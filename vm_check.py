#!/usr/bin/env python3
"""VM 上一次跑完三家驗證，輸出可直接貼回聊天室的脫敏報告。

只輸出：版本、欄位形狀（key 名與型別）、登入方式、檔案是否存在，
以及 agent 狀態偵測需要的形狀（最新 session 的事件類型、tool 名、
subagent 檔案數量與新鮮度）。不輸出 prompt、回覆、檔案路徑或專案名。
永遠不輸出 token / key / email 的值；字串值一律遮罩，
只有白名單 key（name/label/model/pool/auth_mode/subscriptionType 等）
且短、無 @、不像 token 時才保留原文，方便對齊 parser。
用法：uv run python vm_check.py
"""
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

SAFE_KEYS = {
    "name", "label", "model", "pool", "group", "auth_mode",
    "subscriptiontype", "subscription_type", "plan", "tier",
    "window", "type", "status", "unit",
}


def shape(value, key=""):
    """把任意 JSON 變成只有形狀的版本：key 名保留，值換成型別。"""
    if isinstance(value, dict):
        return {k: shape(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(value[0], key)] if value else []
    if isinstance(value, bool):
        return "<bool>"
    if isinstance(value, (int, float)):
        return "<number>"
    if isinstance(value, str):
        if (key.lower() in SAFE_KEYS and len(value) <= 40
                and "@" not in value and " " not in value):
            return value
        return f"<str len={len(value)}>"
    return "<null>"


def run(cmd, timeout=30):
    if not shutil.which(cmd[0]):
        return None, f"{cmd[0]}: not found in PATH"
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p, None
    except Exception as e:  # noqa: BLE001 - 報告用途，任何失敗都印出來
        return None, f"{' '.join(cmd)}: {e}"


def first_line(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[0][:120] if lines else "(no output)"


def json_file_shape(path):
    if not path.exists():
        return "not found"
    try:
        return json.loads(path.read_text())
    except Exception as e:  # noqa: BLE001
        return f"exists but unreadable as JSON: {e}"


def count_files(path, pattern="*"):
    if not path.is_dir():
        return "dir not found"
    return sum(1 for _ in path.rglob(pattern) if _.is_file())


SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.:/-]{1,48}$")


def safe_token(value):
    """只保留短、無空白的類型/名稱字串（事件類型、tool 名這種）。"""
    return value if isinstance(value, str) and SAFE_TOKEN.match(value) else None


def age_text(mtime):
    seconds = max(0, int(time.time() - mtime))
    if seconds < 90:
        return f"{seconds}s ago"
    if seconds < 5400:
        return f"{seconds // 60}m ago"
    if seconds < 172800:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def jsonl_files(path):
    if not path.is_dir():
        return []
    files = [p for p in path.rglob("*.jsonl") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def event_descriptor(obj):
    """把一筆 session 事件縮成類型標籤，不帶任何內容文字。"""
    if not isinstance(obj, dict):
        return type(obj).__name__
    parts = []
    for key in ("type", "subtype", "role"):
        token = safe_token(obj.get(key))
        if token:
            parts.append(f"{key}={token}")
    payload = obj.get("payload")
    if isinstance(payload, dict):
        for key in ("type", "role", "name"):
            token = safe_token(payload.get(key))
            if token:
                parts.append(f"payload.{key}={token}")
    message = obj.get("message")
    if isinstance(message, dict):
        token = safe_token(message.get("role"))
        if token:
            parts.append(f"message.role={token}")
        content = message.get("content")
        if isinstance(content, list):
            kinds = []
            for item in content:
                if isinstance(item, dict):
                    kind = safe_token(item.get("type"))
                    if kind:
                        label = kind
                        name = safe_token(item.get("name"))
                        if name:
                            label += f":{name}"
                        kinds.append(label)
            if kinds:
                parts.append("content=" + ",".join(kinds[:6]))
    tool = safe_token(obj.get("tool_name") or obj.get("toolName"))
    if tool:
        parts.append(f"tool={tool}")
    return " ".join(parts) or "(no type fields)"


def jsonl_tail_summary(path, max_bytes=512_000, max_events=12):
    """讀最新 session 檔尾段，只回報 key 集合與最後幾筆事件類型。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                fh.readline()  # 丟掉被切一半的第一行
            raw = fh.read().decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return f"unreadable: {e}"
    objects = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            objects.append(json.loads(line))
        except Exception:  # noqa: BLE001 - 形狀報告，壞行跳過
            continue
    if not objects:
        return "no parseable JSON lines in tail"
    keys = sorted({k for obj in objects if isinstance(obj, dict) for k in obj})
    flags = [k for k in ("isSidechain", "agentId", "parentUuid", "sessionId",
                         "cwd", "timestamp", "uuid") if k in keys]
    lines = [
        f"tail events parsed: {len(objects)}",
        "top-level keys: " + ", ".join(keys),
        "presence flags: " + (", ".join(flags) or "(none)"),
        "last events (types only):",
    ]
    lines += [f"  - {event_descriptor(obj)}" for obj in objects[-max_events:]]
    return "\n".join(lines)


def session_activity(label, path):
    """一家 agent 的本地 session 活動形狀：數量、新鮮度、最新檔事件類型。"""
    # 主 session 與 subagent 分開看，免得最新檔是 subagent 時遮住主線形狀
    files = [p for p in jsonl_files(path)
             if not p.name.startswith("agent-") and "subagents" not in p.parts]
    if not path.is_dir():
        print(f"{label}: dir not found")
        return
    now = time.time()
    recent_1h = sum(1 for p in files if now - p.stat().st_mtime < 3600)
    recent_24h = sum(1 for p in files if now - p.stat().st_mtime < 86400)
    print(f"{label} (main sessions): {len(files)} jsonl files, "
          f"modified <1h: {recent_1h}, <24h: {recent_24h}")
    if files:
        print(f"  latest file: {age_text(files[0].stat().st_mtime)}, "
              f"{files[0].stat().st_size} bytes")
        for line in jsonl_tail_summary(files[0]).splitlines():
            print(f"  {line}")


def subagent_activity(label, path):
    """subagent 檔案線索：只看檔名形狀與新鮮度，不讀內容、不印路徑。"""
    if not path.is_dir():
        print(f"{label} subagent files: dir not found")
        return
    candidates = [
        p for p in path.rglob("*.jsonl")
        if p.is_file() and (p.name.startswith("agent-") or "subagents" in p.parts)
    ]
    now = time.time()
    recent_24h = sum(1 for p in candidates if now - p.stat().st_mtime < 86400)
    latest = age_text(max(p.stat().st_mtime for p in candidates)) if candidates else "-"
    print(f"{label} subagent files (agent-*.jsonl or */subagents/*): "
          f"{len(candidates)}, modified <24h: {recent_24h}, latest: {latest}")


KNOWN_STATE_DIRS = {
    "brain", "conversations", "logs", "storage", "User", "workspaceStorage",
    "globalStorage", "extensions", "CachedData", "cache", "sessions", "tasks",
}


def antigravity_state_dirs(home):
    """Antigravity 本地狀態可能落點：只報存在與形狀，不印專案名/路徑內容。"""
    candidates = [
        home / ".antigravity",
        home / ".config" / "antigravity",
        home / ".gemini" / "antigravity",
        home / ".local" / "share" / "antigravity",
        home / ".config" / "Google" / "Antigravity",
        home / ".config" / "Antigravity",
    ]
    found = False
    for cand in candidates:
        if not cand.is_dir():
            continue
        found = True
        files = [p for p in cand.rglob("*") if p.is_file()]
        exts = Counter(p.suffix.lower() or "(none)" for p in files)
        top = sorted(d.name for d in cand.iterdir()
                     if d.is_dir() and d.name in KNOWN_STATE_DIRS)
        latest = age_text(max(p.stat().st_mtime for p in files)) if files else "-"
        print(f"  ~/{cand.relative_to(home)}: {len(files)} files, latest {latest}, "
              f"known subdirs: {', '.join(top) or '(none)'}")
        print("    extensions: " + ", ".join(
            f"{ext} x{n}" for ext, n in exts.most_common(8)))
    if not found:
        print("  no known Antigravity state dir found "
              "(狀態可能只在 language server / agy CLI)")


def running_agent_processes():
    """Linux /proc 只數程序名，不看 cmdline（可能含路徑或參數）。"""
    proc = Path("/proc")
    if not proc.is_dir():
        return
    names = {"claude", "codex", "agy", "antigravity", "language_server"}
    counts = Counter()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip().lower()
        except Exception:  # noqa: BLE001
            continue
        if comm in names:
            counts[comm] += 1
    if counts:
        print("running processes by name:", ", ".join(
            f"{name} x{n}" for name, n in sorted(counts.items())))


def main():
    home = Path.home()
    print("=== TURMO VM 驗證報告（已脫敏，可直接貼回）===")
    print(f"python: {sys.version.split()[0]}  os: {platform.system()} {platform.release()}")

    print("\n--- Antigravity ---")
    p, err = run(["agy", "--version"])
    print("agy --version:", err or first_line(p.stdout or p.stderr))
    p, err = run(["agy", "usage", "--json"])
    if err:
        print("agy usage --json:", err)
    elif p.returncode != 0:
        print(f"agy usage --json: exit {p.returncode}: {first_line(p.stderr or p.stdout)}")
    else:
        try:
            print("agy usage --json shape:")
            print(json.dumps(shape(json.loads(p.stdout)), ensure_ascii=False, indent=1))
        except Exception as e:  # noqa: BLE001
            print(f"agy usage --json: stdout is not JSON ({e}); first line: {first_line(p.stdout)}")

    print("\n--- Claude Code ---")
    p, err = run(["claude", "--version"])
    print("claude --version:", err or first_line(p.stdout or p.stderr))
    print("ANTHROPIC_API_KEY env set:", bool(os.environ.get("ANTHROPIC_API_KEY")))
    cred = json_file_shape(home / ".claude" / ".credentials.json")
    print("~/.claude/.credentials.json:",
          json.dumps(shape(cred), ensure_ascii=False) if isinstance(cred, dict) else cred)
    print("~/.claude/projects session files:", count_files(home / ".claude" / "projects", "*.jsonl"))
    session_activity("claude session activity", home / ".claude" / "projects")
    subagent_activity("claude", home / ".claude" / "projects")

    print("\n--- Codex ---")
    p, err = run(["codex", "--version"])
    print("codex --version:", err or first_line(p.stdout or p.stderr))
    print("OPENAI_API_KEY env set:", bool(os.environ.get("OPENAI_API_KEY")))
    auth = json_file_shape(home / ".codex" / "auth.json")
    print("~/.codex/auth.json:",
          json.dumps(shape(auth), ensure_ascii=False) if isinstance(auth, dict) else auth)
    print("~/.codex/sessions files:", count_files(home / ".codex" / "sessions", "*.jsonl"))
    session_activity("codex session activity", home / ".codex" / "sessions")
    subagent_activity("codex", home / ".codex" / "sessions")

    print("\n--- Antigravity 本地狀態落點 ---")
    antigravity_state_dirs(home)

    print("\n--- 程序 ---")
    running_agent_processes()

    print("\n--- USB 螢幕（在插著螢幕的那台 PC 上才有意義）---")
    p, err = run(["lsusb"])
    if err:
        print("lsusb:", err, "（Windows 請看裝置管理員的 VID:PID，或先跳過）")
    else:
        ids = sorted({tok for ln in p.stdout.splitlines()
                      for tok in ln.split() if len(tok) == 9 and tok[4] == ":"})
        print("USB IDs:", ", ".join(ids) or "(none)")
        print("1a86:5722 present:", "1a86:5722" in ids)


if __name__ == "__main__":
    main()
