"""VM 端 FastAPI 收集器服務。

  uv run uvicorn app:app --host 127.0.0.1 --port 8765   （在 collector/ 目錄）
經 Cloudflare Tunnel + Access service token 對外，VM 不開公網 port；
本機再驗 X-Relay-Token（雙層）。額度快取 5 分鐘（未公開端點限流），
狀態每次即時掃本地檔案。
"""
import hashlib
import json
import os
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fastapi import FastAPI, Header, HTTPException, Request  # noqa: E402

from collector import collect_once  # noqa: E402
from status import all_status  # noqa: E402

app = FastAPI(title="turmo collector")
RELAY_TOKEN = os.environ.get("RELAY_TOKEN", "")
_quota_cache = {"at": 0.0, "snap": None}
QUOTA_TTL = 300


def _check(token: str | None):
    if RELAY_TOKEN and token != RELAY_TOKEN:
        raise HTTPException(401, "bad relay token")


def _local_host():
    """collector 這台的主機名稱：程式自己取，不寫死 vm。"""
    return socket.gethostname()


def _local_account(provider):
    """VM 本機那份額度的帳號名：從 report.py 的回報學，不讀它的
    設定檔——.turmo-report.ini 是 hooks 回報端的設定，collector
    只管收集彙總。還沒收到本機回報前回空字串（顯示位置代號）。"""
    local = _local_host()
    candidates = [ss for ss in _hook_sessions.get(provider, {}).values()
                  if ss.get("account")
                  and ss.get("host") in ("", local)]
    candidates += [q for q in _quotas.get(provider, {}).values()
                   if q.get("account") and q.get("host") in ("", local)]
    rep = _reported_accounts.get(provider)
    if rep and rep.get("account") and rep.get("host") in ("", local):
        candidates.append(rep)
    candidates += [{"account": a["label"], "at": a.get("at", 0)}
                   for a in _known_accounts.values()
                   if a.get("provider") == provider and a.get("label")
                   and a.get("host") in ("", local)]
    # 重啟後還沒收到 hello 前，先用持久化 registry 的標籤，
    # 不然本機列會先變空白標籤、學回標籤後 ID 又換一個
    candidates += [{"account": e["label"], "at": e.get("at", 0)}
                   for e in _account_registry().values()
                   if isinstance(e, dict)
                   and e.get("provider") == provider and e.get("label")
                   and e.get("host") in ("", local)]
    if not candidates:
        return ""
    return max(candidates, key=lambda x: x.get("at", 0))["account"]


def _quota():
    now = time.time()
    if _quota_cache["snap"] is None or now - _quota_cache["at"] > QUOTA_TTL:
        snap = collect_once()
        prev = {p["name"]: p for p in (_quota_cache["snap"] or {}).get("providers", [])}
        for provider in snap.get("providers", []):
            old = prev.get(provider["name"], {})
            wins = provider.get("windows") or [
                w for pool in provider.get("pools", [])
                for w in pool.get("windows", [])]
            has_data = any(isinstance(w, dict)
                           and w.get("remaining_pct") is not None
                           for w in wins)
            if not has_data and not provider.get("error"):
                # 端點回空/全 null 不是成功：標 error 走保留舊值，
                # 不然好好的百分比被 --/-- 蓋掉還假裝剛更新
                provider["error"] = "額度端點回了空資料"
            if provider.get("error") and not has_data and old:
                # PlanUsage/畫面都保留最後成功值並帶 error，不一次失敗就變空。
                for key in ("windows", "pools", "extras", "plan",
                            "reset_credits_available", "fetched_at"):
                    if old.get(key) not in (None, [], ""):
                        provider[key] = old[key]
            elif not provider.get("fetched_at"):
                provider["fetched_at"] = snap.get("fetched_at")
        _quota_cache["snap"] = snap
        _quota_cache["at"] = now
    return _quota_cache["snap"]


@app.get("/health")
def health():
    return {"ok": True}


# ---- PlanUsage 單帳號 API ----
# PlanUsage 一鍵換一個帳號、只有畫面上的帳號才抓：探索只回 metadata，
# 查詢只回被問的那個帳號；剩餘百分比依 5h/weekly 分窗，不合併。
_PLAN_USAGE_PROVIDERS = ("claude_code", "codex", "antigravity")
_known_accounts = {}  # identity key -> metadata（hello/hook/quota 學到）
_registry_cache = None


def _registry_path():
    return Path(os.environ.get(
        "TURMO_PLANUSAGE_REGISTRY",
        str(Path.home() / ".turmo" / "planusage-accounts.json")))


