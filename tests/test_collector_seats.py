import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
sys.path.insert(0, str(Path(__file__).parent.parent / "collector"))
import app  # noqa: E402


def setup_function():
    app._hook_state.clear()
    app._hook_sessions.clear()


def _session(status, task, at, first_seen):
    return {"status": status, "task": task, "subs": 0,
            "at": at, "first_seen": first_seen}


def test_one_session_one_seat_not_duplicated():
    app._hook_sessions["claude_code"] = {
        "s1": _session("working", "改 code", 1000, 900)}
    seats = app._seats("claude_code", {"status": "working", "task": "改 code",
                                       "subs": []}, now=1010)
    assert len(seats) == 1
    assert seats[0]["main"] and seats[0]["label"] == "改 code"
    assert seats[0]["last_active_sec"] == 10


def test_sessions_ordered_by_first_seen_with_own_age():
    app._hook_sessions["claude_code"] = {
        "s2": _session("working", "執行指令", 2000, 1500),
        "s1": _session("idle", "閒置", 1000, 900)}
    seats = app._seats("claude_code", {"subs": []}, now=2000)
    assert [s["label"] for s in seats] == ["閒置", "執行指令"]
    assert seats[0]["main"] and seats[0]["last_active_sec"] == 1000
    assert not seats[1]["main"] and seats[1]["last_active_sec"] == 0


def test_waiting_over_10min_becomes_sleeping():
    # 等你滿 10 分鐘在座位上睡著（U U），不是轉閒置空位
    app._hook_sessions["codex"] = {
        "s1": _session("waiting", "等你確認", 1000, 900)}
    seats = app._seats("codex", {"subs": []}, now=1601)
    assert seats[0]["status"] == "sleeping"


def test_working_never_expires():
    app._hook_sessions["codex"] = {
        "s1": _session("working", "長任務", 1000, 900)}
    seats = app._seats("codex", {"subs": []}, now=100000)
    assert seats[0]["status"] == "working"


def test_no_hook_session_falls_back_to_file_scan():
    seats = app._seats("antigravity",
                       {"status": "idle", "task": "無 session",
                        "last_active_sec": 42,
                        "subs": [{"label": "sub", "active": True}]},
                       now=2000)
    assert [s["label"] for s in seats] == ["無 session", "sub"]
    assert seats[0]["main"]


def test_cross_host_sessions_seat_separately_with_host_label():
    app._hook_sessions["claude_code"] = {
        "vm:s1": {"status": "working", "task": "改 code", "host": "vm",
                  "at": 1000, "first_seen": 900},
        "office:s1": {"status": "working", "task": "跑測試", "host": "office",
                      "at": 1000, "first_seen": 950}}
    seats = app._seats("claude_code", {"subs": []}, now=1010)
    # 沒填帳號才退回位置代號（host 首字母大寫）
    assert [s["label"] for s in seats] == ["改 code@V", "跑測試@O"]


def test_seat_carries_account_for_quota_label():
    # 工程師標示以帳號分：座位要帶 account/host 給 client 對額度
    app._hook_sessions["claude_code"] = {
        "office:s1": {"status": "working", "task": "改 code",
                      "host": "office", "account": "公司", "tag": "O",
                      "at": 1000, "first_seen": 900}}
    seats = app._seats("claude_code", {"subs": []}, now=1010)
    assert seats[0]["label"] == "改 code@公司"
    assert seats[0]["account"] == "公司"
    assert seats[0]["host"] == "office"


def test_local_account_learned_from_reports():
    # collector 不讀 report ini：帳號名從 report.py 回報學
    app._hook_sessions.clear(); app._quotas.clear()
    assert app._local_account("claude_code") == ""
    local = app._local_host()
    app._hook_sessions["claude_code"] = {
        "s1": {"host": local, "account": "公司", "at": 100}}
    app._quotas["claude_code"] = {
        "office/個人": {"host": "office", "account": "個人", "at": 200}}
    # 別的主機的帳號不能冒充本機
    assert app._local_account("claude_code") == "公司"
    app._hook_sessions.clear(); app._quotas.clear()


def test_local_account_from_init_hello():
    app._hook_sessions.clear(); app._quotas.clear()
    app._reported_accounts.clear()
    app._reported_accounts["codex"] = {
        "host": app._local_host(), "account": "Plus", "at": 100}
    assert app._local_account("codex") == "Plus"
    app._reported_accounts.clear()


