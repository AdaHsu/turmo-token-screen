import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import doctor


def test_state_url_direct_and_tunnel():
    assert doctor.state_url("http://192.168.1.50:8765/hook") == \
        "http://192.168.1.50:8765/state"
    assert doctor.state_url("https://state.example.net/agents/hook") == \
        "https://state.example.net/agents/state"


def test_plan_usage_base_direct_and_tunnel():
    assert doctor.plan_usage_base("http://192.168.1.50:8765/hook") == \
        "http://192.168.1.50:8765/plan-usage/accounts"
    assert doctor.plan_usage_base("https://state.example.net/agents/hook") == \
        "https://state.example.net/agents/plan-usage/accounts"


def test_check_plan_usage_queries_only_first_account(monkeypatch, capsys):
    calls = []

    def fake_get(cfg, url):
        calls.append(url)
        if url.endswith("/plan-usage/accounts"):
            return {"accounts": [
                {"id": "a1", "provider": "claude_code", "label": "公司",
                 "plan": "team"},
                {"id": "a2", "provider": "codex", "label": "Plus",
                 "plan": None}]}, ""
        return {"account": {"provider": "claude_code", "label": "公司",
                            "stale": False, "fetched_at": "2026-12-25T00:00:00Z",
                            "error": None,
                            "windows": [
                                {"group": None, "label": "5h",
                                 "remaining_pct": 80},
                                {"group": None, "label": "weekly",
                                 "remaining_pct": None}]}}, ""

    monkeypatch.setattr(doctor, "_get_json", fake_get)
    doctor.fails.clear()
    doctor.check_plan_usage({"url": "http://vm:8765/hook"})
    assert len(calls) == 2 and calls[1].endswith("/accounts/a1")
    assert doctor.fails == []
    out = capsys.readouterr().out
    assert "2 個帳號" in out and "weekly --" in out


def test_parse_hook_command_windows_paths():
    exe, script = doctor.parse_hook_command(
        r'"C:\Users\ada\Downloads\turmo\.venv\Scripts\python.exe" '
        r'"C:\Users\ada\.turmo\report.py" codex')
    assert exe.endswith(r".venv\Scripts\python.exe")
    assert script.endswith(r".turmo\report.py")


def test_count_turmo_hooks(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"hooks": {
        "SessionStart": [{"hooks": [
            {"type": "command",
             "command": "python ~/.turmo/report.py claude_code"},
            {"type": "command", "command": "echo other"}]}],
        "Stop": [{"hooks": [
            {"type": "command",
             "command": "python ~/.turmo/report.py claude_code"}]}],
    }}), encoding="utf-8")
    assert doctor.count_turmo_hooks(settings) == 2
    assert doctor.count_turmo_hooks(tmp_path / "missing.json") is None


def test_load_cfg_appends_hook_and_reads_accounts(tmp_path, monkeypatch):
    (tmp_path / ".turmo-report.ini").write_text(
        "[collector]\nurl = http://192.168.1.50:8765\n"
        "relay_token = secret-value\n\n"
        "[claude]\naccount = 公司\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    cfg, error = doctor.load_cfg()
    assert error == ""
    assert cfg["url"] == "http://192.168.1.50:8765/hook"
    assert cfg["accounts"]["claude_code"] == "公司"
    assert cfg["accounts"]["codex"] == ""


def test_load_cfg_missing_ini(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    cfg, error = doctor.load_cfg()
    assert cfg is None and "找不到" in error


def test_check_plan_usage_provider_antigravity(monkeypatch, capsys):
    calls = []

    def fake_get(cfg, url):
        calls.append(url)
        if url.endswith("/plan-usage/accounts"):
            return {"accounts": [
                {"id": "a1", "provider": "claude_code", "label": "公司"},
                {"id": "g1", "provider": "antigravity", "label": "Plus"},
                {"id": "g2", "provider": "antigravity", "label": "Pro"}]}, ""
        return {"account": {"provider": "antigravity", "label": "x",
                            "stale": False, "windows": [
                                {"group": "Gemini", "label": "5h",
                                 "remaining_pct": 55},
                                {"group": "Gemini", "label": "weekly",
                                 "remaining_pct": 70},
                                {"group": "Claude/GPT", "label": "5h",
                                 "remaining_pct": None},
                                {"group": "Claude/GPT", "label": "weekly",
                                 "remaining_pct": 90}]}}, ""

    monkeypatch.setattr(doctor, "_get_json", fake_get)
    doctor.fails.clear()
    doctor.check_plan_usage({"url": "http://vm:8765/hook"}, "antigravity")
    # 探索 + 兩個 antigravity 帳號逐一查，不查 claude
    assert [c.rsplit("/", 1)[-1] for c in calls] == ["accounts", "g1", "g2"]
    assert doctor.fails == []
    out = capsys.readouterr().out
    assert "Gemini 5h 55%" in out and "Claude/GPT 5h --" in out


def test_check_plan_usage_empty_windows_is_fail(monkeypatch, capsys):
    def fake_get(cfg, url):
        if url.endswith("/plan-usage/accounts"):
            return {"accounts": [{"id": "g1", "provider": "antigravity",
                                  "label": "Pro"}]}, ""
        return {"account": {"provider": "antigravity", "label": "Pro",
                            "stale": True, "fetched_at": None,
                            "error": "尚未收到額度資料",
                            "windows": [
                                {"group": None, "label": "5h",
                                 "remaining_pct": None},
                                {"group": None, "label": "weekly",
                                 "remaining_pct": None}]}}, ""

    monkeypatch.setattr(doctor, "_get_json", fake_get)
    doctor.fails.clear()
    doctor.check_plan_usage({"url": "http://vm:8765/hook"}, "antigravity")
    assert doctor.fails
    out = capsys.readouterr().out
    assert "沒收到額度" in out and "agy usage --json" in out


def test_every_fail_carries_a_hint():
    # Hsu 2026-12-26：FAIL 訊息應該提供建議——強制每個 fail() 都帶 hint
    import ast
    tree = ast.parse(Path(doctor.__file__).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "fail"]
    assert calls
    assert all(len(c.args) >= 2 for c in calls)
