import importlib.util
import io
import json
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


def test_derived_account_id_from_login_identity(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch, "[claude]\naccount = 公司\n"
               "[codex]\naccount = Plus\n[antigravity]\naccount = Pro\n")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "accountUuid": "acct-1", "organizationUuid": "org-team"}}),
        encoding="utf-8")
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text(json.dumps(
        {"tokens": {"account_id": "ws-123"}}), encoding="utf-8")
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "google_accounts.json").write_text(
        json.dumps({"active": "Ada@Example.com"}), encoding="utf-8")

    ids = {p: report._cfg(p)["account_id"]
           for p in ("claude_code", "codex", "antigravity")}
    assert all(v.startswith("auto-") and len(v) == 21 for v in ids.values())
    assert len(set(ids.values())) == 3
    # 同身分再算一次同值（快取）；換 org 是不同訂閱、不同 id
    assert report.derived_account_id("claude_code") == ids["claude_code"]
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "accountUuid": "acct-1", "organizationUuid": "org-personal"}}),
        encoding="utf-8")
    assert report.derived_account_id("claude_code") != ids["claude_code"]


def test_label_and_account_auto_when_ini_blank(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch, "[claude]\nlabel =\naccount =\n"
               "[antigravity]\nlabel =\naccount =\n")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "accountUuid": "acct-1", "organizationUuid": "org-1",
        "organizationName": "Acme Team"}}), encoding="utf-8")
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "google_accounts.json").write_text(
        json.dumps({"active": "ada@example.com"}), encoding="utf-8")
    claude = report._cfg("claude_code")
    assert claude["account"] == "Acme Team"
    assert claude["account_id"].startswith("auto-")
    assert report._cfg("antigravity")["account"] == "ada"


def test_new_names_and_old_names_both_read(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[claude]\nlabel = 公司\naccount = claude-company\n"
               "[codex]\naccount = Plus\naccount_id = my-codex\n")
    claude = report._cfg("claude_code")
    assert (claude["account"], claude["account_id"]) == \
        ("公司", "claude-company")
    codex = report._cfg("codex")
    assert (codex["account"], codex["account_id"]) == ("Plus", "my-codex")