def test_waiting_over_10min_sleeps_not_empty():
    app._hook_sessions.clear()
    app._hook_sessions["codex"] = {"s1": {
        "status": "waiting", "task": "等你確認", "at": 0,
        "first_seen": 0, "host": "Agent", "account": "Plus"}}
    seats = app._seats("codex", {}, now=601)
    assert seats[0]["status"] == "sleeping"
    app._hook_sessions.clear()


def test_permission_request_and_interrupt_wait_for_user():
    for event in ("PermissionRequest", "Interrupt"):
        st = {"status": "working", "task": "執行指令",
              "handoff_to": "antigravity"}
        app._apply_event(st, "codex", event, "Bash", "")
        assert st["status"] == "waiting"
        assert st["task"] == "等你確認"
        assert "handoff_to" not in st


def test_post_compact_returns_to_working():
    st = {"status": "working", "task": "壓縮上下文"}
    app._apply_event(st, "codex", "PostCompact", "", "")
    assert st == {"status": "working", "task": "工作中"}


def test_antigravity_status_uses_only_start_and_pre_events():
    st = {"status": "idle", "task": "閒置", "subs": 0}
    app._apply_event(st, "antigravity", "SessionStart", "", "")
    assert st["task"] == "準備中"
    app._apply_event(st, "antigravity", "PreInvocation", "", "")
    assert st["task"] == "工作中"
    app._apply_event(st, "antigravity", "PreToolUse", "read_file", "")
    assert st["task"] == "讀檔案"
    for event in ("PostToolUse", "PostInvocation"):
        app._apply_event(st, "antigravity", event, "run_command", "")
        assert st["task"] == "讀檔案"
    app._apply_event(st, "antigravity", "PreInvocation", "", "")
    assert st["task"] == "工作中"
    app._apply_event(st, "antigravity", "Stop", "", "")
    assert st["status"] == "waiting"
    assert st["task"] == "等你確認"


def test_antigravity_tool_names_are_explained_or_generic():
    cases = {
        "run_command": "執行指令",
        "list_dir": "看目錄",
        "find_by_name": "找檔案",
        "grep_search": "搜尋",
        "write_to_file": "寫檔案",
        "replace_file_content": "改 code",
        "search_web": "查資料",
        "read_url_content": "讀網頁",
        "invoke_subagent": "派 sub",
        "browser_click": "操作瀏覽器",
        "some_new_mcp_tool": "使用工具中",
        "": "使用工具中",
    }
    for tool, label in cases.items():
        assert app._tool_label("antigravity", tool) == label


def test_subagent_end_removes_sub_seat():
    for event in ("SubagentStop", "SubagentEnd"):
        st = {"status": "working", "task": "工作中", "subs": 2}
        app._apply_event(st, "claude_code", event, "", "")
        assert st == {"status": "working", "task": "工作中", "subs": 1}
    st = {"status": "working", "task": "工作中", "subs": 0}
    app._apply_event(st, "claude_code", "SubagentEnd", "", "")
    assert st["subs"] == 0

def test_session_end_removes_only_that_session_seat():
    app._hook_sessions["codex"] = {
        "vm:s1": {**_session("working", "改 code", 1000, 900),
                  "host": "vm"},
        "office:s2": {**_session("waiting", "等你確認", 1100, 950),
                      "host": "office"},
    }
    app._hook_state["codex"] = {"status": "working", "task": "改 code",
                                "subs": 0, "at": 1000}

    app._end_session("codex", "vm", "s1", now=1200)

    assert list(app._hook_sessions["codex"]) == ["office:s2"]
    assert app._hook_state["codex"]["status"] == "waiting"
    assert app._hook_state["codex"]["task"] == "等你確認"


