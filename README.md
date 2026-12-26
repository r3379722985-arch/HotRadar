# HotRadar

轻量热点监控脚本。在 Telegram 里查看 AI、科技、游戏等热点，并按平台生成发帖文案。

本次开源发布标记为 v1.0.0。脚本内部版本号是 2.2.0。

单文件 `hot_monitor_bot.py`，只用 Python 3 标准库。不监听公网端口。适合内存较小的 Linux 服务器。

## 功能

- 定时抓取热点，按分类推送到 Telegram。
- 指令：`/hot` 立即查看，`/hot ai`、`/hot tech`、`/hot game`、`/hot trend` 看单个分类，`/hot on`、`/hot off` 开关自动推送，`/hot status` 看状态。
- 可改巡检间隔、免打扰时段、监控分类和关注关键词。
- `/post` 按平台写文案：`/post x`、`/post xen`、`/post xhh`、`/post gen`、`/post all`、`/post deep`。写文案需要配置 Gemini API Key。
- 抓取外链时会检查解析到的地址是否为公网，并在重定向时再次检查。

## 部署

```bash
sudo mkdir -p /opt/hotmonitor
sudo cp hot_monitor_bot.py /opt/hotmonitor/
sudo chmod +x /opt/hotmonitor/hot_monitor_bot.py
```

创建 `/opt/hotmonitor/.env`：

```ini
TELEGRAM_BOT_TOKEN=在这里填写你的BotToken
GEMINI_API_KEY=在这里填写你的GeminiKey

TELEGRAM_CHAT_ID=你的chat_id
TELEGRAM_ALLOWED_CHAT_IDS=你的chat_id
```

```bash
sudo chmod 600 /opt/hotmonitor/.env
```

创建 `/etc/systemd/system/hot-monitor-bot.service`：

```ini
[Unit]
Description=HotRadar Telegram hot-topic monitor
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/hotmonitor
EnvironmentFile=/opt/hotmonitor/.env
ExecStart=/usr/bin/python3 -u /opt/hotmonitor/hot_monitor_bot.py
Restart=always
RestartSec=5
Nice=10
MemoryMax=80M
CPUQuota=35%
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hot-monitor-bot
sudo systemctl status hot-monitor-bot
```

## 注意

- Bot Token、Gemini Key 和 chat_id 只放在服务器的 `.env` 里，不要提交到仓库。
- `TELEGRAM_ALLOWED_CHAT_IDS` 留空表示不限制谁能用这个 Bot。自己用时建议填上自己的 chat_id。
- 没配 Gemini Key 时，热点抓取仍可用，生成文案会提示未配置。
- 热点来自公开网页和订阅源，源站变更后个别来源可能暂时抓不到。

## 协议

MIT License。见 [LICENSE](LICENSE)。
