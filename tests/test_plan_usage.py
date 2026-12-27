import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
sys.path.insert(0, str(Path(__file__).parent.parent / "collector"))
import app  # noqa: E402
from parsers import parse_antigravity, parse_codex_usage  # noqa: E402


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    app._quotas.clear()
    app._known_accounts.clear()
    app._reported_accounts.clear()
    app._hook_sessions.clear()
    app._registry_cache = {}
    monkeypatch.setenv("TURMO_PLANUSAGE_REGISTRY",
                       str(tmp_path / "planusage-accounts.json"))
    monkeypatch.setattr(app, "_quota", lambda: {
        "fetched_at": "2026-12-24T04:40:00Z",
        "providers": [
            {"name": "claude_code", "plan": "team", "error": None,
             "windows": [
                 {"group": None, "label": "5h", "used_pct": 19,
                  "remaining_pct": 81, "window_seconds": 18000,
                  "resets_at": "2026-12-24T08:00:00Z"},
                 {"group": None, "label": "weekly", "used_pct": 42,
                  "remaining_pct": 58, "window_seconds": 604800,
                  "resets_at": "2026-12-28T00:00:00Z"}]},
            {"name": "antigravity", "error": None, "pools": [
                {"name": "Gemini", "windows": [
                    {"group": "Gemini", "label": "5h", "remaining_pct": 91},
                    {"group": "Gemini", "label": "weekly",
                     "remaining_pct": 57}]},
                {"name": "Claude/GPT", "windows": [
                    {"group": "Claude/GPT", "label": "5h",
                     "remaining_pct": 34},
                    {"group": "Claude/GPT", "label": "weekly",
                     "remaining_pct": 28}]}]},
        ]})
    yield
    app._registry_cache = None


def test_discovery_is_metadata_only_and_single_account_splits_windows():
    app._remember_account("claude_code", app._local_host(), "公司",
                          "claude-main", time.time())
    discovery = app.plan_usage_accounts()
    assert discovery["schema_version"] == 1
    claude = next(a for a in discovery["accounts"]
                  if a["provider"] == "claude_code")
    assert set(claude) == {"id", "provider", "kind", "label", "plan"}
    assert claude["label"] == "公司"

    result = app.plan_usage_account(claude["id"])
    account = result["account"]
    assert [(w["label"], w["remaining_pct"]) for w in account["windows"]] == [
        ("5h", 81), ("weekly", 58)]
    assert account["stale"] is True  # fixture 時間已舊


def test_antigravity_pools_keep_group_and_both_windows():
    discovery = app.plan_usage_accounts()
    agy = next(a for a in discovery["accounts"]
               if a["provider"] == "antigravity")
    windows = app.plan_usage_account(agy["id"])["account"]["windows"]
    assert [(w["group"], w["label"], w["remaining_pct"]) for w in windows] == [
        ("Gemini", "5h", 91), ("Gemini", "weekly", 57),
        ("Claude/GPT", "5h", 34), ("Claude/GPT", "weekly", 28)]


def test_unknown_account_404_and_bad_token_401(monkeypatch):
    with pytest.raises(app.HTTPException) as exc:
        app.plan_usage_account("codex:missing")
    assert exc.value.status_code == 404
    monkeypatch.setattr(app, "RELAY_TOKEN", "secret")
    with pytest.raises(app.HTTPException) as exc:
        app.plan_usage_accounts("wrong")
    assert exc.value.status_code == 401


def test_remote_quota_object_and_error_preserves_old_windows():
    now = time.time()
    app._apply_quota("codex", "office", "Plus", "O", {
        "account_id": "codex-main",
        "quota": {"plan": "plus", "reset_credits_available": 2,
                  "extras": [{"name": "mini", "remaining_pct": 90}],
                  "windows": [{"label": "weekly", "remaining_pct": 39,
                               "resets_at": 1767000000}]}}, now)
    discovery = app.plan_usage_accounts()
    codex = next(a for a in discovery["accounts"] if a["provider"] == "codex")
    account = app.plan_usage_account(codex["id"])["account"]
    # 缺 5h 窗補 null，不拿 weekly 代替；epoch 正規化為 ISO UTC
    assert [(w["label"], w["remaining_pct"]) for w in account["windows"]] == [
        ("5h", None), ("weekly", 39)]
    assert account["windows"][1]["resets_at"].endswith("Z")
    assert account["plan"] == "plus"
    assert account["reset_credits_available"] == 2
    assert account["stale"] is False

    app._apply_quota("codex", "office", "Plus", "O", {
        "account_id": "codex-main", "quota_error": "credential expired"},
        now + 60)
    account = app.plan_usage_account(codex["id"])["account"]
    assert account["error"] == "credential expired"
    assert account["windows"][1]["remaining_pct"] == 39
    assert account["fetched_at"] is not None


