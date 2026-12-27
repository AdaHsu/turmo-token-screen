"""三家額度 parser，欄位形狀已依 2026-12-20 VM 實測對齊。

Antigravity: agy 1.5.30 usage --json ->
  command.data.groups[].buckets[] {window, remaining_fraction, reset_time}
Claude Code: team 訂閱，~/.claude/.credentials.json claudeAiOauth.accessToken
  -> GET api.anthropic.com/api/oauth/usage（未公開，唯讀，不寫憑證）
Codex: chatgpt 登入，~/.codex/auth.json tokens.access_token + account_id
  -> GET chatgpt.com/backend-api/wham/usage（未公開，唯讀）
"""
import json
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from schema import Provider, Window


def _get_json(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _iso(value):
    """epoch 秒/毫秒或 ISO 字串一律正規化成 ISO8601 UTC；無法解析回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _window(label, remaining, resets_at, group=None):
    seconds = {"5h": 18000, "weekly": 604800}.get(label)
    return {"group": group, "label": label,
            "used_pct": None if remaining is None else 100 - remaining,
            "remaining_pct": remaining, "window_seconds": seconds,
            "resets_at": _iso(resets_at)}


def parse_antigravity(data: dict) -> Provider:
    groups = (((data.get("command") or {}).get("data") or {}).get("groups") or [])
    pools = []
    for g in groups:
        name = g.get("name", "?")
        windows = []
        for b in g.get("buckets", []):
            raw = b.get("window")
            label = {"5h": "5h", "five_hour": "5h", "weekly": "weekly",
                     "seven_day": "weekly", "week": "weekly"}.get(raw, raw)
            frac = b.get("remaining_fraction")
            windows.append(_window(label, None if frac is None else frac * 100,
                                   b.get("reset_time"), group=name))
        pools.append({"name": name, "windows": windows})
    return Provider("antigravity", "ok" if pools else "error", pools=pools,
                    error=None if pools else "no groups in agy usage output")


def agy_cmd() -> str:
    """agy 的實際路徑。collector 在 systemd 下跑時 PATH 只有系統目錄，
    不含 ~/.local/bin（agy 和 uv 都裝在那），直接叫 "agy" 會找不到、
    額度靜默變空——Claude/Codex 走檔案+API 不受影響，只有 Agy 中招。
    PATH 找不到就退回 ~/.local/bin/agy。"""
    found = shutil.which("agy")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "agy"
    return str(local) if local.exists() else "agy"


def fetch_antigravity() -> Provider:
    try:
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        out = subprocess.run([agy_cmd(), "usage", "--json"],
                             capture_output=True, text=True, timeout=60, **kw)
        if not out.stdout.strip():
            raise RuntimeError(
                f"agy usage 無輸出（exit {out.returncode}）："
                f"{out.stderr.strip()[:200]}")
        return parse_antigravity(json.loads(out.stdout))
    except Exception as e:
        return Provider("antigravity", "error", error=str(e))


def parse_claude_usage(data: dict, plan=None) -> Provider:
    windows = []
    for key, label in [("five_hour", "5h"), ("seven_day", "weekly")]:
        w = data.get(key) or {}
        used = w.get("utilization")
        remaining = None if used is None else 100 - used
        windows.append(Window(label, remaining, _iso(w.get("resets_at")),
                              used_pct=used,
                              window_seconds=18000 if label == "5h" else 604800))
    return Provider("claude_code", "ok", windows=windows, plan=plan)


def fetch_claude_code() -> Provider:
    cred = Path.home() / ".claude" / ".credentials.json"
    try:
        oauth = json.loads(cred.read_text())["claudeAiOauth"]
        token = oauth["accessToken"]
        data = _get_json("https://api.anthropic.com/api/oauth/usage", {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "turmo-token-screen/0.1"})
        return parse_claude_usage(data, oauth.get("subscriptionType"))
    except Exception as e:
        return Provider("claude_code", "error", error=str(e))


def _codex_window(w):
    seconds = w.get("limit_window_seconds")
    label = {18000: "5h", 604800: "weekly"}.get(seconds)
    if not label:
        return None
    used = w.get("used_percent", w.get("used_percentage"))
    remaining = None if used is None else 100 - used
    reset = w.get("reset_at")
    if reset is None and w.get("reset_after_seconds") is not None:
        reset = datetime.now(timezone.utc).timestamp() + w["reset_after_seconds"]
    return Window(label, remaining, _iso(reset), used_pct=used,
                  window_seconds=seconds)


def parse_codex_usage(data: dict) -> Provider:
    windows = []
    rl = data.get("rate_limit") or {}
    for key in ("primary_window", "secondary_window"):
        win = _codex_window(rl.get(key) or {})
        if win:
            windows.append(win)
    extras = []
    for item in data.get("additional_rate_limits") or []:
        if not isinstance(item, dict):
            continue
        win = _codex_window(((item.get("rate_limit") or {}).get("primary_window") or {}))
        if not win:
            continue
        name = (item.get("name") or item.get("limit_name") or
                item.get("metered_feature") or item.get("model") or "extra")
        extras.append({"group": None, "name": str(name),
                       "used_pct": win.used_pct,
                       "remaining_pct": win.remaining_pct,
                       "window_seconds": win.window_seconds,
                       "resets_at": win.resets_at})
    credits = (data.get("rate_limit_reset_credits") or {}).get("available_count")
    return Provider("codex", "ok", windows=windows, plan=data.get("plan_type"),
                    extras=extras, reset_credits_available=credits)


def fetch_codex() -> Provider:
    auth = Path.home() / ".codex" / "auth.json"
    try:
        tokens = json.loads(auth.read_text())["tokens"]
        data = _get_json("https://chatgpt.com/backend-api/wham/usage", {
            "Authorization": f"Bearer {tokens['access_token']}",
            "ChatGPT-Account-Id": tokens.get("account_id", ""),
            "User-Agent": "turmo-token-screen/0.1"})
        return parse_codex_usage(data)
    except Exception as e:
        return Provider("codex", "error", error=str(e))
