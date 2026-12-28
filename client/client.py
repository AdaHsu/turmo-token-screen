"""生產線真資料 client（Windows PC 用）。

  uv run python client/client.py            # 抓 VM /state，送畫面到螢幕，持續更新
  uv run python client/client.py --preview  # 只存 client-preview.png
執行中在 console 輸入 snapshot + Enter：把目前畫面存成 PNG
（正向圖，不用拍照）；snapshot <路徑> 可指定存檔路徑。
輸入 off / on 可手動關閉／開啟顯示；全員閒置或睡著滿
[display] auto_off_minutes（預設 10，0=停用）也會自動關閉，
有人開始工作或變成等你時自動亮回來。手動 off 後舊工作
不喚醒，但有新工作進來會自動亮。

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


def _float(value, default, name=""):
    # 行尾註解（auto_off_minutes = 0 # 停用）configparser 不剝，先剝掉；
    # 還是解析不了就印警告，不要靜默退回預設值讓停用失效
    if isinstance(value, str):
        value = value.split("#", 1)[0].split(";", 1)[0].strip()
    try:
        return float(value)
    except (TypeError, ValueError):
        print(f"警告：{name or '設定'} 的值 {value!r} 看不懂，"
              f"先用預設 {default:g}", flush=True)
        return default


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
        "auto_off_minutes": _float(office.get("auto_off_minutes", "10"), 10,
                                   "auto_off_minutes"),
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


def office_is_quiet(state):
    """整個辦公室是否安靜：沒人工作、沒人剛等你。

    waiting 滿 10 分鐘會變 sleeping，所以睡著後才開始算安靜；
    額度與時鐘變化不算動靜。抓不到狀態（None）不算安靜。"""
    if not state or not state.get("providers"):
        return False
    for provider in state["providers"]:
        seats = provider.get("seats") or []
        # 有 seats 時以 seats 為準：彙總 status 是檔案掃描兜底，
        # Agy 等輸入時 process 還活著、彙總會翻回 working，
        # 但座位上的人明明睡著了——看彙總就永遠不自動關
        if not seats and provider.get("status") in ("working", "waiting"):
            return False
        for seat in seats:
            if seat.get("status") in ("working", "waiting"):
                return False
        if any(sub.get("active") for sub in provider.get("subs") or []):
            return False
    return True


def active_work(state):
    """目前正在工作/等你的座位集合，(provider, 座位序, 狀態)。

    手動 off 時記下這份名單當基準：名單裡的舊工作繼續做不喚醒，
    之後新出現的（新座位、閒置轉工作、等你轉工作）算新工作，要亮。"""
    keys = set()
    if not state or not state.get("providers"):
        return keys
    for provider in state["providers"]:
        name = provider.get("name", "")
        seats = provider.get("seats") or []
        if not seats and provider.get("status") in ("working", "waiting"):
            keys.add((name, -1, provider["status"]))
        for i, seat in enumerate(seats):
            if seat.get("status") in ("working", "waiting"):
                keys.add((name, i, seat["status"]))
        for j, sub in enumerate(provider.get("subs") or []):
            if sub.get("active"):
                keys.add((name, f"sub{j}", "working"))
    return keys


class DisplayPower:
    """顯示電源狀態：手動 off 後舊工作不喚醒、新工作喚醒；
    自動關只看辦公室安靜多久。"""

    def __init__(self, auto_off_minutes=10):
        self.auto_off_sec = max(0, auto_off_minutes) * 60
        self.manual_off = False
        self.is_off = False
        self.quiet_since = None
        self._active = set()       # 最近一次看到的工作名單
        self._off_baseline = None  # 手動 off 當下的工作名單

    def command(self, name, now):
        if name == "off":
            self.manual_off = True
            self._off_baseline = set(self._active)
        elif name == "on":
            self.manual_off = False
            self._off_baseline = None
            self.quiet_since = now  # 手動開燈後重新計安靜時間，不立刻又關
        return self.manual_off

    def update(self, state, now):
        """回傳目前應否關閉顯示。"""
        if state:
            self._active = active_work(state)
        if self.manual_off:
            if self._off_baseline is None:
                self._off_baseline = set(self._active)
            if self._active - self._off_baseline:
                # 有新工作進來：手動關也亮（舊的不管了）
                self.manual_off = False
                self._off_baseline = None
                self.quiet_since = None
                self.is_off = False
                return False
            self.is_off = True
            return True
        if not office_is_quiet(state):
            self.quiet_since = None
            self.is_off = False
            return False
        if self.quiet_since is None:
            self.quiet_since = now
        self.is_off = bool(self.auto_off_sec and
                           now - self.quiet_since >= self.auto_off_sec)
        return self.is_off


def handle_commands(commands, frame, power, now=None, screen_off=None):
    """處理 snapshot / off / on。

    off/on 的結果訊息由主迴圈在真的切換背光時印一次；這裡只在
    已經是該狀態時回一句，避免指令處理與狀態切換各印一次。"""
    now = time.time() if now is None else now
    changed = False
    while True:
        try:
            line = commands.get_nowait()
        except queue.Empty:
            return changed
        if not line:
            continue
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        if cmd in ("off", "on"):
            was_manual = power.manual_off
            power.command(cmd, now)
            changed = True
            if screen_off is not None and screen_off == (cmd == "off"):
                if cmd == "off" and not was_manual:
                    # 本來是自動關，現在變手動關：舊工作不喚醒，要講清楚
                    print("顯示已改為手動關閉（舊工作不喚醒，有新工作會自動亮）",
                          flush=True)
                else:
                    print("顯示已經關閉（輸入 on 開啟）" if cmd == "off"
                          else "顯示已經開啟", flush=True)
        elif cmd in ("snapshot", "s"):
            if frame is None:
                print("snapshot：還沒有畫面可截", flush=True)
            else:
                try:
                    path = save_snapshot(
                        frame, parts[1] if len(parts) > 1 else "")
                    print(f"snapshot 已存：{path}", flush=True)
                except Exception as e:
                    print(f"snapshot 失敗：{e}", flush=True)
        else:
            print(f"不認識的指令：{line}（snapshot 截圖、off 關閉、on 開啟）",
                  flush=True)


# 舊名稱保留給既有測試/外部呼叫
def handle_snapshot_commands(commands, frame):
    handle_commands(commands, frame, DisplayPower(0))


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
    power = DisplayPower(cfg.get("auto_off_minutes", 10))
    print("送畫面中，輸入 snapshot 截圖、off 關閉顯示、on 開啟顯示，"
          "Ctrl+C 結束", flush=True)
    if power.auto_off_sec:
        print(f"全員閒置/睡著滿 {cfg.get('auto_off_minutes', 10):g} "
              "分鐘自動關閉顯示", flush=True)
    tick, last_fetch = 0, 0.0
    fetch_failures = 0
    latest_frame = None
    screen_off = False
    try:
        while True:
            handle_commands(commands, latest_frame, power,
                            screen_off=screen_off)
            if time.time() - last_fetch >= FETCH_SEC:
                try:
                    state = fetch(cfg)
                    last_error = ""
                    fetch_failures = 0
                except Exception as e:
                    last_error = str(e)
                    fetch_failures += 1
                    print("抓狀態失敗：", e, flush=True)
                last_fetch = time.time()
            # 連續抓不到就不要拿舊 state 無限期判讀：自動關著時
            # collector 掛了會永遠黑著像壞掉，舊 state 是 working
            # 則永遠亮著凍結。3 次失敗（約 15 秒）後改顯示錯誤畫面，
            # 自動關也跟著亮回來（手動 off 不受影響）
            if state is None or fetch_failures >= 3:
                latest_frame = error_frame(last_error, office=args.office)
                should_off = power.update(None, time.time())
            else:
                latest_frame = render_frame(state, tick, cfg, args.office)
                should_off = power.update(state, time.time())
                tick += 1
            if should_off and not screen_off:
                scr.turn_off()
                screen_off = True
                print("顯示已手動關閉（舊工作不喚醒，有新工作會自動亮）"
                      if power.manual_off else
                      "辦公室安靜太久，顯示自動關閉"
                      "（有人工作/等你時自動開啟）", flush=True)
            elif not should_off:
                if screen_off:
                    scr.turn_on()
                    screen_off = False
                    print("顯示已開啟", flush=True)
                scr.show(display_frame(latest_frame, cfg, args.office))
            handle_commands(commands, latest_frame, power,
                            screen_off=screen_off)
            time.sleep(1 if state is None or screen_off else 0.22)
    except KeyboardInterrupt:
        # 結束前送最後一幀：全員下班（關著也要亮回來送）
        try:
            if state is None:
                raise RuntimeError("no state")
            scr.turn_on()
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
