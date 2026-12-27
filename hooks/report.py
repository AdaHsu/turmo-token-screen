#!/usr/bin/env python3
"""三家 agent 共用 hook：讀 stdin 事件 JSON，POST 到 collector /hook。
永遠快速回 allow、不擋事；只送事件類型與工具名，不送 prompt 內容。
各家可在 ~/.turmo-report.ini 自己的 section 設
keep_hook_content = yes，並用 hook_content_path 指定存檔路徑，
把 hook 收到的原始內容留在本機 log；預設 no、路徑留空用
~/.turmo/hook-logs/<provider>.jsonl，原始內容不送 collector。
用法（設定檔裡）：report.py claude_code|codex|antigravity"""
import configparser
from datetime import datetime, timezone
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


# 三家在 ini 裡各一個 section：[claude] [codex] [antigravity]
SECTIONS = {"claude_code": "claude", "codex": "codex",
            "antigravity": "antigravity"}
HOOK_LOG_MAX_BYTES = 10 * 1024 * 1024


def _hook_content_path(provider, raw_path=""):
    """解析該家 hook 內容存檔路徑。

    留空用 ~/.turmo/hook-logs/<provider>.jsonl。設定值是檔案路徑；
    若填的是目錄（結尾 / 或 \\，或已存在的目錄），自動在裡面用
    <provider>.jsonl。支援 ~ 與環境變數；相對路徑以家目錄為基準，
    不受 agent 當下工作目錄影響。"""
    raw = (raw_path or "").strip().strip('"').strip("'")
    if not raw:
        return Path.home() / ".turmo" / "hook-logs" / f"{provider}.jsonl"
    expanded = os.path.expandvars(raw)
    is_dir = expanded.endswith(("/", "\\"))
    path = Path(expanded).expanduser()
    if not path.is_absolute():
        path = Path.home() / path
    if is_dir or path.is_dir():
        path = path / f"{provider}.jsonl"
    return path


def _claude_plan_label(home):
    """Claude 訂閱方案名（Pro/Max/Team…）：credentials 的
    subscriptionType，只讀這個欄位、不碰 token。"""
    try:
        oauth = json.loads((home / ".claude" / ".credentials.json")
                           .read_text(encoding="utf-8-sig"))["claudeAiOauth"]
        return (oauth.get("subscriptionType") or "").strip().title()
    except Exception:
        return ""


def _identity_source(provider):
    """這家登入身分的本機來源檔與原始識別字串，找不到回 (None, "")。

    只讀識別欄位、不讀 token；原始識別（uuid/email）不離開這台，
    送 collector 的只有雜湊後的 account_id。"""
    home = Path.home()
    try:
        if provider == "claude_code":
            config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
            path = (Path(config_dir) / ".claude.json" if config_dir
                    else home / ".claude.json")
            oauth = json.loads(path.read_text(
                encoding="utf-8-sig")).get("oauthAccount") or {}
            account = (oauth.get("accountUuid") or "").strip()
            org = (oauth.get("organizationUuid") or "").strip()
            label = (oauth.get("organizationName") or "").strip()
            if "@" in label:
                # 個人版 org 名是 "<email>'s Organization"，不是人看的
                # 標籤；改用訂閱方案名（Pro/Max），跟 Codex 取 plan 一致
                label = _claude_plan_label(home)
            # 同一人 personal + Team 是兩個訂閱，org 必須進身分
            return path, f"{account}\0{org}" if account else "", label
        if provider == "codex":
            path = home / ".codex" / "auth.json"
            tokens = json.loads(path.read_text(
                encoding="utf-8-sig")).get("tokens") or {}
            return path, (tokens.get("account_id") or "").strip(), \
                _codex_plan_label(tokens.get("id_token") or "")
        if provider == "antigravity":
            path = home / ".gemini" / "google_accounts.json"
            active = json.loads(path.read_text(
                encoding="utf-8-sig")).get("active") or ""
            if active.strip():
                email = active.strip().lower()
                return path, email, email.split("@")[0]
            path = home / ".gemini" / "google_account_id"
            return path, path.read_text(encoding="utf-8-sig").strip(), ""
    except Exception:
        return None, "", ""
    return None, "", ""


