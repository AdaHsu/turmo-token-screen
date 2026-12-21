import os
"""Agent 狀態偵測（2026-12-20 VM 實測形狀）。

Claude Code: ~/.claude/projects/**/*.jsonl，最新檔 mtime + 尾端事件
  assistant tool_use -> working（tool 名對粗粒度標籤）
  system turn_duration / assistant text 結尾 -> waiting
  waiting 超過 10 分鐘沒回應 -> idle（進閒置流程）；working 不逾期
  subagent: agent-*.jsonl 或 */subagents/*，近期修改 = 運轉中
Codex: ~/.codex/sessions/**/*.jsonl
  event_msg task_complete 結尾 -> waiting/idle（看新鮮度）
  response_item tool call 結尾 -> working
Antigravity: 本地無可用狀態檔（~/.config/antigravity 幾乎空），
  只能以 agy 程序存在與否粗判；無程序 = idle。
不讀 prompt/回覆內容，只看事件類型與 tool 名。
"""
import json
import subprocess
import time
from pathlib import Path

WAITING_SEC = 10 * 60  # waiting 等逾 10 分鐘轉 idle；working 永不逾期（長任務正常）
SUB_IDLE_SEC = 3 * 60  # sub agent 完成後檔案不再更新，3 分鐘沒動視為下班
TOOL_LABELS = {
    "Bash": "執行指令", "run_command": "執行指令", "shell": "執行指令",
    "Edit": "改 code", "edit_file": "改 code", "MultiEdit": "改 code",
    "Write": "寫檔案", "write_file": "寫檔案",
    "Read": "讀檔案", "read_file": "讀檔案", "view_file": "讀檔案",
    "Grep": "搜尋", "Glob": "搜尋", "search": "搜尋",
    "Task": "派 sub", "Agent": "派 sub",
    "WebSearch": "查資料", "WebFetch": "查資料", "browser": "查資料",
    "TodoWrite": "排工作", "NotebookEdit": "改筆記",
    "apply_patch": "改 code", "exec_command": "執行指令",
    "update_plan": "排工作", "ask_question": "問你問題",
}


def _tail_events(path: Path, n=40):
    try:
        lines = path.read_bytes()[-262144:].decode("utf-8", "ignore").splitlines()
    except OSError:
        return []
    events = []
    for line in lines[-n * 3:]:
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events[-n:]


def _latest_jsonl(root: Path, exclude_sub=False):
    files = [p for p in root.rglob("*.jsonl")
             if not (exclude_sub and ("subagents" in p.parts
                                      or p.name.startswith("agent-")))]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _age(path):
    return time.time() - path.stat().st_mtime


def _expire(status, task, age):
    """檔案掃描兜底的逾期規則與 hook 一致：waiting 等逾 10 分鐘
    轉 idle，working 不逾期（工具跑再久都還在工作）。"""
    if status == "waiting" and age > WAITING_SEC:
        return "idle", "閒置"
    return status, task


def claude_status():
    root = Path.home() / ".claude" / "projects"
    main = _latest_jsonl(root, exclude_sub=True) if root.exists() else None
    subs = []
    if root.exists():
        active = [p for p in root.rglob("*.jsonl")
                  if ("subagents" in p.parts or p.name.startswith("agent-"))
                  and _age(p) < SUB_IDLE_SEC]
        labels = _sub_labels(main) if main else []
        for i in range(len(active)):
            subs.append({"label": labels[i] if i < len(labels) else "sub",
                         "active": True})
    if not main:
        return {"status": "idle", "task": "無 session", "subs": subs,
                "last_active_sec": 99999}
    age = _age(main)
    events = _tail_events(main)
    status, task = "idle", "閒置"
    for e in reversed(events):
        t = e.get("type")
        if e.get("isCompactSummary") or e.get("subtype") == "compact_boundary":
            status, task = "working", "壓縮上下文"
            break
        if t == "system" and e.get("subtype") == "turn_duration":
            status, task = "waiting", "等你確認"
            break
        if t == "assistant":
            content = (e.get("message") or {}).get("content") or []
            tools = [c.get("name") for c in content
                     if isinstance(c, dict) and c.get("type") == "tool_use"]
            if tools:
                status = "working"
                task = TOOL_LABELS.get(tools[-1], tools[-1][:10])
            else:
                status, task = "waiting", "等你確認"
            break
        if t == "user":
            status, task = "working", "處理中"
            break
    status, task = _expire(status, task, age)
    return {"status": status, "task": task, "subs": subs[:3],
            "last_active_sec": int(age)}


def codex_status():
    root = Path.home() / ".codex" / "sessions"
    main = _latest_jsonl(root) if root.exists() else None
    if not main:
        return {"status": "idle", "task": "無 session", "subs": [],
                "last_active_sec": 99999}
    age = _age(main)
    events = _tail_events(main)
    status, task = "idle", "閒置"
    for e in reversed(events):
        payload = e.get("payload") or {}
        pt = payload.get("type")
        if pt in ("context_compaction", "compacted"):
            status, task = "working", "壓縮上下文"
            break
        if pt == "task_complete":
            status, task = "waiting", "等你確認"
            break
        if pt in ("custom_tool_call", "function_call", "local_shell_call"):
            status, task = "working", "執行中"
            break
        if pt == "message" and payload.get("role") == "assistant":
            status, task = "waiting", "等你確認"
            break
        if pt == "reasoning":
            status, task = "working", "思考中"
            break
    status, task = _expire(status, task, age)
    return {"status": status, "task": task, "subs": [],
            "last_active_sec": int(age)}


_agy_last_seen = time.time()  # collector 啟動起算，agy 沒跑就從這裡閒置


def antigravity_status():
    global _agy_last_seen
    try:
        cmd = (["tasklist", "/FI", "IMAGENAME eq agy.exe"]
               if os.name == "nt" else ["pgrep", "-af", "agy|antigravity"])
        out = subprocess.run(cmd,
                             capture_output=True, text=True, timeout=5)
        running = bool(out.stdout.strip())
    except Exception:
        running = False
    if running:
        _agy_last_seen = time.time()
    return {"status": "working" if running else "idle",
            "task": "運轉中" if running else "閒置", "subs": [],
            "last_active_sec": int(time.time() - _agy_last_seen)}


def all_status():
    return {"claude_code": claude_status(), "codex": codex_status(),
            "antigravity": antigravity_status()}


def _sub_labels(main_path):
    """從主 session 最近的 Task/Agent 呼叫描述取 sub 標籤（截短，不存全文）。"""
    labels = []
    for e in _tail_events(main_path, n=120):
        if e.get("type") != "assistant":
            continue
        for c in (e.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" \
                    and c.get("name") in ("Task", "Agent"):
                desc = (c.get("input") or {}).get("description") or ""
                labels.append(desc[:6] if desc else "sub")
    return labels[-5:]