def test_accounts_survive_collector_restart(monkeypatch):
    # 遠端帳號 + 本機帳號都學過之後模擬 collector 重啟：
    # 記憶體清空、registry 從檔案重讀，探索清單標籤與 ID 不變，
    # 查詢回 stale 而不是 404，本機列也不變空白標籤
    app._remember_account("claude_code", app._local_host(), "公司",
                          "", time.time())
    app._remember_account("codex", "office", "Plus",
                          "codex-main", time.time())
    before = {a["provider"]: a for a in
              app.plan_usage_accounts()["accounts"]}
    app._known_accounts.clear()
    app._quotas.clear()
    app._reported_accounts.clear()
    app._hook_sessions.clear()
    app._registry_cache = None
    after = {a["provider"]: a for a in
             app.plan_usage_accounts()["accounts"]}
    assert after["claude_code"]["label"] == "公司"
    assert after["claude_code"]["id"] == before["claude_code"]["id"]
    assert after["codex"]["label"] == "Plus"
    assert after["codex"]["id"] == before["codex"]["id"]
    account = app.plan_usage_account(after["codex"]["id"])["account"]
    assert account["stale"] is True
    assert account["fetched_at"] is None


def test_local_error_without_identity_is_not_a_blank_row(monkeypatch):
    # 本機沒登入 codex（收集 error、沒身分）時探索清單不冒空白列；
    # 遠端回報的 Plus 才是那一列
    monkeypatch.setattr(app, "_quota", lambda: {
        "fetched_at": "2026-12-24T04:40:00Z",
        "providers": [{"name": "codex", "error": "no auth file",
                       "windows": []}]})
    app._remember_account("codex", "office", "Plus",
                          "codex-main", time.time())
    codex_rows = [a for a in app.plan_usage_accounts()["accounts"]
                  if a["provider"] == "codex"]
    assert [a["label"] for a in codex_rows] == ["Plus"]


def test_local_blank_label_row_hidden_when_named_account_exists(monkeypatch):
    # collector 重啟後本機 codex 收集成功（有 plan）但還沒收到 hook
    # 回報、標籤未知：同家已有具名帳號時空白列是重複列，要藏起來
    monkeypatch.setattr(app, "_quota", lambda: {
        "fetched_at": "2026-12-25T05:47:47Z",
        "providers": [{"name": "codex", "plan": "plus",
                       "windows": [{"label": "5h", "remaining_pct": 90}]}]})
    app._remember_account("codex", "DESKTOP", "Plus", "", time.time())
    codex_rows = [a for a in app.plan_usage_accounts()["accounts"]
                  if a["provider"] == "codex"]
    assert [a["label"] for a in codex_rows] == ["Plus"]


def test_account_id_survives_label_and_host_change():
    first = app._account_public_id("codex", "Plus", "codex-main")
    second = app._account_public_id("codex", "公司 Plus", "codex-main")
    assert first == second


