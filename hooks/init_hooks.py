#!/usr/bin/env python3
"""把三家 agent 的 hooks 接到 report.py（跨平台，VM/PC 都可跑）。
重複跑安全，也會清掉舊版留下的重覆 turmo 註冊。
Windows: uv run python hooks\\init_hooks.py
Linux: python3 hooks/init_hooks.py"""
import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOL_EVENTS = {"PreToolUse", "PermissionRequest", "PostToolUse",
               "PostToolUseFailure"}
EVENTS = {
    "claude_code": ((".claude", "settings.json"),
                    ["SessionStart", "SessionEnd", "UserPromptSubmit",
                     "PreToolUse", "PermissionRequest", "PostToolUse",
                     "PostToolUseFailure", "Notification",
                     "SubagentStart", "SubagentStop",
                     "PreCompact", "PostCompact", "Stop"]),
    "codex": ((".codex", "hooks.json"),
              ["SessionStart", "SessionEnd", "UserPromptSubmit",
               "PreToolUse", "PermissionRequest", "PostToolUse",
               "PreCompact", "PostCompact",
               "SubagentStart", "SubagentStop", "Stop", "Interrupt"]),
    "antigravity": ((".gemini", "config", "hooks.json"),
                    ["SessionStart", "PreInvocation", "PostInvocation",
                     "PreToolUse", "PostToolUse", "Stop"]),
}


def _is_turmo_command(command, provider):
    """認出我們歷代註冊的 report.py command（含舊專案路徑）。

    只認帶 provider 參數、且路徑落在 ~/.turmo/ 或舊版
    .../hooks/report.py 的 command，避免誤刪使用者自己的 hook。
    """
    if not isinstance(command, str):
        return False
    normalized = command.replace("\\", "/").lower()
    if "report.py" not in normalized:
        return False
    if not re.search(rf"(?:^|\s){re.escape(provider)}(?:\s|$)",
                     normalized):
        return False
    return any(marker in normalized for marker in (
        "/.turmo/report.py",
        "/hooks/report.py",
        "turmo-token-screen",
    ))


def _strip_turmo(entry, provider):
    """從一個 handler entry 移除 turmo command，保留其他人的 hook。"""
    if not isinstance(entry, dict):
        return entry, 0
    nested = entry.get("hooks")
    if isinstance(nested, list):
        kept = []
        removed = 0
        for handler in nested:
            command = handler.get("command") \
                if isinstance(handler, dict) else None
            if _is_turmo_command(command, provider):
                removed += 1
            else:
                kept.append(handler)
        if not kept:
            return None, removed
        if removed:
            entry = {**entry, "hooks": kept}
        return entry, removed
    if _is_turmo_command(entry.get("command"), provider):
        return None, 1
    return entry, 0


def _desired_entry(provider, event, hook, executable):
    cmd = {"type": "command",
           "command": f'"{executable}" "{hook}" {provider}',
           # Codex 的 SessionEnd／Interrupt timeout 上限是 3 秒
           "timeout": 3 if event in ("SessionEnd", "Interrupt") else 5}
    if event in TOOL_EVENTS:
        return {"matcher": "", "hooks": [cmd]}
    if provider == "antigravity":
        # Antigravity 只有工具事件用 matcher 包 hooks；其他事件
        # 直接放 command 物件，包成 {"hooks": [...]} 不會觸發。
        return cmd
    return {"hooks": [cmd]}


def _is_canonical_entry(entry, provider, event, hook):
    """已是 ~/.turmo/report.py 且形狀正確就保留，避免 Codex 因
    python 路徑寫法不同被迫重新信任同一支 hook。"""
    if not isinstance(entry, dict):
        return False
    if event in TOOL_EVENTS:
        if entry.get("matcher") not in ("", "*"):
            return False
        nested = entry.get("hooks")
        if not isinstance(nested, list) or len(nested) != 1:
            return False
        handler = nested[0]
    elif provider == "antigravity":
        handler = entry
    else:
        nested = entry.get("hooks")
        if not isinstance(nested, list) or len(nested) != 1:
            return False
        handler = nested[0]
    if not isinstance(handler, dict):
        return False
    command = handler.get("command")
    if not _is_turmo_command(command, provider):
        return False
    normalized_command = command.replace("\\", "/").lower()
    normalized_hook = str(hook).replace("\\", "/").lower()
    if normalized_hook not in normalized_command:
        return False
    # command 裡的 python 路徑已不存在（例如指向解壓資料夾的 .venv，
    # 資料夾被刪/搬走）就不能保留，否則 hook 每次都 exit 1。
    m = re.match(r'\s*(?:"([^"]+)"|(\S+))', command)
    exe = (m.group(1) or m.group(2)) if m else ""
    if ("/" in exe or "\\" in exe) and not Path(exe).exists():
        return False
    return True


