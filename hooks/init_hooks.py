#!/usr/bin/env python3
"""把三家 agent 的 hooks 接到 report.py（跨平台，VM/PC 都可跑）。
重複跑安全。Windows: uv run python hooks\\init_hooks.py
Linux: python3 hooks/init_hooks.py"""
import json
import shutil
import sys
from pathlib import Path

# report.py 複製到 ~/.turmo/，hook 註冊那份；解壓資料夾之後可刪
SRC = Path(__file__).resolve().parent / "report.py"
HOOK = Path.home() / ".turmo" / "report.py"
HOOK.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(SRC, HOOK)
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
    if path.exists() and path.read_text(encoding="utf-8-sig").strip():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            print(f"{provider}: {path} 不是合法 JSON，跳過，請手動處理")
            continue
    target = cfg.setdefault("turmo", {}) if provider == "antigravity" \
        else cfg.setdefault("hooks", {})
    added = 0
    for ev in events:
        handlers = target.setdefault(ev, [])
        if str(HOOK) in json.dumps(handlers):
            continue
        cmd = {"type": "command",
               "command": f'"{sys.executable}" "{HOOK}" {provider}',
               "timeout": 5}
        if ev in ("PreToolUse", "PostToolUse"):
            handlers.append({"matcher": "", "hooks": [cmd]})
        else:
            handlers.append({"hooks": [cmd]})
        added += 1
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    print(f"{provider}: {path} 新增 {added} 個 hook")
print("完成。agent 新 session 起生效。跨主機回報先寫 ~/.turmo-report.ini"
      "（範例 hooks/.turmo-report.example.ini）；Codex hooks 要在 Settings > Hooks 批准。")
