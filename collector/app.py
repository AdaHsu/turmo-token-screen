"""VM 端 FastAPI 收集器服務。

  uv run uvicorn app:app --host 127.0.0.1 --port 8765   （在 collector/ 目錄）
經 Cloudflare Tunnel + Access service token 對外，VM 不開公網 port；
本機再驗 X-Relay-Token（雙層）。額度快取 5 分鐘（未公開端點限流），
狀態每次即時掃本地檔案。
"""
import os
import socket
import sys
import time
from datetime import datetime, timezone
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


def _local_host():
    """collector 這台的主機名稱：程式自己取，不寫死 vm。"""
    return socket.gethostname()


def _local_account(provider):
    """VM 本機那份額度的帳號名：從 report.py 的回報學，不讀它的
    設定檔——.turmo-report.ini 是 hooks 回報端的設定，collector
    只管收集彙總。還沒收到本機回報前回空字串（顯示位置代號）。"""
    local = _local_host()
    candidates = [ss for ss in _hook_sessions.get(provider, {}).values()
                  if ss.get("account")
                  and ss.get("host") in ("", local)]
    candidates += [q for q in _quotas.get(provider, {}).values()
                   if q.get("account") and q.get("host") in ("", local)]
    rep = _reported_accounts.get(provider)
    if rep and rep.get("account") and rep.get("host") in ("", local):
        candidates.append(rep)
    if not candidates:
        return ""
    return max(candidates, key=lambda x: x.get("at", 0))["account"]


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
        seats = _seats(p["name"], st)
        if seats and not seats[0].get("host"):
            # 檔案掃描的主工程師就是 collector 這台自己
            seats[0]["host"] = _local_host()
            if not seats[0].get("account"):
                seats[0]["account"] = _local_account(p["name"])
        quotas = [{"host": _local_host(),
                   "account": _local_account(p["name"]),
                   "tag": _local_host()[:1].upper(), "local": True,
                   "windows": wins,
                   "pct": min(pcts) if pcts else None,
                   # 抓不到時把原因帶出來，不要靜默變空（查 @Pro 沒% 查半天）
                   "error": p.get("error")}]
        for q in _quotas.get(p["name"], {}).values():
            if time.time() - q["at"] < 1800:  # 30 分鐘沒回報視為過期
                quotas.append(q)
        providers.append({"name": p["name"], "seats": seats,
                          "quotas": quotas,
                          "status": st.get("status", "idle"),
                          "task": st.get("task", ""),
                          "quota_pct": min(pcts) if pcts else None,
                          "subs": st.get("subs", []),
                          "last_active_sec": st.get("last_active_sec")})
    # fetched_at 是這次狀態回應的時間（右上角時鐘）；額度快照
    # 快取 5 分鐘，它的時間另外放 quota_fetched_at，別混用，
    # 不然狀態一直變、右上角時間卻停在上次抓額度那一刻
    return {"fetched_at": datetime.now(timezone.utc).isoformat(),
            "quota_fetched_at": snap["fetched_at"],
            "providers": providers, "handoff": None, "output": {}}


# ---- hooks 事件狀態（即時，檔案掃描兜底）----
_hook_state = {}  # provider -> {status, task, subs, at}（彙總，生產線用）
_hook_sessions = {}  # provider -> {session_id: {status, task, at, first_seen}}
_quotas = {}  # provider -> {host/account: {host, account, windows, at}}
_reported_accounts = {}  # provider -> {host, account, at}（init 招呼/任一回報）


def _seats(name, st, now=None):
    """辦公室座位清單：有 hook session 就一人一張座位（依 session 出現
    先後，第一個是主工程師），不再把彙總狀態多算一個人；沒有 hook
    session 才用檔案掃描的彙總狀態當主工程師。sub 接在 session 後面。
    waiting 逾 10 分鐘轉 sleeping（在座位上睡著，不是空位；
    client 據此把睡太久的第一個移出、第二個升主工程師）；
    working 不逾期。"""
    now = time.time() if now is None else now
    sessions = sorted(_hook_sessions.get(name, {}).values(),
                      key=lambda ss: ss["first_seen"])
    if sessions:
        seats = []
        for i, ss in enumerate(sessions):
            age = int(now - ss["at"])
            status, task = ss["status"], ss["task"]
            if status == "waiting" and age > 600:
                status, task = "sleeping", "睡著了"
            host = ss.get("host", "")
            acct = ss.get("account", "")
            # 以帳號分，不以地點分；沒填帳號才退回位置代號
            tag = acct[:4] or ss.get("tag") or \
                (host[:1].upper() if host else "")
            seats.append({"label": f"{task}@{tag}" if tag else task,
                          "status": status, "host": host,
                          "account": acct, "tag": ss.get("tag", ""),
                          "main": i == 0, "last_active_sec": age})
    else:
        seats = [{"label": st.get("task", ""),
                  "status": st.get("status", "idle"), "main": True,
                  "last_active_sec": st.get("last_active_sec") or 0}]
    seats += [{"label": s.get("label", "sub"), "status": "working"}
              for s in st.get("subs", []) if s.get("active")]
    return seats
