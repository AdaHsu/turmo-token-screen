import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "client"))
import office  # noqa: E402

AWAY = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]


def setup_function():
    office._idle_labels.clear()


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


def test_empty_row_still_has_main_engineer():
    people = office.select_seats([])
    assert len(people) == 1 and people[0]["main"]
