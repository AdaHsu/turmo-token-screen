import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "collector"))
from parsers import parse_claude_usage, parse_codex_usage


def test_claude():
    p = parse_claude_usage({
        "five_hour": {"utilization": 30, "resets_at": "2026-12-19T15:00:00Z"},
        "seven_day": {"utilization": 55, "resets_at": "2026-12-24T00:00:00Z"},
    })
    assert [w.remaining_pct for w in p.windows] == [70, 45]


def test_codex_window_by_length():
    p = parse_codex_usage({"rate_limit": {
        "primary_window": {"limit_window_seconds": 604800, "used_percent": 20,
                           "reset_at": "2026-12-24T00:00:00Z"},
        "secondary_window": {"limit_window_seconds": 18000, "used_percent": 80,
                             "reset_at": "2026-12-19T15:00:00Z"},
    }})
    by_label = {w.label: w.remaining_pct for w in p.windows}
    assert by_label == {"weekly": 80, "5h": 20}


def test_agy_cmd_falls_back_to_local_bin(tmp_path, monkeypatch):
    # systemd 的 PATH 不含 ~/.local/bin，agy 裝在那：PATH 找不到要退回該路徑
    import parsers
    agy = tmp_path / ".local" / "bin" / "agy"
    agy.parent.mkdir(parents=True)
    agy.touch()
    monkeypatch.setattr(parsers.shutil, "which", lambda _: None)
    monkeypatch.setattr(parsers.Path, "home", classmethod(lambda cls: tmp_path))
    assert parsers.agy_cmd() == str(agy)


def test_agy_cmd_prefers_path(monkeypatch):
    import parsers
    monkeypatch.setattr(parsers.shutil, "which", lambda _: "/usr/bin/agy")
    assert parsers.agy_cmd() == "/usr/bin/agy"