def test_manual_account_id_wins_over_derived(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[codex]\naccount = Plus\naccount_id = my-codex\n")
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text(json.dumps(
        {"tokens": {"account_id": "ws-123"}}), encoding="utf-8")
    assert report._cfg("codex")["account_id"] == "my-codex"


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


def test_keep_hook_content_per_provider(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[claude]\nkeep_hook_content = yes\n"
               "[codex]\nkeep_hook_content = no\n")
    assert report._cfg("claude_code")["keep_hook_content"] is True
    assert report._cfg("codex")["keep_hook_content"] is False
    # 沒寫開關的舊 ini 預設不留內容
    assert report._cfg("antigravity")["keep_hook_content"] is False
    # 沒寫存檔路徑就用各家預設路徑
    assert report._cfg("claude_code")["hook_content_path"] == str(
        tmp_path / ".turmo" / "hook-logs" / "claude_code.jsonl")


def test_hook_content_path_per_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("TURMO_LOG_DIR", str(tmp_path / "env-logs"))
    _write_ini(tmp_path, monkeypatch,
               "[claude]\nkeep_hook_content = yes\n"
               "hook_content_path = ~/logs/claude-hooks.jsonl\n"
               "[codex]\nkeep_hook_content = yes\n"
               "hook_content_path = logs/codex-hooks.jsonl\n"
               "[antigravity]\nkeep_hook_content = yes\n"
               "hook_content_path = $TURMO_LOG_DIR/\n")
    assert report._cfg("claude_code")["hook_content_path"] == str(
        tmp_path / "logs" / "claude-hooks.jsonl")
    # 相對路徑以家目錄為基準，不受 agent 工作目錄影響
    assert report._cfg("codex")["hook_content_path"] == str(
        tmp_path / "logs" / "codex-hooks.jsonl")
    # 填目錄就自動在裡面用 <provider>.jsonl
    assert report._cfg("antigravity")["hook_content_path"] == str(
        tmp_path / "env-logs" / "antigravity.jsonl")


def test_main_keeps_hook_content_only_when_enabled(
        tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch,
               "[claude]\nkeep_hook_content = yes\n"
               "hook_content_path = logs/claude-hooks.jsonl\n"
               "[codex]\nkeep_hook_content = no\n")
    sent = []
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.append(obj))
    monkeypatch.setattr(report, "maybe_quota", lambda provider: None)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": "echo secret-ish"},
               "session_id": "s1"}
    monkeypatch.setattr(sys, "argv", ["report.py", "claude_code"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    report.main()
    assert capsys.readouterr().out.strip() == "{}"
    log = tmp_path / "logs" / "claude-hooks.jsonl"
    assert not (tmp_path / ".turmo" / "hook-logs"
                / "claude_code.jsonl").exists()
    record = json.loads(log.read_text(encoding="utf-8"))
    assert record["provider"] == "claude_code"
    assert record["content"] == payload
    # 送 collector 的仍只有事件/工具等欄位，不含原始 tool_input
    assert "tool_input" not in sent[-1]

    monkeypatch.setattr(sys, "argv", ["report.py", "codex"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    report.main()
    assert not (tmp_path / ".turmo" / "hook-logs" / "codex.jsonl").exists()


def test_main_keeps_invalid_hook_content_as_raw(
        tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch,
               "[antigravity]\nkeep_hook_content = yes\n")
    monkeypatch.setattr(report, "_post", lambda cfg, obj: None)
    monkeypatch.setattr(report, "maybe_quota", lambda provider: None)
    monkeypatch.setattr(sys, "argv", ["report.py", "antigravity"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    report.main()
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}
    log = tmp_path / ".turmo" / "hook-logs" / "antigravity.jsonl"
    assert json.loads(log.read_text(encoding="utf-8"))["content"] == "not json"


def test_hook_content_log_rotates(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch, "[codex]\n")
    monkeypatch.setattr(report, "HOOK_LOG_MAX_BYTES", 120)
    report._keep_hook_content("codex", {"event": "first", "pad": "x" * 80})
    report._keep_hook_content("codex", {"event": "second"})
    log = tmp_path / ".turmo" / "hook-logs" / "codex.jsonl"
    assert json.loads(Path(str(log) + ".1").read_text(
        encoding="utf-8"))["content"]["event"] == "first"
    assert json.loads(log.read_text(
        encoding="utf-8"))["content"]["event"] == "second"


def test_main_malformed_ini_still_allows_antigravity(
        tmp_path, monkeypatch, capsys):
    # ini 少寫 = 不能讓 fail-closed 的 Antigravity 被擋住
    _write_ini(tmp_path, monkeypatch,
               "[antigravity]\nkeep_hook_content yes\n")
    sent = []
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.append(obj))
    monkeypatch.setattr(report, "maybe_quota",
                        lambda provider: sent.append("quota"))
    monkeypatch.setattr(sys, "argv", ["report.py", "antigravity"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"hook_event_name": "PreToolUse"}'))
    report.main()
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}
    assert sent == []  # 設定壞了只放行，不猜 collector 位址亂送
    assert report._cfg("antigravity")["config_error"]


def test_main_unexpected_payload_shape_still_allows(
        tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch, "[antigravity]\naccount = Pro\n")
    monkeypatch.setattr(report, "_post", lambda cfg, obj: None)
    monkeypatch.setattr(report, "maybe_quota", lambda provider: None)
    monkeypatch.setattr(sys, "argv", ["report.py", "antigravity"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"hookEventName": "PreToolUse",
         "toolCall": {"name": "Bash", "args": ["not", "a", "dict"]}})))
    report.main()
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}


def test_host_defaults_to_hostname(tmp_path, monkeypatch):
    import socket
    _write_ini(tmp_path, monkeypatch, "[collector]\nhost =\n")
    assert report._cfg("codex")["host"] == socket.gethostname()
    _write_ini(tmp_path, monkeypatch, "[codex]\naccount = 個人\n")
    assert report._cfg("codex")["host"] == socket.gethostname()


def test_place_is_separate_from_host_identity(tmp_path, monkeypatch):
    import socket
    _write_ini(tmp_path, monkeypatch, "[collector]\nplace = 家裡\n")
    cfg = report._cfg("codex")
    assert cfg["place"] == "家裡"
    assert cfg["host"] == socket.gethostname()
    # 上一版叫人把中文地點填進 host：自動轉 place，host 回 hostname
    _write_ini(tmp_path, monkeypatch, "[collector]\nhost = 辦公室\n")
    cfg = report._cfg("codex")
    assert cfg["place"] == "辦公室"
    assert cfg["host"] == socket.gethostname()


def test_url_base_gets_hook_appended(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".turmo-report.ini").write_text(
        "[collector]\nurl = https://example.net/agents\n")
    assert report._cfg("codex")["url"] == "https://example.net/agents/hook"


def test_hello_reports_delivery(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch,
               "[claude]\naccount = 公司\nkeep_hook_content = yes\n"
               "hook_content_path = logs/claude-hooks.jsonl\n")
    sent = {}
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.update(obj))
    assert report.hello_main("claude_code") == 0
    assert sent["event"] == "Hello" and sent["account"] == "公司"
    out = capsys.readouterr().out
    assert "送達" in out and "hook 內容保留：開" in out
    assert str(tmp_path / "logs" / "claude-hooks.jsonl") in out
    # init 當場檢查路徑寫得進去，log 檔會先被建立
    assert (tmp_path / "logs" / "claude-hooks.jsonl").exists()


