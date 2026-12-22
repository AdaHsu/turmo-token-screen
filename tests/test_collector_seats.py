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


def test_waiting_over_10min_becomes_idle():
    app._hook_sessions["codex"] = {
        "s1": _session("waiting", "等你確認", 1000, 900)}
    seats = app._seats("codex", {"subs": []}, now=1601)
    assert seats[0]["status"] == "idle"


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


def test_vm_account_per_provider(tmp_path, monkeypatch):
    (tmp_path / ".turmo-report.ini").write_text(
        "[collector]\nhost = vm\naccount = 個人\n"
        "account_claude_code = 公司\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert app._vm_account("claude_code") == "公司"
    assert app._vm_account("codex") == "個人"
    assert app._vm_account() == "個人"


def test_vm_account_per_provider_section(tmp_path, monkeypatch):
    (tmp_path / ".turmo-report.ini").write_text(
        "[claude]\naccount = 公司\n[codex]\naccount = 個人\n",
        encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert app._vm_account("claude_code") == "公司"
    assert app._vm_account("codex") == "個人"
    assert app._vm_account("antigravity") == ""
