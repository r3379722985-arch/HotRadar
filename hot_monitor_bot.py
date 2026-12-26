#!/usr/bin/env python3
"""
HotMonitorBot - 轻量级实时热点监控 + 多平台写帖文案助手 (纯 Python 3 标准库)
适配低配 Debian 12 VPS (1 vCPU / 1GB RAM)，常驻内存 < 50MB，零第三方依赖。
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import datetime
import email.utils
import gc
import hashlib
import html
import html.parser
import http.client
import ipaddress
import json
import logging
import os
import pathlib
import re
import signal
import socket
import sqlite3
import ssl
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

__version__ = "2.2.0"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 HotMonitorBot/2.2"
)

BJT = datetime.timezone(datetime.timedelta(hours=8))

CATEGORY_LABELS: Dict[str, str] = {
    "ai": "AI前沿",
    "tech": "科技数码",
    "game": "游戏ACG",
    "trend": "全网热搜",
    "custom": "自定义话题",
}

ALL_CATEGORIES: Tuple[str, ...] = ("ai", "tech", "game", "trend")

GEMINI_MODEL_CHAIN: Tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
)

MODE_LABELS: Dict[str, str] = {
    "x": "X 中文",
    "xen": "X 英文",
    "xhh": "小黑盒帖",
    "gen": "通用多平台",
    "all": "三平台全写",
    "deep": "深挖背景要点",
}

REWRITE_ANGLES: Tuple[str, ...] = (
    "默认视角：客观提炼核心亮点，兼顾信息密度与社区传播感",
    "反常识/锐评视角：抓住大家容易忽略的痛点或行业反差，切入更犀利但不抬杠",
    "普通人/实操影响视角：聚焦这件事对普通玩家、开发者或日常用户的实际改变",
    "吃瓜复盘视角：用轻松讲故事的口吻交代来龙去脉，引发评论区讨论",
    "极简克制视角：极致精炼、信息纯度拉满，冷静抛出一句耐人寻味的结语",
)

IRON_RULES_PROMPT = """【铁律：事实边界与纯文本输出】
1. 事实铁律：绝对只能基于【已核实参考素材】中明确出现的信息写作。严禁编造任何素材里没出现的具体数字、价格、日期、版本号、跑分、销量、人物原话或未证实的因果细节；如果素材信息有限（例如只有热搜词和几条新闻标题），就只围绕已确认的核心事件与讨论角度展开，绝不强行补全细节。
2. 纯文本铁律：禁止输出任何 Markdown 语法符号！绝对不能出现 **、*、###、---、___、反引号、[文字](链接)、> 引用符。用自然换行、中文全角方括号【】和普通序号排版。
3. 去 AI 味铁律：严禁使用套话——"近日"、"据悉"、"值得关注的是"、"不仅如此"、"总而言之"、"让我们拭目以待"、"引发广泛热议"、"是一把双刃剑"、"标志着…迈出重要一步"、"重磅来袭"、"震撼发布"、"不得不说"。"""

FILTER_RULES_PROMPT = """降噪筛选：一票否决——电商促销/打折/史低/国补/补贴攻略/领券/带货软文；厂商公关通稿/空洞战略合作/获奖喜报/常规融资；日常小版本维护更新；无实锤情绪八卦；同一事件最多保留 1 条。放行门槛——AI 重大发布/开源格局/定价冲击；科技重磅新品反转/重大漏洞/政策突变；游戏重磅新作/口碑反转/厂商争议；破圈热搜。严格 JSON：{"picks":[{"id":..,"summary":"一句话看点","reason":"为什么值得发帖"}]}，0 条时返回空数组。"""

TRACKING_PARAMS: Set[str] = {
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "twclid", "igshid",
    "mc_cid", "mc_eid", "ref", "ref_src", "ref_url", "referrer", "source",
    "spm", "from", "isappinstalled", "share_id", "si", "feature", "s",
    "vd_source", "share_source", "share_medium", "guccounter", "oc",
}

SENSITIVE_HEADERS: Set[str] = {"authorization", "cookie", "x-goog-api-key", "proxy-authorization"}

CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
BENCHMARK_NET = ipaddress.ip_network("198.18.0.0/15")

# 已在硅谷节点实测可稳定直连的数据源列表
DATA_SOURCES: List[Dict[str, str]] = [
    # AI 前沿
    {
        "id": "openai_rss",
        "name": "OpenAI",
        "category": "ai",
        "type": "rss",
        "url": "https://openai.com/news/rss.xml",
    },
    {
        "id": "google_ai_rss",
        "name": "Google AI Blog",
        "category": "ai",
        "type": "rss",
        "url": "https://blog.google/technology/ai/rss/",
    },
    {
        "id": "verge_ai_rss",
        "name": "The Verge AI",
        "category": "ai",
        "type": "rss",
        "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    },
    {
        "id": "hf_blog_rss",
        "name": "HuggingFace Blog",
        "category": "ai",
        "type": "rss",
        "url": "https://huggingface.co/blog/feed.xml",
    },
    {
        "id": "gnews_ai_rss",
        "name": "Google News AI",
        "category": "ai",
        "type": "rss",
        "url": (
            "https://news.google.com/rss/search?"
            "q=AI+OR+OpenAI+OR+Claude+OR+Gemini+OR+DeepSeek+when:1d"
            "&hl=en-US&gl=US&ceid=US:en"
        ),
    },
    # 科技数码
    {
        "id": "hn_rss",
        "name": "HackerNews",
        "category": "tech",
        "type": "rss",
        "url": "https://hnrss.org/frontpage?points=100&count=10",
    },
    {
        "id": "ithome_rss",
        "name": "IT之家",
        "category": "tech",
        "type": "rss",
        "url": "https://www.ithome.com/rss/",
    },
    {
        "id": "solidot_rss",
        "name": "Solidot",
        "category": "tech",
        "type": "rss",
        "url": "https://www.solidot.org/index.rss",
    },
    {
        "id": "v2ex_hot",
        "name": "V2EX热门",
        "category": "tech",
        "type": "v2ex_json",
        "url": "https://www.v2ex.com/api/topics/hot.json",
    },
    {
        "id": "gnews_tech_cn",
        "name": "Google News 科技",
        "category": "tech",
        "type": "rss",
        "url": (
            "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY"
            "?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        ),
    },
    # 游戏 / ACG
    {
        "id": "yystv_rss",
        "name": "游研社",
        "category": "game",
        "type": "rss",
        "url": "https://www.yystv.cn/rss/feed",
    },
    {
        "id": "gcores_rss",
        "name": "机核",
        "category": "game",
        "type": "rss",
        "url": "https://www.gcores.com/rss",
    },
    # 全网实时热搜
    {
        "id": "bili_hotword",
        "name": "B站热搜",
        "category": "trend",
        "type": "bili_hotword",
        "url": "https://s.search.bilibili.com/main/hotword",
    },
    {
        "id": "baidu_realtime",
        "name": "百度热搜",
        "category": "trend",
        "type": "baidu_realtime",
        "url": "https://top.baidu.com/api/board?platform=wise&tab=realtime",
    },
    {
        "id": "gnews_cn_top",
        "name": "Google News 中文热点",
        "category": "trend",
        "type": "rss",
        "url": "https://news.google.com/rss?hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    },
]

XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CDATA_BLOCK_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
DOCTYPE_RE = re.compile(r"<!DOCTYPE\b[^>]*?(?:\[.*?\])?\s*>", re.DOTALL | re.IGNORECASE)
BARE_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)")
TAG_PREFIX_RE = re.compile(r"<(/?)[a-zA-Z0-9_-]+:([a-zA-Z0-9_-]+)")
ATTR_PREFIX_RE = re.compile(r"(\s)[a-zA-Z0-9_-]+:([a-zA-Z0-9_-]+\s*=)")
WHITESPACE_RE = re.compile(r"\s+")
URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'\]\)\u3000-\u303f\uff00-\uffef]+")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

logger = logging.getLogger("hot_monitor_bot")


# ============================================================================
# 1. Config & Utilities
# ============================================================================


def _env_int(name: str, default: int, min_val: int, max_val: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(min_val, min(max_val, val))


@dataclasses.dataclass
class Config:
    telegram_bot_token: str
    gemini_api_key: str
    default_chat_id: str
    allowed_chat_ids: Set[str]
    db_path: str
    default_interval_min: int
    default_quiet_hours: str
    http_timeout: int
    max_fetch_bytes: int
    max_workers: int
    retention_days: int
    log_level: str

    @classmethod
    def from_env(cls) -> "Config":
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        default_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        allowed_raw = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
        allowed: Set[str] = set()
        if allowed_raw:
            for part in re.split(r"[,;\s]+", allowed_raw):
                if part.strip():
                    allowed.add(part.strip())
        if default_chat:
            allowed.add(default_chat)

        base_dir = pathlib.Path(__file__).resolve().parent
        db_path = os.environ.get("HOT_DB_PATH", "").strip() or str(base_dir / "hot_monitor.db")

        return cls(
            telegram_bot_token=token,
            gemini_api_key=gemini_key,
            default_chat_id=default_chat,
            allowed_chat_ids=allowed,
            db_path=db_path,
            default_interval_min=_env_int("HOT_INTERVAL_MIN", 20, 5, 1440),
            default_quiet_hours=os.environ.get("HOT_QUIET_HOURS", "23:30-08:00").strip() or "23:30-08:00",
            http_timeout=_env_int("HOT_HTTP_TIMEOUT", 12, 5, 60),
            max_fetch_bytes=_env_int("HOT_MAX_BYTES", 1024 * 1024, 262144, 8 * 1024 * 1024),
            max_workers=_env_int("HOT_MAX_WORKERS", 3, 1, 8),
            retention_days=_env_int("HOT_RETENTION_DAYS", 14, 1, 90),
            log_level=(os.environ.get("HOT_LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        )


def truncate_text(text: str, max_len: int) -> str:
    cleaned = WHITESPACE_RE.sub(" ", (text or "")).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def extract_urls(text: str) -> List[str]:
    urls: List[str] = []
    for raw in URL_IN_TEXT_RE.findall(text or ""):
        cleaned = raw.rstrip(".,;:!?`'\"")
        if cleaned:
            urls.append(cleaned)
    return urls


def canonicalize_url(url: str) -> str:
    if not url:
        return ""
    url = html.unescape(url.strip())
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return url
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if (scheme == "http" and netloc.endswith(":80")) or (
        scheme == "https" and netloc.endswith(":443")
    ):
        netloc = netloc.rsplit(":", 1)[0]
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    kept: List[Tuple[str, str]] = []
    if parsed.query:
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False):
            kl = k.lower()
            if kl.startswith("utm_") or kl in TRACKING_PARAMS:
                continue
            kept.append((k, v))
        kept.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urllib.parse.urlencode(kept, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def hash_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def normalize_title(title: str) -> str:
    t = html.unescape(title or "").strip().lower()
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\s+[-–—|]\s+[^-–—|]{1,28}$", "", t)
    t = re.sub(r"[^\w\u4e00-\u9fff]+", "", t)
    return t


def char_2grams(norm_text: str) -> Set[str]:
    if not norm_text:
        return set()
    if len(norm_text) < 2:
        return {norm_text}
    return {norm_text[i : i + 2] for i in range(len(norm_text) - 1)}


def jaccard_sets(ga: Set[str], gb: Set[str]) -> float:
    if not ga or not gb:
        return 0.0
    union = len(ga | gb)
    return (len(ga & gb) / union) if union else 0.0


class TitleGrams(set):
    """Set[str] subclass carrying normalized title for conflict-aware dedup."""

    __slots__ = ("norm_title",)

    def __init__(self, norm_title: str, grams: Optional[Set[str]] = None) -> None:
        super().__init__(char_2grams(norm_title) if grams is None else grams)
        self.norm_title = norm_title


_ANTONYM_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("涨价", "降价"), ("提价", "降价"), ("上涨", "下跌"), ("大涨", "大跌"),
    ("暴涨", "暴跌"), ("上调", "下调"), ("加息", "降息"), ("增持", "减持"),
    ("买入", "卖出"), ("利好", "利空"), ("盈利", "亏损"), ("增长", "下滑"),
    ("增长", "下降"), ("上升", "下降"), ("突破", "跌破"), ("批准", "驳回"),
    ("批准", "否决"), ("通过", "否决"), ("支持", "反对"), ("同意", "拒绝"),
    ("允许", "禁止"), ("解禁", "封禁"), ("开放", "关闭"), ("开启", "关闭"),
    ("上线", "下线"), ("上架", "下架"), ("开源", "闭源"), ("免费", "收费"),
    ("取消", "恢复"), ("暂停", "恢复"), ("停止", "启动"), ("放弃", "重启"),
    ("收购", "出售"), ("入职", "离职"), ("招聘", "裁员"), ("扩招", "裁员"),
    ("胜诉", "败诉"), ("获胜", "落败"), ("承认", "否认"), ("证实", "辟谣"),
    ("确认", "否认"), ("宣布", "否认"), ("升级", "降级"), ("提速", "降速"),
    ("放宽", "收紧"), ("升温", "降温"), ("提前", "推迟"), ("提前", "延期"),
)
_SINGLE_CHAR_ANTONYMS: Set[Tuple[str, str]] = {
    ("涨", "降"), ("涨", "跌"), ("加", "降"), ("加", "减"), ("升", "降"),
    ("增", "减"), ("多", "少"), ("开", "关"), ("进", "退"), ("买", "卖"),
    ("赢", "输"), ("胜", "败"), ("盈", "亏"), ("高", "低"), ("大", "小"),
    ("早", "晚"), ("前", "后"), ("新", "旧"), ("停", "启"), ("禁", "放"),
    ("正", "反"), ("是", "否"), ("有", "无"), ("未", "已"),
}
_CN_DIGITS = set("零〇一二两三四五六七八九十百千万亿")
_NEGATION_MARKERS = {
    "不", "未", "非", "没", "没有", "不再", "不会", "并未",
    "否认", "辟谣", "取消", "禁止", "拒绝", "停止", "暂停", "放弃",
}


def _titles_conflict(norm_a: str, norm_b: str) -> bool:
    if not norm_a or not norm_b or norm_a == norm_b:
        return False
    toks_a = set(re.findall(r"[a-z0-9]+", norm_a))
    toks_b = set(re.findall(r"[a-z0-9]+", norm_b))
    if (toks_a - toks_b) and (toks_b - toks_a):
        return True
    for w1, w2 in _ANTONYM_PAIRS:
        if (w1 in norm_a and w2 in norm_b and w2 not in norm_a and w1 not in norm_b) or (
            w2 in norm_a and w1 in norm_b and w1 not in norm_a and w2 not in norm_b
        ):
            return True
    import difflib

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, norm_a, norm_b).get_opcodes():
        if tag == "replace":
            da, db = norm_a[i1:i2], norm_b[j1:j2]
            if (da, db) in _SINGLE_CHAR_ANTONYMS or (db, da) in _SINGLE_CHAR_ANTONYMS:
                return True
            if (da in _NEGATION_MARKERS) != (db in _NEGATION_MARKERS):
                return True
            if da and db and da != db and all(c in _CN_DIGITS for c in da) and all(c in _CN_DIGITS for c in db):
                return True
        elif tag in ("insert", "delete"):
            diff = norm_b[j1:j2] if tag == "insert" else norm_a[i1:i2]
            if diff in _NEGATION_MARKERS:
                return True
    return False


def _is_truthy_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0 and val == val
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return False


def parse_timestamp(raw: Any) -> float:
    now = time.time()
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts > 1e12:
            ts /= 1000.0
        return ts if 946684800 < ts < now + 86400 else 0.0

    s = str(raw).strip()
    if not s:
        return 0.0
    if s.isdigit():
        return parse_timestamp(int(s))

    iso = s
    if iso.endswith(("Z", "z")):
        iso = iso[:-1] + "+00:00"
    iso = re.sub(r"\.(\d{6})\d+", r".\1", iso)
    try:
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BJT)
        return dt.timestamp()
    except ValueError:
        pass

    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=BJT)
            return dt.timestamp()
    except (TypeError, ValueError, IndexError):
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            dt = datetime.datetime.strptime(s[:19], fmt)
            return dt.replace(tzinfo=BJT).timestamp()
        except ValueError:
            continue
    return 0.0


def format_bjt_time(ts: float) -> str:
    try:
        val = float(ts)
        if not (val > 0):
            return "时间未知"
        dt = datetime.datetime.fromtimestamp(val, tz=BJT)
        return dt.strftime("%m-%d %H:%M")
    except Exception:
        return "时间未知"


def parse_quiet_range(spec: str) -> Optional[Tuple[int, int]]:
    s = (spec or "").strip().lower()
    if not s or s == "off":
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$", s)
    if not m:
        return None
    h1, m1, h2, m2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= h2 <= 23 and 0 <= m2 <= 59):
        return None
    return (h1 * 60 + m1, h2 * 60 + m2)


def is_in_quiet_hours(spec: str, now_dt: Optional[datetime.datetime] = None) -> bool:
    parsed = parse_quiet_range(spec)
    if not parsed:
        return False
    start_min, end_min = parsed
    dt = now_dt or datetime.datetime.now(BJT)
    cur_min = dt.hour * 60 + dt.minute
    if start_min == end_min:
        return False
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


def get_rss_mb() -> float:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(int(parts[1]) / 1024.0, 1)
    except OSError:
        pass
    return 0.0


def safe_callback_data(raw: str) -> str:
    """Guarantee Telegram callback_data is strictly <= 64 UTF-8 bytes."""
    encoded = raw.encode("utf-8")
    if len(encoded) <= 64:
        return raw
    raise ValueError(f"callback_data exceeds 64 bytes: {len(encoded)} ({raw})")


def utf16_len(text: str) -> int:
    """Telegram enforces 4096 limit in UTF-16 code units (astral emoji = 2 units)."""
    return len(text.encode("utf-16-le")) // 2


def _utf16_prefix_limit(text: str, max_units: int) -> int:
    units = 0
    for idx, ch in enumerate(text):
        w = 2 if ord(ch) > 0xFFFF else 1
        if units + w > max_units:
            return idx
        units += w
    return len(text)


def _find_best_breakpoint(window: str, min_pos: int) -> int:
    """Breakpoint priority: double newline > single newline > sentence end > space."""
    pos = window.rfind("\n\n")
    if pos >= min_pos:
        return pos + 2

    pos = window.rfind("\n")
    if pos >= min_pos:
        return pos + 1

    best_sent = -1
    for marker in ("。", "！", "？", "；", ". ", "! ", "? ", "; "):
        p = window.rfind(marker)
        if p >= min_pos:
            end_p = p + len(marker)
            if end_p > best_sent:
                best_sent = end_p
    if best_sent >= min_pos:
        return best_sent

    pos = window.rfind(" ")
    if pos >= min_pos:
        return pos + 1

    return len(window)


def split_telegram_text(text: str, max_utf16_units: int = 4000) -> List[str]:
    """Split text strictly under Telegram's 4096 UTF-16 code-unit limit."""
    cap = min(max(256, max_utf16_units), 4096)
    remaining = (text or "").strip()
    if not remaining:
        return []
    if utf16_len(remaining) <= cap:
        return [remaining]

    chunks: List[str] = []
    while remaining:
        if utf16_len(remaining) <= cap:
            chunks.append(remaining)
            break
        limit_idx = _utf16_prefix_limit(remaining, cap)
        if limit_idx <= 0:
            limit_idx = 1
        window = remaining[:limit_idx]
        cut = _find_best_breakpoint(window, min_pos=max(1, limit_idx // 3))
        piece = remaining[:cut].rstrip()
        if not piece:
            piece = remaining[:limit_idx]
            cut = limit_idx
        chunks.append(piece)
        remaining = remaining[cut:].lstrip()
    return [c for c in chunks if c]


def strip_markdown(text: str) -> str:
    """剥离模型误输出的 Markdown 标记，同时保护 URL 原样、#标签、全角【】与段落换行。"""
    if not text:
        return ""
    out = text.replace("\r\n", "\n").replace("\r", "\n")
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL | re.IGNORECASE)
    # 围栏代码块保留内部内容
    out = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", out)
    out = out.replace("```", "")
    # Markdown 链接 [文本](URL) -> 文本 URL
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 \2", out)

    # 临时保护 URL，防止其中的下划线或星号被 Markdown 清洗规则破坏
    saved_urls: List[str] = []

    def _stash_url(match: re.Match[str]) -> str:
        idx = len(saved_urls)
        saved_urls.append(match.group(0))
        return f"\x00URL{idx}\x00"

    out = URL_IN_TEXT_RE.sub(_stash_url, out)

    # 标题行 ### 标题 -> 标题（# 后需空白，保护 #AI 标签）
    out = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", out)
    # 分割线 --- / *** / ___
    out = re.sub(r"(?m)^\s*(?:[-*_]\s*){3,}$", "", out)
    # 引用行 >
    out = re.sub(r"(?m)^\s*>\s?", "", out)
    # 无序列表 "* " -> "• "
    out = re.sub(r"(?m)^(\s*)\*\s+", r"\1• ", out)
    # 粗体 / 斜体 / 删除线 / 反引号
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out)
    out = re.sub(r"__(.+?)__", r"\1", out)
    out = re.sub(r"~~(.+?)~~", r"\1", out)
    out = re.sub(r"`([^`\n]+)`", r"\1", out)
    out = re.sub(r"(?<!\*)\*([^*\n]{1,160})\*(?!\*)", r"\1", out)
    # 清理残余双星号、反引号、连续下划线
    out = out.replace("**", "").replace("`", "")
    out = re.sub(r"_{2,}", "", out)

    # 还原 URL
    for idx, original_url in enumerate(saved_urls):
        out = out.replace(f"\x00URL{idx}\x00", original_url)

    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