def test_last_session_end_turns_provider_idle_and_clears_handoff():
    app._hook_sessions["codex"] = {
        "vm:s1": {**_session("working", "改 code", 1000, 900),
                  "host": "vm"}}
    app._hook_state["codex"] = {"status": "working", "task": "改 code",
                                "subs": 2, "at": 1000}
    app._hook_state["claude_code"] = {
        "status": "working", "task": "等 Codex 回覆",
        "handoff_to": "codex", "subs": 0, "at": 1000}

    app._end_session("codex", "vm", "s1", now=1200)

    assert app._hook_sessions["codex"] == {}
    assert app._hook_state["codex"] == {
        "status": "idle", "task": "閒置", "subs": 0, "at": 1200}
    # 球回到 Claude 手上：等你確認，不是永遠卡在「等 Codex 回覆」
    # （working 永不逾期，只清 handoff_to 會卡死、也不會睡著）
    assert "handoff_to" not in app._hook_state["claude_code"]
    assert app._hook_state["claude_code"]["status"] == "waiting"
    assert app._hook_state["claude_code"]["task"] == "等你確認"
    assert app._hook_state["claude_code"]["at"] == 1200


def _handoff_waiter(task="等 Codex 回覆"):
    app._hook_state["claude_code"] = {
        "status": "working", "task": task,
        "handoff_to": "codex", "subs": 0, "at": 1000}
    app._hook_sessions["claude_code"] = {"vm:c1": {
        **_session("working", task, 1000, 900),
        "host": "vm", "handoff_to": "codex"}}


def test_handoff_waiter_released_when_target_stops():
    _handoff_waiter()
    # Codex 這一輪 Stop 了：session 轉 waiting，沒人在工作
    app._hook_sessions["codex"] = {
        "vm:s1": {**_session("waiting", "等你確認", 1100, 900),
                  "host": "vm"}}
    app._release_handoff_waiters("codex", now=1200)
    for st in (app._hook_state["claude_code"],
               app._hook_sessions["claude_code"]["vm:c1"]):
        assert st["status"] == "waiting"
        assert st["task"] == "等你確認"
        assert st["at"] == 1200  # 睡著計時從對方結束起算
        assert "handoff_to" not in st


def test_handoff_waiter_keeps_waiting_while_target_still_works():
    _handoff_waiter()
    # Codex 一個 session Stop、另一個還在工作：先不放行
    app._hook_sessions["codex"] = {
        "vm:s1": {**_session("waiting", "等你確認", 1100, 900),
                  "host": "vm"},
        "office:s2": {**_session("working", "改 code", 1150, 950),
                      "host": "office"}}
    app._release_handoff_waiters("codex", now=1200)
    st = app._hook_state["claude_code"]
    assert st["status"] == "working"
    assert st["task"] == "等 Codex 回覆"
    assert st["handoff_to"] == "codex"


def test_sync_handoff_not_flipped_to_waiting_for_user():
    # 還在「交付給 Codex」= 同步等 Bash 回來，接下來還會自己工作：
    # 只清交付標記，不改成等你確認
    _handoff_waiter(task="交付給 Codex")
    app._hook_sessions["codex"] = {
        "vm:s1": {**_session("waiting", "等你確認", 1100, 900),
                  "host": "vm"}}
    app._release_handoff_waiters("codex", now=1200)
    st = app._hook_state["claude_code"]
    assert st["status"] == "working"
    assert st["task"] == "交付給 Codex"
    assert "handoff_to" not in st


def test_remote_quota_error_keeps_last_pct():
    # 跨主機額度失敗：error 存下來供 /state 查，舊百分比先留著顯示
    app._quotas.clear()
    app._apply_quota("antigravity", "office", "Pro", "O",
                     {"quota": [{"label": "5h", "remaining_pct": 63}]}, 1000)
    app._apply_quota("antigravity", "office", "Pro", "O",
                     {"quota_error": "agy usage 無輸出"}, 1300)
    q = app._quotas["antigravity"]["office/Pro"]
    assert q["pct"] == 63 and "無輸出" in q["error"] and q["at"] == 1300
    # 成功回報清掉 error
    app._apply_quota("antigravity", "office", "Pro", "O",
                     {"quota": [{"label": "5h", "remaining_pct": 60}]}, 1600)
    q = app._quotas["antigravity"]["office/Pro"]
    assert q["pct"] == 60 and q["error"] is None
    app._quotas.clear()


def test_remote_quota_error_without_history():
    app._quotas.clear()
    app._apply_quota("codex", "home", "Plus", "H",
                     {"quota_error": "HTTP Error 401"}, 1000)
    q = app._quotas["codex"]["home/Plus"]
    assert q["pct"] is None and "401" in q["error"]
    app._quotas.clear()