TOOL_LABELS = {
    "Bash": "執行指令", "run_command": "執行指令", "shell": "執行指令",
    "exec_command": "執行指令",
    "Edit": "改 code", "edit_file": "改 code", "MultiEdit": "改 code",
    "replace_file_content": "改 code",
    "multi_replace_file_content": "改 code", "apply_patch": "改 code",
    "Write": "寫檔案", "write_file": "寫檔案",
    "write_to_file": "寫檔案", "create_file": "寫檔案",
    "Read": "讀檔案", "read_file": "讀檔案", "view_file": "讀檔案",
    "list_dir": "看目錄", "list_directory": "看目錄",
    "find_by_name": "找檔案", "find_file": "找檔案",
    "search_directory": "找檔案",
    "Grep": "搜尋", "Glob": "搜尋", "search": "搜尋",
    "grep_search": "搜尋",
    "Task": "派 sub", "Agent": "派 sub",
    "invoke_subagent": "派 sub", "start_subagent": "派 sub",
    "WebSearch": "查資料", "WebFetch": "查資料", "browser": "查資料",
    "search_web": "查資料", "read_url_content": "讀網頁",
    "TodoWrite": "排工作", "NotebookEdit": "改筆記",
    "update_plan": "排工作", "ask_question": "問你問題",
    "manage_task": "管理任務", "schedule": "排程中",
    "generate_image": "生圖中", "finish": "收尾中",
}


def _tool_label(provider, tool):
    """PreToolUse 的工具標籤：認得的翻成人話；Antigravity 認不得的
    一律「使用工具中」，不把陌生工具名直接丟上螢幕。其他兩家維持
    原本顯示工具名，方便看出新工具。"""
    if not isinstance(tool, str):
        tool = ""
    if tool in TOOL_LABELS:
        return TOOL_LABELS[tool]
    if tool.startswith("browser_"):
        return "操作瀏覽器"
    if provider == "antigravity":
        return "使用工具中"
    return tool[:10] if tool else "使用工具中"


def _apply_event(st, provider, event, tool, target):
    """把一個 hook 事件套到某個 session（或彙總）狀態上。"""
    NAMES = {"claude_code": "Claude", "codex": "Codex",
             "antigravity": "Antigravity"}
    # 狀態只看開始事件：SessionStart/Stop 與 Pre*。Post* 不改狀態，
    # 標籤停在最近一個 Pre*，直到下一輪推論或 Stop 才換。
    # 唯一例外是 PostCompact：壓縮完要從「壓縮上下文」回到推論。
    if event == "SessionStart":
        st.update(status="working", task="準備中")
    elif event in ("UserPromptSubmit", "PreInvocation"):
        st.update(status="working", task="工作中")
    elif event == "PreToolUse":
        if target:
            st["handoff_to"] = target
            st.update(status="working",
                      task=f"交付給 {NAMES.get(target, target)}")
        else:
            st.update(status="working", task=_tool_label(provider, tool))
    elif event == "SubagentStart":
        st["subs"] = st.get("subs", 0) + 1
    elif event in ("SubagentStop", "SubagentEnd"):
        # 有些來源把 subagent 結束叫 SubagentEnd；跟 SubagentStop
        # 一樣把 sub 座位收掉，不改主工程師目前的狀態標籤
        st["subs"] = max(0, st.get("subs", 0) - 1)
    elif event == "PreCompact":
        st.update(status="working", task="壓縮上下文")
    elif event == "PostCompact":
        st.update(status="working", task="工作中")
    elif event in ("PermissionRequest", "Interrupt"):
        st.pop("handoff_to", None)
        st.update(status="waiting", task="等你確認")
    elif event == "SessionEnd":
        st.pop("handoff_to", None)
        st.update(status="idle", task="閒置", subs=0)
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


def _release_handoff_waiters(provider, now):
    """對方這一輪結束了（Stop／SessionEnd）：等它回覆的人把球拿回來。

    只清 handoff_to 不夠——「等 X 回覆」是 working，working 永不
    逾期，對方回來後自己又沒新事件的人會永遠卡在等回覆、也不
    會睡著。球回到手上就是等你確認，睡著計時從對方結束起算。
    對方還有別的 session 在工作就先不放；還在「交付給 X」（同步
    等 Bash 回來）的人只清交付標記、不改等你，他接下來還會工作。
    """
    sessions = _hook_sessions.get(provider, {})
    if any(ss.get("status") == "working" for ss in sessions.values()):
        return

    def release(st):
        if st.get("handoff_to") != provider:
            return
        st.pop("handoff_to", None)
        task = st.get("task") or ""
        if task.startswith("等 ") and task.endswith("回覆"):
            st.update(status="waiting", task="等你確認", at=now)

    for name, st in _hook_state.items():
        if name != provider:
            release(st)
    for name, ss_map in _hook_sessions.items():
        if name != provider:
            for ss in ss_map.values():
                release(ss)


