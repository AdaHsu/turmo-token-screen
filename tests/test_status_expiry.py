import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "collector"))
import status  # noqa: E402


def _aged_jsonl(path, event, age_sec):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(event) + "\n", encoding="utf-8")
    old = time.time() - age_sec
    os.utime(path, (old, old))


def test_codex_working_never_expires(tmp_path, monkeypatch):
    # 檔案掃描兜底（hooks 未批准時）也要遵守：working 不逾期
    monkeypatch.setenv("HOME", str(tmp_path))
    _aged_jsonl(tmp_path / ".codex/sessions/s.jsonl",
                {"payload": {"type": "function_call"}}, 3600)
    st = status.codex_status()
    assert st["status"] == "working"


def test_codex_waiting_over_10min_becomes_idle(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _aged_jsonl(tmp_path / ".codex/sessions/s.jsonl",
                {"payload": {"type": "task_complete"}}, 601)
    assert status.codex_status()["status"] == "idle"
    _aged_jsonl(tmp_path / ".codex/sessions/s.jsonl",
                {"payload": {"type": "task_complete"}}, 599)
    assert status.codex_status()["status"] == "waiting"


def test_claude_working_never_expires(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _aged_jsonl(tmp_path / ".claude/projects/p/s.jsonl",
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "Bash"}]}}, 3600)
    st = status.claude_status()
    assert st["status"] == "working" and st["task"] == "執行指令"


def test_claude_waiting_over_10min_becomes_idle(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _aged_jsonl(tmp_path / ".claude/projects/p/s.jsonl",
                {"type": "system", "subtype": "turn_duration"}, 601)
    assert status.claude_status()["status"] == "idle"


def test_no_session_reports_long_idle(tmp_path, monkeypatch):
    # 無 session 要給 last_active_sec，辦公室才會顯示離席而不是永遠待命中
    monkeypatch.setenv("HOME", str(tmp_path))
    assert status.codex_status()["last_active_sec"] > 600
    assert status.claude_status()["last_active_sec"] > 600


def test_antigravity_idle_age_grows(monkeypatch):
    monkeypatch.setattr(status, "_agy_last_seen", time.time() - 900)
    monkeypatch.setattr(status.subprocess, "run",
                        lambda *a, **k: type("R", (), {"stdout": ""})())
    st = status.antigravity_status()
    assert st["status"] == "idle" and st["last_active_sec"] >= 900