# ============================================================================
# 2. Pinned-IP SSRF-Safe HTTP Client (Anti-DNS-Rebinding TOCTOU)
# ============================================================================


class SSRFBlockedError(ValueError):
    """Raised when any resolved IP, host, or scheme violates SSRF policy."""


def _is_ip_public(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        elif ip_obj.sixtofour is not None:
            if not _is_ip_public(str(ip_obj.sixtofour)):
                return False
        elif ip_obj.teredo is not None:
            server, client = ip_obj.teredo
            if not (_is_ip_public(str(server)) and _is_ip_public(str(client))):
                return False

    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in CGNAT_NET or ip_obj in BENCHMARK_NET:
            return False

    if (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    return True


def _normalize_ascii_host(host: str) -> str:
    raw = (host or "").strip().lower().rstrip(".")
    if not raw:
        raise SSRFBlockedError("Empty host")
    try:
        ipaddress.ip_address(raw)
        return raw
    except ValueError:
        pass
    try:
        return raw.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SSRFBlockedError(f"Invalid IDNA host: {raw}") from exc


def resolve_and_validate_ips(ascii_host: str, port: int) -> List[str]:
    """
    Resolve DNS once and validate EVERY returned IP is public.
    Returns deduplicated validated IPs (IPv4 prioritized first to avoid IPv6 blackholes).
    """
    if (
        ascii_host in ("localhost", "localhost.localdomain")
        or ascii_host.endswith(".local")
        or ascii_host.endswith(".internal")
        or ascii_host.endswith(".localhost")
    ):
        raise SSRFBlockedError(f"Blocked local hostname: {ascii_host}")

    ip_obj: Any = None
    try:
        ip_obj = ipaddress.ip_address(ascii_host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if not _is_ip_public(ascii_host):
            raise SSRFBlockedError(f"Blocked non-public IP literal: {ascii_host}")
        return [ascii_host]

    try:
        infos = socket.getaddrinfo(ascii_host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for {ascii_host}: {exc}") from exc

    if not infos:
        raise SSRFBlockedError(f"No DNS records for {ascii_host}")

    v4_ips: List[str] = []
    v6_ips: List[str] = []
    seen: Set[str] = set()
    for info in infos:
        family = info[0]
        ip_str = info[4][0]
        if not _is_ip_public(ip_str):
            raise SSRFBlockedError(f"Host {ascii_host} resolved to non-public IP {ip_str}")
        if ip_str not in seen:
            seen.add(ip_str)
            if family == socket.AF_INET:
                v4_ips.append(ip_str)
            else:
                v6_ips.append(ip_str)

    ordered = v4_ips + v6_ips
    if not ordered:
        raise SSRFBlockedError(f"No usable public IP for {ascii_host}")
    return ordered


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection connecting directly to a pre-validated pinned IP with original Host header."""

    def __init__(
        self,
        orig_host: str,
        port: int,
        pinned_ip: str,
        timeout: float,
    ) -> None:
        super().__init__(host=orig_host, port=port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._pinned_ip, self.port),
            self.timeout,
            self.source_address,
        )
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection connecting to a pinned IP while keeping SNI & cert verification on orig_host."""

    def __init__(
        self,
        orig_host: str,
        port: int,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host=orig_host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_sock = socket.create_connection(
            (self._pinned_ip, self.port),
            self.timeout,
            self.source_address,
        )
        try:
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


@dataclasses.dataclass
class HTTPResult:
    status: int
    body: bytes
    headers: Dict[str, str]
    final_url: str


def _build_request_target(parsed: urllib.parse.SplitResult) -> str:
    raw_path = parsed.path or "/"
    safe_path = urllib.parse.quote(raw_path, safe="/:@!$&'()*+,;=-._~%")
    if parsed.query:
        safe_query = urllib.parse.quote(parsed.query, safe="/:@!$&'()*+,;=-._~?%")
        return f"{safe_path}?{safe_query}"
    return safe_path


class SafeHTTPClient:
    """Thread-safe pinned-IP HTTP/HTTPS client with per-hop SSRF validation and bounded reads."""

    def __init__(self, timeout: int = 12, max_bytes: int = 1024 * 1024) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_decompressed_bytes = max_bytes * 4
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = True
        self._ssl_ctx.verify_mode = ssl.CERT_REQUIRED

    def _read_bounded(self, resp: http.client.HTTPResponse, max_bytes: Optional[int] = None) -> bytes:
        cap = max_bytes or self.max_bytes
        chunks: List[bytes] = []
        total = 0
        while True:
            try:
                chunk = resp.read(32768)
            except http.client.IncompleteRead as exc:
                if exc.partial:
                    rem = max(0, cap - total)
                    chunks.append(exc.partial[:rem])
                break
            if not chunk:
                break
            total += len(chunk)
            if total > cap:
                overflow = total - cap
                chunks.append(chunk[:-overflow])
                break
            chunks.append(chunk)
        return b"".join(chunks)

    def _decompress(self, data: bytes, encoding: str) -> bytes:
        enc = (encoding or "").lower().strip()
        if not enc or enc == "identity":
            return data
        if "gzip" in enc:
            try:
                decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                return decomp.decompress(data, self.max_decompressed_bytes)
            except zlib.error:
                return data
        if "deflate" in enc:
            for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
                try:
                    decomp = zlib.decompressobj(wbits)
                    return decomp.decompress(data, self.max_decompressed_bytes)
                except zlib.error:
                    continue
        return data

    def _open_and_send(
        self,
        scheme: str,
        host: str,
        port: int,
        pinned_ip: Optional[str],
        method: str,
        target: str,
        headers: Dict[str, str],
        data: Optional[bytes],
        timeout: float,
        max_bytes: Optional[int],
        conn_tracker: Optional[Callable[[Optional[http.client.HTTPConnection]], None]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        if pinned_ip is not None:
            if scheme == "https":
                conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
                    orig_host=host,
                    port=port,
                    pinned_ip=pinned_ip,
                    timeout=timeout,
                    context=self._ssl_ctx,
                )
            else:
                conn = _PinnedHTTPConnection(
                    orig_host=host,
                    port=port,
                    pinned_ip=pinned_ip,
                    timeout=timeout,
                )
        else:
            if scheme == "https":
                conn = http.client.HTTPSConnection(
                    host=host, port=port, timeout=timeout, context=self._ssl_ctx
                )
            else:
                conn = http.client.HTTPConnection(host=host, port=port, timeout=timeout)

        if conn_tracker:
            conn_tracker(conn)
        try:
            conn.request(method, target, body=data, headers=headers)
            resp = conn.getresponse()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            raw = self._read_bounded(resp, max_bytes=max_bytes)
            body = self._decompress(raw, resp_headers.get("content-encoding", ""))
            return status, resp_headers, body
        finally:
            if conn_tracker:
                conn_tracker(None)
            try:
                conn.close()
            except Exception:
                pass

    def request(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        data: Optional[bytes] = None,
        timeout: Optional[int] = None,
        check_ssrf: bool = True,
        max_redirects: int = 5,
        max_bytes: Optional[int] = None,
        conn_tracker: Optional[Callable[[Optional[http.client.HTTPConnection]], None]] = None,
    ) -> HTTPResult:
        current_url = url
        current_method = method.upper()
        current_data = data
        current_headers = dict(headers or {})
        eff_timeout = float(timeout or self.timeout)

        for _ in range(max_redirects + 1):
            parsed = urllib.parse.urlsplit(current_url)
            scheme = parsed.scheme.lower()
            if scheme not in ("http", "https"):
                raise SSRFBlockedError(f"Unsupported scheme: {scheme}")
            ascii_host = _normalize_ascii_host(parsed.hostname or "")
            port = parsed.port or (443 if scheme == "https" else 80)
            target = _build_request_target(parsed)

            req_headers = {
                "User-Agent": USER_AGENT,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "*/*",
                "Connection": "close",
            }
            for hk, hv in current_headers.items():
                if hk.lower() != "host":
                    req_headers[hk] = hv
            if current_data is not None:
                req_headers["Content-Length"] = str(len(current_data))
            else:
                req_headers.pop("Content-Length", None)

            if check_ssrf:
                pinned_ips = resolve_and_validate_ips(ascii_host, port)
                last_exc: Optional[Exception] = None
                status = 0
                resp_headers: Dict[str, str] = {}
                body = b""
                succeeded = False
                for ip_candidate in pinned_ips[:3]:
                    try:
                        status, resp_headers, body = self._open_and_send(
                            scheme=scheme,
                            host=ascii_host,
                            port=port,
                            pinned_ip=ip_candidate,
                            method=current_method,
                            target=target,
                            headers=req_headers,
                            data=current_data,
                            timeout=eff_timeout,
                            max_bytes=max_bytes,
                            conn_tracker=conn_tracker,
                        )
                        succeeded = True
                        break
                    except (OSError, http.client.HTTPException) as exc:
                        last_exc = exc
                        continue
                if not succeeded:
                    raise last_exc or OSError(f"Failed to connect to {ascii_host}")
            else:
                status, resp_headers, body = self._open_and_send(
                    scheme=scheme,
                    host=ascii_host,
                    port=port,
                    pinned_ip=None,
                    method=current_method,
                    target=target,
                    headers=req_headers,
                    data=current_data,
                    timeout=eff_timeout,
                    max_bytes=max_bytes,
                    conn_tracker=conn_tracker,
                )

            if status in (301, 302, 303, 307, 308) and "location" in resp_headers:
                loc = resp_headers["location"].strip()
                if "\r" in loc or "\n" in loc:
                    raise SSRFBlockedError("Invalid CRLF in redirect Location header")
                next_url = urllib.parse.urljoin(current_url, loc)
                next_parsed = urllib.parse.urlsplit(next_url)
                next_host = (next_parsed.hostname or "").strip().lower()
                if next_host != ascii_host or (next_parsed.scheme or "").lower() != scheme:
                    current_headers = {
                        k: v for k, v in current_headers.items() if k.lower() not in SENSITIVE_HEADERS
                    }
                if status in (301, 302, 303) and current_method != "HEAD":
                    current_method = "GET"
                    current_data = None
                    current_headers = {
                        k: v
                        for k, v in current_headers.items()
                        if k.lower() not in ("content-type", "content-length")
                    }
                current_url = next_url
                continue

            return HTTPResult(
                status=status,
                body=body,
                headers=resp_headers,
                final_url=current_url,
            )

        raise OSError(f"Too many redirects for {url}")


def decode_bytes(data: bytes, content_type: str = "") -> str:
    candidates: List[str] = []
    if content_type:
        m = re.search(r"charset=([^\s;\"']+)", content_type, re.IGNORECASE)
        if m:
            candidates.append(m.group(1).strip())
    head = data[:512]
    m_xml = re.search(rb'encoding=["\']([a-zA-Z0-9._-]+)["\']', head)
    if m_xml:
        candidates.append(m_xml.group(1).decode("ascii", errors="ignore"))
    m_meta = re.search(rb'charset=["\']?([a-zA-Z0-9._-]+)', head, re.IGNORECASE)
    if m_meta:
        candidates.append(m_meta.group(1).decode("ascii", errors="ignore"))
    candidates.extend(["utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"])

    seen: Set[str] = set()
    for enc in candidates:
        el = enc.lower()
        if el in seen:
            continue
        seen.add(el)
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


class _SimpleHTMLStripper(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "iframe"):
            self._skip += 1
        elif t in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "iframe") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            self._parts.append(data)

    def text(self) -> str:
        return WHITESPACE_RE.sub(" ", "".join(self._parts)).strip()


def strip_html(raw: str, max_len: int = 320) -> str:
    if not raw:
        return ""
    p = _SimpleHTMLStripper()
    try:
        p.feed(raw)
        p.close()
        txt = p.text()
    except Exception:
        txt = WHITESPACE_RE.sub(" ", re.sub(r"<[^>]+>", " ", raw)).strip()
    return truncate_text(html.unescape(txt), max_len)


class _ArticleExtractor(html.parser.HTMLParser):
    """Extract readable title, meta description, and body paragraphs from web pages."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "form", "button"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta_desc = ""
        self._in_title = False
        self._skip_depth = 0
        self._in_article = 0
        self._in_p = False
        self._cur_p: List[str] = []
        self._article_paras: List[str] = []
        self._all_paras: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t == "meta" and not self.meta_desc:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            key = (attr_map.get("name") or attr_map.get("property") or "").lower()
            if key in ("description", "og:description", "twitter:description"):
                content = WHITESPACE_RE.sub(" ", attr_map.get("content", "")).strip()
                if len(content) >= 20:
                    self.meta_desc = content
            return

        if t in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in ("article", "main"):
            self._in_article += 1
        elif t in ("p", "h1", "h2", "h3", "li", "blockquote"):
            self._in_p = True
            self._cur_p = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t in ("article", "main"):
            if self._in_article > 0:
                self._in_article -= 1
        elif t in ("p", "h1", "h2", "h3", "li", "blockquote") and self._in_p:
            para = WHITESPACE_RE.sub(" ", "".join(self._cur_p)).strip()
            self._in_p = False
            self._cur_p = []
            if len(para) >= 18:
                self._all_paras.append(para)
                if self._in_article > 0:
                    self._article_paras.append(para)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title and not self.title:
            self.title = WHITESPACE_RE.sub(" ", data).strip()
        elif self._in_p:
            self._cur_p.append(data)

    def get_content(self, max_chars: int = 3800) -> Tuple[str, str]:
        chosen = self._article_paras if len("".join(self._article_paras)) >= 220 else self._all_paras
        out_lines: List[str] = []
        total = 0
        if self.meta_desc and not any(self.meta_desc[:30] in p for p in chosen[:3]):
            out_lines.append(self.meta_desc)
            total += len(self.meta_desc) + 1
        for p in chosen:
            if total + len(p) > max_chars:
                rem = max_chars - total
                if rem > 60:
                    out_lines.append(p[:rem] + "…")
                break
            out_lines.append(p)
            total += len(p) + 1
        return self.title, "\n".join(out_lines)


def fetch_article_text(http: SafeHTTPClient, url: str, max_chars: int = 3800) -> Tuple[str, str]:
    """Fetch external web page with pinned-IP SSRF protection and extract readable title + body."""
    try:
        resp = http.request(
            url,
            headers={"Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5"},
            timeout=12,
            check_ssrf=True,
            max_bytes=1200 * 1024,
        )
    except SSRFBlockedError as exc:
        logger.warning("SSRF blocked for %s: %s", url, exc)
        return "", ""
    except Exception as exc:
        logger.warning("Article fetch failed for %s: %s", url, exc)
        return "", ""

    if resp.status < 200 or resp.status >= 300 or not resp.body:
        return "", ""

    ctype = resp.headers.get("content-type", "").lower()
    if ctype and not any(k in ctype for k in ("html", "text", "xml", "json")):
        return "", ""

    text = decode_bytes(resp.body, ctype)
    if "text/plain" in ctype:
        return "", truncate_text(text, max_chars)

    parser = _ArticleExtractor()
    try:
        parser.feed(text)
        parser.close()
        return parser.get_content(max_chars=max_chars)
    except Exception:
        return "", strip_html(text, max_chars)


# ============================================================================
# 3. Data Model & SQLite Storage
# ============================================================================


@dataclasses.dataclass
class HotItem:
    title: str
    url: str
    source: str
    category: str
    summary: str = ""
    published_at: float = 0.0
    is_hotword: bool = False
    # Filled by storage / pipeline
    id: int = 0
    canonical_url: str = ""
    url_hash: str = ""
    norm_title: str = ""
    created_at: float = 0.0
    pushed: int = 0  # 0=待推送临时行, 1=已推送/基线, 2=AI已筛选淘汰, 3=手动/hot暂存
    ai_summary: str = ""
    ai_reason: str = ""
    cached_context: str = ""

    def finalize(self) -> None:
        self.title = truncate_text(html.unescape(self.title), 220)
        self.summary = truncate_text(self.summary, 360)
        self.canonical_url = canonicalize_url(self.url) if self.url else ""
        self.norm_title = normalize_title(self.title)
        if self.canonical_url:
            self.url_hash = hash_key(self.canonical_url)
        else:
            self.url_hash = hash_key(f"{self.source}:{self.norm_title}")
        if not self.published_at or self.published_at < 0:
            self.published_at = 0.0


class Storage:
    """Thread-safe SQLite store with bounded page cache and 14-day auto cleanup."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        pathlib.Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cache_kb = _env_int("HOT_SQLITE_CACHE_KB", 2000, 512, 16384)
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute(f"PRAGMA cache_size=-{cache_kb};")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url_hash TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    norm_title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    published_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    is_hotword INTEGER NOT NULL DEFAULT 0,
                    pushed INTEGER NOT NULL DEFAULT 0,
                    ai_summary TEXT NOT NULL DEFAULT '',
                    ai_reason TEXT NOT NULL DEFAULT '',
                    cached_context TEXT NOT NULL DEFAULT ''
                )
                """
            )
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(items)").fetchall()
            }
            if "ai_summary" not in cols:
                self._conn.execute(
                    "ALTER TABLE items ADD COLUMN ai_summary TEXT NOT NULL DEFAULT ''"
                )

            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_items_url_hash ON items(url_hash)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_items_created_at ON items(created_at)")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def _row_to_item(self, row: sqlite3.Row) -> HotItem:
        return HotItem(
            id=int(row["id"]),
            url_hash=row["url_hash"],
            canonical_url=row["canonical_url"],
            title=row["title"],
            norm_title=row["norm_title"],
            source=row["source"],
            category=row["category"],
            summary=row["summary"],
            url=row["url"],
            published_at=float(row["published_at"]),
            created_at=float(row["created_at"]),
            is_hotword=bool(row["is_hotword"]),
            pushed=int(row["pushed"]),
            ai_summary=row["ai_summary"],
            ai_reason=row["ai_reason"],
            cached_context=row["cached_context"],
        )

    def get_recent_dedup_state(self, hours: int = 14 * 24) -> Tuple[Set[str], List[Set[str]]]:
        """Return seen url_hashes and precomputed 2-gram sets from the last N hours."""
        cutoff = time.time() - hours * 3600
        with self._lock:
            rows = self._conn.execute(
                "SELECT url_hash, norm_title FROM items WHERE created_at >= ? AND pushed IN (1, 2)",
                (cutoff,),
            ).fetchall()
        hashes = {r["url_hash"] for r in rows}
        title_grams: List[Set[str]] = [TitleGrams(r["norm_title"]) for r in rows if r["norm_title"]]
        return hashes, title_grams

    def find_by_url_hash(self, url_hash: str) -> Optional[HotItem]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM items WHERE url_hash = ? ORDER BY id DESC LIMIT 1",
                (url_hash,),
            ).fetchone()
            return self._row_to_item(row) if row else None

    def insert_item(self, item: HotItem, pushed: int = 0) -> HotItem:
        item.finalize()
        now = time.time()
        item.created_at = now
        item.pushed = pushed
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO items (
                    url_hash, canonical_url, title, norm_title, source, category,
                    summary, url, published_at, created_at, is_hotword, pushed,
                    ai_summary, ai_reason, cached_context
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.url_hash,
                    item.canonical_url,
                    item.title,
                    item.norm_title,
                    item.source,
                    item.category,
                    item.summary,
                    item.url,
                    item.published_at,
                    item.created_at,
                    1 if item.is_hotword else 0,
                    item.pushed,
                    item.ai_summary,
                    item.ai_reason,
                    item.cached_context[:4500],
                ),
            )
            item.id = int(cur.lastrowid)
        return item

    def upsert_for_manual(self, item: HotItem) -> HotItem:
        item.finalize()
        existing = self.find_by_url_hash(item.url_hash)
        if existing:
            return existing
        return self.insert_item(item, pushed=3)

    def get_item(self, item_id: int) -> Optional[HotItem]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row) if row else None

    def mark_pushed(self, item_id: int, ai_summary: str = "", ai_reason: str = "") -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE items
                SET pushed = 1,
                    ai_summary = COALESCE(NULLIF(?, ''), ai_summary),
                    ai_reason = COALESCE(NULLIF(?, ''), ai_reason)
                WHERE id = ?
                """,
                (ai_summary, ai_reason, item_id),
            )

    def delete_pending_item(self, item_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM items WHERE id = ? AND pushed = 0", (item_id,))

    def update_cached_context(self, item_id: int, context: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE items SET cached_context = ? WHERE id = ?",
                (context[:4500], item_id),
            )

    def count_items(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM items").fetchone()
            return int(row["cnt"]) if row else 0

    def cleanup_old(self, retention_days: int = 14) -> int:
        cutoff = time.time() - max(1, retention_days) * 86400
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM items WHERE created_at < ?", (cutoff,))
            deleted = cur.rowcount
        if deleted > 0:
            with self._lock:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    if deleted >= 200:
                        self._conn.execute("VACUUM;")
                except sqlite3.Error:
                    pass
        return deleted


# ============================================================================
# 4. Source Fetcher (XML/CDATA/Bare-& Tolerant + JSON + Google News Grounding)
# ============================================================================


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _sanitize_xml(xml_text: str) -> str:
    """
    Strip illegal XML 1.0 control chars and DOCTYPE, unwrap CDATA by escaping &, <, >,
    and escape all bare & (including inside broken/unclosed CDATA segments).
    """
    cleaned = XML_INVALID_CHARS_RE.sub("", xml_text).lstrip("\ufeff \t\r\n")
    cleaned = DOCTYPE_RE.sub("", cleaned)

    def _cdata_to_escaped(match: re.Match[str]) -> str:
        inner = match.group(1)
        return inner.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    cleaned = CDATA_BLOCK_RE.sub(_cdata_to_escaped, cleaned)
    cleaned = cleaned.replace("<![CDATA[", "").replace("]]>", "")
    cleaned = BARE_AMP_RE.sub("&amp;", cleaned)
    return cleaned


def _parse_xml_tolerant(xml_text: str) -> Optional[ET.Element]:
    sanitized = _sanitize_xml(xml_text)
    idx = sanitized.find("<")
    if idx > 0:
        sanitized = sanitized[idx:]
    try:
        return ET.fromstring(sanitized)
    except ET.ParseError as exc:
        if "unbound prefix" in str(exc).lower():
            stripped = TAG_PREFIX_RE.sub(r"<\1\2", sanitized)
            stripped = ATTR_PREFIX_RE.sub(r"\1\2", stripped)
            try:
                return ET.fromstring(stripped)
            except ET.ParseError:
                return None
        return None


def _extract_atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _local_tag(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "".join(child.itertext())).strip()
        if not href:
            continue
        rel = (child.attrib.get("rel") or "alternate").lower()
        if rel == "alternate":
            return html.unescape(href)
        if rel != "self" and not fallback:
            fallback = html.unescape(href)
    return fallback


class SourceFetcher:
    """Concurrent fetcher for all verified AI/Tech/Game/Trend sources."""

    def __init__(self, http: SafeHTTPClient, max_workers: int = 3) -> None:
        self.http = http
        self.max_workers = max_workers

    def parse_rss_xml(
        self,
        xml_text: str,
        source_name: str,
        category: str,
        limit: int = 12,
    ) -> List[HotItem]:
        root = _parse_xml_tolerant(xml_text)
        if root is None:
            logger.warning("XML parse failed: %s", source_name)
            return []

        root_tag = _local_tag(root.tag)
        nodes: List[ET.Element] = []
        if root_tag == "feed":
            nodes = [el for el in root if _local_tag(el.tag) == "entry"]
        elif root_tag == "rss":
            for ch in root:
                if _local_tag(ch.tag) == "channel":
                    nodes.extend(el for el in ch if _local_tag(el.tag) == "item")
        elif root_tag == "rdf":
            nodes = [el for el in root if _local_tag(el.tag) == "item"]
        else:
            nodes = [el for el in root.iter() if _local_tag(el.tag) in ("item", "entry")]

        items: List[HotItem] = []
        for node in nodes[:limit]:
            title = ""
            link = ""
            guid = ""
            summary = ""
            pub_raw = ""
            if _local_tag(node.tag) == "entry":
                link = _extract_atom_link(node)

            for child in node:
                lt = _local_tag(child.tag)
                txt = "".join(child.itertext()).strip()
                if lt == "title" and not title:
                    title = strip_html(txt, 220)
                elif lt == "link" and not link:
                    raw_link = (child.attrib.get("href") or "").strip() or txt
                    link = html.unescape(raw_link)
                elif lt == "guid" and not guid:
                    guid = html.unescape(txt)
                elif lt in ("description", "summary", "content", "encoded") and not summary:
                    if txt:
                        summary = strip_html(txt, 320)
                elif lt in ("pubdate", "published", "updated", "date") and not pub_raw:
                    pub_raw = txt

            if not link and guid.startswith(("http://", "https://")):
                link = guid
            if not title:
                continue

            item = HotItem(
                title=title,
                url=link,
                source=source_name,
                category=category,
                summary=summary,
                published_at=parse_timestamp(pub_raw),
                is_hotword=False,
            )
            item.finalize()
            items.append(item)
        return items

    def _fetch_rss(self, src: Dict[str, str], limit: int = 12) -> List[HotItem]:
        resp = self.http.request(
            src["url"],
            headers={
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.8"
            },
            check_ssrf=True,
        )
        if resp.status < 200 or resp.status >= 300 or not resp.body:
            logger.warning("RSS HTTP %d: %s", resp.status, src["name"])
            return []
        xml_text = decode_bytes(resp.body, resp.headers.get("content-type", ""))
        return self.parse_rss_xml(xml_text, src["name"], src["category"], limit=limit)

    def _fetch_v2ex(self, src: Dict[str, str], limit: int = 12) -> List[HotItem]:
        resp = self.http.request(src["url"], headers={"Accept": "application/json"}, check_ssrf=True)
        if resp.status < 200 or resp.status >= 300 or not resp.body:
            logger.warning("V2EX HTTP %d", resp.status)
            return []
        data = json.loads(decode_bytes(resp.body, resp.headers.get("content-type", "")))
        if not isinstance(data, list):
            return []
        items: List[HotItem] = []
        for entry in data[:limit]:
            if not isinstance(entry, dict):
                continue
            title = (entry.get("title") or "").strip()
            url = (entry.get("url") or "").strip()
            if not title or not url:
                continue
            replies = int(entry.get("replies") or 0)
            node_title = ""
            if isinstance(entry.get("node"), dict):
                node_title = (entry["node"].get("title") or "").strip()
            content = strip_html(entry.get("content") or "", 240)
            prefix = f"[{node_title} · {replies}回复] " if node_title else f"[{replies}回复] "
            item = HotItem(
                title=title,
                url=url,
                source=src["name"],
                category=src["category"],
                summary=prefix + content,
                published_at=parse_timestamp(entry.get("created")),
                is_hotword=False,
            )
            item.finalize()
            items.append(item)
        return items

    def _fetch_bili_hotword(self, src: Dict[str, str], limit: int = 12) -> List[HotItem]:
        resp = self.http.request(src["url"], headers={"Accept": "application/json"}, check_ssrf=True)
        if resp.status < 200 or resp.status >= 300 or not resp.body:
            logger.warning("B站热搜 HTTP %d", resp.status)
            return []
        data = json.loads(decode_bytes(resp.body, resp.headers.get("content-type", "")))
        raw_list = data.get("list") or data.get("data", {}).get("trending", {}).get("list") or []
        items: List[HotItem] = []
        now = time.time()
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            stat_datas = entry.get("stat_datas")
            stat_comm = stat_datas.get("is_commercial") if isinstance(stat_datas, dict) else None
            if _is_truthy_flag(entry.get("is_commercial")) or _is_truthy_flag(stat_comm):
                continue
            kw = (entry.get("show_name") or entry.get("keyword") or "").strip()
            if not kw:
                continue
            search_kw = (entry.get("keyword") or kw).strip()
            url = f"https://search.bilibili.com/all?keyword={urllib.parse.quote(search_kw)}"
            item = HotItem(
                title=kw,
                url=url,
                source=src["name"],
                category=src["category"],
                summary="B站实时热搜词条",
                published_at=now,
                is_hotword=True,
            )
            item.finalize()
            items.append(item)
            if len(items) >= limit:
                break
        return items

    def _fetch_baidu_realtime(self, src: Dict[str, str], limit: int = 12) -> List[HotItem]:
        resp = self.http.request(src["url"], headers={"Accept": "application/json"}, check_ssrf=True)
        if resp.status < 200 or resp.status >= 300 or not resp.body:
            logger.warning("百度热搜 HTTP %d", resp.status)
            return []
        data = json.loads(decode_bytes(resp.body, resp.headers.get("content-type", "")))
        cards = data.get("data", {}).get("cards") or []
        extracted: List[Dict[str, Any]] = []
        for card in cards:
            if not isinstance(card, dict):
                continue
            content_list = card.get("content") or []
            for elem in content_list:
                if not isinstance(elem, dict):
                    continue
                inner = elem.get("content")
                if isinstance(inner, list):
                    for sub in inner:
                        if isinstance(sub, dict):
                            extracted.append(sub)
                else:
                    extracted.append(elem)

        items: List[HotItem] = []
        now = time.time()
        # 仅跳过真正的置顶项；若完全无 isTop 字段则保留首条兜底跳过
        has_top_flag = any("isTop" in e for e in extracted)
        for idx, entry in enumerate(extracted):
            if _is_truthy_flag(entry.get("isTop")) or (not has_top_flag and idx == 0):
                continue
            word = (entry.get("word") or entry.get("query") or "").strip()
            if not word:
                continue
            desc = truncate_text(entry.get("desc") or "", 220)
            url = (entry.get("rawUrl") or entry.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                url = f"https://www.baidu.com/s?wd={urllib.parse.quote(word)}"
            item = HotItem(
                title=word,
                url=url,
                source=src["name"],
                category=src["category"],
                summary=desc or "百度实时热搜词条",
                published_at=now,
                is_hotword=True,
            )
            item.finalize()
            items.append(item)
            if len(items) >= limit:
                break
        return items

    def fetch_source_status(self, src: Dict[str, str], limit: int = 12) -> Tuple[List[HotItem], bool]:
        import copy

        class _HttpStatusProxy:
            def __init__(self, inner: Any) -> None:
                self._inner = inner
                self.failed = False

            def _record(self, resp: Any) -> Any:
                st = getattr(resp, "status", 200)
                self.failed = st < 200 or st >= 300 or not getattr(resp, "body", b"")
                return resp

            def request(self, *args: Any, **kwargs: Any) -> Any:
                return self._record(self._inner.request(*args, **kwargs))

            def get(self, *args: Any, **kwargs: Any) -> Any:
                return self._record(self._inner.get(*args, **kwargs))

            def __getattr__(self, attr: str) -> Any:
                return getattr(self._inner, attr)

        worker = copy.copy(self)
        proxy = _HttpStatusProxy(self.http) if getattr(self, "http", None) is not None else None
        if proxy is not None:
            worker.http = proxy
        stype = src["type"]
        try:
            if stype == "rss":
                res = worker._fetch_rss(src, limit=limit)
            elif stype == "v2ex_json":
                res = worker._fetch_v2ex(src, limit=limit)
            elif stype == "bili_hotword":
                res = worker._fetch_bili_hotword(src, limit=limit)
            elif stype == "baidu_realtime":
                res = worker._fetch_baidu_realtime(src, limit=limit)
            else:
                return [], False
            return res, not (proxy is not None and proxy.failed)
        except SSRFBlockedError as exc:
            logger.warning("SSRF blocked source %s: %s", src["name"], exc)
        except Exception as exc:
            logger.warning("Fetch failed [%s]: %s", src["name"], exc)
        return [], False

    def fetch_source(self, src: Dict[str, str], limit: int = 12) -> List[HotItem]:
        items, _ = self.fetch_source_status(src, limit=limit)
        return items

    def fetch_categories_with_status(
        self, categories: Sequence[str], limit_per_source: int = 12
    ) -> Tuple[List[HotItem], Set[str], Set[str]]:
        cat_set = set(categories)
        targets = [s for s in DATA_SOURCES if s["category"] in cat_set]
        if not targets:
            return [], set(), set()
        collected: List[HotItem] = []
        ok_sources: Set[str] = set()
        failed_sources: Set[str] = set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            future_map = {
                pool.submit(self.fetch_source_status, src, limit_per_source): src["name"]
                for src in targets
            }
            for fut in concurrent.futures.as_completed(future_map):
                name = future_map[fut]
                try:
                    res, ok = fut.result()
                    logger.debug("Source %-18s -> %d items (ok=%s)", name, len(res), ok)
                    collected.extend(res)
                    if ok:
                        ok_sources.add(name)
                    else:
                        failed_sources.add(name)
                except Exception as exc:
                    logger.warning("Source worker error [%s]: %s", name, exc)
                    failed_sources.add(name)
        return collected, ok_sources, failed_sources

    def fetch_categories(self, categories: Sequence[str], limit_per_source: int = 12) -> List[HotItem]:
        items, _, _ = self.fetch_categories_with_status(categories, limit_per_source=limit_per_source)
        return items

    def search_google_news(self, query: str, limit: int = 6) -> List[Tuple[str, str]]:
        """
        优先查询 Google News 中文 RSS 拉取相关报道标题作事实参考；
        若查询为纯英文且中文结果少于 2 条，自动回退英文 Google News RSS。
        """
        q = re.sub(r"\s+[-–—|]\s+[^-–—|]{1,28}$", "", (query or "").strip())
        q = truncate_text(q, 80)
        if not q:
            return []

        def _query_url(hl: str, gl: str, ceid: str) -> List[Tuple[str, str]]:
            url = (
                "https://news.google.com/rss/search?"
                f"q={urllib.parse.quote(q)}&hl={hl}&gl={gl}&ceid={ceid}"
            )
            try:
                resp = self.http.request(url, timeout=10, check_ssrf=True)
                if resp.status < 200 or resp.status >= 300 or not resp.body:
                    return []
                xml_text = decode_bytes(resp.body, resp.headers.get("content-type", ""))
                items = self.parse_rss_xml(xml_text, "Google News", "trend", limit=limit)
                return [(it.title, it.summary) for it in items]
            except Exception as exc:
                logger.warning("Google News lookup (%s) failed for '%s': %s", hl, q, exc)
                return []

        results = _query_url("zh-CN", "CN", "CN:zh-Hans")
        if len(results) < 2 and not CJK_CHAR_RE.search(q):
            en_results = _query_url("en-US", "US", "US:en")
            if en_results:
                results = en_results
        return results[:limit]


# ============================================================================
# 5. Gemini REST Client (Model Fallback Chain + 429 Cooldown + Anti-Hallucination)
# ============================================================================


class GeminiClient:
    """Zero-dependency Gemini REST client with 429 cooldown & fallback chain."""

    API_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(
        self,
        api_key: str,
        http: SafeHTTPClient,
        models: Sequence[str] = GEMINI_MODEL_CHAIN,
    ) -> None:
        self.api_key = api_key
        self.http = http
        self.models = tuple(models)
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}
        self._last_used_model: str = self.models[0] if self.models else ""

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def status_summary(self) -> str:
        if not self.enabled:
            return "未配置 GEMINI_API_KEY"
        now = time.time()
        with self._lock:
            parts = []
            for m in self.models:
                rem = int(self._cooldowns.get(m, 0) - now)
                parts.append(f"{m}({f'冷却{rem}s' if rem > 0 else '可用'})")
            return f"上次成功: {self._last_used_model} | " + ", ".join(parts)

    def _candidate_models(self) -> List[str]:
        """Return all ready models; if all are cooling, probe only the soonest-expiring one."""
        now = time.time()
        with self._lock:
            ready = [m for m in self.models if self._cooldowns.get(m, 0) <= now]
            if ready:
                return ready
            soonest = min(self.models, key=lambda m: self._cooldowns.get(m, 0))
            return [soonest]

    def _set_cooldown(self, model: str, seconds: int) -> None:
        with self._lock:
            self._cooldowns[model] = time.time() + seconds

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.5,
        max_output_tokens: int = 1600,
        json_mode: bool = False,
    ) -> str:
        if not self.enabled:
            raise RuntimeError("GEMINI_API_KEY 未配置")

        gen_cfg: Dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        }
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        last_error = "未知错误"
        for model in self._candidate_models():
            url = self.API_TEMPLATE.format(model=model)
            try:
                resp = self.http.request(
                    url,
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": self.api_key,
                    },
                    data=encoded,
                    timeout=45,
                    check_ssrf=False,
                    max_redirects=2,
                )
            except Exception as exc:
                last_error = f"{model} 网络异常: {exc}"
                logger.warning("Gemini request error [%s]: %s", model, exc)
                self._set_cooldown(model, 30)
                continue

            if 200 <= resp.status < 300:
                try:
                    data = json.loads(decode_bytes(resp.body))
                    candidates = data.get("candidates") or []
                    if not candidates:
                        last_error = f"{model} 返回空候选"
                        continue
                    parts = candidates[0].get("content", {}).get("parts") or []
                    text_parts = [
                        p.get("text", "")
                        for p in parts
                        if isinstance(p, dict) and p.get("text") and not p.get("thought")
                    ]
                    result = "".join(text_parts).strip()
                    if result:
                        with self._lock:
                            self._last_used_model = model
                            self._cooldowns.pop(model, None)
                        return result
                    last_error = f"{model} 返回空文本"
                except Exception as exc:
                    last_error = f"{model} 响应解析失败: {exc}"
                    continue
            elif resp.status == 429:
                retry_sec = 120
                ra = resp.headers.get("retry-after", "").strip()
                if ra.isdigit():
                    retry_sec = max(30, min(600, int(ra)))
                logger.warning(
                    "Gemini 429 rate-limited [%s], cooling %ds and falling back",
                    model,
                    retry_sec,
                )
                self._set_cooldown(model, retry_sec)
                last_error = f"{model} HTTP 429 限流"
            elif resp.status == 404:
                logger.warning("Gemini 404 model unavailable [%s], cooling 600s", model)
                self._set_cooldown(model, 600)
                last_error = f"{model} HTTP 404 不可用"
            elif resp.status >= 500:
                logger.warning("Gemini HTTP %d [%s], cooling 45s", resp.status, model)
                self._set_cooldown(model, 45)
                last_error = f"{model} HTTP {resp.status}"
            else:
                snippet = truncate_text(decode_bytes(resp.body[:300]), 180)
                logger.warning("Gemini HTTP %d [%s]: %s", resp.status, model, snippet)
                self._set_cooldown(model, 60)
                last_error = f"{model} HTTP {resp.status}: {snippet}"

        raise RuntimeError(f"所有 Gemini 模型暂不可用 ({last_error})")

    @staticmethod
    def extract_json(raw: str) -> Any:
        cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()
        fence = re.search(r"```(?:json)?\s*([\{\[].*?[\}\]])\s*```", cleaned, flags=re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        else:
            start_obj = cleaned.find("{")
            start_arr = cleaned.find("[")
            starts = [x for x in (start_obj, start_arr) if x != -1]
            if starts:
                s = min(starts)
                end_ch = "}" if cleaned[s] == "{" else "]"
                e = cleaned.rfind(end_ch)
                if e > s:
                    cleaned = cleaned[s : e + 1]
        return json.loads(cleaned)

    def filter_breaking_items(
        self,
        candidates: List[HotItem],
        keywords: Sequence[str],
    ) -> List[Tuple[int, str, str]]:
        """
        对候选列表（使用 1..N 临时批次索引）筛选 0~3 条真正值得发帖的高热/高讨论度条目。
        返回 [(batch_idx_0based, 一句话看点 summary, 为什么值得发帖 reason)]。
        """
        if not candidates or not self.enabled:
            return []

        window = candidates[:40]
        compact = [
            {
                "id": idx,
                "cat": CATEGORY_LABELS.get(it.category, it.category),
                "source": it.source,
                "title": it.title,
                "snippet": truncate_text(it.summary, 140),
            }
            for idx, it in enumerate(window, 1)
        ]
        kw_note = (
            f"用户特别关注的关键词（满足放行门槛时优先考虑）：{', '.join(keywords)}。"
            if keywords
            else ""
        )

        sys_prompt = (
            "你是资深科技/AI/游戏内容主编，负责从新抓取的资讯中严格筛选 0 到 3 条真正值得发帖的爆款热点。\n"
            f"{IRON_RULES_PROMPT}\n\n"
            f"{FILTER_RULES_PROMPT}\n"
            '注意：每次最多选 3 条，没有达标的就返回 {"picks":[]}；summary 和 reason 均用简短大白话（各 18~45 字），严禁 Markdown 符号与编造素材外事实。'
        )
        user_prompt = f"{kw_note}\n【已核实参考素材】（候选热点列表）：\n{json.dumps(compact, ensure_ascii=False)}"

        raw = self.generate(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=0.2,
            max_output_tokens=800,
            json_mode=True,
        )
        parsed = self.extract_json(raw)
        if isinstance(parsed, dict):
            rows = parsed.get("picks")
            if rows is None:
                rows = parsed.get("selected", [])
        elif isinstance(parsed, list):
            rows = parsed
        else:
            rows = []

        if not isinstance(rows, list):
            return []

        result: List[Tuple[int, str, str]] = []
        seen_idx: Set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                batch_id = int(row.get("id"))
            except (TypeError, ValueError):
                continue
            zero_idx = batch_id - 1
            if zero_idx < 0 or zero_idx >= len(window) or zero_idx in seen_idx:
                continue
            summary = truncate_text(strip_markdown(str(row.get("summary") or "")).strip(), 90)
            reason = truncate_text(strip_markdown(str(row.get("reason") or "")).strip(), 90)
            if not summary and reason:
                summary = reason
            if not reason:
                reason = "热度与社区讨论度较高，适合切入点评。"
            result.append((zero_idx, summary, reason))
            seen_idx.add(zero_idx)
            if len(result) >= 3:
                break
        return result

    def generate_post(
        self,
        mode: str,
        title: str,
        url: str,
        source: str,
        facts_context: str,
        angle_idx: int = 0,
    ) -> str:
        angle_desc = REWRITE_ANGLES[angle_idx % len(REWRITE_ANGLES)]

        mode_specs: Dict[str, Tuple[str, int]] = {
            "x": (
                "任务：写 X (Twitter) 中文推文。\n"
                "排版结构（纯文本，用全角【】分段）：\n"
                "【主力版】120~240 字，高网感、去营销号味、有鲜明观点，读起来像真人博主顺手发的点评，末尾附 2~4 个精准 #标签。\n"
                "【极简快讯版】50~90 字，只留已核实的最硬核信息 + 一句短评 + 2 个 #标签。",
                1100,
            ),
            "xen": (
                "Task: Write English X (Twitter) posts strictly grounded in 【已核实参考素材】.\n"
                "Plain text only, ZERO Markdown (no **, *, ###, ---, backticks, >). Natural human tone, no corporate/AI hype.\n"
                "Output format:\n"
                "【Single Post】Idiomatic English tweet strictly under 270 characters including 1-2 #hashtags.\n"
                "【2-Tweet Mini Thread】\n"
                "1/ Hook + verified core fact (under 270 chars)\n"
                "2/ Why it matters + sharp takeaway or question (under 270 chars)",
                1000,
            ),
            "xhh": (
                "任务：写小黑盒社区帖子（受众为玩家、数码极客、二次元/游戏圈，极度反感官腔与营销号）。\n"
                "排版结构（纯文本，用全角【】分段）：\n"
                "【备选标题】给出 3 个接地气、有点击欲但不标题党的备选标题（用 1. 2. 3. 换行排列）。\n"
                "【正文】220~420 字，有社区讨论感和自然吐槽节奏，只讲素材里确有其事的内容，分段清晰不堆砌。\n"
                "【结尾抛问】1~2 句自然引导盒友在评论区站队或讨论的互动问题。\n"
                "【建议标签】3~5 个小黑盒话题 #标签。",
                1450,
            ),
            "gen": (
                "任务：写一套适配小红书 / 微博 / 即刻 / B站动态的通用多平台中文文案。\n"
                "排版结构（纯文本，用全角【】分段）：\n"
                "【吸睛标题】2 个短平快标题（15~22字，用 1. 2. 排列）。\n"
                "【通用正文】180~320 字，短句分行、可读性强，讲清已核实的核心事件 + 为什么值得关心 + 一句轻互动结尾。\n"
                "【建议标签】4~6 个通用 #标签。",
                1300,
            ),
            "all": (
                "任务：一次性输出三大平台可直接复制发布的纯文本文案（紧凑实用，不啰嗦）：\n"
                "【X 中文】120~220 字主力版（高网感去AI味 + Tag） + 一条 60 字极简快讯版。\n"
                "【X 英文】一条地道英文短推（严格 <=270 字符，含 1~2 个 #Tag）。\n"
                "【小黑盒帖】2 个接地气备选标题 + 200~320 字社区讨论感正文 + 结尾抛问 + 标签。",
                2200,
            ),
            "deep": (
                "任务：深挖这件事的背景与可聊要点，帮博主快速备课写长文或回复评论区。\n"
                "排版结构（纯文本，用全角【】分段）：\n"
                "【已核实核心事实】3~5 条严格出自参考素材的要点（绝不补造数字/日期/原话）。\n"
                "【背景与看点】这件事在行业或圈子里为什么有讨论度。\n"
                "【评论区争议/讨论角度】2~3 个最容易引发互动和站队的切入点。\n"
                "【信息缺口与防翻车提醒】目前素材里尚未证实、发帖时不要过度发挥的地方。",
                1600,
            ),
        }

        spec_text, max_tokens = mode_specs.get(mode, mode_specs["x"])
        sys_prompt = (
            f"{IRON_RULES_PROMPT}\n"
            f"4. 本次切入角度：{angle_desc}\n\n"
            f"{spec_text}"
        )

        verified_material = (
            facts_context
            or "仅有上述标题与来源信息，暂无正文或延伸报道。请严格围绕标题本身切入讨论，绝不编造任何具体数字、价格、日期、版本号或细节。"
        )
        user_prompt = (
            "【已核实参考素材】\n"
            f"标题/话题：{title}\n"
            f"来源：{source}\n"
            f"链接：{url or '无直接文章链接（热搜词条/自定义话题）'}\n\n"
            f"{verified_material}"
        )

        raw = self.generate(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=0.62 if angle_idx > 0 else 0.45,
            max_output_tokens=max_tokens,
            json_mode=False,
        )
        return strip_markdown(raw)


# ============================================================================
# 6. HotMonitorService (Core Orchestrator - Standalone or Embeddable)
# ============================================================================


class HotMonitorService:
    """
    核心业务编排层：去重、基线冷启动、定时巡检、事实抓取与写帖生成。
    可直接被独立 TelegramBot 调用，也可 import 挂载到现有 Bot 框架。
    """

    def __init__(
        self,
        config: Config,
        storage: Storage,
        http: SafeHTTPClient,
        fetcher: SourceFetcher,
        gemini: GeminiClient,
        push_callback: Optional[Callable[[str, str, Optional[Dict[str, Any]]], bool]] = None,
    ) -> None:
        self.config = config
        self.storage = storage
        self.http = http
        self.fetcher = fetcher
        self.gemini = gemini
        self.push_callback = push_callback

        self._stop_event = threading.Event()
        self._poll_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._last_poll_at: float = 0.0
        self._last_poll_summary: str = "尚未执行"
        self._init_default_settings()

    def _init_default_settings(self) -> None:
        defaults = {
            "enabled": "1",
            "interval_min": str(self.config.default_interval_min),
            "quiet_hours": self.config.default_quiet_hours,
            "categories": ",".join(ALL_CATEGORIES),
            "keywords": "",
            "baseline_done": "0",
            "push_chat_id": self.config.default_chat_id,
        }
        for k, v in defaults.items():
            if self.storage.get_setting(k, "__MISSING__") == "__MISSING__":
                self.storage.set_setting(k, v)
            elif k == "push_chat_id" and not self.storage.get_setting(k) and v:
                self.storage.set_setting(k, v)

    # --- Settings Accessors ---

    def is_enabled(self) -> bool:
        return self.storage.get_setting("enabled", "1") == "1"

    def set_enabled(self, flag: bool) -> None:
        self.storage.set_setting("enabled", "1" if flag else "0")

    def get_interval_min(self) -> int:
        try:
            return max(5, int(self.storage.get_setting("interval_min", str(self.config.default_interval_min))))
        except ValueError:
            return 20

    def set_interval_min(self, minutes: int) -> None:
        self.storage.set_setting("interval_min", str(max(5, min(1440, minutes))))

    def get_quiet_hours(self) -> str:
        return self.storage.get_setting("quiet_hours", self.config.default_quiet_hours)

    def set_quiet_hours(self, spec: str) -> None:
        self.storage.set_setting("quiet_hours", spec)

    def get_categories(self) -> List[str]:
        raw = self.storage.get_setting("categories", ",".join(ALL_CATEGORIES))
        cats = [c.strip() for c in raw.split(",") if c.strip() in ALL_CATEGORIES]
        return cats or list(ALL_CATEGORIES)

    def set_categories(self, cats: Sequence[str]) -> List[str]:
        valid = [c for c in ALL_CATEGORIES if c in set(cats)]
        if not valid:
            valid = list(ALL_CATEGORIES)
        self.storage.set_setting("categories", ",".join(valid))
        return valid

    def get_keywords(self) -> List[str]:
        raw = self.storage.get_setting("keywords", "")
        return [k.strip() for k in raw.split(",") if k.strip()]

    def add_keyword(self, kw: str) -> List[str]:
        kw = kw.strip()
        kws = self.get_keywords()
        if kw and kw.lower() not in {x.lower() for x in kws}:
            kws.append(kw)
            self.storage.set_setting("keywords", ",".join(kws))
        return kws

    def del_keyword(self, kw: str) -> Tuple[bool, List[str]]:
        kw_l = kw.strip().lower()
        kws = self.get_keywords()
        new_kws = [x for x in kws if x.lower() != kw_l]
        removed = len(new_kws) != len(kws)
        if removed:
            self.storage.set_setting("keywords", ",".join(new_kws))
        return removed, new_kws

    def get_push_chat_id(self) -> str:
        return self.storage.get_setting("push_chat_id", self.config.default_chat_id).strip()

    def set_push_chat_id(self, chat_id: str) -> None:
        if chat_id.strip():
            self.storage.set_setting("push_chat_id", chat_id.strip())

    # --- Deduplication & Balanced Interleaving ---

    def _deduplicate_items(
        self,
        raw_items: List[HotItem],
        existing_hashes: Set[str],
        existing_title_grams: List[Set[str]],
        threshold: float = 0.50,
    ) -> List[HotItem]:
        fresh: List[HotItem] = []
        batch_hashes: Set[str] = set()
        batch_grams: List[Set[str]] = []

        def _is_similar(cur_norm: str, cur_g: Set[str], other_g: Any) -> bool:
            if isinstance(other_g, str):
                other_norm = other_g
                og: Set[str] = char_2grams(other_g)
            else:
                other_norm = getattr(other_g, "norm_title", "")
                og = other_g
            if jaccard_sets(cur_g, og) < threshold:
                return False
            if cur_norm and other_norm and _titles_conflict(cur_norm, other_norm):
                return False
            return True

        for item in raw_items:
            item.finalize()
            if item.url_hash in existing_hashes or item.url_hash in batch_hashes:
                continue
            dup = False
            cur_grams: Set[str] = TitleGrams(item.norm_title) if item.norm_title else set()
            if cur_grams:
                for old_g in existing_title_grams:
                    if _is_similar(item.norm_title, cur_grams, old_g):
                        dup = True
                        break
                if not dup:
                    for bg in batch_grams:
                        if _is_similar(item.norm_title, cur_grams, bg):
                            dup = True
                            break
            if dup:
                continue
            batch_hashes.add(item.url_hash)
            if cur_grams:
                batch_grams.append(cur_grams)
            fresh.append(item)
        return fresh

    def _interleave_candidates(
        self, items: List[HotItem], keywords: Sequence[str], max_total: int = 40
    ) -> List[HotItem]:
        """按来源分组排序后轮询交错，防止高产单源挤占低频优质源名额。"""
        kw_lowers = [k.lower() for k in keywords]

        def score_key(it: HotItem) -> Tuple[int, int, float]:
            hay = f"{it.title} {it.summary}".lower()
            kw_hits = sum(1 for k in kw_lowers if k in hay)
            ts = it.published_at or 0.0
            return (kw_hits, 1 if ts > 0 else 0, ts)

        buckets: Dict[str, List[HotItem]] = {}
        for it in items:
            buckets.setdefault(it.source, []).append(it)
        for src_list in buckets.values():
            src_list.sort(key=score_key, reverse=True)

        # 按每个源最高分项决定轮询次序
        ordered_sources = sorted(
            buckets.keys(),
            key=lambda s: score_key(buckets[s][0]),
            reverse=True,
        )

        interleaved: List[HotItem] = []
        depth = 0
        while len(interleaved) < max_total:
            added_any = False
            for src in ordered_sources:
                src_list = buckets[src]
                if depth < len(src_list):
                    interleaved.append(src_list[depth])
                    added_any = True
                    if len(interleaved) >= max_total:
                        break
            if not added_any:
                break
            depth += 1
        return interleaved

    # --- Card Formatting & Keyboards ---

    @staticmethod
    def format_push_card(item: HotItem, summary: str = "", reason: str = "") -> str:
        cat_label = CATEGORY_LABELS.get(item.category, item.category)
        lines = [
            f"【{cat_label}】{item.title}",
            "",
        ]
        viewpoint = summary or item.ai_summary or truncate_text(item.summary, 120)
        why = reason or item.ai_reason
        if viewpoint:
            lines.append(f"一句话看点：{strip_markdown(viewpoint)}")
        if why and why != viewpoint:
            lines.append(f"值得发帖：{strip_markdown(why)}")
        lines.append(f"来源：{item.source} · {format_bjt_time(item.published_at)}")
        if item.url:
            lines.append(f"链接：{item.url}")
        return "\n".join(lines)

    @staticmethod
    def build_write_keyboard(item_id: int) -> Dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "🐦 写 X 中文", "callback_data": safe_callback_data(f"p:x:{item_id}")},
                    {"text": "🌐 写 X 英文", "callback_data": safe_callback_data(f"p:xen:{item_id}")},
                ],
                [
                    {"text": "🎮 写小黑盒帖", "callback_data": safe_callback_data(f"p:xhh:{item_id}")},
                    {"text": "📱 通用多平台", "callback_data": safe_callback_data(f"p:gen:{item_id}")},
                ],
                [
                    {"text": "⚡ 三平台全写", "callback_data": safe_callback_data(f"p:all:{item_id}")},
                    {"text": "🔍 深挖背景要点", "callback_data": safe_callback_data(f"p:deep:{item_id}")},
                ],
            ]
        }

    @staticmethod
    def build_rewrite_keyboard(mode: str, item_id: int, next_angle: int) -> Dict[str, Any]:
        rows: List[List[Dict[str, str]]] = [
            [
                {
                    "text": "🔄 换个角度重写",
                    "callback_data": safe_callback_data(f"r:{mode}:{item_id}:{next_angle}"),
                }
            ]
        ]
        if mode != "all":
            rows[0].append(
                {"text": "⚡ 三平台全写", "callback_data": safe_callback_data(f"p:all:{item_id}")}
            )
        if mode != "deep":
            rows.append(
                [{"text": "🔍 深挖背景要点", "callback_data": safe_callback_data(f"p:deep:{item_id}")}]
            )
        return {"inline_keyboard": rows}

    # --- Fact Grounding & Post Generation ---

    def gather_facts_context(self, item: HotItem) -> str:
        if item.cached_context:
            return item.cached_context

        parts: List[str] = []
        if item.summary:
            parts.append(f"原始摘要：{item.summary}")

        need_gnews = item.is_hotword or not item.url
        if item.url and not item.is_hotword:
            host = (urllib.parse.urlsplit(item.url).hostname or "").lower()
            if "news.google.com" in host or "search.bilibili.com" in host or "baidu.com" in host:
                need_gnews = True
            else:
                page_title, page_body = fetch_article_text(self.http, item.url, max_chars=3600)
                if page_title and page_title.lower() != item.title.lower():
                    parts.append(f"网页标题：{page_title}")
                if len(page_body) >= 160:
                    parts.append(f"原文正文节选：\n{page_body}")
                else:
                    if page_body:
                        parts.append(f"网页简介：{page_body}")
                    need_gnews = True

        if need_gnews:
            related = self.fetcher.search_google_news(item.title, limit=6)
            if related:
                ref_lines = []
                for idx, (r_title, r_sum) in enumerate(related, 1):
                    line = f"{idx}. {r_title}"
                    if r_sum and r_sum != r_title:
                        line += f"（{truncate_text(r_sum, 100)}）"
                    ref_lines.append(line)
                parts.append("相关公开报道参考（Google News）：\n" + "\n".join(ref_lines))

        context = "\n\n".join(parts).strip()
        if item.id > 0 and context:
            self.storage.update_cached_context(item.id, context)
            item.cached_context = context
        return context

    def generate_for_item(
        self, item_id: int, mode: str, angle_idx: int = 0
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        item = self.storage.get_item(item_id)
        if not item:
            return "该热点记录已过期或不存在，请发 /hot 重新拉取。", None
        if not self.gemini.enabled:
            return "未配置 GEMINI_API_KEY，无法生成文案。", None

        facts = self.gather_facts_context(item)
        content = self.gemini.generate_post(
            mode=mode,
            title=item.title,
            url=item.url,
            source=item.source,
            facts_context=facts,
            angle_idx=angle_idx,
        )
        label = MODE_LABELS.get(mode, mode)
        angle_tag = f" · 角度{(angle_idx % len(REWRITE_ANGLES)) + 1}" if angle_idx > 0 else ""
        header = f"【{label}{angle_tag}】{truncate_text(item.title, 50)}\n\n"
        next_angle = (angle_idx + 1) % len(REWRITE_ANGLES)
        kb = self.build_rewrite_keyboard(mode, item.id, next_angle)
        return header + content, kb

    def create_custom_item_and_generate(
        self, mode: str, raw_input: str
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        raw_input = (raw_input or "").strip()
        if not raw_input:
            return "请提供链接、话题或粘贴内容，例如：/post xhh https://...", None

        urls = extract_urls(raw_input)
        url = urls[0] if urls else ""
        text_without_url = URL_IN_TEXT_RE.sub("", raw_input).strip()

        title = truncate_text(text_without_url, 120) if text_without_url else ""
        is_hotword = not bool(url) and len(text_without_url) <= 45
        pasted_context = ""

        if url:
            page_title, page_body = fetch_article_text(self.http, url, max_chars=3600)
            if not title:
                title = truncate_text(page_title or url, 120)
            ctx_parts: List[str] = []
            if text_without_url:
                ctx_parts.append(f"用户补充内容：\n{text_without_url[:1800]}")
            if page_title and page_title.lower() != title.lower():
                ctx_parts.append(f"网页标题：{page_title}")
            if len(page_body) >= 140:
                ctx_parts.append(f"原文正文节选：\n{page_body}")
            else:
                if page_body:
                    ctx_parts.append(f"网页简介：{page_body}")
                related = self.fetcher.search_google_news(title, limit=6)
                if related:
                    ctx_parts.append(
                        "相关公开报道参考（Google News）：\n"
                        + "\n".join(f"{i}. {t}" for i, (t, _) in enumerate(related, 1))
                    )
            pasted_context = "\n\n".join(ctx_parts).strip()
        elif len(text_without_url) > 45:
            # 用户直接粘贴大段文字，完整存入 cached_context 避免被 summary 360字截断
            pasted_context = f"用户粘贴的完整素材：\n{text_without_url[:4200]}"

        item = HotItem(
            title=title or truncate_text(raw_input, 120),
            url=url,
            source="手动提交",
            category="custom",
            summary=truncate_text(text_without_url, 360),
            published_at=time.time(),
            is_hotword=is_hotword,
            cached_context=pasted_context[:4500],
        )
        saved = self.storage.insert_item(item, pushed=1)
        return self.generate_for_item(saved.id, mode=mode, angle_idx=0)

    # --- Manual /hot Top 6 ---

    def fetch_manual_top6(
        self, category: Optional[str] = None
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        cats = [category] if category in ALL_CATEGORIES else self.get_categories()
        raw_items = self.fetcher.fetch_categories(cats, limit_per_source=10)
        if not raw_items:
            return "暂时未能抓取到热点，请稍后再试。", None

        deduped = self._deduplicate_items(raw_items, set(), [], threshold=0.50)
        ordered = self._interleave_candidates(deduped, self.get_keywords(), max_total=18)

        picked: List[HotItem] = []
        source_cnt: Dict[str, int] = {}
        max_per_src = 2 if len(cats) > 1 else 3
        for it in ordered:
            if source_cnt.get(it.source, 0) >= max_per_src:
                continue
            saved = self.storage.upsert_for_manual(it)
            picked.append(saved)
            source_cnt[it.source] = source_cnt.get(it.source, 0) + 1
            if len(picked) >= 6:
                break

        cat_name = CATEGORY_LABELS.get(category, "全部分类") if category else "当前监控分类"
        lines = [f"【实时热点 Top {len(picked)}】{cat_name} · {format_bjt_time(time.time())}", ""]
        buttons: List[Dict[str, str]] = []
        for idx, it in enumerate(picked, 1):
            c_tag = CATEGORY_LABELS.get(it.category, it.category)
            lines.append(f"{idx}. 【{c_tag}】{it.title}")
            lines.append(f"   来源：{it.source} · {format_bjt_time(it.published_at)}")
            if it.url:
                lines.append(f"   {it.url}")
            lines.append("")
            buttons.append({"text": str(idx), "callback_data": safe_callback_data(f"s:{it.id}")})

        lines.append("点击下方数字按钮，展开该条热点并一键生成各平台文案：")
        kb_rows = [buttons[:3], buttons[3:]] if len(buttons) > 3 else [buttons]
        return "\n".join(lines).strip(), {"inline_keyboard": [r for r in kb_rows if r]}

    # --- Scheduled Polling Cycle ---

    BASELINE_MAX_SOURCE_RETRIES = 6

    def _fetch_with_status(
        self, categories: Sequence[str], limit_per_source: int
    ) -> Tuple[List[HotItem], Set[str], Set[str]]:
        if hasattr(self.fetcher, "fetch_categories_with_status"):
            return self.fetcher.fetch_categories_with_status(categories, limit_per_source=limit_per_source)
        items = self.fetcher.fetch_categories(categories, limit_per_source=limit_per_source)
        return items, {it.source for it in items}, set()

    def run_poll_cycle(self) -> None:
        if not self._poll_lock.acquire(blocking=False):
            return
        try:
            self._last_poll_at = time.time()
            pruned = self.storage.cleanup_old(self.config.retention_days)
            if pruned:
                logger.info("Cleaned up %d items older than %d days", pruned, self.config.retention_days)

            baseline_state = self.storage.get_setting("baseline_done", "0")
            if baseline_state == "0":
                logger.info("First startup: silently ingesting baseline items...")
                raw, _, failed_sources = self._fetch_with_status(ALL_CATEGORIES, limit_per_source=12)
                fresh = self._deduplicate_items(raw, set(), [], threshold=0.50)
                if not fresh:
                    self._last_poll_summary = "首次基线抓取为空，将在下轮重试"
                    logger.warning("Baseline fetch returned 0 items; will retry next cycle")
                    return
                for it in fresh:
                    self.storage.insert_item(it, pushed=1)
                pending = {name: 1 for name in sorted(failed_sources)}
                self.storage.set_setting("baseline_pending_sources", json.dumps(pending, ensure_ascii=False))
                if pending:
                    self.storage.set_setting("baseline_done", "partial")
                    self._last_poll_summary = f"首次静默基线写入 {len(fresh)} 条（{len(pending)} 个来源失败待补录）"
                else:
                    self.storage.set_setting("baseline_done", "1")
                    self._last_poll_summary = f"首次静默基线写入 {len(fresh)} 条"
                logger.info("Baseline initialized silently with %d items (pending=%d)", len(fresh), len(pending))
                return

            if not self.is_enabled():
                self._last_poll_summary = "已暂停监控"
                return

            quiet_spec = self.get_quiet_hours()
            if is_in_quiet_hours(quiet_spec):
                self._last_poll_summary = f"免打扰时段内 ({quiet_spec})，跳过推送"
                logger.info("Quiet hours (%s) active; skipping scheduled poll", quiet_spec)
                return

            push_chat_id = self.get_push_chat_id()
            if not push_chat_id:
                self._last_poll_summary = "未设置推送目标 chat_id"
                logger.warning("No push_chat_id configured yet; send /start or /hot on in Telegram")
                return

            cats = self.get_categories()
            raw_items, ok_sources, failed_sources = self._fetch_with_status(cats, limit_per_source=10)
            dedup_hours = max(1, int(self.config.retention_days)) * 24
            existing_hashes, existing_grams = self.storage.get_recent_dedup_state(hours=dedup_hours)

            # 对首次基线阶段失败的来源，在其恢复后的首次成功抓取中静默补录为基线
            backfilled_cnt = 0
            if baseline_state != "1":
                pending_raw = self.storage.get_setting("baseline_pending_sources", "")
                pending_map: Dict[str, int] = {}
                if pending_raw:
                    try:
                        loaded = json.loads(pending_raw)
                        if isinstance(loaded, dict):
                            pending_map = {str(k): int(v) for k, v in loaded.items()}
                    except Exception:
                        pending_map = {}

                if pending_map:
                    recovered = {s for s in pending_map if s in ok_sources}
                    if recovered:
                        to_backfill = [it for it in raw_items if it.source in recovered]
                        raw_items = [it for it in raw_items if it.source not in recovered]
                        backfill_fresh = self._deduplicate_items(
                            to_backfill, existing_hashes, existing_grams, threshold=0.50
                        )
                        for it in backfill_fresh:
                            self.storage.insert_item(it, pushed=1)
                            existing_hashes.add(it.url_hash)
                            if it.norm_title:
                                existing_grams.append(TitleGrams(it.norm_title))
                        backfilled_cnt = len(backfill_fresh)
                        for s in recovered:
                            pending_map.pop(s, None)
                    for s in list(pending_map):
                        if s in failed_sources:
                            pending_map[s] = pending_map.get(s, 0) + 1
                            if pending_map[s] >= self.BASELINE_MAX_SOURCE_RETRIES:
                                logger.warning(
                                    "Baseline pending source [%s] failed %d times; stop waiting",
                                    s,
                                    pending_map[s],
                                )
                                pending_map.pop(s, None)
                    self.storage.set_setting("baseline_pending_sources", json.dumps(pending_map, ensure_ascii=False))
                if not pending_map:
                    self.storage.set_setting("baseline_done", "1")

            fresh = self._deduplicate_items(raw_items, existing_hashes, existing_grams, threshold=0.50)
            if not fresh:
                if backfilled_cnt:
                    self._last_poll_summary = f"静默补录基线 {backfilled_cnt} 条，扫描 {len(raw_items)} 条，无新增"
                else:
                    self._last_poll_summary = f"扫描 {len(raw_items)} 条，无新增"
                logger.info("Poll done: %d raw, 0 fresh (backfilled=%d)", len(raw_items), backfilled_cnt)
                return

            keywords = self.get_keywords()
            window = self._interleave_candidates(fresh, keywords, max_total=40)

            if not self.gemini.enabled:
                self._last_poll_summary = f"新增 {len(window)} 条（未配置 Gemini，跳过自动筛选）"
                logger.warning("GEMINI_API_KEY missing; skipping auto filter push")
                return

            # 先筛选再落库：避免 Gemini 临时 429/超时导致整批新热点被永久吃掉
            try:
                picks = self.gemini.filter_breaking_items(window, keywords)
            except Exception as exc:
                self._last_poll_summary = f"新增 {len(window)} 条，Gemini 筛选失败(下轮重试): {exc}"
                logger.error("Gemini filter failed (items kept unrecorded for retry): %s", exc)
                return

            picked_map: Dict[int, Tuple[str, str]] = {idx: (s, r) for idx, s, r in picks}
            pushed_cnt = 0
            failed_cnt = 0

            for idx, item in enumerate(window):
                if idx in picked_map:
                    summary, reason = picked_map[idx]
                    item.ai_summary = summary
                    item.ai_reason = reason
                    saved = self.storage.insert_item(item, pushed=0)
                    card_text = self.format_push_card(saved, summary=summary, reason=reason)
                    kb = self.build_write_keyboard(saved.id)
                    ok = True
                    if self.push_callback:
                        try:
                            ok = bool(self.push_callback(push_chat_id, card_text, kb))
                        except Exception as exc:
                            logger.warning("Push callback error for item %d: %s", saved.id, exc)
                            ok = False
                    if ok:
                        self.storage.mark_pushed(saved.id, ai_summary=summary, ai_reason=reason)
                        pushed_cnt += 1
                    else:
                        self.storage.delete_pending_item(saved.id)
                        failed_cnt += 1
                    time.sleep(0.6)
                else:
                    # 已被 AI 筛选淘汰，落库防下轮重复送审
                    self.storage.insert_item(item, pushed=2)

            if pushed_cnt == 0 and failed_cnt > 0:
                self._last_poll_summary = (
                    f"扫描 {len(raw_items)} / 审阅 {len(window)} / 推送失败 {failed_cnt} 条（下轮重试）"
                )
            elif pushed_cnt > 0 and failed_cnt > 0:
                self._last_poll_summary = (
                    f"扫描 {len(raw_items)} / 审阅 {len(window)} / 推送 {pushed_cnt} 条，失败 {failed_cnt} 条（下轮重试）"
                )
            elif pushed_cnt == 0:
                self._last_poll_summary = f"新增 {len(window)} 条，无重磅热点（保持安静）"
            else:
                self._last_poll_summary = f"扫描 {len(raw_items)} / 审阅 {len(window)} / 推送 {pushed_cnt} 条"
            logger.info("Poll completed: %s", self._last_poll_summary)
        finally:
            self._poll_lock.release()
            gc.collect()

    def _scheduler_loop(self) -> None:
        if not self._stop_event.wait(2.0):
            try:
                self.run_poll_cycle()
            except Exception as exc:
                logger.exception("Initial poll cycle error: %s", exc)

        while not self._stop_event.is_set():
            wait_sec = self.get_interval_min() * 60
            elapsed = 0
            while elapsed < wait_sec and not self._stop_event.is_set():
                step = min(15, wait_sec - elapsed)
                if self._stop_event.wait(step):
                    return
                elapsed += step
                wait_sec = self.get_interval_min() * 60
            if self._stop_event.is_set():
                return
            try:
                self.run_poll_cycle()
            except Exception as exc:
                logger.exception("Scheduled poll cycle error: %s", exc)

    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._scheduler_loop, name="HotScheduler", daemon=True)
        self._thread.start()

    def stop_background(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=8.0)

    def build_status_text(self) -> str:
        state_str = "开启" if self.is_enabled() else "已暂停"
        cats = ", ".join(f"{c}({CATEGORY_LABELS[c]})" for c in self.get_categories())
        kws = ", ".join(self.get_keywords()) or "未设置"
        quiet = self.get_quiet_hours() or "已关闭"
        last_str = format_bjt_time(self._last_poll_at) if self._last_poll_at else "尚未运行"
        rss_mb = get_rss_mb()
        mem_str = f"{rss_mb} MB" if rss_mb > 0 else "N/A"
        return "\n".join(
            [
                f"【HotMonitorBot v{__version__} 运行状态】",
                f"定时监控：{state_str}",
                f"巡检间隔：每 {self.get_interval_min()} 分钟",
                f"免打扰时段：{quiet}（北京时间）",
                f"监控分类：{cats}",
                f"关注关键词：{kws}",
                f"推送目标：{self.get_push_chat_id() or '未绑定'}",
                f"上次巡检：{last_str}（{self._last_poll_summary}）",
                f"本地缓存：{self.storage.count_items()} 条（自动保留 {self.config.retention_days} 天）",
                f"进程内存：{mem_str}",
                f"Gemini 状态：{self.gemini.status_summary()}",
            ]
        )


# ============================================================================
# 7. Telegram Bot (Long-Polling + Commands + Inline Callbacks)
# ============================================================================


class TelegramBot:
    """Zero-dependency Telegram Bot API long-polling runner with signal-safe stop."""

    def __init__(self, config: Config, http: SafeHTTPClient, service: HotMonitorService) -> None:
        self.config = config
        self.http = http
        self.service = service
        self.api_base = f"https://api.telegram.org/bot{config.telegram_bot_token}"
        self._stop_event = threading.Event()
        self._stopped = False
        self._active_poll_conn: Optional[http.client.HTTPConnection] = None
        self._inflight_lock = threading.Lock()
        self._inflight_callbacks: Set[str] = set()
        self._workers = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="TgTask")

        saved_offset = self.service.storage.get_setting("tg_last_offset", "0")
        try:
            self._offset = max(0, int(saved_offset))
        except ValueError:
            self._offset = 0

    def _track_poll_conn(self, conn: Optional[http.client.HTTPConnection]) -> None:
        self._active_poll_conn = conn

    def request_stop(self) -> None:
        """Signal-handler safe: no logging, no locks, wakes up blocked long-poll socket."""
        self._stop_event.set()
        conn = self._active_poll_conn
        if conn is not None:
            sock = getattr(conn, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _tg_call(
        self,
        method: str,
        payload: Dict[str, Any],
        timeout: int = 20,
        retries: int = 3,
        is_long_poll: bool = False,
    ) -> Optional[Dict[str, Any]]:
        url = f"{self.api_base}/{method}"
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        tracker = self._track_poll_conn if is_long_poll else None

        for attempt in range(1, retries + 1):
            if self._stop_event.is_set() and is_long_poll:
                return None
            try:
                resp = self.http.request(
                    url,
                    method="POST",
                    headers={"Content-Type": "application/json"},
                    data=encoded,
                    timeout=timeout,
                    check_ssrf=False,
                    max_redirects=2,
                    conn_tracker=tracker,
                )
            except Exception as exc:
                if self._stop_event.is_set() and is_long_poll:
                    return None
                if attempt == retries:
                    logger.warning("Telegram %s network error: %s", method, exc)
                    return None
                time.sleep(min(2 ** attempt, 8))
                continue

            if 200 <= resp.status < 300:
                try:
                    data = json.loads(decode_bytes(resp.body))
                    if data.get("ok"):
                        return data
                    logger.warning("Telegram %s returned ok=false: %s", method, data)
                    return None
                except json.JSONDecodeError:
                    return None

            if resp.status == 429:
                retry_after = 3
                try:
                    err = json.loads(decode_bytes(resp.body))
                    retry_after = int(err.get("parameters", {}).get("retry_after", 3))
                except Exception:
                    pass
                time.sleep(min(max(retry_after, 1) + 1, 30))
                continue

            if resp.status >= 500 and attempt < retries:
                time.sleep(min(2 ** attempt, 8))
                continue

            logger.warning(
                "Telegram %s HTTP %d: %s",
                method,
                resp.status,
                truncate_text(decode_bytes(resp.body[:300]), 200),
            )
            return None
        return None

    def send_text(
        self,
        chat_id: str,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        reply_to_message_id: Optional[int] = None,
    ) -> bool:
        """纯文本发送（严禁 parse_mode），按 UTF-16 码元 <=4000 切分，末段附按钮。"""
        clean_text = strip_markdown(text)
        chunks = split_telegram_text(clean_text, max_utf16_units=4000)
        if not chunks:
            return False
        all_ok = True
        for idx, chunk in enumerate(chunks):
            payload: Dict[str, Any] = {
                "chat_id": chat_id,
                "text": chunk,
                "disable_web_page_preview": True,
            }
            if reply_to_message_id and idx == 0:
                payload["reply_to_message_id"] = reply_to_message_id
            if reply_markup and idx == len(chunks) - 1:
                payload["reply_markup"] = reply_markup
            res = self._tg_call("sendMessage", payload, timeout=20, retries=3)
            if not res:
                all_ok = False
            if idx < len(chunks) - 1:
                time.sleep(0.4)
        return all_ok

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        payload: Dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = truncate_text(text, 180)
        self._tg_call("answerCallbackQuery", payload, timeout=10, retries=1)

    def register_commands(self) -> None:
        commands = [
            {"command": "hot", "description": "抓最新热点 Top6 或管理监控设置"},
            {"command": "post", "description": "指定链接/话题/回复消息一键写帖"},
            {"command": "help", "description": "查看全部指令说明"},
        ]
        self._tg_call("setMyCommands", {"commands": commands}, timeout=12, retries=1)

    def _is_authorized(self, chat_id: str) -> bool:
        if not self.config.allowed_chat_ids:
            return True
        return chat_id in self.config.allowed_chat_ids

    @staticmethod
    def _help_text() -> str:
        return "\n".join(
            [
                "【HotMonitorBot 使用说明】",
                "",
                "1. 实时热点与监控管理：",
                "/hot [ai|tech|game|trend]  立刻抓最新热点 Top 6（带点选写帖按钮）",
                "/hot on / off  开启或暂停后台定时推送",
                "/hot status  查看运行状态、内存与模型状态",
                "/hot interval 20  修改巡检间隔（分钟）",
                "/hot quiet 23:30-08:00  设置免打扰时段（北京时间），/hot quiet off 关闭",
                "/hot cat all 或 /hot cat ai tech  设置监控分类（ai/tech/game/trend）",
                "/hot kw add 关键词 / /hot kw del 关键词  增删重点关注关键词",
                "",
                "2. 手动一键写帖：",
                "/post x <链接或话题>  写 X 中文（主力版 + 极简快讯版）",
                "/post xen <链接或话题>  写 X 英文（短推 + 2条小串）",
                "/post xhh <链接或话题>  写小黑盒帖（3标题 + 正文 + 抛问）",
                "/post gen <链接或话题>  写通用多平台文案（小红书/微博/即刻）",
                "/post all <链接或话题>  三平台一次性全写",
                "/post deep <链接或话题>  深挖背景与核心要点",
                "也支持直接回复任意消息发送 /post xhh（或其它平台代号）。",
            ]
        )

    def _handle_hot_command(self, chat_id: str, args_str: str) -> None:
        if not self.service.get_push_chat_id():
            self.service.set_push_chat_id(chat_id)

        tokens = args_str.split()
        if not tokens:
            self.send_text(chat_id, "正在并发抓取最新热点，请稍候...")
            txt, kb = self.service.fetch_manual_top6(None)
            self.send_text(chat_id, txt, reply_markup=kb)
            return

        sub = tokens[0].lower()
        if sub in ALL_CATEGORIES:
            self.send_text(chat_id, f"正在抓取 {CATEGORY_LABELS[sub]} 最新热点...")
            txt, kb = self.service.fetch_manual_top6(sub)
            self.send_text(chat_id, txt, reply_markup=kb)
            return

        if sub == "on":
            self.service.set_push_chat_id(chat_id)
            self.service.set_enabled(True)
            self.send_text(
                chat_id,
                f"已开启实时热点监控推送（目标会话 {chat_id}，间隔 {self.service.get_interval_min()} 分钟）。",
            )
            return

        if sub == "off":
            self.service.set_enabled(False)
            self.send_text(chat_id, "已暂停后台定时监控推送（仍可手动使用 /hot 和 /post）。")
            return

        if sub == "status":
            self.send_text(chat_id, self.service.build_status_text())
            return

        if sub == "interval":
            if len(tokens) < 2 or not tokens[1].isdigit():
                self.send_text(chat_id, "用法：/hot interval <分钟数>，例如 /hot interval 20")
                return
            mins = int(tokens[1])
            if mins < 5 or mins > 1440:
                self.send_text(chat_id, "间隔范围需在 5 到 1440 分钟之间。")
                return
            self.service.set_interval_min(mins)
            self.send_text(chat_id, f"巡检间隔已更新为每 {mins} 分钟。")
            return

        if sub == "quiet":
            if len(tokens) < 2:
                self.send_text(
                    chat_id,
                    f"当前免打扰时段：{self.service.get_quiet_hours() or '已关闭'}\n"
                    "用法：/hot quiet 23:30-08:00 或 /hot quiet off",
                )
                return
            val = tokens[1].strip().lower()
            if val == "off":
                self.service.set_quiet_hours("off")
                self.send_text(chat_id, "已关闭免打扰时段。")
                return
            if parse_quiet_range(val) is None:
                self.send_text(chat_id, "格式错误，请使用 HH:MM-HH:MM，例如 /hot quiet 23:30-08:00")
                return
            self.service.set_quiet_hours(val)
            self.send_text(chat_id, f"免打扰时段已设置为 {val}（北京时间）。")
            return

        if sub == "cat":
            if len(tokens) < 2:
                cur = ", ".join(self.service.get_categories())
                self.send_text(
                    chat_id,
                    f"当前监控分类：{cur}\n可选：ai, tech, game, trend\n示例：/hot cat ai tech game 或 /hot cat all",
                )
                return
            raw_cats = " ".join(tokens[1:]).lower()
            if "all" in raw_cats.split():
                updated = self.service.set_categories(ALL_CATEGORIES)
            else:
                cur_set = set(self.service.get_categories())
                parts = [p for p in re.split(r"[,;\s]+", raw_cats) if p]
                if all(p.startswith(("+", "-")) for p in parts):
                    for p in parts:
                        cname = p[1:]
                        if cname in ALL_CATEGORIES:
                            if p.startswith("+"):
                                cur_set.add(cname)
                            else:
                                cur_set.discard(cname)
                    updated = self.service.set_categories(list(cur_set))
                else:
                    picked = [p for p in parts if p in ALL_CATEGORIES]
                    if not picked:
                        self.send_text(chat_id, "未识别有效分类，可选：ai, tech, game, trend 或 all。")
                        return
                    updated = self.service.set_categories(picked)
            desc = ", ".join(f"{c}({CATEGORY_LABELS[c]})" for c in updated)
            self.send_text(chat_id, f"监控分类已更新为：{desc}")
            return

        if sub == "kw":
            if len(tokens) < 2 or tokens[1].lower() == "list":
                kws = ", ".join(self.service.get_keywords()) or "暂无"
                self.send_text(chat_id, f"当前关注关键词：{kws}\n用法：/hot kw add 关键词 或 /hot kw del 关键词")
                return
            action = tokens[1].lower()
            word = " ".join(tokens[2:]).strip()
            if action == "add" and word:
                kws = self.service.add_keyword(word)
                self.send_text(chat_id, f"已添加关键词「{word}」。当前：{', '.join(kws)}")
                return
            if action in ("del", "rm", "remove") and word:
                ok, kws = self.service.del_keyword(word)
                if ok:
                    self.send_text(chat_id, f"已删除关键词「{word}」。当前：{', '.join(kws) or '无'}")
                else:
                    self.send_text(chat_id, f"未找到关键词「{word}」。")
                return
            self.send_text(chat_id, "用法：/hot kw add <词> 或 /hot kw del <词>")
            return

        self.send_text(chat_id, "未识别的 /hot 子命令。\n\n" + self._help_text())

    def _handle_post_command(
        self,
        chat_id: str,
        args_str: str,
        reply_text: str,
        msg_id: int,
    ) -> None:
        args_str = args_str.strip()
        mode = "x"
        rest = args_str

        if args_str:
            parts = args_str.split(None, 1)
            first = parts[0].lower()
            if first in MODE_LABELS:
                mode = first
                rest = parts[1].strip() if len(parts) > 1 else ""

        combined = rest
        if reply_text:
            combined = f"{reply_text}\n补充要求：{rest}" if rest else reply_text

        if not combined.strip():
            self.send_text(
                chat_id,
                "用法：/post [x|xen|xhh|gen|all|deep] <链接/话题/粘贴内容>\n或直接回复某条消息发送 /post xhh",
                reply_to_message_id=msg_id,
            )
            return

        self.send_text(chat_id, f"正在核对事实材料并生成【{MODE_LABELS[mode]}】文案，请稍候...")
        try:
            out, kb = self.service.create_custom_item_and_generate(mode, combined)
            self.send_text(chat_id, out, reply_markup=kb)
        except Exception as exc:
            logger.exception("/post generation error: %s", exc)
            self.send_text(chat_id, f"生成失败：{exc}")

    def _handle_message(self, msg: Dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "")
        if not chat_id:
            return
        if not self._is_authorized(chat_id):
            logger.warning("Ignored unauthorized message from chat_id=%s", chat_id)
            return

        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return

        msg_id = int(msg.get("message_id") or 0)
        reply_msg = msg.get("reply_to_message") or {}
        reply_text = (reply_msg.get("text") or reply_msg.get("caption") or "").strip()

        parts = text.split(None, 1)
        cmd_raw = parts[0].split("@", 1)[0].lower()
        args_str = parts[1].strip() if len(parts) > 1 else ""

        if cmd_raw in ("/start", "/help"):
            if not self.service.get_push_chat_id():
                self.service.set_push_chat_id(chat_id)
            self.send_text(chat_id, self._help_text())
        elif cmd_raw == "/hot":
            self._handle_hot_command(chat_id, args_str)
        elif cmd_raw == "/post":
            self._handle_post_command(chat_id, args_str, reply_text, msg_id)

    def _handle_callback(self, cb: Dict[str, Any]) -> None:
        cb_id = str(cb.get("id") or "")
        data = str(cb.get("data") or "")
        msg = cb.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        if not chat_id or not self._is_authorized(chat_id):
            self.answer_callback(cb_id, "无权限操作")
            return

        dedup_key = f"{chat_id}:{data}"
        with self._inflight_lock:
            if dedup_key in self._inflight_callbacks:
                self.answer_callback(cb_id, "正在生成中，请勿重复点击")
                return
            self._inflight_callbacks.add(dedup_key)

        try:
            parts = data.split(":")
            action = parts[0]
            if action == "s" and len(parts) == 2:
                item_id = int(parts[1])
                item = self.service.storage.get_item(item_id)
                if not item:
                    self.answer_callback(cb_id, "该条目已过期")
                    return
                self.answer_callback(cb_id, "已展开写帖选项")
                card = self.service.format_push_card(item)
                kb = self.service.build_write_keyboard(item.id)
                self.send_text(chat_id, card, reply_markup=kb)
                return

            if action == "p" and len(parts) == 3:
                mode = parts[1]
                item_id = int(parts[2])
                if mode not in MODE_LABELS:
                    self.answer_callback(cb_id, "未知文案模式")
                    return
                self.answer_callback(cb_id, f"正在生成{MODE_LABELS[mode]}文案...")
                out, kb = self.service.generate_for_item(item_id, mode=mode, angle_idx=0)
                self.send_text(chat_id, out, reply_markup=kb)
                return

            if action == "r" and len(parts) == 4:
                mode = parts[1]
                item_id = int(parts[2])
                angle_idx = int(parts[3])
                if mode not in MODE_LABELS:
                    self.answer_callback(cb_id, "未知文案模式")
                    return
                self.answer_callback(cb_id, "正在切换角度重写...")
                out, kb = self.service.generate_for_item(item_id, mode=mode, angle_idx=angle_idx)
                self.send_text(chat_id, out, reply_markup=kb)
                return

            self.answer_callback(cb_id, "无效按钮")
        except Exception as exc:
            logger.exception("Callback handling error (%s): %s", data, exc)
            self.answer_callback(cb_id, "处理失败")
            self.send_text(chat_id, f"生成失败：{exc}")
        finally:
            with self._inflight_lock:
                self._inflight_callbacks.discard(dedup_key)

    def _safe_dispatch(self, fn: Callable[..., None], *args: Any) -> None:
        try:
            fn(*args)
        except Exception as exc:
            logger.exception("Unhandled handler error: %s", exc)

    def run_forever(self) -> None:
        self.register_commands()
        self.service.start_background()
        logger.info(
            "HotMonitorBot v%s started (RSS=%.1f MB, allowed_chats=%s)",
            __version__,
            get_rss_mb(),
            ",".join(sorted(self.config.allowed_chat_ids)) or "ANY(未限制)",
        )

        while not self._stop_event.is_set():
            payload = {
                "offset": self._offset,
                "timeout": 20,
                "allowed_updates": ["message", "callback_query"],
            }
            data = self._tg_call("getUpdates", payload, timeout=28, retries=1, is_long_poll=True)
            if self._stop_event.is_set():
                break
            if not data:
                if self._stop_event.wait(3.0):
                    break
                continue

            updates = data.get("result") or []
            if not updates:
                continue
            for upd in updates:
                upd_id = int(upd.get("update_id") or 0)
                if upd_id >= self._offset:
                    self._offset = upd_id + 1
                if "message" in upd:
                    self._workers.submit(self._safe_dispatch, self._handle_message, upd["message"])
                elif "callback_query" in upd:
                    self._workers.submit(self._safe_dispatch, self._handle_callback, upd["callback_query"])
            self.service.storage.set_setting("tg_last_offset", str(self._offset))

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        logger.info("Shutting down HotMonitorBot...")
        self.request_stop()
        self.service.stop_background()
        self._workers.shutdown(wait=True, cancel_futures=True)


# ============================================================================
# 8. Entrypoint
# ============================================================================


def setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )


def main() -> int:
    config = Config.from_env()
    setup_logging(config.log_level)

    if not config.telegram_bot_token:
        logger.error("缺少必需环境变量 TELEGRAM_BOT_TOKEN")
        return 2
    if not config.gemini_api_key:
        logger.warning("未配置 GEMINI_API_KEY：自动筛选与一键写帖功能将不可用，仅支持 /hot 手动拉取")

    http = SafeHTTPClient(timeout=config.http_timeout, max_bytes=config.max_fetch_bytes)
    storage = Storage(config.db_path)
    fetcher = SourceFetcher(http=http, max_workers=config.max_workers)
    gemini = GeminiClient(api_key=config.gemini_api_key, http=http)

    bot_holder: List[TelegramBot] = []

    def push_callback(chat_id: str, text: str, reply_markup: Optional[Dict[str, Any]]) -> bool:
        if bot_holder:
            return bot_holder[0].send_text(chat_id, text, reply_markup=reply_markup)
        return False

    service = HotMonitorService(
        config=config,
        storage=storage,
        http=http,
        fetcher=fetcher,
        gemini=gemini,
        push_callback=push_callback,
    )
    bot = TelegramBot(config=config, http=http, service=service)
    bot_holder.append(bot)

    def _on_signal(_signum: int, _frame: Any) -> None:
        bot.request_stop()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    try:
        bot.run_forever()
    finally:
        bot.stop()
        storage.close()
        logger.info("HotMonitorBot exited cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