def _end_session(provider, host, sid, now):
    """SessionEnd：把該 session 從座位移除，不要留一個假工程師。

    同一家還有其他 session 時，彙總狀態退回最近活動的那個；
    沒有 session 了才轉閒置。等它回覆的人一併放行（見
    _release_handoff_waiters），不要卡在等回覆。
    """
    sessions = _hook_sessions.setdefault(provider, {})
    if sid:
        sessions.pop(f"{host}:{sid}", None)
        sessions.pop(sid, None)  # 舊版未帶 host 的 key
    st = _hook_state.setdefault(provider, {"status": "idle", "task": "閒置",
                                           "subs": 0, "at": now})
    if sessions:
        latest = max(sessions.values(), key=lambda ss: ss.get("at", 0))
        st.update(status=latest.get("status", "idle"),
                  task=latest.get("task", "閒置"),
                  subs=latest.get("subs", 0),
                  at=latest.get("at", now))
        if latest.get("handoff_to"):
            st["handoff_to"] = latest["handoff_to"]
        else:
            st.pop("handoff_to", None)
        _release_handoff_waiters(provider, now)
        return
    st.pop("handoff_to", None)
    st.update(status="idle", task="閒置", subs=0, at=now)
    _release_handoff_waiters(provider, now)


def _apply_quota(provider, host, account, tag, data, now):
    """各主機 report.py 回報的額度。抓不到時 report.py 送
    quota_error：原因存進 quotas[].error 供 /state 查，舊的
    百分比先留著顯示（不要一次失敗就讓畫面沒%），成功回報
    自然清掉 error。"""
    key = f"{host}/{account}"
    store = _quotas.setdefault(provider, {})
    if data.get("quota"):
        wins = data["quota"]
        pcts = [w["remaining_pct"] for w in wins
                if w.get("remaining_pct") is not None]
        store[key] = {"host": host, "account": account, "tag": tag,
                      "windows": wins,
                      "pct": min(pcts) if pcts else None,
                      "error": None, "at": now}
    elif data.get("quota_error"):
        prev = store.get(key, {})
        store[key] = {"host": host, "account": account, "tag": tag,
                      "windows": prev.get("windows", []),
                      "pct": prev.get("pct"),
                      "error": str(data["quota_error"])[:200], "at": now}


@app.post("/hook")
@app.post("/agents/hook")
async def hook(req: Request):
    # 本機（VM 自己的 hooks / Tunnel 轉入）免 token；區網其他主機
    # 直連要帶 relay token。Tunnel 路徑由 Access service token 把關。
    if (RELAY_TOKEN and req.client and req.client.host != "127.0.0.1"
            and req.headers.get("x-relay-token") != RELAY_TOKEN):
        raise HTTPException(401, "bad relay token")
    data = await req.json()
    provider, event, tool = (data.get("provider"), data.get("event", ""),
                             data.get("tool", ""))
    target = data.get("target", "")
    now = time.time()
    host = (data.get("host") or "")[:16]
    account = (data.get("account") or "")[:16]
    if provider and account:
        _reported_accounts[provider] = {"host": host,
                                        "account": account, "at": now}
    if event == "Hello":
        # init 招呼：只學帳號名，不動任何狀態（不然閒置的人會被叫醒）
        return {"ok": True}
    if event == "Quota" and provider:
        # 額度回報只更新額度，不刷新狀態計時（不然等你的人
        # 每 5 分鐘被額度回報續命、永遠不睡著）
        _apply_quota(provider, host, account,
                     (data.get("tag") or "")[:4], data, now)
        return {"ok": True}
    if event == "SessionEnd" and provider:
        _end_session(provider, host, data.get("session", ""), now)
        return {"ok": True}
    if isinstance(event, str) and event.startswith("Post") \
            and event != "PostCompact":
        # Post* 只供 hook log 除錯，不刷新狀態或計時；畫面看 Pre* 就好
        return {"ok": True}
    # 彙總狀態（生產線與 provider 狀態用）：最後一個事件說了算
    st = _hook_state.setdefault(provider, {"status": "idle", "task": "閒置",
                                           "subs": 0, "at": 0})
    _apply_event(st, provider, event, tool, target)
    st["at"] = now
    # 每個 session 各記各的（辦公室座位用）：互不覆蓋，
    # first_seen 決定座位先後與主工程師是誰
    sid = data.get("session", "")
    if sid and provider:
        ss = _hook_sessions.setdefault(provider, {}).setdefault(
            f"{host}:{sid}", {"status": "idle", "task": "閒置", "subs": 0,
                              "host": host, "account": account,
                              "tag": (data.get("tag") or "")[:4],
                              "at": now, "first_seen": now})
        ss.update(host=host, account=account,
                  tag=(data.get("tag") or "")[:4])
        _apply_event(ss, provider, event, tool, target)
        ss["at"] = now
    if event == "Stop" and provider:
        _release_handoff_waiters(provider, now)
    return {"ok": True}
