#!/usr/bin/env python3
"""Offline regression test suite for HotRadar H1-H9 fixes and invariants.

Usage:
    python3 test_hotradar_regressions.py [path/to/hot_monitor_bot.py]
    python3 -m unittest test_hotradar_regressions.py
    (or set env HOTRADAR_BOT_PATH)
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple


def _resolve_bot_path() -> str:
    if __name__ == "__main__" and len(sys.argv) > 1:
        cand = sys.argv[1]
        if (
            cand
            and not cand.startswith("-")
            and os.path.isfile(cand)
            and os.path.realpath(cand) != os.path.realpath(__file__)
        ):
            sys.argv.pop(1)
            return cand
    env_path = os.environ.get("HOTRADAR_BOT_PATH", "").strip()
    if env_path:
        return env_path
    sibling = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hot_monitor_bot.py")
    if os.path.isfile(sibling):
        return sibling
    return "hot_monitor_bot.py"


BOT_PATH = _resolve_bot_path()


def _load_bot(path: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("hot_monitor_bot_under_test", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


bot = _load_bot(BOT_PATH)


def _close_storage(storage: Any) -> None:
    if hasattr(storage, "close") and callable(storage.close):
        storage.close()
    elif getattr(storage, "_conn", None) is not None:
        storage._conn.close()


class FakeGemini:
    def __init__(
        self,
        picker: Optional[Callable[[List[Any], Sequence[str]], List[Tuple[int, str, str]]]] = None,
        enabled: bool = True,
    ) -> None:
        self.enabled = enabled
        self.calls: List[List[str]] = []
        self._picker = picker

    def filter_breaking_items(self, window: List[Any], keywords: Sequence[str]) -> List[Tuple[int, str, str]]:
        self.calls.append([it.title for it in window])
        if self._picker is not None:
            return self._picker(window, keywords)
        return [(i, f"摘要:{it.title}", "重磅") for i, it in enumerate(window)]


class FakeFetcher:
    def __init__(self, handler: Callable[[Sequence[str], int], Tuple[List[Any], Set[str], Set[str]]]) -> None:
        self._handler = handler

    def fetch_categories_with_status(
        self, categories: Sequence[str], limit_per_source: int = 12
    ) -> Tuple[List[Any], Set[str], Set[str]]:
        return self._handler(categories, limit_per_source)

    def fetch_categories(self, categories: Sequence[str], limit_per_source: int = 12) -> List[Any]:
        items, _, _ = self._handler(categories, limit_per_source)
        return items


class FakeHttp:
    def __init__(self, responder: Callable[[str], Any]) -> None:
        self._responder = responder

    def request(self, url: str, headers: Optional[Dict[str, str]] = None, check_ssrf: bool = True) -> Any:
        return self._responder(url)

    def get(self, url: str, headers: Optional[Dict[str, str]] = None, check_ssrf: bool = True) -> Any:
        return self._responder(url)


def make_resp(payload: Any, status: int = 200, content_type: str = "application/json; charset=utf-8") -> Any:
    if isinstance(payload, bytes):
        body = payload
    elif isinstance(payload, str):
        body = payload.encode("utf-8")
    else:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return types.SimpleNamespace(status=status, body=body, headers={"content-type": content_type})


def make_fetcher(fake_http: FakeHttp) -> Any:
    sig = inspect.signature(bot.SourceFetcher.__init__)
    params = [p for p in sig.parameters if p != "self"]
    mapping = {"http": fake_http, "http_client": fake_http, "client": fake_http, "max_workers": 4}
    try:
        return bot.SourceFetcher(**{p: mapping[p] for p in params if p in mapping})
    except Exception:
        f = object.__new__(bot.SourceFetcher)
        f.http = fake_http
        f.max_workers = 4
        return f


def make_service(
    db_path: str,
    fetcher: Any,
    gemini: Any,
    push_callback: Optional[Callable[..., bool]] = None,
    retention_days: int = 14,
) -> Tuple[Any, Any]:
    storage = bot.Storage(db_path)
    cfg = types.SimpleNamespace(
        retention_days=retention_days,
        default_categories=list(bot.ALL_CATEGORIES),
        default_keywords=[],
        quiet_hours="",
        push_chat_id="10001",
        poll_interval=600,
    )
    sig = inspect.signature(bot.HotMonitorService.__init__)
    params = [p for p in sig.parameters if p != "self"]
    mapping = {
        "config": cfg, "cfg": cfg,
        "storage": storage, "db": storage,
        "fetcher": fetcher,
        "gemini": gemini, "ai": gemini,
        "push_callback": push_callback,
    }
    try:
        svc = bot.HotMonitorService(**{p: mapping[p] for p in params if p in mapping})
    except Exception:
        svc = object.__new__(bot.HotMonitorService)
        svc.config = cfg
        svc.storage = storage
        svc.fetcher = fetcher
        svc.gemini = gemini
        svc.push_callback = push_callback
        svc._poll_lock = threading.Lock()
        svc._last_poll_at = 0.0
        svc._last_poll_summary = ""
    svc.config = cfg
    svc.push_callback = push_callback
    svc.is_enabled = lambda: True
    svc.get_quiet_hours = lambda: ""
    svc.get_push_chat_id = lambda: "10001"
    svc.get_categories = lambda: list(bot.ALL_CATEGORIES)
    svc.get_keywords = lambda: []
    return svc, storage


def mk_item(title: str, url: str, source: str = "OpenAI", category: str = "tech", pub: float = 0.0) -> Any:
    return bot.HotItem(
        title=title,
        url=url,
        source=source,
        category=category,
        summary="测试摘要",
        published_at=pub if pub else time.time(),
    )


class HotRadarRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "hot.db")
        self._storages: List[Any] = []
        self._orig_sleep = bot.time.sleep
        bot.time.sleep = lambda *_a, **_kw: None

    def tearDown(self) -> None:
        bot.time.sleep = self._orig_sleep
        try:
            for st in reversed(self._storages):
                _close_storage(st)
            self._storages.clear()
        finally:
            self._tmp.cleanup()

    def _make_service(
        self,
        fetcher: Any,
        gemini: Any,
        push_callback: Optional[Callable[..., bool]] = None,
        retention_days: int = 14,
        db_path: Optional[str] = None,
    ) -> Tuple[Any, Any]:
        svc, storage = make_service(
            db_path or self.db_path,
            fetcher,
            gemini,
            push_callback=push_callback,
            retention_days=retention_days,
        )
        self._storages.append(storage)
        return svc, storage

    def test_h1_manual_hot_does_not_skip_auto_poll_and_button_works(self) -> None:
        fetcher = FakeFetcher(lambda _c, _l: ([mk_item("OpenAI 发布全新旗舰模型", "https://openai.com/news/flagship")], {"OpenAI"}, set()))
        gemini = FakeGemini()
        pushed: List[str] = []
        svc, storage = self._make_service(fetcher, gemini, lambda _cid, txt, _kb: (pushed.append(txt), True)[1])
        storage.set_setting("baseline_done", "1")

        text, kb = svc.fetch_manual_top6()
        self.assertIn("OpenAI 发布全新旗舰模型", text)
        self.assertIsNotNone(kb)
        row = storage._conn.execute("SELECT id, pushed FROM items").fetchone()
        self.assertEqual(row["pushed"], 3)
        self.assertIn(f"s:{row['id']}", json.dumps(kb, ensure_ascii=False))
        self.assertIsNotNone(storage.get_item(row["id"]))

        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 1)
        self.assertEqual(len(pushed), 1)

        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 1)

    def test_h1_legacy_pushed_zero_row_upgrades_safely(self) -> None:
        fetcher = FakeFetcher(lambda _c, _l: ([mk_item("旧库暂存热点", "https://example.com/legacy0")], {"OpenAI"}, set()))
        gemini = FakeGemini()
        svc, storage = self._make_service(fetcher, gemini, lambda *_a: True)
        storage.set_setting("baseline_done", "1")
        saved = storage.insert_item(mk_item("旧库暂存热点", "https://example.com/legacy0"), pushed=0)
        self.assertIsNotNone(storage.get_item(saved.id))
        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 1)

    def test_h2_push_failure_not_persisted_retries_and_reports_status(self) -> None:
        fetcher = FakeFetcher(lambda _c, _l: ([mk_item("重磅突破新闻", "https://example.com/h2")], {"OpenAI"}, set()))
        gemini = FakeGemini()
        mode = ["false"]
        sent: List[str] = []

        def cb(_cid: str, txt: str, _kb: Any) -> bool:
            if mode[0] == "false":
                return False
            if mode[0] == "raise":
                raise RuntimeError("telegram timeout")
            sent.append(txt)
            return True

        svc, storage = self._make_service(fetcher, gemini, cb)
        storage.set_setting("baseline_done", "1")

        svc.run_poll_cycle()
        self.assertEqual(len(sent), 0)
        self.assertIn("推送失败", svc._last_poll_summary)
        self.assertNotIn("无重磅热点", svc._last_poll_summary)
        self.assertEqual(storage._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 0)

        mode[0] = "raise"
        svc.run_poll_cycle()
        self.assertEqual(storage._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 0)
        self.assertIn("推送失败", svc._last_poll_summary)

        mode[0] = "ok"
        svc.run_poll_cycle()
        self.assertEqual(len(sent), 1)
        self.assertIn("推送 1 条", svc._last_poll_summary)
        rows = storage._conn.execute("SELECT pushed FROM items").fetchall()
        self.assertEqual([r["pushed"] for r in rows], [1])

        svc2, storage2 = self._make_service(
            FakeFetcher(lambda _c, _l: ([mk_item("无回调测试", "https://example.com/h2n")], {"OpenAI"}, set())),
            FakeGemini(),
            push_callback=None,
            db_path=os.path.join(self._tmp.name, "h2_none.db"),
        )
        storage2.set_setting("baseline_done", "1")
        svc2.run_poll_cycle()
        self.assertIn("推送 1 条", svc2._last_poll_summary)

    def test_h3_dedup_window_follows_retention_days(self) -> None:
        title, url = "B站连续挂榜热搜", "https://search.bilibili.com/all?keyword=test"
        fetcher = FakeFetcher(lambda _c, _l: ([mk_item(title, url, source="B站热搜")], {"B站热搜"}, set()))
        gemini = FakeGemini()
        svc, storage = self._make_service(fetcher, gemini, lambda *_a: True, retention_days=14)
        storage.set_setting("baseline_done", "1")

        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 1)

        storage._conn.execute("UPDATE items SET created_at = ?", (time.time() - 49 * 3600,))
        storage._conn.commit()
        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 1)

        storage._conn.execute("UPDATE items SET created_at = ?", (time.time() - 15 * 86400,))
        storage._conn.commit()
        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 2)

    def test_h4_opposite_and_model_diff_preserved_while_true_dups_filtered(self) -> None:
        svc, storage = self._make_service(FakeFetcher(lambda _c, _l: ([], set(), set())), FakeGemini())
        keep_pairs = [
            ("小米SU7降价", "小米SU7涨价"),
            ("特斯拉召回Model3", "特斯拉召回ModelY"),
            ("美联储宣布降息25个基点", "美联储宣布加息25个基点"),
            ("苹果发布新款iPhone", "苹果发布新款iPad"),
        ]
        for idx, (a, b) in enumerate(keep_pairs):
            res = svc._deduplicate_items(
                [mk_item(a, f"https://e.com/a{idx}"), mk_item(b, f"https://e.com/b{idx}")],
                set(),
                [],
                threshold=0.50,
            )
            self.assertEqual(len(res), 2, f"Same-batch falsely deduped: {a} vs {b}")

        for idx, (a, _) in enumerate(keep_pairs):
            storage.insert_item(mk_item(a, f"https://e.com/db{idx}"), pushed=1)
        hashes, grams = storage.get_recent_dedup_state(hours=336)
        new_items = [mk_item(b, f"https://e.com/new{idx}") for idx, (_, b) in enumerate(keep_pairs)]
        self.assertEqual(len(svc._deduplicate_items(new_items, hashes, grams, threshold=0.50)), len(keep_pairs))

        dup_pairs = [
            ("OpenAI 发布 GPT-5", "OpenAI发布GPT-5 - 新浪科技"),
            ("苹果发布iPhone 17 Pro", "苹果发布 iPhone 17 Pro！"),
            ("某公司发布新品 - 新浪财经", "某公司发布新品"),
        ]
        for idx, (a, b) in enumerate(dup_pairs):
            res = svc._deduplicate_items(
                [mk_item(a, f"https://e.com/da{idx}"), mk_item(b, f"https://e.com/db2{idx}")],
                set(),
                [],
                threshold=0.50,
            )
            self.assertEqual(len(res), 1, f"True duplicate missed: {a} vs {b}")

        same_url = svc._deduplicate_items(
            [mk_item("标题甲", "https://e.com/same"), mk_item("完全不同标题乙", "https://e.com/same")],
            set(),
            [],
        )
        self.assertEqual(len(same_url), 1)

    def test_h5_partial_baseline_not_done_backfills_and_caps_retries(self) -> None:
        cycle = [0]

        def fetch_handler(_cats: Sequence[str], _lim: int) -> Tuple[List[Any], Set[str], Set[str]]:
            cycle[0] += 1
            if cycle[0] == 1:
                return ([mk_item("OpenAI 去年旧闻", "https://o.ai/1", source="OpenAI")], {"OpenAI"}, {"IT之家", "坏源"})
            if cycle[0] == 2:
                return (
                    [
                        mk_item("苹果发布 M5 Ultra 芯片", "https://o.ai/2", source="OpenAI"),
                        mk_item("IT之家三天前的旧文章", "https://ithome.com/old", source="IT之家"),
                    ],
                    {"OpenAI", "IT之家"},
                    {"坏源"},
                )
            return (
                [
                    mk_item("IT之家三天前的旧文章", "https://ithome.com/old", source="IT之家"),
                    mk_item("IT之家今日新热点", "https://ithome.com/new", source="IT之家"),
                ],
                {"OpenAI", "IT之家"},
                {"坏源"},
            )

        gemini = FakeGemini()
        pushed: List[str] = []
        svc, storage = self._make_service(
            FakeFetcher(fetch_handler),
            gemini,
            lambda _cid, txt, _kb: (pushed.append(txt), True)[1],
        )

        svc.run_poll_cycle()
        self.assertNotEqual(storage.get_setting("baseline_done"), "1")
        self.assertEqual(storage.get_setting("baseline_done"), "partial")
        pending = json.loads(storage.get_setting("baseline_pending_sources", "{}"))
        self.assertIn("IT之家", pending)
        self.assertIn("坏源", pending)

        svc.run_poll_cycle()
        self.assertEqual(gemini.calls, [["苹果发布 M5 Ultra 芯片"]])
        self.assertEqual(len(pushed), 1)
        self.assertEqual(storage.get_setting("baseline_done"), "partial")

        svc.run_poll_cycle()
        self.assertEqual(gemini.calls[-1], ["IT之家今日新热点"])

        for _ in range(5):
            svc.run_poll_cycle()
        self.assertEqual(json.loads(storage.get_setting("baseline_pending_sources", "{}")), {})
        self.assertEqual(storage.get_setting("baseline_done"), "1")

    def test_h6_and_h7_timestamps_unknown_and_bjt_naive(self) -> None:
        for bad in (None, "", "   ", "3天前", "not-a-date", 0, False, float("nan")):
            self.assertEqual(bot.parse_timestamp(bad), 0.0)
        for bad_ts in (0.0, -1.0, None, "bad", float("nan")):
            self.assertEqual(bot.format_bjt_time(bad_ts), "时间未知")

        it_unknown = bot.HotItem(title="未知时间文章", url="https://e.com/u", source="S", category="tech", published_at=0.0)
        it_unknown.finalize()
        self.assertEqual(it_unknown.published_at, 0.0)
        self.assertEqual(bot.format_bjt_time(it_unknown.published_at), "时间未知")

        svc, _ = self._make_service(FakeFetcher(lambda _c, _l: ([], set(), set())), FakeGemini())
        it_known = bot.HotItem(title="已知时间文章", url="https://e.com/k", source="S", category="tech", published_at=1700000000.0)
        it_known.finalize()
        ordered = svc._interleave_candidates([it_unknown, it_known], [], max_total=10)
        self.assertEqual(ordered[0].title, "已知时间文章")

        cases = {
            "2026-12-26 10:00:00": "12-26 10:00",
            "2026-12-26T10:00:00": "12-26 10:00",
            "Sat, 26 Dec 2026 10:00:00": "12-26 10:00",
            "2026-12-26": "12-26 00:00",
            "Sat, 26 Dec 2026 10:00:00 +0800": "12-26 10:00",
            "2026-12-26T02:00:00Z": "12-26 10:00",
            "2026-12-26T10:00:00+08:00": "12-26 10:00",
        }
        for raw, expected in cases.items():
            ts = bot.parse_timestamp(raw)
            self.assertGreater(ts, 0)
            self.assertEqual(bot.format_bjt_time(ts), expected, f"Failed for {raw}")

    def test_h8_bili_commercial_filtering(self) -> None:
        payload = {
            "list": [
                {"show_name": "商业推广1", "keyword": "ad1", "stat_datas": {"is_commercial": "1"}},
                {"show_name": "商业推广2", "keyword": "ad2", "stat_datas": {"is_commercial": 1}},
                {"show_name": "顶层商业", "keyword": "ad3", "is_commercial": True},
                {"show_name": "正常词条A", "keyword": "okA", "is_commercial": "0", "stat_datas": {"is_commercial": "0"}},
                {"show_name": "正常词条B", "keyword": "okB", "is_commercial": "false", "stat_datas": None},
                {"show_name": "正常词条C", "keyword": "okC", "stat_datas": ["bad"]},
            ]
        }
        fetcher = make_fetcher(FakeHttp(lambda _u: make_resp(payload)))
        src = {"name": "B站热搜", "category": "social", "type": "bili_hotword", "url": "https://s.search.bilibili.com/main/hotword"}
        items, ok = fetcher.fetch_source_status(src, limit=12)
        self.assertTrue(ok)
        self.assertEqual([it.title for it in items], ["正常词条A", "正常词条B", "正常词条C"])
        self.assertTrue(all(it.published_at > 0 for it in items))

    def test_h9_baidu_realtime_istop_handling(self) -> None:
        src = {"name": "百度热搜", "category": "social", "type": "baidu_realtime", "url": "https://top.baidu.com/api/board"}

        p1 = {"data": {"cards": [{"content": [
            {"word": "要升温了！明起寒潮影响趋于结束", "isTop": False},
            {"word": "4架无人机抬棺 官方最新回应", "isTop": False},
        ]}]}}
        items1 = make_fetcher(FakeHttp(lambda _u: make_resp(p1)))._fetch_baidu_realtime(src)
        self.assertEqual([i.title for i in items1], ["要升温了！明起寒潮影响趋于结束", "4架无人机抬棺 官方最新回应"])

        p2 = {"data": {"cards": [{"content": [
            {"word": "置顶宣传", "isTop": "1"},
            {"word": "普通热搜1", "isTop": "0"},
            {"word": "普通热搜2", "isTop": "false"},
        ]}]}}
        items2 = make_fetcher(FakeHttp(lambda _u: make_resp(p2)))._fetch_baidu_realtime(src)
        self.assertEqual([i.title for i in items2], ["普通热搜1", "普通热搜2"])

        p3 = {"data": {"cards": [{"content": [{"word": "疑似置顶"}, {"word": "普通热搜"}]}]}}
        items3 = make_fetcher(FakeHttp(lambda _u: make_resp(p3)))._fetch_baidu_realtime(src)
        self.assertEqual([i.title for i in items3], ["普通热搜"])

    def test_invariants_gemini_retry_rejected_pushed2_and_parsers(self) -> None:
        fail_first = [True]

        def picker(window: List[Any], _kw: Sequence[str]) -> List[Tuple[int, str, str]]:
            if fail_first[0]:
                fail_first[0] = False
                raise RuntimeError("429")
            return []

        fetcher = FakeFetcher(lambda _c, _l: ([mk_item("普通新闻", "https://e.com/inv")], {"OpenAI"}, set()))
        gemini = FakeGemini(picker=picker)
        svc, storage = self._make_service(fetcher, gemini, lambda *_a: True)
        storage.set_setting("baseline_done", "1")

        svc.run_poll_cycle()
        self.assertEqual(storage._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 0)
        svc.run_poll_cycle()
        self.assertEqual(storage._conn.execute("SELECT pushed FROM items").fetchone()["pushed"], 2)
        svc.run_poll_cycle()
        self.assertEqual(len(gemini.calls), 2)

        src = {"name": "B站热搜", "category": "social", "type": "bili_hotword", "url": "https://s.search.bilibili.com/main/hotword"}
        self.assertEqual(make_fetcher(FakeHttp(lambda _u: make_resp(b"", status=500))).fetch_source_status(src), ([], False))
        self.assertEqual(make_fetcher(FakeHttp(lambda _u: make_resp({"list": []}))).fetch_source_status(src), ([], True))

        v2_src = {"name": "V2EX", "category": "tech", "type": "v2ex_json", "url": "https://www.v2ex.com/api/topics/hot.json"}
        v2_items, v2_ok = make_fetcher(FakeHttp(lambda _u: make_resp([
            {"title": "V2测试", "url": "https://www.v2ex.com/t/1", "replies": "12", "created": int(time.time()) - 60}
        ]))).fetch_source_status(v2_src)
        self.assertTrue(v2_ok)
        self.assertEqual(len(v2_items), 1)

        rss_xml = (
            '<?xml version="1.0" encoding="utf-8"?><rss><channel><item>'
            '<title><![CDATA[A & B 新闻]]></title><link>https://e.com/rss1</link>'
            '<description>Tom & Jerry</description><pubDate>2026-12-26 10:00:00</pubDate>'
            '</item></channel></rss>'
        )
        rss_src = {"name": "RSS测试", "category": "tech", "type": "rss", "url": "https://e.com/feed.xml"}
        rss_items, rss_ok = make_fetcher(FakeHttp(lambda _u: make_resp(rss_xml, content_type="application/xml"))).fetch_source_status(rss_src)
        self.assertTrue(rss_ok)
        self.assertEqual(len(rss_items), 1)
        self.assertEqual(bot.format_bjt_time(rss_items[0].published_at), "12-26 10:00")


if __name__ == "__main__":
    unittest.main(verbosity=2)
