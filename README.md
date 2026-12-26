# heybox-api

[中文](#中文说明与-ai-自主检索指南) | English

Read-only XiaoHeiHe (Heybox) API CLI (`v0.2.0`) powered by offline web `hkey` signing. Pure Python standard library (zero third-party dependencies), direct connection by default.

## Quick Start

Always run with `-B` to avoid creating `__pycache__`:

```bash
# Guest read-only endpoints
python3 -B heybox_api.py news --limit 5
python3 -B heybox_api.py news --limit 5 --days 3 --json
python3 -B heybox_api.py feeds --limit 5
python3 -B heybox_api.py game 2358720                  # PC game (auto fallback: pc -> console -> mobile)
python3 -B heybox_api.py game 900000091                # Switch game (Xenoblade Chronicles 2)
python3 -B heybox_api.py games 2358720 1245620 --json

# Read-only login session (mode 0600 in .heybox_session.json; zero write APIs)
python3 -B heybox_api.py login --browser
python3 -B heybox_api.py login --cookie-file cookie.txt
python3 -B heybox_api.py login-status --json
python3 -B heybox_api.py logout

# Search, topics, reviews, user posts, threads, and images
python3 -B heybox_api.py search "黑神话" --type general --limit 5
python3 -B heybox_api.py search "黑神话 攻略" --type link --days 30 --json
python3 -B heybox_api.py search "异度神剑" --type game --limit 5
python3 -B heybox_api.py topic --appid 2358720 --limit 10
python3 -B heybox_api.py topic 568547 --sort new --days 7 --json
python3 -B heybox_api.py reviews 2358720 --limit 5
python3 -B heybox_api.py user-posts <userid> --limit 5
python3 -B heybox_api.py detail <link_id>
python3 -B heybox_api.py comments <link_id> --limit 20
python3 -B heybox_api.py comments <link_id> --owner-only
python3 -B heybox_api.py subcomments <root_comment_id>
python3 -B heybox_api.py thread <link_id> --format md
python3 -B heybox_api.py fetch-pics <link_id> --out /tmp/heybox_pics --limit 5 --json
```

## Notes

- **Direct connection by default**: ignores `http_proxy` / `https_proxy` / `all_proxy` unless `--proxy <url>`, `HEYBOX_PROXY`, or `heybox-api.json` `proxy` is explicitly set.
- **Session privacy**: `.heybox_session.json` is written with mode `0600`; raw `pkey` and Cookie strings are never printed in CLI output or errors.
- **Error exit codes**: `2` (`auth_required`), `3` (`captcha`), `4` (`api_error`), `5` (`network_error`). With `--json`, `--raw`, or `thread --format json`, errors are printed as `{"error": {...}}`.
- **Configuration priority**: `HEYBOX_<KEY>` env vars > `./heybox-api.json` > `~/.config/heybox-api/config.json` > defaults. See [config.example.json](config.example.json).
- **Disclaimer**: This read-only client is intended for personal learning and research use only. Please respect the platform's terms of service and rate limits.

---

## 中文说明与 AI 自主检索指南

面向 AI 自主查阅小黑盒（游戏攻略/评测/MOD、Steam 与主机价格史低、社区讨论与硬件反馈）的纯标准库只读 CLI（`v0.2.0`），全部三个阶段已验证收官：
- **阶段 1**：工程骨架、离线 `hkey` 签名（预留 `_rnd` v15）、默认直连 HTTP 客户端、`news` / `feeds` / `game` / `games`。
- **阶段 2**：零依赖 `login --browser`（`0600` 只读会话、`%uXXXX` 昵称解码）、`login-status` / `logout`、`search`、`detail`（解析 `#post-content` 正文与原图）、`comments` / `subcomments`、`thread` 整帖聚合。
- **阶段 3**：`game` 多平台自动回退（`pc` → `console` → `mobile`）、`topic` 游戏社区流、`reviews` 玩家评测、`user-posts` 作者发帖、`fetch-pics` 按需原图下载（白名单后缀 + 20 MB 上限）。

### AI 使用规范

1. **运行与红线**
   - 始终执行 `python3 -B heybox_api.py ...`，不装第三方依赖、不产生 `__pycache__`。
   - 默认强制直连国内接口，无需切换或清除环境代理；仅按需显式传 `--proxy`。
   - 全程只读，无发帖/评论/点赞/收藏写接口；绝不打印 `.heybox_session.json` 里的 `pkey` 或 Cookie。

2. **三步检索工作流**
   - **宽筛**：先用 `search "<关键词>" --type general|link|game`（可加 `--days`）、`topic --appid <id>`、`reviews <appid>` 或 `news` / `feeds` 收集候选游戏 `appid` 和帖子 `link_id`。
   - **深读**：查价格/史低/评分/元信息用 `game <appid>`（自动兼容 PC/主机/手游）；读攻略/避坑/MOD/硬件讨论用 `thread <link_id> --format md`，一次拿齐 `#post-content` 正文、外链、配图 URL、楼主回复及展开后的楼中楼（不少 MOD 下载链接和避坑修正仅在评论区）。
   - **按需核图**：关键配图（攻略长图、报错截图、设置参数图）可用 `fetch-pics <link_id> --out /tmp/heybox_pics_<id> --json` 下载查看，读完立即删除临时目录。

3. **异常处理**
   - 退出码 `2`（`auth_required`）或 `3`（`captcha`）时直接向用户汇报，不尝试绕过验证码；游客可用命令（`news` / `feeds` / `game` / `games`）仍可继续使用。
