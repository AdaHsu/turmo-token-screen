#!/usr/bin/env python3
"""把三家 agent 的 hooks 接到 report.py（跨平台，VM/PC 都可跑）。
重複跑安全。Windows: uv run python hooks\\init_hooks.py
Linux: python3 hooks/init_hooks.py"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

# report.py 複製到 ~/.turmo/，hook 註冊那份；解壓資料夾之後可刪
SRC = Path(__file__).resolve().parent / "report.py"
HOOK = Path.home() / ".turmo" / "report.py"
HOOK.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(SRC, HOOK)
# 回報設定不存在就從範本複製一份，存在不覆蓋
INI = Path.home() / ".turmo-report.ini"
if not INI.exists():
    shutil.copyfile(SRC.parent / ".turmo-report.example.ini", INI)
    print(f"已建立 {INI}（範本複製），記得填 url/token 與三家 account")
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
# 主動打招呼：讓 collector 先學到這台三家的帳號名，
# 不用等 agent 第一次動作才從位置代號變 @帳號。
# 送達與否當場印出來——回報被靜默吞掉時畫面只剩 @A，查不出原因。
for provider in EVENTS:
    try:
        r = subprocess.run([sys.executable, str(HOOK), "--hello", provider],
                           text=True, timeout=15, capture_output=True)
        print(r.stdout.strip() or
              f"{provider}: 回報失敗（{r.stderr.strip()[:120]}）")
    except Exception as e:
        print(f"{provider}: 回報失敗（{e}）")
print("完成。agent 新 session 起生效。跨主機回報設定在 ~/.turmo-report.ini；"
      "Codex hooks 要在 Settings > Hooks 批准。")