def test_hello_reports_failure(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch, "[claude]\naccount = 公司\n")

    def boom(cfg, obj):
        raise OSError("HTTP Error 401: Unauthorized")
    monkeypatch.setattr(report, "_post", boom)
    assert report.hello_main("claude_code") == 1
    out = capsys.readouterr().out
    assert "送不到" in out and "401" in out


def test_hello_reports_malformed_ini(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch,
               "[claude]\naccount = 公司\n[claude]\naccount = 個人\n")
    sent = []
    monkeypatch.setattr(report, "_post",
                        lambda cfg, obj: sent.append(obj))
    assert report.hello_main("claude_code") == 1
    out = capsys.readouterr().out
    assert "解析失敗" in out and "只放行" in out
    assert sent == []


def test_hello_reports_unwritable_hook_content_path(
        tmp_path, monkeypatch, capsys):
    (tmp_path / "blocker").write_text("not a directory", encoding="utf-8")
    _write_ini(tmp_path, monkeypatch,
               "[claude]\naccount = 公司\nkeep_hook_content = yes\n"
               "hook_content_path = blocker/claude-hooks.jsonl\n")
    monkeypatch.setattr(report, "_post", lambda cfg, obj: None)
    assert report.hello_main("claude_code") == 1
    out = capsys.readouterr().out
    assert "送達" in out
    assert "存檔路徑寫不進去" in out
    assert str(tmp_path / "blocker" / "claude-hooks.jsonl") in out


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


def test_report_section_new_name_and_old_collector_compat(tmp_path, monkeypatch):
    _write_ini(tmp_path, monkeypatch,
               "[report]\nplace = 家裡\nurl = http://x/hook\n")
    cfg = report._cfg()
    assert cfg["place"] == "家裡" and cfg["url"] == "http://x/hook"
    # 舊 [collector] 仍可讀；兩者都有時 [report] 優先
    _write_ini(tmp_path, monkeypatch,
               "[collector]\nplace = 辦公室\n[report]\nplace = 家裡\n")
    assert report._cfg()["place"] == "家裡"


def test_antigravity_hello_reminds_manual_fill(tmp_path, monkeypatch, capsys):
    _write_ini(tmp_path, monkeypatch, "[report]\nurl = http://x/hook\n")
    monkeypatch.setattr(report, "_post", lambda cfg, payload: None)
    assert report.hello_main("antigravity") == 0
    assert "agy 不提供登入者資訊" in capsys.readouterr().out
    _write_ini(tmp_path, monkeypatch,
               "[report]\nplace = 家裡\n"
               "[antigravity]\nlabel = Pro\naccount = agy-home\n")
    assert report.hello_main("antigravity") == 0
    assert "agy 不提供登入者資訊" not in capsys.readouterr().out


def test_claude_personal_org_label_is_plan(tmp_path, monkeypatch):
    # 個人版 organizationName 是 "<email>'s Organization"，
    # 自動標籤要用方案名 Pro，不是 email
    _write_ini(tmp_path, monkeypatch, "[claude]\nlabel =\naccount =\n")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "accountUuid": "acct-1", "organizationUuid": "org-1",
        "organizationName": "ada@example.com's Organization"}}),
        encoding="utf-8")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").write_text(json.dumps(
        {"claudeAiOauth": {"subscriptionType": "pro"}}), encoding="utf-8")
    assert report._cfg("claude_code")["account"] == "Pro"


def test_claude_team_org_label_is_plan(tmp_path, monkeypatch):
    # Teams 版 org 名是組織名（CA3），自動標籤要用方案名 Team
    _write_ini(tmp_path, monkeypatch, "[claude]\nlabel =\naccount =\n")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "accountUuid": "acct-1", "organizationUuid": "org-1",
        "organizationName": "CA3"}}), encoding="utf-8")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").write_text(json.dumps(
        {"claudeAiOauth": {"subscriptionType": "team"}}), encoding="utf-8")
    assert report._cfg("claude_code")["account"] == "Team"
