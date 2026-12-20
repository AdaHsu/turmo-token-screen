"""VM 端收集器：每 5 分鐘抓三家，寫 latest.json 並追加歷史。
對外提供 JSON 的 server 另起（見 server.py），經 Cloudflare Tunnel + Access。"""
import json
import time
from pathlib import Path

from parsers import fetch_antigravity, fetch_claude_code, fetch_codex
from schema import snapshot

DATA = Path(__file__).parent / "data"
INTERVAL = 300  # 未公開端點限流，至少 5 分鐘


def collect_once() -> dict:
    providers = []
    for fetch in (fetch_claude_code, fetch_codex, fetch_antigravity):
        try:
            providers.append(fetch())
        except Exception as e:  # 單家失敗只灰一區
            from schema import Provider
            providers.append(Provider(fetch.__name__, "error", error=str(e)))
    snap = snapshot(providers)
    DATA.mkdir(exist_ok=True)
    (DATA / "latest.json").write_text(json.dumps(snap, ensure_ascii=False, indent=2))
    with open(DATA / "history.jsonl", "a") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")
    return snap


if __name__ == "__main__":
    while True:
        collect_once()
        time.sleep(INTERVAL)


def production_state() -> dict:
    """生產線 client 用：額度 + 狀態合併。"""
    from status import all_status
    snap = collect_once()
    statuses = all_status()
    providers = []
    for p in snap["providers"]:
        st = statuses.get(p["name"], {})
        quota = None
        wins = p.get("windows") or [w for pool in p.get("pools", [])
                                    for w in pool["windows"]]
        pcts = [w["remaining_pct"] for w in wins
                if w.get("remaining_pct") is not None]
        if pcts:
            quota = min(pcts)
        providers.append({"name": p["name"], "status": st.get("status", "idle"),
                          "task": st.get("task", ""), "quota_pct": quota,
                          "subs": st.get("subs", [])})
    return {"fetched_at": snap["fetched_at"], "providers": providers,
            "handoff": None, "output": {}}