def _codex_plan_label(id_token):
    """從 Codex id_token 的 plan claim 取顯示標籤（Plus/Pro…）。

    只解 payload 不驗簽——本機檔案、只當標籤用，不做身分判斷。"""
    try:
        import base64
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        auth = claims.get("https://api.openai.com/auth") or {}
        plan = (auth.get("chatgpt_plan_type") or "").strip()
        return plan.title() if plan else ""
    except Exception:
        return ""


def derived_label(provider):
    """ini 沒填 label 時的自動顯示標籤：Claude org 名、Codex plan、
    Antigravity 帳號名。都拿不到回空字串（畫面退回位置代號）。"""
    derived_account_id(provider)  # 順便刷新快取（含 label）
    cache = Path.home() / ".turmo" / f"account-id-{provider}.txt"
    try:
        lines = cache.read_text(encoding="utf-8").split("\n")
        return lines[2].strip() if len(lines) > 2 else ""
    except Exception:
        return ""


def derived_account_id(provider):
    """ini 沒填 account_id 時，從這家登入身分自動衍生穩定代號。

    同帳號不同主機衍生出同一個值，探索清單自動收斂成一列；
    來源檔沒變就用快取（~/.claude.json 可能很大，不要每次 hook 都讀）。"""
    path, identity, label = _identity_source(provider)
    if not identity:
        return ""
    cache = Path.home() / ".turmo" / f"account-id-{provider}.txt"
    try:
        mtime = str(path.stat().st_mtime_ns)
        cached = cache.read_text(encoding="utf-8").split("\n")
        if len(cached) >= 3 and cached[0] == mtime and cached[1] \
                and cached[2].strip() == label:
            return cached[1].strip()
    except Exception:
        mtime = ""
    digest = hashlib.sha256(
        f"{provider}\0{identity}".encode()).hexdigest()[:16]
    derived = f"auto-{digest}"
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(f"{mtime}\n{derived}\n{label}", encoding="utf-8")
    except Exception:
        pass
    return derived


