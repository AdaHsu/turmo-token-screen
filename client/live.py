"""生產線真資料 client（Windows PC 用）。

  uv run python client/live.py            # 抓 VM /state，送畫面到螢幕，持續更新
  uv run python client/live.py --preview  # 只存 live-preview.png

設定讀同目錄 config.ini：
  [vm]
  url = http://<vm-ip>:8765/state
  relay_token = <VM 上產生的 token>
走 Tunnel 時 url 換 https 網域，並填 cf_access_client_id/secret。
每 5 秒抓一次狀態，畫面動畫 tick 每幀推進；抓不到就保留最後一幀。
"""
import argparse
import configparser
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from production import render_production  # noqa: E402

FETCH_SEC = 5


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    # config 搜尋順序：作業目錄 -> 程式檔所在目錄 -> client/ 子目錄
    exe = Path(sys.executable) if getattr(sys, "frozen", False) \
        else Path(__file__)
    # 設定檔名跟執行檔走：turmo-client.exe -> turmo-client.ini，找不到才 config.ini
    names = [exe.with_suffix(".ini").name, "config.ini"]
    cands = [d / n for n in names
             for d in (Path.cwd(), exe.parent, Path.cwd() / "client",
                       Path(__file__).parent)]
    for cand in cands:
        if cand.exists():
            print(f"設定檔：{cand}")
            cfg.read(cand, encoding="utf-8-sig")
            break
    vm = cfg["vm"] if cfg.has_section("vm") else {}
    office = cfg["display"] if cfg.has_section("display") else (cfg["office"] if cfg.has_section("office") else {})
    return {
        "url": os.environ.get("VM_URL", vm.get("url", "")),
        "cf_id": os.environ.get("CF_ACCESS_CLIENT_ID",
                                vm.get("cf_access_client_id", "")),
        "cf_secret": os.environ.get("CF_ACCESS_CLIENT_SECRET",
                                    vm.get("cf_access_client_secret", "")),
        "relay_token": os.environ.get("RELAY_TOKEN", vm.get("relay_token", "")),
        "office_main": office.get("main", "claude_code"),
        "office_subs": (office.get("sub1", "codex"), office.get("sub2", "antigravity")),
        "flipped": office.get("orientation", "normal").strip().lower() == "flipped",
        "mode": office.get("mode", "production").strip().lower(),
    }


def fetch(cfg: dict) -> dict:
    headers = {"X-Relay-Token": cfg["relay_token"],
               "User-Agent": "turmo-client/0.2"}
    if cfg["cf_id"]:
        headers["CF-Access-Client-Id"] = cfg["cf_id"]
        headers["CF-Access-Client-Secret"] = cfg["cf_secret"]
    req = urllib.request.Request(cfg["url"], headers=headers)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--office", action="store_true", help="橫式辦公室模式（螢幕轉橫放）")
    args = ap.parse_args()
    cfg = load_config()
    if args.office:
        cfg["mode"] = "office"
    args.office = cfg.get("mode") == "office"
    if not cfg["url"]:
        print("config.ini 沒填 url，照 config.example.ini 複製一份填好")
        return
    print(f"連線目標：{cfg['url']}")
    try:
        state = fetch(cfg)
    except Exception as e:
        print(f"連線失敗：{e}")
        print("檢查：VM collector 有沒有跑（systemctl status turmo-collector）、"
              "config.ini url 對不對、走 Tunnel 時 Access token 填了沒")
        return
    if args.preview:
        out = Path(__file__).parent / "live-preview.png"
        if args.office:
            from office import render_office
            render_office(state, 0, main=cfg.get("office_main", "claude_code"), subs_order=cfg.get("office_subs", ("codex", "antigravity"))).save(out)
        else:
            render_production(state, 0).save(out)
        print("saved", out)
        return
    from screen import Screen
    scr = Screen()
    print("送畫面中，Ctrl+C 結束")
    tick, last_fetch = 0, time.time()
    try:
        while True:
            if time.time() - last_fetch >= FETCH_SEC:
                try:
                    state = fetch(cfg)
                except Exception as e:
                    print("抓狀態失敗，保留最後一幀：", e)
                last_fetch = time.time()
            if args.office:
                from office import render_office
                frame = render_office(state, tick, main=cfg.get("office_main", "claude_code"), subs_order=cfg.get("office_subs", ("codex", "antigravity"))).rotate(90 if cfg.get("flipped") else -90, expand=True)
            else:
                frame = render_production(state, tick)
                if cfg.get("flipped"):
                    frame = frame.rotate(180)
            scr.show(frame)
            tick += 1
            time.sleep(0.22)
    except KeyboardInterrupt:
        # 結束前送最後一幀：全員下班
        try:
            off = {"fetched_at": state.get("fetched_at"),
                   "providers": [{**p, "status": "idle", "task": "下班了",
                                  "subs": [], "seats": [], "last_active_sec": 99999}
                                 for p in state["providers"]]}
            if args.office:
                from office import render_office
                frame = render_office(off, tick, main=cfg.get("office_main", "claude_code"), subs_order=cfg.get("office_subs", ("codex", "antigravity"))).rotate(90 if cfg.get("flipped") else -90, expand=True)
            else:
                frame = render_production(off, tick)
                if cfg.get("flipped"):
                    frame = frame.rotate(180)
            scr.show(frame)
        except Exception:
            pass
        print("全員下班，結束")


if __name__ == "__main__":
    main()