def _account_registry():
    """registry: 身分鍵 -> {id, provider, label, host, account_id, at}。

    舊版只存公開 ID 字串，讀到時就地升級成物件；metadata 跟 ID 一起
    持久化，collector 重啟後探索清單不必等各主機重新 hello 才有標籤，
    已勾選的列也不會因為還沒學回身分就變 404。"""
    global _registry_cache
    if _registry_cache is None:
        path = _registry_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _registry_cache = data if isinstance(data, dict) else {}
        except FileNotFoundError:
            _registry_cache = {}
        except Exception as e:
            # registry 壞了不要靜默變空、再被下一次 save 覆蓋掉：
            # 先備份起來並講出來，ID 才有機會救回
            print(f"警告：PlanUsage registry 讀不了（{e}），備份後重建",
                  flush=True)
            try:
                path.replace(path.with_suffix(
                    f".corrupt-{int(time.time())}.json"))
            except Exception:
                pass
            _registry_cache = {}
        for key, value in list(_registry_cache.items()):
            if isinstance(value, str):
                provider = key.split(":", 1)[0]
                label = key.split(":label:", 1)[1] \
                    if ":label:" in key else ""
                _registry_cache[key] = {
                    "id": value, "provider": provider,
                    "label": "" if label == provider else label,
                    "host": "", "account_id": "", "at": 0}
    return _registry_cache


def _save_registry():
    try:
        path = _registry_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_account_registry(),
                                  ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
    except Exception as e:
        # 寫不進去仍回本次 ID，但要講出來：不然重啟換 ID 查無此列
        print(f"警告：PlanUsage registry 寫不進去（{e}），"
              "重啟後帳號 ID 可能改變", flush=True)


def _identity_key(provider, label, account_id=""):
    return (f"{provider}:id:{account_id}" if account_id
            else f"{provider}:label:{label or provider}")


def _account_public_id(provider, label, account_id=""):
    """穩定不透明 ID，持久化在 collector；不由 label/host 直接衍生。

    ini 有填 account_id 時以它為身分鍵，改 label/換主機仍是同一列；
    沒填才退回 provider+label 首次出現時產生 ID（改 label 會是新列）。"""
    key = _identity_key(provider, label, account_id)
    registry = _account_registry()
    entry = registry.get(key)
    if not isinstance(entry, dict) or not entry.get("id"):
        entry = {"id": f"{provider}:{uuid.uuid4().hex[:12]}",
                 "provider": provider, "label": label or "",
                 "host": "", "account_id": account_id or "", "at": 0}
        registry[key] = entry
        _save_registry()
    return entry["id"]


