import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "report", Path(__file__).parent.parent / "hooks" / "report.py")
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)


def _write_ini(tmp_path, monkeypatch, body):
    (tmp_path / ".turmo-report.ini").write_text(body, encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(tmp_path))


def test_account_per_provider(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[collector]\nhost = vm\naccount = 個人\n"
               "account_claude_code = 公司\n")
    assert report._cfg("claude_code")["account"] == "公司"
    assert report._cfg("codex")["account"] == "個人"  # 沒分家設就用預設
    assert report._cfg("antigravity")["account"] == "個人"


def test_account_all_per_provider_no_default(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[collector]\nhost = office\n"
               "account_claude_code = 公司\naccount_codex = 個人\n"
               "account_antigravity = 學校\n")
    assert report._cfg("claude_code")["account"] == "公司"
    assert report._cfg("codex")["account"] == "個人"
    assert report._cfg("antigravity")["account"] == "學校"


def test_account_per_provider_section(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[collector]\naccount = 預設\n"
               "[claude]\naccount = 公司\n"
               "[codex]\naccount = 個人\n"
               "[antigravity]\naccount = 學校\n")
    assert report._cfg("claude_code")["account"] == "公司"
    assert report._cfg("codex")["account"] == "個人"
    assert report._cfg("antigravity")["account"] == "學校"


def test_host_defaults_to_hostname(tmp_path, monkeypatch):
    import socket
    _write_ini(tmp_path, monkeypatch, "[collector]\nhost =\n")
    assert report._cfg("codex")["host"] == socket.gethostname()
    _write_ini(tmp_path, monkeypatch, "[codex]\naccount = 個人\n")
    assert report._cfg("codex")["host"] == socket.gethostname()


def test_url_base_gets_hook_appended(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".turmo-report.ini").write_text(
        "[collector]\nurl = https://example.net/agents\n")
    assert report._cfg("codex")["url"] == "https://example.net/agents/hook"


def test_hello_reports_delivery(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch, "[claude]\naccount = 公司\n")
    sent = {}
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.update(obj))
    assert report.hello_main("claude_code") == 0
    assert sent["event"] == "Hello" and sent["account"] == "公司"
    assert "送達" in capsys.readouterr().out


def test_hello_reports_failure(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch, "[claude]\naccount = 公司\n")

    def boom(cfg, obj):
        raise OSError("HTTP Error 401: Unauthorized")
    monkeypatch.setattr(report, "_post", boom)
    assert report.hello_main("claude_code") == 1
    out = capsys.readouterr().out
    assert "送不到" in out and "401" in out


def test_quota_failure_reports_error_not_silent(tmp_path, monkeypatch):
    # 跨主機抓不到額度也要把原因送給 collector，不能靜默變空
    _write_ini(tmp_path, monkeypatch, "[antigravity]\naccount = Pro\n")
    sent = {}
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.update(obj))
    def boom(provider):
        raise RuntimeError("agy usage 無輸出（exit 1）：not logged in")
    monkeypatch.setattr(report, "fetch_quota", boom)
    report.quota_main("antigravity")
    assert sent["event"] == "Quota"
    assert "not logged in" in sent["quota_error"]
    assert sent["account"] == "Pro"


def test_quota_empty_reports_error(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch, "[claude]\naccount = 公司\n")
    sent = {}
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.update(obj))
    monkeypatch.setattr(report, "fetch_quota", lambda provider: None)
    report.quota_main("claude_code")
    assert "quota_error" in sent and "quota" not in sent
