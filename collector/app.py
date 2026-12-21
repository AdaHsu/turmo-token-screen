"""VM 端 FastAPI 收集器服務。

  uv run uvicorn app:app --host 127.0.0.1 --port 8765   （在 collector/ 目錄）
經 Cloudflare Tunnel + Access service token 對外，VM 不開公網 port；
本機再驗 X-Relay-Token（雙層）。額度快取 5 分鐘（未公開端點限流），
狀態每次即時掃本地檔案。
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fastapi import FastAPI, Header, HTTPException, Request  # noqa: E402

from collector import collect_once  # noqa: E402
from status import all_status  # noqa: E402

app = FastAPI(title="turmo collector")
RELAY_TOKEN = os.environ.get("RELAY_TOKEN", "")
_quota_cache = {"at": 0.0, "snap": None}
QUOTA_TTL = 300


def _check(token: str | None):
    if RELAY_TOKEN and token != RELAY_TOKEN:
        raise HTTPException(401, "bad relay token")


def _quota():
    now = time.time()
    if _quota_cache["snap"] is None or now - _quota_cache["at"] > QUOTA_TTL:
        _quota_cache["snap"] = collect_once()
        _quota_cache["at"] = now
    return _quota_cache["snap"]


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/state")
@app.get("/agents")
@app.get("/agents/state")
def state(x_relay_token: str | None = Header(default=None)):
    _check(x_relay_token)
    snap = _quota()
    statuses = all_status()
    providers = []
    for p in snap["providers"]:
        st = statuses.get(p["name"], {})
        wins = p.get("windows") or [w for pool in p.get("pools", [])
                                    for w in pool["windows"]]
        pcts = [w["remaining_pct"] for w in wins
                if w.get("remaining_pct") is not None]
        hs = _hook_state.get(p["name"])
        if hs:
            age = time.time() - hs["at"]
            # 狀態會逾期：waiting 10 分鐘沒回應 -> idle（翹班流程）；
            # working 不逾期（長任務正常，除非過勞死再說）
            limit = float("inf") if hs["status"] == "working" else 600
            if age < limit:
                st = {**st, "status": hs["status"], "task": hs["task"],
                      "last_active_sec": int(age)}
                if hs.get("subs"):
                    st["subs"] = [{"label": "sub", "active": True}] * hs["subs"]
            elif st.get("status") != "working":
                st = {**st, "status": "idle", "task": "閒置",
                      "last_active_sec": int(age)}
        seats = [{"label": st.get("task", ""), "status": st.get("status", "idle"),
                  "main": True,
                  "last_active_sec": st.get("last_active_sec") or 0}]
        for sid, ss in _hook_sessions.get(p["name"], {}).items():
            if time.time() - ss["at"] < 1800 and ss["status"] != "idle":
                seats.append({"label": ss["task"], "status": ss["status"]})
        seats += [{"label": s.get("label", "sub"), "status": "working"}
                  for s in st.get("subs", []) if s.get("active")]
        providers.append({"name": p["name"], "seats": seats,
                          "status": st.get("status", "idle"),
                          "task": st.get("task", ""),
                          "quota_pct": min(pcts) if pcts else None,
                          "subs": st.get("subs", []),
                          "last_active_sec": st.get("last_active_sec")})
    return {"fetched_at": snap["fetched_at"], "providers": providers,
            "handoff": None, "output": {}}


# ---- hooks 事件狀態（即時，檔案掃描兜底）----
_hook_state = {}  # provider -> {status, task, subs, at}
_hook_sessions = {}  # provider -> {session_id: {status, task, at}}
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


@app.post("/hook")
async def hook(req: Request):
    data = await req.json()
    provider, event, tool = (data.get("provider"), data.get("event", ""),
                             data.get("tool", ""))
    target = data.get("target", "")
    NAMES = {"claude_code": "Claude", "codex": "Codex",
             "antigravity": "Antigravity"}
    st = _hook_state.setdefault(provider, {"status": "idle", "task": "閒置",
                                           "subs": 0, "at": 0})
    if event in ("UserPromptSubmit", "PreInvocation", "SessionStart"):
        st.update(status="working", task="處理中")
    elif event in ("PreToolUse", "PostToolUse"):
        if target:
            st["handoff_to"] = target
            st.update(status="working",
                      task=f"交付給 {NAMES.get(target, target)}")
        else:
            st.update(status="working",
                      task=TOOL_LABELS.get(tool, tool[:10] if tool else "工作中"))
    elif event == "SubagentStart":
        st["subs"] = st.get("subs", 0) + 1
    elif event == "SubagentStop":
        st["subs"] = max(0, st.get("subs", 0) - 1)
    elif event == "PreCompact":
        st.update(status="working", task="壓縮上下文")
    elif event in ("Stop", "Notification"):
        pending = st.get("handoff_to")
        other = _hook_state.get(pending or "", {})
        if pending and other.get("status") == "working":
            # 把工作交給別家了：等的是對方，不是使用者
            st.update(status="working",
                      task=f"等 {NAMES.get(pending, pending)} 回覆")
        else:
            st.pop("handoff_to", None)
            st.update(status="waiting", task="等你確認")
    if event in ("Stop",) and provider:
        for other_st in _hook_state.values():
            if other_st.get("handoff_to") == provider:
                other_st.pop("handoff_to", None)
    st["at"] = time.time()
    sid = data.get("session", "")
    if sid:
        _hook_sessions.setdefault(provider, {})[sid] = {
            "status": st["status"], "task": st["task"], "at": st["at"]}
    return {"ok": True}