def test_state_fetched_at_is_response_time_not_quota_cache(monkeypatch):
    # 右上角時鐘要跟狀態一起更新，不能拿 5 分鐘快取的額度時間
    old = "2026-12-23T00:00:00+00:00"
    monkeypatch.setattr(app, "_quota",
                        lambda: {"fetched_at": old, "providers": []})
    monkeypatch.setattr(app, "all_status", lambda: {})
    out = app.state(x_relay_token=app.RELAY_TOKEN or None)
    assert out["quota_fetched_at"] == old
    assert out["fetched_at"] != old


def test_known_account_merges_into_unnamed_local_row_keeping_pct():
    # Agy 本機列沒標籤但有百分比、已知帳號 @Pro 同 account_id：
    # 標籤補進本機列，不另開 pct 空列（不然 client 對到空列，
    # @Agent 100% 會變 --%、桌牌也還是空的）
    app._known_accounts.clear()
    app._known_accounts["antigravity:id:auto-1"] = {
        "provider": "antigravity", "host": "VM", "label": "Pro",
        "account_id": "auto-1", "plan": None, "at": 100}
    quotas = app._with_known_accounts("antigravity", [
        {"host": "Agent", "account": "", "account_id": "auto-1",
         "plan": None, "pct": 100, "local": True}])
    assert len(quotas) == 1
    assert quotas[0]["account"] == "Pro" and quotas[0]["pct"] == 100
    app._known_accounts.clear()


def test_known_account_same_host_unnamed_row_gets_label():
    app._known_accounts.clear()
    app._known_accounts["antigravity:Pro"] = {
        "provider": "antigravity", "host": "Agent", "label": "Pro",
        "account_id": "", "plan": None, "at": 100}
    quotas = app._with_known_accounts("antigravity", [
        {"host": "Agent", "account": "", "account_id": "auto-9",
         "plan": None, "pct": 100, "local": True}])
    assert len(quotas) == 1 and quotas[0]["account"] == "Pro"
    assert quotas[0]["pct"] == 100
    app._known_accounts.clear()


def test_known_account_unmatched_appends_pct_none_row():
    # 額度逾 30 分鐘被濾掉的遠端帳號：補 pct 空列給睡著座位對桌牌
    app._known_accounts.clear()
    app._known_accounts["claude_code:id:auto-2"] = {
        "provider": "claude_code", "host": "office", "label": "adahsu0",
        "account_id": "auto-2", "plan": "pro", "at": 100}
    quotas = app._with_known_accounts("claude_code", [
        {"host": "Agent", "account": "vm-label", "account_id": "auto-3",
         "plan": "pro", "pct": 80, "local": True}])
    assert len(quotas) == 2
    assert quotas[1]["account"] == "adahsu0" and quotas[1]["pct"] is None
    assert quotas[1]["plan"] == "pro"
    app._known_accounts.clear()


def test_known_account_does_not_overwrite_named_row():
    # 同主機但既有列已命名別的帳號：不覆寫，另列已知帳號
    app._known_accounts.clear()
    app._known_accounts["codex:Old"] = {
        "provider": "codex", "host": "home", "label": "Old",
        "account_id": "", "plan": "plus", "at": 100}
    quotas = app._with_known_accounts("codex", [
        {"host": "home", "account": "Plus", "account_id": "auto-4",
         "plan": "plus", "pct": 55}])
    assert quotas[0]["account"] == "Plus" and quotas[0]["pct"] == 55
    assert len(quotas) == 2 and quotas[1]["account"] == "Old"
    app._known_accounts.clear()


def test_local_seat_inherits_local_place():
    # session 在 ini 填 place 之前就存在：本機座位繼承 collector
    # 學到的本機地點，不要退回 hostname（@Agent 而非 @Lab）
    app._hook_sessions.clear()
    app._local_place = "Lab"
    app._hook_sessions["codex"] = {"s1": {
        "status": "idle", "task": "閒置", "at": 1000,
        "host": app._local_host(), "place": "", "account": "Plus",
        "first_seen": 900}}
    seats = app._seats("codex", {"status": "idle"}, now=1000)
    assert seats[0]["place"] == "Lab"
    app._hook_sessions.clear()
    app._local_place = ""
