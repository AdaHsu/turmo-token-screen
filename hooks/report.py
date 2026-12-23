#!/usr/bin/env python3
"""三家 agent 共用 hook：讀 stdin 事件 JSON，POST 到 collector /hook。
永遠快速回 allow、不擋事；只送事件類型與工具名，不送 prompt 內容。
各家可在 ~/.turmo-report.ini 自己的 section 設
keep_hook_content = yes，並用 hook_content_path 指定存檔路徑，
把 hook 收到的原始內容留在本機 log；預設 no、路徑留空用
~/.turmo/hook-logs/<provider>.jsonl，原始內容不送 collector。
用法（設定檔裡）：report.py claude_code|codex|antigravity"""
import configparser
from datetime import datetime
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


def _cfg(provider=None):
    """跨主機回報設定 ~/.turmo-report.ini：
    [collector] url / relay_token / cf_access_client_id /
    cf_access_client_secret，host 可留空（程式取主機名稱）。
    帳號分家設在 [claude] / [codex] / [antigravity] 各自的
    account——同一台上三家可能是不同帳號；同 section 的
    keep_hook_content = yes/no 決定這家是否把 hook 收到的
    原始內容留在本機（預設 no），同 section 的
    hook_content_path 指定存檔路徑（留空用預設路徑）。舊寫法
    [collector] account_<provider> / account 共同預設仍可讀。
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
    g = lambda k, d="": c.get("collector", k, fallback=d).strip()
    account = ""
    keep_hook_content = False
    hook_content_path = ""
    if provider:
        section = SECTIONS.get(provider, provider)
        account = c.get(section, "account", fallback="").strip() \
            or g(f"account_{provider}")
        keep_hook_content = c.get(
            section, "keep_hook_content", fallback="no"
        ).strip().lower() in {"yes", "true", "on", "1"}
        hook_content_path = str(_hook_content_path(
            provider,
            c.get(section, "hook_content_path", fallback="")))
    url = g("url") or "http://127.0.0.1:8765/hook"
    if not url.rstrip("/").endswith("/hook"):
        url = url.rstrip("/") + "/hook"  # 填 base 網址也行，程式補路徑
    return {"url": url,
            "host": g("host") or socket.gethostname(),
            "relay_token": g("relay_token"),
            "cf_id": g("cf_access_client_id"),
            "cf_secret": g("cf_access_client_secret"),
            "account": account or g("account"),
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


def fetch_quota(provider):
    """回傳 [{label, remaining_pct}]；失敗回 None（憑證過期等 agent 自己刷新）。"""
    home = Path.home()
    if provider == "claude_code":
        cred = json.loads((home / ".claude" / ".credentials.json")
                          .read_text(encoding="utf-8-sig"))
        token = cred["claudeAiOauth"]["accessToken"]
        data = _get("https://api.anthropic.com/api/oauth/usage", {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "turmo-report/0.6"})
        out = []
        for key, label in (("five_hour", "5h"), ("seven_day", "weekly")):
            used = (data.get(key) or {}).get("utilization")
            if used is not None:
                out.append({"label": label, "remaining_pct": 100 - used})
        return out or None
    if provider == "codex":
        tokens = json.loads((home / ".codex" / "auth.json")
                            .read_text(encoding="utf-8-sig"))["tokens"]
        data = _get("https://chatgpt.com/backend-api/wham/usage", {
            "Authorization": f"Bearer {tokens['access_token']}",
            "ChatGPT-Account-Id": tokens.get("account_id", ""),
            "User-Agent": "turmo-report/0.6"})
        out = []
        rl = data.get("rate_limit") or {}
        for key in ("primary_window", "secondary_window"):
            w = rl.get(key) or {}
            label = {18000: "5h", 604800: "weekly"}.get(
                w.get("limit_window_seconds"))
            if label and w.get("used_percent") is not None:
                out.append({"label": label,
                            "remaining_pct": 100 - w["used_percent"]})
        return out or None
    if provider == "antigravity":
        # hook 的 PATH 不一定含 ~/.local/bin（agy 裝在那），找不到就退回該路徑
        agy = shutil.which("agy") or str(
            Path.home() / ".local" / "bin" / "agy")
        out = subprocess.run([agy, "usage", "--json"], capture_output=True,
                             text=True, timeout=60)
        if not out.stdout.strip():
            raise RuntimeError(
                f"agy usage 無輸出（exit {out.returncode}）："
                f"{out.stderr.strip()[:200]}")
        data = json.loads(out.stdout)
        wins = []
        groups = (((data.get("command") or {}).get("data") or {})
                  .get("groups") or [])
        for g in groups:
            for b in g.get("buckets", []):
                if b.get("remaining_fraction") is not None:
                    wins.append({"label": b.get("window", "?"),
                                 "remaining_pct":
                                     b["remaining_fraction"] * 100})
        return wins or None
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
                    "host": cfg["host"], "account": cfg["account"],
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
    print(f"{provider}: 回報送達 {cfg['url']}，{acct}；"
          f"hook 內容保留：{keep}")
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
        wins = fetch_quota(provider)
        if not wins:
            raise RuntimeError("額度端點回了空資料（憑證可能過期）")
        _post(cfg, {"provider": provider, "event": "Quota",
                    "host": cfg["host"], "account": cfg["account"], "tag": cfg["tag"],
                    "quota": wins})
    except Exception as e:
        if cfg is None:
            return
        try:
            _post(cfg, {"provider": provider, "event": "Quota",
                        "host": cfg["host"], "account": cfg["account"],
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
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW | 0x8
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
                        "account": cfg["account"], "tag": cfg["tag"],
                        "session": data.get("session_id")
                        or data.get("conversationId") or ""})
        except Exception:
            pass  # collector 沒跑也不擋 agent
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
