import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "client"))
import office  # noqa: E402

AWAY = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]


def setup_function():
    office._idle_labels.clear()
    office._was_waiting.clear()


def test_under_5min_is_standby():
    assert office.idle_label("codex", 299) == "待命中"
    assert "codex" not in office._idle_labels  # 還沒抽


def test_label_fixed_for_whole_idle_episode():
    first = office.idle_label("codex", 300)
    assert first in AWAY
    # 之後閒置再久都不換（舊版用 idle_sec//3600，每小時自己輪替）
    for sec in (301, 3600, 7200, 86400):
        assert office.idle_label("codex", sec) == first


def test_next_work_round_redraws():
    office.idle_label("codex", 600)
    office.note_active("codex")  # 工作中/等你
    assert office.idle_label("codex", 60) == "待命中"
    assert office.idle_label("codex", 600) in AWAY


def test_providers_independent():
    office.idle_label("codex", 600)
    office.note_active("antigravity")
    assert "codex" in office._idle_labels


def _seat(label, status="working", age=0):
    return {"label": label, "status": status, "last_active_sec": age}


def test_single_session_is_main_even_idle_long():
    people = office.select_seats([_seat("閒置", "idle", 86400)])
    assert len(people) == 1 and people[0]["main"]


def test_first_idle_too_long_promotes_second():
    people = office.select_seats([_seat("閒置", "idle", 601),
                                  _seat("改 code")])
    assert [p["label"] for p in people] == ["改 code"]
    assert people[0]["main"]


def test_first_waiting_too_long_promotes_second():
    # waiting 等逾 10 分鐘算閒置，一樣換人接任主工程師
    people = office.select_seats([_seat("等你確認", "waiting", 601),
                                  _seat("改 code")])
    assert [p["label"] for p in people] == ["改 code"]
    assert people[0]["main"]


def test_working_never_expires():
    people = office.select_seats([_seat("長任務", "working", 86400),
                                  _seat("改 code")])
    assert [p["label"] for p in people] == ["長任務", "改 code"]
    assert people[0]["main"] and not people[1]["main"]


def test_idle_extra_session_leaves_seat():
    people = office.select_seats([_seat("改 code"),
                                  _seat("閒置", "idle", 601),
                                  {"label": "sub", "status": "working"}])
    assert [p["label"] for p in people] == ["改 code", "sub"]


def test_sleeping_extra_session_stays_seated():
    # 等你逾 10 分鐘是睡著了，人留座位上，不是空位（非主工程師也一樣）
    people = office.select_seats([_seat("改 code"),
                                  _seat("睡著了", "sleeping", 601)])
    assert [p["label"] for p in people] == ["改 code", "睡著了"]
    assert not people[1]["main"]


def test_waiting_too_long_sleeps_and_stays_seated():
    people = office._apply_sleeping("codex", [
        _seat("改 code"), _seat("等你確認", "waiting", 601)])
    assert people[1]["status"] == "sleeping"
    people = office.select_seats(people)
    assert [p["label"] for p in people] == ["改 code", "等你確認"]


def test_old_collector_idle_after_waiting_sleeps():
    # 舊 collector 逾時只說 idle：client 記得他等過你，逾 10 分鐘算睡著
    office._apply_sleeping("codex", [
        {**_seat("等你確認", "waiting", 60),
         "account": "Plus", "host": "Agent"}])
    people = office._apply_sleeping("codex", [
        _seat("改 code"),
        {**_seat("閒置", "idle", 601), "account": "Plus", "host": "Agent"}])
    assert people[1]["status"] == "sleeping"
    assert len(office.select_seats(people)) == 2


def test_first_sleeping_promotes_second():
    people = office.select_seats([_seat("睡著了", "sleeping", 601),
                                  _seat("改 code")])
    assert [p["label"] for p in people] == ["改 code"]
    assert people[0]["main"]


def test_empty_row_still_has_main_engineer():
    people = office.select_seats([])
    assert len(people) == 1 and people[0]["main"]


def _provider(quotas, quota_pct=None):
    return {"name": "claude_code", "quotas": quotas,
            "quota_pct": quota_pct}


def test_quota_line_on_engineer_by_account():
    provider = _provider([
        {"host": "vm", "account": "個人", "tag": "V", "pct": 82},
        {"host": "office", "account": "公司", "tag": "O", "pct": 45},
    ])
    seat = {"label": "改 code@公司", "account": "公司",
            "host": "office", "main": False}
    assert office.quota_line(seat, provider) == "@公司 45%"
    # 同帳號另一個工程師顯示同一份額度
    seat2 = {"label": "查資料@個人", "account": "個人",
             "host": "vm", "main": True}
    assert office.quota_line(seat2, provider) == "@個人 82%"


def test_quota_line_old_collector_label_suffix():
    provider = _provider([
        {"host": "office", "account": "公司", "tag": "O", "pct": 45}])
    seat = {"label": "改 code@公司", "host": "office", "main": False}
    assert office.quota_line(seat, provider) == "@公司 45%"


def test_quota_line_no_account_falls_back_to_tag():
    provider = _provider([
        {"host": "office", "account": "", "tag": "O", "pct": 45}])
    seat = {"label": "改 code", "host": "office", "main": False}
    assert office.quota_line(seat, provider) == "@O 45%"


def test_quota_line_sub_has_none():
    provider = _provider([
        {"host": "vm", "account": "個人", "tag": "V", "pct": 82}])
    seat = {"label": "sub", "status": "working"}
    assert office.quota_line(seat, provider) == ""


def test_quota_line_file_scan_main_uses_vm_quota():
    provider = _provider([
        {"host": "vm", "account": "個人", "tag": "V", "pct": 82},
        {"host": "office", "account": "公司", "tag": "O", "pct": 45},
    ])
    seat = {"label": "改 code", "main": True}
    assert office.quota_line(seat, provider) == "@個人 82%"


def test_quota_line_file_scan_main_uses_local_quota():
    provider = _provider([
        {"host": "Agent", "account": "公司", "tag": "A",
         "local": True, "pct": 45},
        {"host": "office-pc", "account": "個人", "tag": "O", "pct": 82},
    ])
    seat = {"label": "改 code", "main": True}
    assert office.quota_line(seat, provider) == "@公司 45%"
