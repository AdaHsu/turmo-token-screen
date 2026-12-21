import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "client"))
import office  # noqa: E402

AWAY = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]


def setup_function():
    office._idle_labels.clear()


def test_under_5min_is_standby():
    assert office.idle_label("codex", AWAY, 299) == "待命中"
    assert "codex" not in office._idle_labels  # 還沒抽


def test_label_fixed_for_whole_idle_episode():
    first = office.idle_label("codex", AWAY, 300)
    assert first in AWAY
    # 之後閒置再久都不換（舊版用 idle_sec//3600，每小時自己輪替）
    for sec in (301, 3600, 7200, 86400):
        assert office.idle_label("codex", AWAY, sec) == first


def test_next_work_round_redraws():
    office.idle_label("codex", AWAY, 600)
    office.note_active("codex")  # 工作中/等你
    assert office.idle_label("codex", AWAY, 60) == "待命中"
    assert office.idle_label("codex", AWAY, 600) in AWAY


def test_providers_independent():
    office.idle_label("codex", AWAY, 600)
    office.note_active("antigravity")
    assert "codex" in office._idle_labels
