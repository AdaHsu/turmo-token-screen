#!/usr/bin/env bash
# VM 初始化：把三家 agent 的 hooks 接到 collector。重複跑安全（已裝就跳過）。
# 用法：bash init.sh
set -e
cd "$(dirname "$0")"
HOOK="$PWD/hooks/report.py"
chmod +x "$HOOK"
python3 - "$HOOK" <<'PYEOF'
import json, sys
from pathlib import Path

hook = sys.argv[1]
EVENTS = {
    "claude_code": (Path.home() / ".claude" / "settings.json",
                    ["UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop",
                     "SubagentStart", "SubagentStop", "Notification",
                     "PreCompact", "SessionStart"]),
    "codex": (Path.home() / ".codex" / "hooks.json",
              ["SessionStart", "UserPromptSubmit", "PreToolUse",
               "PostToolUse", "Stop"]),
    "antigravity": (Path.home() / ".gemini" / "config" / "hooks.json",
                    ["SessionStart", "PreInvocation", "PostInvocation",
                     "PreToolUse", "PostToolUse", "Stop"]),
}
for provider, (path, events) in EVENTS.items():
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if path.exists() and path.read_text().strip():
        try:
            cfg = json.loads(path.read_text())
        except json.JSONDecodeError:
            print(f"{provider}: {path} 不是合法 JSON，跳過，請手動處理")
            continue
    if provider == "antigravity":
        group = cfg.setdefault("turmo", {})
        target = group
    else:
        target = cfg.setdefault("hooks", {})
    added = 0
    for ev in events:
        handlers = target.setdefault(ev, [])
        flat = json.dumps(handlers)
        if hook in flat:
            continue
        cmd = {"type": "command",
               "command": f"python3 {hook} {provider}", "timeout": 5}
        if ev in ("PreToolUse", "PostToolUse"):
            handlers.append({"matcher": "", "hooks": [cmd]})
        else:
            handlers.append({"hooks": [cmd]})
        added += 1
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    print(f"{provider}: {path} 新增 {added} 個 hook")
print("完成。agent 新 session 起生效；collector 要先跑著（systemctl status turmo-collector）")
PYEOF
