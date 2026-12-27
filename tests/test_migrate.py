import configparser
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import migrate


def _parse(path):
    c = configparser.ConfigParser(interpolation=None)
    c.read(path, encoding="utf-8")
    return c


def test_migrate_renames_section_and_preserves_values(tmp_path):
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text(
        "[collector]\nurl = http://192.168.1.50:8765\n"
        "relay_token = secret123\nhost = 辦公室\n"
        "[claude]\naccount = 公司\nkeep_hook_content = yes\n"
        "[custom]\nfoo = bar\n", encoding="utf-8")
    assert migrate.migrate(ini) == 0
    c = _parse(ini)
    assert not c.has_section("collector")
    assert c.get("report", "url") == "http://192.168.1.50:8765"
    assert c.get("report", "relay_token") == "secret123"
    # 中文地點從 host 搬到 place
    assert c.get("report", "place") == "辦公室"
    assert c.get("report", "host", fallback="") == ""
    assert c.get("claude", "label") == "公司"  # 舊 account 改名
    assert c.get("claude", "keep_hook_content") == "yes"
    # 範本沒有的舊項目保留
    assert c.get("custom", "foo") == "bar"
    # 新說明在檔裡、舊檔備份存在
    assert "collector 不讀這個檔" in ini.read_text(encoding="utf-8")
    backups = list(tmp_path.glob(".turmo-report.ini.bak-*"))
    assert len(backups) == 1
    assert "secret123" in backups[0].read_text(encoding="utf-8")


def test_migrate_check_touches_nothing(tmp_path):
    ini = tmp_path / ".turmo-report.ini"
    old = "[collector]\nplace = 家裡\n"
    ini.write_text(old, encoding="utf-8")
    assert migrate.migrate(ini, check=True) == 0
    assert ini.read_text(encoding="utf-8") == old
    assert not list(tmp_path.glob("*.bak-*"))


def test_migrate_missing_file(tmp_path):
    assert migrate.migrate(tmp_path / "nope.ini") == 1


def test_migrate_unknown_key_in_known_section(tmp_path):
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text("[collector]\nplace = 家裡\ncustom_key = x\n"
                   "[claude]\nweird = y\n", encoding="utf-8")
    assert migrate.migrate(ini) == 0
    c = _parse(ini)
    assert c.get("report", "custom_key") == "x"
    assert c.get("claude", "weird") == "y"


def test_migrate_old_keys_renamed_not_preserved(tmp_path):
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text(
        "[collector]\naccount = 共同\naccount_codex = Plus\n"
        "[claude]\naccount = 公司\naccount_id = claude-company\n"
        "[codex]\naccount = Plus\n"
        "[antigravity]\naccount_id = agy-home\n", encoding="utf-8")
    assert migrate.migrate(ini) == 0
    text = ini.read_text(encoding="utf-8")
    assert not any(l.startswith("account_id") for l in text.splitlines())
    c = _parse(ini)
    assert c.get("claude", "label") == "公司"
    assert c.get("claude", "account") == "claude-company"
    assert c.get("codex", "label") == "Plus"
    assert c.get("antigravity", "account") == "agy-home"
    assert c.get("report", "label") == "共同"
    assert not c.has_option("report", "account_codex")


def test_migrate_second_run_is_idempotent(tmp_path):
    # 第一次把 account_id 換成 account（身分）；第二次重跑不能
    # 再把 account 當舊標籤搬成 label，Antigravity 帳號會散掉
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text("[collector]\nplace = 家裡\n"
                   "[antigravity]\naccount_id = agy-home\n",
                   encoding="utf-8")
    assert migrate.migrate(ini) == 0
    assert migrate.migrate(ini) == 0
    c = _parse(ini)
    assert c.get("antigravity", "account") == "agy-home"
    assert c.get("antigravity", "label") == ""


def test_migrate_new_format_account_is_identity(tmp_path):
    # 新格式手填的 account 是身分代號（label 沒填也一樣），不搬
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text("[report]\nplace = 辦公室\n"
                   "[antigravity]\naccount = agy-office\n",
                   encoding="utf-8")
    assert migrate.migrate(ini) == 0
    c = _parse(ini)
    assert c.get("antigravity", "account") == "agy-office"
    assert c.get("antigravity", "label") == ""


def test_migrate_section_case_and_default(tmp_path):
    ini = tmp_path / ".turmo-report.ini"
    ini.write_text("[DEFAULT]\nfoo = bar\n[Claude]\nlabel = 公司\n"
                   "[Codex]\nlabel = Plus\n", encoding="utf-8")
    assert migrate.migrate(ini) == 0
    text = ini.read_text(encoding="utf-8")
    assert "[Claude]" not in text and "[Codex]" not in text
    assert text.count("foo = bar") == 1  # DEFAULT 不複製進各 section
    c = _parse(ini)
    assert c.get("claude", "label") == "公司"
    assert c.get("codex", "label") == "Plus"
    assert c.defaults()["foo"] == "bar"