def _cfg(provider=None):
    """跨主機回報設定 ~/.turmo-report.ini：
    [report] url / relay_token / cf_access_client_id /
    cf_access_client_secret，host 可留空（程式取主機名稱）。
    帳號分家設在 [claude] / [codex] / [antigravity] 各自的
    account——同一台上三家可能是不同帳號；同 section 的
    keep_hook_content = yes/no 決定這家是否把 hook 收到的
    原始內容留在本機（預設 no），同 section 的
    hook_content_path 指定存檔路徑（留空用預設路徑）。舊寫法
    [report] account_<provider> / account 共同預設仍可讀。
    沒設定檔 = 本機 collector（VM 現況）。"""
    # interpolation=None：路徑可寫 %USERPROFILE% 這類環境變數，
    # token 裡有 % 也不會被 ini 插值弄壞
    c = configparser.ConfigParser(interpolation=None)
    config_error = ""
    try:
        c.read(Path.home() / ".turmo-report.ini", encoding="utf-8-sig")
    except Exception as e:
        # ini 寫錯不能讓 hook crash（Antigravity fail-closed 會被擋）。
        # 先記下原因：hook 本體只放行、不回報；init hello 再印出來。
        config_error = str(e).replace("\n", "；")
    # 區段叫 [report]（這台機器回報用的設定，collector 不讀此檔）；
    # 舊名 [collector] 相容讀取，[report] 優先
    def g(k, d=""):
        return (c.get("report", k, fallback="").strip()
                or c.get("collector", k, fallback=d).strip())
    account = ""
    account_id = ""
    manual_label = manual_account = False
    keep_hook_content = False
    hook_content_path = ""
    if provider:
        section = SECTIONS.get(provider, provider)
        # 新名：label=顯示標籤、account=身分（留空自動衍生）。
        # 舊名相容：只有 account 時它是舊標籤；account_id 是舊身分。
        raw_label = c.get(section, "label", fallback="").strip()
        raw_account = c.get(section, "account", fallback="").strip()
        raw_id = c.get(section, "account_id", fallback="").strip()
        if raw_label:
            account, account_id = raw_label, raw_account or raw_id
            manual_label, manual_account = True, bool(raw_account)
        else:
            account = raw_account or g(f"account_{provider}")
            account_id = raw_id
            manual_label = bool(account)
        # 都不填最好：身分與標籤都從登入資料自動拿，手填只是覆蓋
        account_id = account_id or derived_account_id(provider)
        account = account or derived_label(provider)
        keep_hook_content = c.get(
            section, "keep_hook_content", fallback="no"
        ).strip().lower() in {"yes", "true", "on", "1"}
        hook_content_path = str(_hook_content_path(
            provider,
            c.get(section, "hook_content_path", fallback="")))
    # 地點與主機身分是兩個軸：place 是顯示用的地點名（家裡/辦公室/VM，
    # 機器不知道自己在哪，只能手填）；host 是主機身分，留空取 hostname，
    # collector 靠它認本機/分座位，不要拿地點名冒充。上一版叫人把中文
    # 地點填進 host，照填過的自動轉成 place、host 回到 hostname。
    hostname = socket.gethostname()
    raw_host = g("host")
    place = g("place")
    if not place and raw_host and raw_host != hostname \
            and any(ord(ch) > 127 for ch in raw_host):
        place, raw_host = raw_host, ""
    url = g("url") or "http://127.0.0.1:8765/hook"
    if not url.rstrip("/").endswith("/hook"):
        url = url.rstrip("/") + "/hook"  # 填 base 網址也行，程式補路徑
    return {"url": url,
            "host": raw_host or hostname,
            "place": place,
            "relay_token": g("relay_token"),
            "cf_id": g("cf_access_client_id"),
            "cf_secret": g("cf_access_client_secret"),
            "account": account or g("account"),
            "manual_label": manual_label,
            "manual_account": manual_account,
            "account_id": account_id,
            "tag": g("tag"),
            "keep_hook_content": keep_hook_content,
            "hook_content_path": hook_content_path,
            "config_error": config_error}


