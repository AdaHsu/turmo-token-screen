"""生產線真資料 client（Windows PC 用）。

  uv run python client/client.py            # 抓 VM /state，送畫面到螢幕，持續更新
  uv run python client/client.py --preview  # 只存 client-preview.png
執行中在 console 輸入 snapshot + Enter：把目前畫面存成 PNG
（正向圖，不用拍照）；snapshot <路徑> 可指定存檔路徑。

設定讀同目錄 config.ini：
  [vm]
  url = http://<vm-ip>:8765/state
  relay_token = <VM 上產生的 token>
走 Tunnel 時 url 換 https 網域，並填 cf_access_client_id/secret。
每 5 秒抓一次狀態，畫面動畫 tick 每幀推進；抓不到就保留最後一幀。
"""
import argparse
print("turmo-client 啟動中...", flush=True)
import configparser
from datetime import datetime
import json
import os
import queue
import sys
import threading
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
            print(f"設定檔：{cand}", flush=True)
            cfg.read(cand, encoding="utf-8-sig")
            break
    else:
        print("找不到設定檔（找過作業目錄、程式目錄、client/ 的 "
              "turmo-client.ini / config.ini）", flush=True)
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


def error_frame(msg, office=False):
    """連不上 collector 時的畫面：顯示原因，持續重試，不黑畫面。"""
    from PIL import Image, ImageDraw
    from production import _font
    w, h = (480, 320) if office else (320, 480)
    img = Image.new("RGB", (w, h), (24, 24, 32))
    d = ImageDraw.Draw(img)
    d.text((20, 30), "連不上 collector", font=_font(28), fill=(240, 228, 66))
    y = 90
    for line in str(msg).splitlines() or [""]:
        d.text((20, y), line[:28], font=_font(20), fill=(235, 235, 235))
        y += 30
    d.text((20, h - 50), "檢查 config.ini 的 url 與 token",
           font=_font(18), fill=(170, 170, 180))
    return img


def render_frame(state, tick, cfg, office):
    """畫目前這一幀的正向圖（snapshot 存這張，不存旋轉後的送螢幕版）。"""
    if office:
        from office import render_office
        return render_office(
            state, tick, main=cfg.get("office_main", "claude_code"),
            subs_order=cfg.get("office_subs", ("codex", "antigravity")))
    return render_production(state, tick)


def display_frame(frame, cfg, office):
    """正向圖轉成 USB 螢幕實際收到的方向。"""
    if office:
        return frame.rotate(90 if cfg.get("flipped") else -90, expand=True)
    if cfg.get("flipped"):
        return frame.rotate(180)
    return frame


def _snapshot_target(raw_path=""):
    name = f"turmo-snapshot-{datetime.now():%Y%m%d-%H%M%S}.png"
    raw = (raw_path or "").strip().strip('"').strip("'")
    if not raw:
        path = Path.cwd() / name
    else:
        expanded = os.path.expandvars(raw)
        is_dir = expanded.endswith(("/", "\\"))
        path = Path(expanded).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if is_dir or path.is_dir():
            path = path / name
    if path.exists():
        stem, suffix = path.stem, path.suffix or ".png"
        for i in range(2, 1000):
            cand = path.with_name(f"{stem}-{i}{suffix}")
            if not cand.exists():
                return cand
    return path


def save_snapshot(frame, raw_path=""):
    path = _snapshot_target(raw_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.save(path)
    return path


def _stdin_commands(commands):
    try:
        for line in sys.stdin:
            commands.put(line.strip())
    except Exception:
        pass


def handle_snapshot_commands(commands, frame):
    while True:
        try:
            line = commands.get_nowait()
        except queue.Empty:
            return
        if not line:
            continue
        parts = line.split(maxsplit=1)
        if parts[0].lower() not in ("snapshot", "s"):
            print(f"不認識的指令：{line}（截圖請輸入 snapshot）", flush=True)
        elif frame is None:
            print("snapshot：還沒有畫面可截", flush=True)
        else:
            try:
                path = save_snapshot(frame, parts[1] if len(parts) > 1 else "")
                print(f"snapshot 已存：{path}", flush=True)
            except Exception as e:
                print(f"snapshot 失敗：{e}", flush=True)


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
        print("config.ini 沒填 url，照 config.example.ini 複製一份填好", flush=True)
        return
    print(f"連線目標：{cfg['url']}", flush=True)
    state, last_error = None, ""
    try:
        state = fetch(cfg)
    except Exception as e:
        last_error = str(e)
        print(f"連線失敗：{e}（螢幕顯示錯誤畫面，持續重試）", flush=True)
        print("檢查：VM collector 有沒有跑、config.ini url 對不對、"
              "走 Tunnel 時 Access token 填了沒")
    if args.preview:
        if state is None:
            return
        out = Path(__file__).parent / "client-preview.png"
        render_frame(state, 0, cfg, args.office).save(out)
        print("saved", out, flush=True)
        return
    from screen import Screen
    scr = Screen()
    commands = queue.Queue()
    threading.Thread(target=_stdin_commands, args=(commands,),
                     daemon=True).start()
    print("送畫面中，輸入 snapshot + Enter 截目前畫面，Ctrl+C 結束",
          flush=True)
    tick, last_fetch = 0, 0.0
    latest_frame = None
    try:
        while True:
            handle_snapshot_commands(commands, latest_frame)
            if time.time() - last_fetch >= FETCH_SEC:
                try:
                    state = fetch(cfg)
                    last_error = ""
                except Exception as e:
                    last_error = str(e)
                    print("抓狀態失敗：", e, flush=True)
                last_fetch = time.time()
            if state is None:
                latest_frame = error_frame(last_error, office=args.office)
                scr.show(display_frame(latest_frame, cfg, args.office))
                handle_snapshot_commands(commands, latest_frame)
                time.sleep(1)
                continue
            latest_frame = render_frame(state, tick, cfg, args.office)
            scr.show(display_frame(latest_frame, cfg, args.office))
            handle_snapshot_commands(commands, latest_frame)
            tick += 1
            time.sleep(0.22)
    except KeyboardInterrupt:
        # 結束前送最後一幀：全員下班
        try:
            if state is None:
                raise RuntimeError("no state")
            off = {"fetched_at": state.get("fetched_at"),
                   "providers": [{**p, "status": "idle", "task": "下班了",
                                  "subs": [], "seats": [], "last_active_sec": 99999}
                                 for p in state["providers"]]}
            frame = render_frame(off, tick, cfg, args.office)
            scr.show(display_frame(frame, cfg, args.office))
        except Exception:
            pass
        print("全員下班，結束", flush=True)


if __name__ == "__main__":
    main()
