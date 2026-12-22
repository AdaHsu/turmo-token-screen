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
import urllib.request
from pathlib import Path

from schema import Provider, Window


def _get_json(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def parse_antigravity(data: dict) -> Provider:
    groups = (((data.get("command") or {}).get("data") or {}).get("groups") or [])
    pools = []
    for g in groups:
        pools.append({
            "name": g.get("name", "?"),
            "windows": [
                {"label": "5h" if b.get("window") in ("5h", "five_hour") else b.get("window"),
                 "remaining_pct": (b.get("remaining_fraction") or 0) * 100,
                 "resets_at": b.get("reset_time")}
                for b in g.get("buckets", [])],
        })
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
        out = subprocess.run([agy_cmd(), "usage", "--json"],
                             capture_output=True, text=True, timeout=60)
        if not out.stdout.strip():
            raise RuntimeError(
                f"agy usage 無輸出（exit {out.returncode}）："
                f"{out.stderr.strip()[:200]}")
        return parse_antigravity(json.loads(out.stdout))
    except Exception as e:
        return Provider("antigravity", "error", error=str(e))


def parse_claude_usage(data: dict) -> Provider:
    windows = []
    for key, label in [("five_hour", "5h"), ("seven_day", "weekly")]:
        w = data.get(key) or {}
        used = w.get("utilization")
        windows.append(Window(label, None if used is None else 100 - used,
                              w.get("resets_at")))
    return Provider("claude_code", "ok", windows=windows)


def fetch_claude_code() -> Provider:
    cred = Path.home() / ".claude" / ".credentials.json"
    try:
        token = json.loads(cred.read_text())["claudeAiOauth"]["accessToken"]
        data = _get_json("https://api.anthropic.com/api/oauth/usage", {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "turmo-token-screen/0.1"})
        return parse_claude_usage(data)
    except Exception as e:
        return Provider("claude_code", "error", error=str(e))


def parse_codex_usage(data: dict) -> Provider:
    windows = []
    rl = data.get("rate_limit") or {}
    for key in ("primary_window", "secondary_window"):
        w = rl.get(key) or {}
        label = {18000: "5h", 604800: "weekly"}.get(w.get("limit_window_seconds"))
        if not label:
            continue
        used = w.get("used_percent")
        windows.append(Window(label, None if used is None else 100 - used,
                              w.get("reset_at")))
    return Provider("codex", "ok", windows=windows)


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