def _epoch(value):
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _iso_utc(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace(
        "+00:00", "Z")


def _normalize_windows(windows):
    """正規化成 group 內的 5h/weekly 兩扇窗；缺窗補 null，不拿另一窗代替。"""
    groups = []
    by_key = {}
    for raw in windows or []:
        if not isinstance(raw, dict):
            continue
        label = {"five_hour": "5h", "seven_day": "weekly",
                 "week": "weekly"}.get(raw.get("label"), raw.get("label"))
        if label not in ("5h", "weekly"):
            continue
        group = raw.get("group")
        if group not in groups:
            groups.append(group)
        remaining = raw.get("remaining_pct")
        used = raw.get("used_pct")
        if remaining is None and used is not None:
            remaining = 100 - used
        if used is None and remaining is not None:
            used = 100 - remaining
        resets = raw.get("resets_at")
        if isinstance(resets, (int, float)):
            resets = _iso_utc(resets / 1000 if resets > 10_000_000_000 else resets)
        by_key[(group, label)] = {
            "group": group, "label": label, "used_pct": used,
            "remaining_pct": remaining,
            "window_seconds": raw.get("window_seconds") or
                              (18000 if label == "5h" else 604800),
            "resets_at": resets}
    if not groups:
        groups = [None]
    out = []
    for group in groups:
        for label in ("5h", "weekly"):
            out.append(by_key.get((group, label), {
                "group": group, "label": label, "used_pct": None,
                "remaining_pct": None,
                "window_seconds": 18000 if label == "5h" else 604800,
                "resets_at": None}))
    return out


def _local_account_id(provider):
    local = _local_host()
    candidates = [q for q in _quotas.get(provider, {}).values()
                  if q.get("account_id") and q.get("host") in ("", local)]
    candidates += [a for a in _known_accounts.values()
                   if a.get("provider") == provider and a.get("account_id")
                   and a.get("host") in ("", local)]
    candidates += [e for e in _account_registry().values()
                   if isinstance(e, dict)
                   and e.get("provider") == provider
                   and e.get("account_id")
                   and e.get("host") in ("", local)]
    if candidates:
        return max(candidates, key=lambda x: x.get("at", 0))["account_id"]
    return _derived_local_account_id(provider)


def _derived_local_account_id(provider):
    """本機這家登入身分的自動衍生 account_id，與 report.py 同算法。

    collector 重啟後還沒收到本機 hook 回報時，本機列靠這個跟其他
    主機同帳號的列收斂，不冒空白/重複列。原始識別不離開這台。"""
    home = Path.home()
    identity = ""
    try:
        if provider == "claude_code":
            config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
            path = (Path(config_dir) / ".claude.json" if config_dir
                    else home / ".claude.json")
            oauth = json.loads(path.read_text(
                encoding="utf-8-sig")).get("oauthAccount") or {}
            account = (oauth.get("accountUuid") or "").strip()
            org = (oauth.get("organizationUuid") or "").strip()
            identity = f"{account}\0{org}" if account else ""
        elif provider == "codex":
            tokens = json.loads((home / ".codex" / "auth.json").read_text(
                encoding="utf-8-sig")).get("tokens") or {}
            identity = (tokens.get("account_id") or "").strip()
        elif provider == "antigravity":
            active = json.loads(
                (home / ".gemini" / "google_accounts.json").read_text(
                    encoding="utf-8-sig")).get("active") or ""
            identity = active.strip().lower() or (
                home / ".gemini" / "google_account_id").read_text(
                    encoding="utf-8-sig").strip()
    except Exception:
        return ""
    if not identity:
        return ""
    digest = hashlib.sha256(
        f"{provider}\0{identity}".encode()).hexdigest()[:16]
    return f"auto-{digest}"


def _remember_account(provider, host, label, account_id, now, plan=None):
    if provider not in _PLAN_USAGE_PROVIDERS or not label:
        return
    if not account_id:
        # 已知這家這個 label 有 account_id 身分時，不要再建一列
        # label 身分的幽靈列（一般 hook 以前沒帶 account_id，
        # 探索清單就多一列永遠 stale 的同名帳號）
        for known in _known_accounts.values():
            if known.get("provider") == provider \
                    and known.get("label") == label \
                    and known.get("account_id"):
                account_id = known["account_id"]
                break
    key = _identity_key(provider, label, account_id)
    if account_id:
        # account_id 身分出現後，清掉舊 label 身分幽靈列（known 與
        # registry 都清，不然重啟又回來）。同主機同 provider 只有
        # 一個登入，所以同主機的舊列不論標籤寫什麼都是被取代的那列
        # ——同帳號異地、各地標籤不同時，舊標籤列不這樣清會永遠
        # stale 留在探索清單。別的主機的舊列不動：還沒升級回報前
        # 無從知道是不是同帳號。本機舊列 host 可能是空字串。
        hosts = {host, ""} if host == _local_host() else {host}
        ghosts = [k for k, known in _known_accounts.items()
                  if known.get("provider") == provider
                  and not known.get("account_id")
                  and (known.get("label") == label
                       or (host and known.get("host") in hosts))]
        registry = _account_registry()
        ghosts += [k for k, entry in registry.items()
                   if isinstance(entry, dict)
                   and entry.get("provider") == provider
                   and not entry.get("account_id")
                   and (entry.get("label") == label
                        or (host and entry.get("host") in hosts))]
        removed = False
        for ghost in set(ghosts):
            if ghost == key:
                continue
            _known_accounts.pop(ghost, None)
            entry = registry.pop(ghost, None)
            if entry is not None:
                removed = True
                # 身分升級（label 身分→account_id 身分）是同一個帳號：
                # 新身分繼承舊列的公開 ID，PlanUsage 已勾選的列
                # 不能因此 404（規範：id 持久、改身分寫法不換列）
                if key not in registry and entry.get("label") == label:
                    registry[key] = entry
        if removed:
            _save_registry()
    prev = _known_accounts.get(key, {})
    _known_accounts[key] = {"provider": provider, "host": host,
                            "label": label, "account_id": account_id,
                            "plan": plan if plan is not None
                            else prev.get("plan"),
                            "at": now}
    # metadata 跟公開 ID 一起持久化（只在真的變了才寫檔，
    # hook 每個事件都會呼叫這裡，不能每次都寫）
    registry = _account_registry()
    entry = registry.get(key)
    if not isinstance(entry, dict) or not entry.get("id"):
        _account_public_id(provider, label, account_id)
        entry = registry[key]
    changed = False
    fields = [("provider", provider), ("label", label),
              ("host", host), ("account_id", account_id or "")]
    if plan is not None:
        fields.append(("plan", plan))  # plan 也持久化，重啟不先變 null
    for field, value in fields:
        if entry.get(field) != value:
            entry[field] = value
            changed = True
    entry["at"] = now
    if changed:
        _save_registry()


def _plan_usage_records():
    """彙總本機收集與各主機回報，同一帳號只留最新一份。"""
    # 重啟後先從持久化 registry 還原已知帳號：遠端帳號在該主機
    # 下一次 hook 前也查得到（stale＋尚未收到額度資料），不是 404
    for key, entry in _account_registry().items():
        if isinstance(entry, dict) and entry.get("label") \
                and entry.get("provider") in _PLAN_USAGE_PROVIDERS:
            _known_accounts.setdefault(key, {
                "provider": entry["provider"],
                "host": entry.get("host", ""),
                "label": entry["label"],
                "account_id": entry.get("account_id", ""),
                "plan": entry.get("plan"),
                "at": entry.get("at", 0)})
    records = {}

    def put(record):
        if not record.get("label") and record.get("account_id"):
            # 空 label 不要蓋掉已知標籤（同 account_id 查 known/registry）
            for known in list(_known_accounts.values()) + \
                    list(_account_registry().values()):
                if isinstance(known, dict) \
                        and known.get("provider") == record["provider"] \
                        and known.get("account_id") == record["account_id"] \
                        and known.get("label"):
                    record["label"] = known["label"]
                    break
        record["id"] = _account_public_id(
            record["provider"], record["label"], record.get("account_id", ""))
        old = records.get(record["id"])
        if old is None or (record.get("fetched_epoch") or 0) >= \
                (old.get("fetched_epoch") or 0):
            records[record["id"]] = record

    snap = _quota()
    for provider in snap.get("providers", []):
        name = provider.get("name")
        if name not in _PLAN_USAGE_PROVIDERS:
            continue
        windows = provider.get("windows") or [
            w for pool in provider.get("pools", []) for w in pool.get("windows", [])]
        label = _local_account(name)
        account_id = _local_account_id(name)
        has_data = any(isinstance(w, dict)
                       and w.get("remaining_pct") is not None
                       for w in windows)
        if provider.get("error") and not has_data \
                and not label and not account_id:
            # 本機沒登入這家、也還不知道任何帳號身分：不要在探索
            # 清單冒一列空白標籤（遠端有同家帳號時還會變重複列）
            continue
        put({"provider": name, "kind": "usage",
             "label": label,
             "account_id": account_id,
             "plan": provider.get("plan"), "host": _local_host(),
             "windows": _normalize_windows(windows),
             "extras": provider.get("extras") or [],
             "credits": None,
             "reset_credits_available":
                 provider.get("reset_credits_available"),
             # 從未成功收集（error 又沒舊值）fetched_at 是 null，
             # 不能拿回應時間假裝剛更新
             "fetched_epoch": None if provider.get("error")
             and not has_data else _epoch(
                 provider.get("fetched_at") or snap.get("fetched_at")),
             "error": provider.get("error")})
    for provider, quotas in _quotas.items():
        if provider not in _PLAN_USAGE_PROVIDERS:
            continue
        for q in quotas.values():
            put({"provider": provider, "kind": "usage",
                 "label": q.get("account", ""),
                 "account_id": q.get("account_id", ""),
                 "plan": q.get("plan"), "host": q.get("host", ""),
                 "windows": _normalize_windows(q.get("windows")),
                 "extras": q.get("extras") or [], "credits": None,
                 "reset_credits_available": q.get("reset_credits_available"),
                 "fetched_epoch": q.get("fetched_at", q.get("at")),
                 "error": q.get("error")})
    for known in _known_accounts.values():
        public_id = _account_public_id(
            known["provider"], known["label"], known.get("account_id", ""))
        if public_id not in records:
            put({"provider": known["provider"], "kind": "usage",
                 "label": known["label"],
                 "account_id": known.get("account_id", ""),
                 "plan": known.get("plan"), "host": known.get("host", ""),
                 "windows": _normalize_windows([]), "extras": [],
                 "credits": None, "reset_credits_available": None,
                 "fetched_epoch": None, "error": "尚未收到額度資料"})
    # 同家已有具名帳號時，空白標籤列（多半是 collector 重啟後本機
    # 還沒收到 hook 回報、身分未知的本機收集）是重複列，藏起來；
    # 全家只剩空白列時保留，至少 PlanUsage 還選得到。
    labeled = {r["provider"] for r in records.values() if r["label"]}
    visible = [r for r in records.values()
               if r["label"] or r["provider"] not in labeled]
    order = {name: i for i, name in enumerate(_PLAN_USAGE_PROVIDERS)}
    return sorted(visible,
                  key=lambda r: (order.get(r["provider"], 99), r["label"]))


@app.get("/plan-usage/accounts")
@app.get("/agents/plan-usage/accounts")
def plan_usage_accounts(x_relay_token: str | None = Header(default=None)):
    _check(x_relay_token)
    return {"schema_version": 1, "accounts": [
        {"id": r["id"], "provider": r["provider"], "kind": r["kind"],
         "label": r["label"], "plan": r["plan"]}
        for r in _plan_usage_records()]}


@app.get("/plan-usage/accounts/{account_id:path}")
@app.get("/agents/plan-usage/accounts/{account_id:path}")
def plan_usage_account(account_id: str,
                       x_relay_token: str | None = Header(default=None)):
    _check(x_relay_token)
    record = next((r for r in _plan_usage_records()
                   if r["id"] == account_id), None)
    if record is None:
        raise HTTPException(404, "account not found")
    fetched = record.get("fetched_epoch")
    account = {k: record[k] for k in (
        "id", "provider", "kind", "label", "plan", "host", "windows",
        "extras", "credits", "reset_credits_available", "error")}
    account["fetched_at"] = _iso_utc(fetched)
    account["stale"] = fetched is None or time.time() - fetched > 900
    return {"schema_version": 1,
            "fetched_at": _iso_utc(time.time()), "account": account}


def _with_known_accounts(provider, quotas):
    """已知帳號併入 /state 的 quotas：桌牌 plan/標籤不能跟著額度
    百分比一起消失，但也不能另開一列 pct 空的同帳號列——client
    以 account_id/帳號對座位時會先對到空列，真的百分比反而變
    --%（Agy @Agent 100% 就是這樣會被吃掉）。對得到既有列
    （同 account_id、同標籤、或同主機的未命名列：同主機同家
    只有一個登入）就只補它缺的 account/plan；對不到才補一列
    pct 空的（額度回報逾 30 分鐘被濾掉的睡著座位靠這列）。"""
    quotas = [dict(q) for q in quotas]
    knowns = sorted(
        (k for k in _known_accounts.values()
         if k.get("provider") == provider and k.get("label")),
        key=lambda k: k.get("at", 0), reverse=True)
    for known in knowns:
        match = None
        for q in quotas:
            if (known.get("account_id")
                    and q.get("account_id") == known["account_id"]) \
                    or q.get("account") == known["label"] \
                    or (not q.get("account") and known.get("host")
                        and q.get("host") == known["host"]):
                match = q
                break
        if match is not None:
            if not match.get("account"):
                match["account"] = known["label"]
            if not match.get("plan") and known.get("plan"):
                match["plan"] = known["plan"]
            if not match.get("account_id") and known.get("account_id"):
                match["account_id"] = known["account_id"]
            continue
        quotas.append({"host": known.get("host", ""),
                       "account": known["label"],
                       "account_id": known.get("account_id", ""),
                       "plan": known.get("plan"), "pct": None,
                       "error": "尚未收到額度資料"})
    return quotas


@app.get("/state")
@app.get("/agents")
@app.get("/agents/state")
def state(x_relay_token: str | None = Header(default=None)):
    _check(x_relay_token)
    snap = _quota()
    statuses = all_status()
    providers = []
    for p in snap["providers"]:
        st = statuses.get(p["name"], {})
        wins = p.get("windows") or [w for pool in p.get("pools", [])
                                    for w in pool["windows"]]
        pcts = [w["remaining_pct"] for w in wins
                if w.get("remaining_pct") is not None]
        hs = _hook_state.get(p["name"])
        if hs:
            age = time.time() - hs["at"]
            # 狀態會逾期：waiting 10 分鐘沒回應 -> idle（翹班流程）；
            # working 不逾期（長任務正常，除非過勞死再說）
            limit = float("inf") if hs["status"] == "working" else 600
            if age < limit:
                st = {**st, "status": hs["status"], "task": hs["task"],
                      "last_active_sec": int(age)}
                if hs.get("subs"):
                    st["subs"] = [{"label": "sub", "active": True}] * hs["subs"]
            elif st.get("status") != "working":
                st = {**st, "status": "idle", "task": "閒置",
                      "last_active_sec": int(age)}
        seats = _seats(p["name"], st)
        if _hook_sessions.get(p["name"]):
            # 有 hook session 時彙總狀態跟座位走：waiting 逾期睡著後，
            # 檔案掃描（Agy process 活著=working）不能把彙總復活成
            # working，不然生產線顯示工作中、client 也永不自動關
            for wanted in ("working", "waiting"):
                hit = next((s for s in seats
                            if s.get("status") == wanted), None)
                if hit:
                    st = {**st, "status": wanted,
                          "task": hit.get("label", st.get("task", ""))}
                    break
            else:
                st = {**st, "status": "idle"}
        if seats and not seats[0].get("host"):
            # 檔案掃描的主工程師就是 collector 這台自己
            seats[0]["host"] = _local_host()
            if not seats[0].get("account"):
                seats[0]["account"] = _local_account(p["name"])
        quotas = [{"host": _local_host(), "place": _local_place,
                   "account": _local_account(p["name"]),
                   "account_id": _local_account_id(p["name"]),
                   "plan": p.get("plan"),
                   "tag": _local_host()[:1].upper(), "local": True,
                   "windows": wins,
                   "pct": min(pcts) if pcts else None,
                   # 抓不到時把原因帶出來，不要靜默變空（查 @Pro 沒% 查半天）
                   "error": p.get("error")}]
        for q in _quotas.get(p["name"], {}).values():
            if time.time() - q["at"] < 1800:  # 30 分鐘沒回報視為過期
                quotas.append(q)
        quotas = _with_known_accounts(p["name"], quotas)
        providers.append({"name": p["name"], "seats": seats,
                          "quotas": quotas,
                          "status": st.get("status", "idle"),
                          "task": st.get("task", ""),
                          "quota_pct": min(pcts) if pcts else None,
                          "subs": st.get("subs", []),
                          "last_active_sec": st.get("last_active_sec")})
    # fetched_at 是這次狀態回應的時間（右上角時鐘）；額度快照
    # 快取 5 分鐘，它的時間另外放 quota_fetched_at，別混用，
    # 不然狀態一直變、右上角時間卻停在上次抓額度那一刻
    return {"fetched_at": datetime.now(timezone.utc).isoformat(),
            "quota_fetched_at": snap["fetched_at"],
            "providers": providers, "handoff": None, "output": {}}


# ---- hooks 事件狀態（即時，檔案掃描兜底）----
_hook_state = {}  # provider -> {status, task, subs, at}（彙總，生產線用）
_hook_sessions = {}  # provider -> {session_id: {status, task, at, first_seen}}
_quotas = {}  # provider -> {host/account: {host, account, windows, at}}
_reported_accounts = {}  # provider -> {host, account, at}（init 招呼/任一回報）
_local_place = ""  # VM 自己的地點名，從本機 report.py 的回報學（place 欄位）


def _seats(name, st, now=None):
    """辦公室座位清單：有 hook session 就一人一張座位（依 session 出現
    先後，第一個是主工程師），不再把彙總狀態多算一個人；沒有 hook
    session 才用檔案掃描的彙總狀態當主工程師。sub 接在 session 後面。
    waiting 逾 10 分鐘轉 sleeping（在座位上睡著，不是空位；
    client 據此把睡太久的第一個移出、第二個升主工程師）；
    working 不逾期。"""
    now = time.time() if now is None else now
    sessions = sorted(_hook_sessions.get(name, {}).values(),
                      key=lambda ss: ss["first_seen"])
    if sessions:
        seats = []
        for i, ss in enumerate(sessions):
            age = int(now - ss["at"])
            status, task = ss["status"], ss["task"]
            if status == "waiting" and age > 600:
                status, task = "sleeping", "睡著了"
            host = ss.get("host", "")
            acct = ss.get("account", "")
            # 以帳號分，不以地點分；沒填帳號才退回位置代號
            tag = acct[:4] or ss.get("tag") or \
                (host[:1].upper() if host else "")
            seats.append({"label": f"{task}@{tag}" if tag else task,
                          "status": status, "host": host,
                          "place": ss.get("place", "") or
                          (_local_place if host in ("", _local_host())
                           else ""),
                          "account": acct,
                          "account_id": ss.get("account_id", ""),
                          "tag": ss.get("tag", ""),
                          "main": i == 0, "last_active_sec": age})
    else:
        seats = [{"label": st.get("task", ""), "place": _local_place,
                  "status": st.get("status", "idle"), "main": True,
                  "last_active_sec": st.get("last_active_sec") or 0}]
    seats += [{"label": s.get("label", "sub"), "status": "working"}
              for s in st.get("subs", []) if s.get("active")]
    return seats
TOOL_LABELS = {
    "Bash": "執行指令", "run_command": "執行指令", "shell": "執行指令",
    "exec_command": "執行指令",
    "Edit": "改 code", "edit_file": "改 code", "MultiEdit": "改 code",
    "replace_file_content": "改 code",
    "multi_replace_file_content": "改 code", "apply_patch": "改 code",
    "Write": "寫檔案", "write_file": "寫檔案",
    "write_to_file": "寫檔案", "create_file": "寫檔案",
    "Read": "讀檔案", "read_file": "讀檔案", "view_file": "讀檔案",
    "list_dir": "看目錄", "list_directory": "看目錄",
    "find_by_name": "找檔案", "find_file": "找檔案",
    "search_directory": "找檔案",
    "Grep": "搜尋", "Glob": "搜尋", "search": "搜尋",
    "grep_search": "搜尋",
    "Task": "派 sub", "Agent": "派 sub",
    "invoke_subagent": "派 sub", "start_subagent": "派 sub",
    "WebSearch": "查資料", "WebFetch": "查資料", "browser": "查資料",
    "search_web": "查資料", "read_url_content": "讀網頁",
    "TodoWrite": "排工作", "NotebookEdit": "改筆記",
    "update_plan": "排工作", "ask_question": "問你問題",
    "manage_task": "管理任務", "schedule": "排程中",
    "generate_image": "生圖中", "finish": "收尾中",
}


def _tool_label(provider, tool):
    """PreToolUse 的工具標籤：認得的翻成人話；Antigravity 認不得的
    一律「使用工具中」，不把陌生工具名直接丟上螢幕。其他兩家維持
    原本顯示工具名，方便看出新工具。"""
    if not isinstance(tool, str):
        tool = ""
    if tool in TOOL_LABELS:
        return TOOL_LABELS[tool]
    if tool.startswith("browser_"):
        return "操作瀏覽器"
    if provider == "antigravity":
        return "使用工具中"
    return tool[:10] if tool else "使用工具中"


def _apply_event(st, provider, event, tool, target):
    """把一個 hook 事件套到某個 session（或彙總）狀態上。"""
    NAMES = {"claude_code": "Claude", "codex": "Codex",
             "antigravity": "Antigravity"}
    # 狀態只看開始事件：SessionStart/Stop 與 Pre*。Post* 不改狀態，
    # 標籤停在最近一個 Pre*，直到下一輪推論或 Stop 才換。
    # 唯一例外是 PostCompact：壓縮完要從「壓縮上下文」回到推論。
    if event == "SessionStart":
        st.update(status="working", task="準備中")
    elif event in ("UserPromptSubmit", "PreInvocation"):
        st.update(status="working", task="工作中")
    elif event == "PreToolUse":
        if target:
            st["handoff_to"] = target
            st.update(status="working",
                      task=f"交付給 {NAMES.get(target, target)}")
        else:
            st.update(status="working", task=_tool_label(provider, tool))
    elif event == "SubagentStart":
        st["subs"] = st.get("subs", 0) + 1
    elif event in ("SubagentStop", "SubagentEnd"):
        # 有些來源把 subagent 結束叫 SubagentEnd；跟 SubagentStop
        # 一樣把 sub 座位收掉，不改主工程師目前的狀態標籤
        st["subs"] = max(0, st.get("subs", 0) - 1)
    elif event == "PreCompact":
        st.update(status="working", task="壓縮上下文")
    elif event == "PostCompact":
        st.update(status="working", task="工作中")
    elif event in ("PermissionRequest", "Interrupt"):
        st.pop("handoff_to", None)
        st.update(status="waiting", task="等你確認")
    elif event == "SessionEnd":
        st.pop("handoff_to", None)
        st.update(status="idle", task="閒置", subs=0)
    elif event in ("Stop", "Notification"):
        pending = st.get("handoff_to")
        other = _hook_state.get(pending or "", {})
        if pending and other.get("status") == "working":
            # 把工作交給別家了：等的是對方，不是使用者
            st.update(status="working",
                      task=f"等 {NAMES.get(pending, pending)} 回覆")
        else:
            st.pop("handoff_to", None)
            st.update(status="waiting", task="等你確認")


def _release_handoff_waiters(provider, now):
    """對方這一輪結束了（Stop／SessionEnd）：等它回覆的人把球拿回來。

    只清 handoff_to 不夠——「等 X 回覆」是 working，working 永不
    逾期，對方回來後自己又沒新事件的人會永遠卡在等回覆、也不
    會睡著。球回到手上就是等你確認，睡著計時從對方結束起算。
    對方還有別的 session 在工作就先不放；還在「交付給 X」（同步
    等 Bash 回來）的人只清交付標記、不改等你，他接下來還會工作。
    """
    sessions = _hook_sessions.get(provider, {})
    if any(ss.get("status") == "working" for ss in sessions.values()):
        return

    def release(st):
        if st.get("handoff_to") != provider:
            return
        st.pop("handoff_to", None)
        task = st.get("task") or ""
        if task.startswith("等 ") and task.endswith("回覆"):
            st.update(status="waiting", task="等你確認", at=now)

    for name, st in _hook_state.items():
        if name != provider:
            release(st)
    for name, ss_map in _hook_sessions.items():
        if name != provider:
            for ss in ss_map.values():
                release(ss)


def _end_session(provider, host, sid, now):
    """SessionEnd：把該 session 從座位移除，不要留一個假工程師。

    同一家還有其他 session 時，彙總狀態退回最近活動的那個；
    沒有 session 了才轉閒置。等它回覆的人一併放行（見
    _release_handoff_waiters），不要卡在等回覆。
    """
    sessions = _hook_sessions.setdefault(provider, {})
    if sid:
        sessions.pop(f"{host}:{sid}", None)
        sessions.pop(sid, None)  # 舊版未帶 host 的 key
    st = _hook_state.setdefault(provider, {"status": "idle", "task": "閒置",
                                           "subs": 0, "at": now})
    if sessions:
        latest = max(sessions.values(), key=lambda ss: ss.get("at", 0))
        st.update(status=latest.get("status", "idle"),
                  task=latest.get("task", "閒置"),
                  subs=latest.get("subs", 0),
                  at=latest.get("at", now))
        if latest.get("handoff_to"):
            st["handoff_to"] = latest["handoff_to"]
        else:
            st.pop("handoff_to", None)
        _release_handoff_waiters(provider, now)
        return
    st.pop("handoff_to", None)
    st.update(status="idle", task="閒置", subs=0, at=now)
    _release_handoff_waiters(provider, now)


def _apply_quota(provider, host, account, tag, data, now, place=""):
    """各主機 report.py 回報的額度。quota 可為新版物件或舊版 windows list。

    抓不到時 report.py 送 quota_error：原因存進 error，舊 windows 與
    fetched_at 保留（不要一次失敗就讓畫面沒%，也不要假裝剛更新）。"""
    account_id = (data.get("account_id") or "")[:64]
    key = f"{host}/{account_id or account}"
    store = _quotas.setdefault(provider, {})
    if account_id:
        # 同主機舊版 report 用標籤當 key 的額度紀錄已被 account_id
        # 那筆取代；不清掉，探索清單會多一列舊標籤的 stale 列，
        # 要等 collector 重啟才消失
        for old_key in [k for k, q in store.items()
                        if q.get("host") == host
                        and not q.get("account_id")]:
            store.pop(old_key, None)
    prev = store.get(key, {})
    quota = data.get("quota")
    if quota:
        if isinstance(quota, list):  # 舊版 report.py
            quota = {"windows": quota}
        wins = quota.get("windows") or []
        pcts = [w["remaining_pct"] for w in wins
                if isinstance(w, dict) and w.get("remaining_pct") is not None]
        if not pcts:
            # 全 null/空 windows 不是成功：保留舊值+error，
            # 不要蓋掉好資料還把 fetched_at 刷成現在
            data = {**data, "quota": None,
                    "quota_error": "額度端點回了空資料"}
            _apply_quota(provider, host, account, tag, data, now, place)
            return
        if account:
            _remember_account(provider, host, account, account_id, now,
                              plan=quota.get("plan"))
        store[key] = {"host": host, "place": place or prev.get("place", ""),
                      "account": account or prev.get("account", ""),
                      "account_id": account_id, "tag": tag,
                      "windows": wins, "extras": quota.get("extras") or [],
                      "plan": quota.get("plan"),
                      "reset_credits_available":
                          quota.get("reset_credits_available"),
                      "pct": min(pcts) if pcts else None,
                      "error": None, "at": now, "fetched_at": now}
    elif data.get("quota_error"):
        store[key] = {"host": host, "place": place or prev.get("place", ""),
                      "account": account or prev.get("account", ""),
                      "account_id": account_id, "tag": tag,
                      "windows": prev.get("windows", []),
                      "extras": prev.get("extras", []),
                      "plan": prev.get("plan"),
                      "reset_credits_available":
                          prev.get("reset_credits_available"),
                      "pct": prev.get("pct"),
                      "error": str(data["quota_error"])[:200],
                      "at": now, "fetched_at": prev.get("fetched_at")}


@app.post("/hook")
@app.post("/agents/hook")
async def hook(req: Request):
    # 本機（VM 自己的 hooks / Tunnel 轉入）免 token；區網其他主機
    # 直連要帶 relay token。Tunnel 路徑由 Access service token 把關。
    if (RELAY_TOKEN and req.client and req.client.host != "127.0.0.1"
            and req.headers.get("x-relay-token") != RELAY_TOKEN):
        raise HTTPException(401, "bad relay token")
    data = await req.json()
    provider, event, tool = (data.get("provider"), data.get("event", ""),
                             data.get("tool", ""))
    target = data.get("target", "")
    now = time.time()
    host = (data.get("host") or "")[:16]
    place = (data.get("place") or "")[:16]
    if place and (host == _local_host() or (req.client
            and req.client.host in ("127.0.0.1", "::1"))):
        # 本機回報的地點就是 collector 這台的地點；VM 的 report.py
        # 走 Tunnel 回報時來源 IP 不是 loopback，要靠 host 認本機。
        # 遠端主機的 place 只進它自己的座位/額度，不冒充本機
        global _local_place
        _local_place = place
    account = (data.get("account") or "")[:16]
    account_id = (data.get("account_id") or "")[:64]
    if provider and account:
        _reported_accounts[provider] = {"host": host, "place": place,
                                        "account": account, "at": now}
        _remember_account(provider, host, account, account_id, now)
    if event == "Hello":
        # init 招呼：只學帳號名，不動任何狀態（不然閒置的人會被叫醒）
        return {"ok": True}
    if event == "Quota" and provider:
        # 額度回報只更新額度，不刷新狀態計時（不然等你的人
        # 每 5 分鐘被額度回報續命、永遠不睡著）
        _apply_quota(provider, host, account,
                     (data.get("tag") or "")[:4], data, now, place)
        return {"ok": True}
    if event == "SessionEnd" and provider:
        _end_session(provider, host, data.get("session", ""), now)
        return {"ok": True}
    if isinstance(event, str) and event.startswith("Post") \
            and event != "PostCompact":
        # Post* 只供 hook log 除錯，不刷新狀態或計時；畫面看 Pre* 就好
        return {"ok": True}
    # 彙總狀態（生產線與 provider 狀態用）：最後一個事件說了算
    st = _hook_state.setdefault(provider, {"status": "idle", "task": "閒置",
                                           "subs": 0, "at": 0})
    _apply_event(st, provider, event, tool, target)
    st["at"] = now
    # 每個 session 各記各的（辦公室座位用）：互不覆蓋，
    # first_seen 決定座位先後與主工程師是誰
    sid = data.get("session", "")
    if sid and provider:
        ss = _hook_sessions.setdefault(provider, {}).setdefault(
            f"{host}:{sid}", {"status": "idle", "task": "閒置", "subs": 0,
                              "host": host, "place": place,
                              "account": account,
                              "account_id": account_id,
                              "tag": (data.get("tag") or "")[:4],
                              "at": now, "first_seen": now})
        ss.update(host=host, place=place or ss.get("place", ""),
                  account=account, account_id=account_id,
                  tag=(data.get("tag") or "")[:4])
        _apply_event(ss, provider, event, tool, target)
        ss["at"] = now
    if event == "Stop" and provider:
        _release_handoff_waiters(provider, now)
    return {"ok": True}