def _sync_event(handlers, provider, event, hook, executable):
    desired = _desired_entry(provider, event, hook, executable)
    if not isinstance(handlers, list):
        return [desired], 1, 0
    kept = []
    added = 0
    removed = 0
    found_desired = False
    for entry in handlers:
        if _is_canonical_entry(entry, provider, event, hook) \
                and not found_desired:
            kept.append(entry)
            found_desired = True
            continue
        stripped, count = _strip_turmo(entry, provider)
        removed += count
        if stripped is not None:
            kept.append(stripped)
    if not found_desired:
        kept.append(desired)
        added = 1
    return kept, added, removed


def sync_provider_config(cfg, provider, events, hook, executable):
    """把一家設定同步成每個事件恰好一支 canonical turmo hook。"""
    target_key = "turmo" if provider == "antigravity" else "hooks"
    target = cfg.get(target_key)
    warnings = []
    if not isinstance(target, dict):
        target = {}
        cfg[target_key] = target
    added = 0
    removed = 0
    for event in events:
        handlers, event_added, event_removed = _sync_event(
            target.get(event, []), provider, event, hook, executable)
        target[event] = handlers
        added += event_added
        removed += event_removed
    if provider == "antigravity" and target.get("enabled") is False:
        warnings.append(
            "antigravity: turmo hook 目前 enabled=false，"
            "請在 Antigravity 的 /hooks 啟用，否則不會回報或留 log")
    return added, removed, warnings


def main(home=None, executable=None):
    home = Path.home() if home is None else Path(home)
    if executable is None:
        # init 經 uv run 執行時 sys.executable 是解壓資料夾裡的 .venv，
        # 資料夾一刪 hook 就全掛；註冊要用 venv 外的穩定 python。
        base = getattr(sys, "_base_executable", "")
        executable = base if base and Path(base).exists() else sys.executable
    # report.py 複製到 ~/.turmo/，hook 註冊那份；解壓資料夾之後可刪
    src = Path(__file__).resolve().parent / "report.py"
    hook = home / ".turmo" / "report.py"
    hook.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, hook)
    # 回報設定不存在就從範本複製一份，存在不覆蓋
    ini = home / ".turmo-report.ini"
    if not ini.exists():
        shutil.copyfile(src.parent / ".turmo-report.example.ini", ini)
        print(f"已建立 {ini}（範本複製），記得填 url/token 與三家 account")

    for provider, (relative_path, events) in EVENTS.items():
        path = home.joinpath(*relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        cfg = {}
        if path.exists() and path.read_text(encoding="utf-8-sig").strip():
            try:
                cfg = json.loads(path.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError:
                print(f"{provider}: {path} 不是合法 JSON，跳過，請手動處理")
                continue
        if not isinstance(cfg, dict):
            print(f"{provider}: {path} 最外層不是 JSON 物件，跳過，請手動處理")
            continue
        before = copy.deepcopy(cfg)
        added, removed, warnings = sync_provider_config(
            cfg, provider, events, hook, executable)
        if cfg != before:
            path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        print(f"{provider}: {path} 新增 {added} 個 hook，"
              f"清除 {removed} 個舊／重覆 turmo hook")
        for warning in warnings:
            print(warning)

    # 主動打招呼：讓 collector 先學到這台三家的帳號名，
    # 不用等 agent 第一次動作才從位置代號變 @帳號。
    # 送達與否當場印出來——回報被靜默吞掉時畫面只剩 @A，查不出原因。
    for provider in EVENTS:
        try:
            r = subprocess.run([executable, str(hook), "--hello", provider],
                               text=True, timeout=15, capture_output=True)
            print(r.stdout.strip() or
                  f"{provider}: 回報失敗（{r.stderr.strip()[:120]}）")
        except Exception as e:
            print(f"{provider}: 回報失敗（{e}）")
    print("完成。agent 新 session 起生效。跨主機回報設定在 ~/.turmo-report.ini；"
          "Codex hooks 要在 /hooks 信任每一支 turmo hook，"
          "command 改過要重新信任。")


if __name__ == "__main__":
    main()