def _prepare_hook_log(path):
    """確保 log 目錄存在且檔案真的能 append；失敗直接 raise。

    init hello 用它當場檢查 hook_content_path 寫不寫得進去，
    不要等 hook 觸發時才靜默失敗、什麼都沒留下來。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    default_dir = Path.home() / ".turmo" / "hook-logs"
    if os.name != "nt" and path.parent == default_dir:
        path.parent.chmod(0o700)
    with path.open("a", encoding="utf-8"):
        pass
    if os.name != "nt":
        path.chmod(0o600)
    return path


def _check_hook_content_path(provider, raw_path=""):
    return _prepare_hook_log(_hook_content_path(provider, raw_path))


def _keep_hook_content(provider, content, raw_path=""):
    """把這家 hook 收到的原始內容 append 到本機 JSONL log。

    只在該家 keep_hook_content = yes 時呼叫；存到該家
    hook_content_path 指定的路徑（留空用預設），內容不送
    collector。滿 10 MiB 輪替保留一份舊檔，避免除錯 log
    無限長大。寫 log 失敗也不擋 agent。"""
    if provider not in SECTIONS:
        return
    try:
        path = _check_hook_content_path(provider, raw_path)
        line = json.dumps({
            "received_at": datetime.now().astimezone().isoformat(
                timespec="seconds"),
            "provider": provider,
            "content": content,
        }, ensure_ascii=False) + "\n"
        if path.exists() and path.stat().st_size \
                and path.stat().st_size + len(line.encode()) \
                > HOOK_LOG_MAX_BYTES:
            path.replace(Path(str(path) + ".1"))
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
        if os.name != "nt":
            path.chmod(0o600)
    except Exception:
        pass


def _post(cfg, obj):
    headers = {"Content-Type": "application/json",
               "User-Agent": "turmo-report/0.6"}
    if cfg["relay_token"]:
        headers["X-Relay-Token"] = cfg["relay_token"]
    if cfg["cf_id"]:
        headers["CF-Access-Client-Id"] = cfg["cf_id"]
        headers["CF-Access-Client-Secret"] = cfg["cf_secret"]
    req = urllib.request.Request(cfg["url"], data=json.dumps(obj).encode(),
                                 headers=headers)
    urllib.request.urlopen(req, timeout=10).read()


def _get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def _iso(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _quota_window(label, remaining, resets_at, group=None):
    return {"group": group, "label": label,
            "used_pct": None if remaining is None else 100 - remaining,
            "remaining_pct": remaining,
            "window_seconds": {"5h": 18000, "weekly": 604800}.get(label),
            "resets_at": _iso(resets_at)}


def fetch_quota(provider):
    """回傳 {windows, extras, plan, reset_credits_available}。

    剩餘百分比依 5 小時／每週分窗；Antigravity 每個 pool 再以
    group 區分。失敗 raise，由 quota_main 回報 quota_error。"""
    home = Path.home()
    if provider == "claude_code":
        oauth = json.loads((home / ".claude" / ".credentials.json")
                           .read_text(encoding="utf-8-sig"))["claudeAiOauth"]
        data = _get("https://api.anthropic.com/api/oauth/usage", {
            "Authorization": f"Bearer {oauth['accessToken']}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "turmo-report/0.6"})
        windows = []
        for key, label in (("five_hour", "5h"), ("seven_day", "weekly")):
            w = data.get(key) or {}
            used = w.get("utilization")
            windows.append(_quota_window(
                label, None if used is None else 100 - used,
                w.get("resets_at")))
        return {"windows": windows, "extras": [],
                "plan": oauth.get("subscriptionType"),
                "reset_credits_available": None}
    if provider == "codex":
        tokens = json.loads((home / ".codex" / "auth.json")
                            .read_text(encoding="utf-8-sig"))["tokens"]
        data = _get("https://chatgpt.com/backend-api/wham/usage", {
            "Authorization": f"Bearer {tokens['access_token']}",
            "ChatGPT-Account-Id": tokens.get("account_id", ""),
            "User-Agent": "turmo-report/0.6"})
        def parse_window(w):
            seconds = w.get("limit_window_seconds")
            label = {18000: "5h", 604800: "weekly"}.get(seconds)
            if not label:
                return None
            used = w.get("used_percent", w.get("used_percentage"))
            reset = w.get("reset_at")
            if reset is None and w.get("reset_after_seconds") is not None:
                reset = time.time() + w["reset_after_seconds"]
            return _quota_window(label,
                                 None if used is None else 100 - used, reset)
        rl = data.get("rate_limit") or {}
        windows = [w for w in (parse_window(rl.get(k) or {})
                               for k in ("primary_window", "secondary_window")) if w]
        extras = []
        for item in data.get("additional_rate_limits") or []:
            if not isinstance(item, dict):
                continue
            win = parse_window(((item.get("rate_limit") or {})
                                .get("primary_window") or {}))
            if win:
                extras.append({
                    "group": None,
                    "name": str(item.get("name") or item.get("limit_name") or
                                item.get("metered_feature") or
                                item.get("model") or "extra"),
                    "used_pct": win["used_pct"],
                    "remaining_pct": win["remaining_pct"],
                    "window_seconds": win["window_seconds"],
                    "resets_at": win["resets_at"]})
        return {"windows": windows, "extras": extras,
                "plan": data.get("plan_type"),
                "reset_credits_available":
                    (data.get("rate_limit_reset_credits") or {})
                    .get("available_count")}
    if provider == "antigravity":
        agy = shutil.which("agy") or str(
            Path.home() / ".local" / "bin" / "agy")
        kw = {}
        if sys.platform == "win32":
            # agy 若是 .cmd/.ps1 shim，不加這個會彈 PowerShell 視窗
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        out = subprocess.run([agy, "usage", "--json"], capture_output=True,
                             text=True, timeout=60, **kw)
        if not out.stdout.strip():
            raise RuntimeError(
                f"agy usage 無輸出（exit {out.returncode}）："
                f"{out.stderr.strip()[:200]}")
        data = json.loads(out.stdout)
        windows = []
        groups = (((data.get("command") or {}).get("data") or {})
                  .get("groups") or [])
        for g in groups:
            for b in g.get("buckets", []):
                label = {"5h": "5h", "five_hour": "5h",
                         "weekly": "weekly", "seven_day": "weekly",
                         "week": "weekly"}.get(b.get("window"), b.get("window"))
                frac = b.get("remaining_fraction")
                windows.append(_quota_window(
                    label, None if frac is None else frac * 100,
                    b.get("reset_time"), group=g.get("name", "?")))
        return {"windows": windows, "extras": [], "plan": None,
                "reset_credits_available": None}
    return None


def hello_main(provider):
    """init 專用：主動回報帳號名，並確認真的送達 collector。
    hook 本身失敗要靜默不擋 agent，但 init 時送不到必須講出來，
    不然畫面只剩位置代號（@A），查半天不知道回報被吞掉。"""
    cfg = _cfg(provider)
    if cfg["config_error"]:
        print(f"{provider}: ~/.turmo-report.ini 解析失敗"
              f"（{cfg['config_error']}）——先修 ini 格式；"
              f"hook 只放行、不回報")
        return 1
    log_error = None
    if cfg["keep_hook_content"]:
        try:
            _check_hook_content_path(provider, cfg["hook_content_path"])
        except Exception as e:
            log_error = e
    acct = f"@{cfg['account']}" if cfg["account"] else "帳號未填（畫面會顯示位置代號）"
    try:
        _post(cfg, {"provider": provider, "event": "Hello",
                    "host": cfg["host"], "place": cfg["place"],
                    "account": cfg["account"],
                    "account_id": cfg.get("account_id", ""),
                    "tag": cfg["tag"]})
    except Exception as e:
        print(f"{provider}: 回報送不到 {cfg['url']}（{e}）——"
              f"檢查 ~/.turmo-report.ini 的 url/token，collector 有沒有跑")
        if log_error is not None:
            print(f"{provider}: hook 內容保留開了，但存檔路徑寫不進去 "
                  f"{cfg['hook_content_path']}（{log_error}）——"
                  f"檢查 hook_content_path")
        return 1
    keep = (f"開（{cfg['hook_content_path']}）"
            if cfg["keep_hook_content"] else "關")
    place = cfg["place"] or "未填（畫面第二行只顯示剩餘%）"
    print(f"{provider}: 回報送達 {cfg['url']}，{acct}；地點：{place}；"
          f"hook 內容保留：{keep}")
    if provider == "antigravity" and not (
            cfg.get("manual_label") and cfg.get("manual_account")
            and cfg["place"]):
        # agy 不提供登入者資訊，自動衍生不可靠，建議自行填
        print("antigravity: 提醒——agy 不提供登入者資訊，"
              "建議在 ini 自行填 [antigravity] label/account，"
              "以及 [report] place（地點）")
    if log_error is not None:
        print(f"{provider}: hook 內容保留開了，但存檔路徑寫不進去 "
              f"{cfg['hook_content_path']}（{log_error}）——"
              f"檢查 hook_content_path")
        return 1
    return 0


def quota_main(provider):
    """背景子程序：收集自己這家額度並回報。不印任何東西。
    抓不到也要把原因回報給 collector（quota_error），不然畫面
    只會默默沒百分比、/state 也查不到為什麼——跟 VM 本機
    v0.7.31 的 error 同一個道理，跨主機這條之前漏了。"""
    cfg = None
    try:
        cfg = _cfg(provider)
        if cfg["config_error"]:
            return  # ini 壞了不要猜 collector 位址亂送；init hello 會講
        quota = fetch_quota(provider)
        if not quota or not any(
                isinstance(w, dict) and w.get("remaining_pct") is not None
                for w in quota.get("windows") or []):
            raise RuntimeError("額度端點回了空資料（憑證可能過期）")
        _post(cfg, {"provider": provider, "event": "Quota",
                    "host": cfg["host"], "place": cfg["place"],
                    "account": cfg["account"],
                    "account_id": cfg.get("account_id", ""),
                    "tag": cfg["tag"], "quota": quota})
    except Exception as e:
        if cfg is None:
            return
        try:
            _post(cfg, {"provider": provider, "event": "Quota",
                        "host": cfg["host"], "place": cfg["place"],
                    "account": cfg["account"],
                        "account_id": cfg.get("account_id", ""),
                        "tag": cfg["tag"], "quota_error": str(e)[:200]})
        except Exception:
            pass  # collector 都連不上就沒地方講了，不擋 agent


def maybe_quota(provider):
    """距上次收集逾 5 分鐘就 spawn 背景子程序收集額度，不擋 hook。"""
    try:
        stamp = Path.home() / ".turmo" / f"quota-{provider}.stamp"
        stamp.parent.mkdir(parents=True, exist_ok=True)
        if stamp.exists() and time.time() - stamp.stat().st_mtime < 300:
            return
        stamp.touch()
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                          "--quota", provider],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kw)
    except Exception:
        pass


def _allow(provider):
    # Antigravity PreToolUse fail-closed：必須印 decision allow；
    # Claude Code 的 decision 只接受 approve|block，印 {} 才是放行
    if provider == "antigravity":
        print(json.dumps({"decision": "allow"}))
    else:
        print("{}")


def main():
    provider = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    try:
        raw = sys.stdin.read()
        try:
            parsed = json.loads(raw or "{}")
        except json.JSONDecodeError:
            parsed = raw
        data = parsed if isinstance(parsed, dict) else {}
        cfg = _cfg(provider)
        if cfg["config_error"]:
            return  # ini 壞了只放行、不猜設定亂送；init hello 會講原因
        if cfg["keep_hook_content"]:
            _keep_hook_content(provider, parsed if raw.strip() else raw,
                               cfg["hook_content_path"])
        event = (data.get("hook_event_name") or data.get("hookEventName")
                 or data.get("event") or "")
        tool = ""
        if isinstance(data.get("tool_name"), str):
            tool = data["tool_name"]
        elif isinstance(data.get("toolCall"), dict):
            tool = data["toolCall"].get("name", "")
        # 交付偵測：Bash 指令裡呼叫別家 agent，只送對象名，不送指令內容
        target = ""
        cmd = ""
        ti = data.get("tool_input") or {}
        if isinstance(ti, dict):
            cmd = ti.get("command", "") or ""
        if isinstance(data.get("toolCall"), dict):
            cmd = (data["toolCall"].get("args") or {}).get(
                "CommandLine", "") or cmd
        if not isinstance(cmd, str):
            cmd = ""
        for kw, name in (("agy", "antigravity"),
                         ("antigravity", "antigravity"),
                         ("codex", "codex"), ("claude", "claude_code")):
            if kw in cmd and name != provider:
                target = name
                break
        try:
            _post(cfg, {"provider": provider, "event": event, "tool": tool,
                        "target": target, "host": cfg["host"],
                        "place": cfg["place"],
                        "account": cfg["account"],
                        "account_id": cfg.get("account_id", ""),
                        "tag": cfg["tag"],
                        "session": data.get("session_id")
                        or data.get("conversationId") or ""})
        except Exception:
            pass  # collector 沒跑也不擋 agent
        if not os.environ.get("TURMO_DOCTOR"):
            maybe_quota(provider)
    except Exception:
        pass  # hook 本體出任何錯都不能擋 agent；設定問題由 init hello 講
    finally:
        _allow(provider)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--quota":
        quota_main(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "--hello":
        sys.exit(hello_main(sys.argv[2]))
    else:
        main()
