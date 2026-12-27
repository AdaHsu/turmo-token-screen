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
    seat = {"label": "改 code", "account": "公司",
            "host": "辦公室", "main": False}
    assert office.quota_line(seat, provider) == "@辦公室 45%"
    # 同帳號另一個工程師顯示同一份額度，地點各自
    seat2 = {"label": "查資料", "account": "個人",
             "host": "家裡", "main": True}
    assert office.quota_line(seat2, provider) == "@家裡 82%"


def test_plate_text_is_plan_name():
    provider = _provider([
        {"host": "vm", "account": "公司", "plan": "team", "pct": 81},
        {"host": "home", "account": "Plus", "plan": "plus", "pct": 76},
    ])
    seat = {"label": "改 code", "account": "公司", "host": "VM",
            "main": True}
    assert office.plate_text(seat, provider) == "Team"
    assert office.quota_line(seat, provider) == "@VM 81%"
    seat2 = {"label": "改 code", "account": "Plus", "host": "家裡",
             "main": False}
    assert office.plate_text(seat2, provider) == "Plus"
    assert office.quota_line(seat2, provider) == "@家裡 76%"


def test_plate_text_two_same_plan_user_labels_pro1_pro2():
    provider = _provider([
        {"host": "VM", "account": "Pro1", "account_id": "auto-a",
         "plan": "pro", "pct": 81},
        {"host": "家裡", "account": "Pro2", "account_id": "auto-b",
         "plan": "pro", "pct": 45},
    ])
    seat = {"label": "改 code", "account": "Pro1",
            "account_id": "auto-a", "host": "VM", "main": True}
    assert office.plate_text(seat, provider) == "Pro1"
    assert office.quota_line(seat, provider) == "@VM 81%"
    seat2 = {"label": "改 code", "account": "Pro2",
             "account_id": "auto-b", "host": "家裡", "main": False}
    assert office.plate_text(seat2, provider) == "Pro2"
    assert office.quota_line(seat2, provider) == "@家裡 45%"


def test_quota_line_old_collector_label_suffix():
    provider = _provider([
        {"host": "office", "account": "公司", "tag": "O", "pct": 45}])
    seat = {"label": "改 code@公司", "host": "辦公室", "main": False}
    assert office.quota_line(seat, provider) == "@辦公室 45%"


def test_quota_line_no_account_falls_back_to_tag():
    provider = _provider([
        {"host": "辦公室", "account": "", "tag": "O", "pct": 45}])
    seat = {"label": "改 code", "host": "辦公室", "main": False}
    assert office.quota_line(seat, provider) == "@辦公室 45%"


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
    assert office.quota_line(seat, provider) == "@vm 82%"


def test_quota_line_file_scan_main_uses_local_quota():
    provider = _provider([
        {"host": "Agent", "account": "公司", "tag": "A",
         "local": True, "pct": 45},
        {"host": "office-pc", "account": "個人", "tag": "O", "pct": 82},
    ])
    seat = {"label": "改 code", "main": True}
    assert office.quota_line(seat, provider) == "@Agent 45%"


def test_quota_line_place_field_wins_over_hostname():
    provider = _provider([
        {"host": "DESKTOP-EXAMPLE", "place": "家裡", "account": "Plus",
         "plan": "plus", "pct": 76}])
    seat = {"label": "改 code", "account": "Plus",
            "host": "DESKTOP-EXAMPLE", "place": "家裡", "main": True}
    assert office.quota_line(seat, provider) == "@家裡 76%"


def test_quota_line_long_hostname_omitted_pct_kept():
    # 舊 report 沒送 place、host 是長 hostname：硬塞會把 % 截掉
    provider = _provider([
        {"host": "DESKTOP-EXAMPLE", "account": "Plus",
         "plan": "plus", "pct": 76}])
    seat = {"label": "改 code", "account": "Plus",
            "host": "DESKTOP-EXAMPLE", "main": True}
    assert office.quota_line(seat, provider) == "76%"


def test_plate_and_line_survive_missing_pct():
    # 額度百分比抓不到時，桌牌與地點不能跟著消失
    provider = _provider([
        {"host": "Agent", "place": "VM", "account": "Team",
         "plan": "team", "pct": None}])
    seat = {"label": "睡著了", "account": "Team", "host": "Agent",
            "place": "VM", "main": True}
    assert office.plate_text(seat, provider) == "Team"
    assert office.quota_line(seat, provider) == "@VM --%"


def test_plate_falls_back_to_label_without_plan():
    # Antigravity 拿不到 plan：用手填的帳號標籤當桌牌
    provider = _provider([
        {"host": "Agent", "account": "Pro", "plan": None, "pct": 100}])
    seat = {"label": "翹班中", "account": "Pro", "host": "Agent",
            "main": True}
    assert office.plate_text(seat, provider) == "Pro"


def test_quota_line_no_match_still_shows_place():
    provider = _provider([])
    seat = {"label": "睡著了", "account": "x@gmail", "place": "VM",
            "main": True}
    assert office.quota_line(seat, provider) == "@VM --%"
    assert office.plate_text(seat, provider) == ""