def test_parsers_normalize_codex_and_antigravity():
    codex = parse_codex_usage({
        "plan_type": "plus",
        "rate_limit": {
            "primary_window": {"limit_window_seconds": 18000,
                               "used_percent": 24, "reset_at": 1767000000},
            "secondary_window": {"limit_window_seconds": 604800,
                                 "used_percent": 61, "reset_at": 1767300000}},
        "additional_rate_limits": [{
            "limit_name": "mini",
            "rate_limit": {"primary_window": {
                "limit_window_seconds": 604800, "used_percent": 10,
                "reset_at": 1767300000}}}],
        "rate_limit_reset_credits": {"available_count": 2}})
    assert [(w.label, w.remaining_pct, w.window_seconds)
            for w in codex.windows] == [("5h", 76, 18000),
                                        ("weekly", 39, 604800)]
    assert codex.windows[0].resets_at.endswith("Z")
    assert codex.plan == "plus"
    assert codex.extras[0]["name"] == "mini"
    assert codex.reset_credits_available == 2

    agy = parse_antigravity({"command": {"data": {"groups": [{
        "name": "Gemini", "buckets": [
            {"window": "five_hour", "remaining_fraction": 0.91,
             "reset_time": 1767000000},
            {"window": "seven_day", "remaining_fraction": 0.57,
             "reset_time": 1767300000}]}]}}})
    windows = agy.pools[0]["windows"]
    assert [(w["group"], w["label"], w["remaining_pct"]) for w in windows] == [
        ("Gemini", "5h", 91.0), ("Gemini", "weekly", pytest.approx(57.0))]


def test_hook_without_account_id_makes_no_ghost_row():
    # 有 account_id 的帳號，之後一般 hook 沒帶 account_id 也不能
    # 多一列同名幽靈（永遠 stale，PlanUsage 勾到就永遠不更新）
    now = time.time()
    app._remember_account("codex", "pc", "Plus", "codex-main", now)
    app._remember_account("codex", "pc", "Plus", "", now + 1)
    rows = [a for a in app.plan_usage_accounts()["accounts"]
            if a["provider"] == "codex"]
    assert len(rows) == 1 and rows[0]["label"] == "Plus"


def test_auto_account_id_clears_old_label_row_on_same_host():
    # 升級到自動衍生 account_id 前，同一台主機用標籤身分留了一列；
    # 標籤跟升級後寫的不同也一樣，那列已被取代，不能永遠 stale
    # 留在探索清單（registry 與額度紀錄都要清，不然重啟又回來）
    now = time.time()
    app._apply_quota("codex", "pc", "舊標籤", "", {"quota": {
        "plan": "plus", "windows": [
            {"label": "5h", "remaining_pct": 70}]}}, now)
    app._remember_account("codex", "office", "辦公室", "", now)
    app._apply_quota("codex", "pc", "Plus", "", {
        "account_id": "auto-0123456789abcdef", "quota": {
            "plan": "plus", "windows": [
                {"label": "5h", "remaining_pct": 69}]}}, now + 60)
    rows = [a for a in app.plan_usage_accounts()["accounts"]
            if a["provider"] == "codex"]
    # pc 的舊標籤列消失；office 還沒升級回報，它的列先留著
    assert sorted(a["label"] for a in rows) == ["Plus", "辦公室"]
    assert not any("舊標籤" in str(e)
                   for e in app._account_registry().values())


def test_all_null_quota_keeps_old_windows_and_error():
    now = time.time()
    good = {"account_id": "codex-main", "quota": {
        "plan": "plus", "windows": [
            {"label": "5h", "remaining_pct": 76},
            {"label": "weekly", "remaining_pct": 39}]}}
    app._apply_quota("codex", "pc", "Plus", "", good, now)
    bad = {"account_id": "codex-main", "quota": {
        "plan": None, "windows": [
            {"label": "5h", "remaining_pct": None},
            {"label": "weekly", "remaining_pct": None}]}}
    app._apply_quota("codex", "pc", "Plus", "", bad, now + 300)
    row = next(a for a in app.plan_usage_accounts()["accounts"]
               if a["provider"] == "codex")
    account = app.plan_usage_account(row["id"])["account"]
    assert [w["remaining_pct"] for w in account["windows"]] == [76, 39]
    assert account["error"] and row["plan"] == "plus"


def test_identity_upgrade_keeps_public_id():
    # label 身分升級成 account_id 身分是同一個帳號：公開 ID 要繼承，
    # PlanUsage 已勾選的列不能因此 404
    now = time.time()
    app._remember_account("antigravity", "pc", "Pro", "", now)
    before = [a for a in app.plan_usage_accounts()["accounts"]
              if a["provider"] == "antigravity"]
    assert len(before) == 1
    app._remember_account("antigravity", "pc", "Pro", "agy-pro", now + 60)
    after = [a for a in app.plan_usage_accounts()["accounts"]
             if a["provider"] == "antigravity"]
    assert len(after) == 1
    assert after[0]["id"] == before[0]["id"]
