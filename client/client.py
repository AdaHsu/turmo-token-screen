"""隨身 client：家裡/辦公室 PC 通用，免安裝、不存 AI 憑證。
連 VM（Cloudflare Tunnel + Access service token + 中繼 token 雙層驗證）
拿 JSON → 畫 320×480 → 推到 TURMO USB 螢幕。
設定讀同目錄 config.ini（見 config.example.ini），環境變數可覆寫。
送畫面協定依螢幕 revision（Turing 3.5" Rev A 系，USB ID 1a86:5722）；
--preview 只存 PNG 不送畫面，先驗版面。"""
import argparse
import configparser
import json
import os
import time
import urllib.request
from pathlib import Path

from render import render

REFRESH = 60


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(Path(__file__).parent / "config.ini", encoding="utf-8-sig")
    vm = cfg["vm"] if cfg.has_section("vm") else {}
    return {
        "url": os.environ.get("VM_URL", vm.get("url", "")),
        "cf_id": os.environ.get("CF_ACCESS_CLIENT_ID", vm.get("cf_access_client_id", "")),
        "cf_secret": os.environ.get("CF_ACCESS_CLIENT_SECRET", vm.get("cf_access_client_secret", "")),
        "relay_token": os.environ.get("RELAY_TOKEN", vm.get("relay_token", "")),
    }


def fetch(cfg: dict) -> dict:
    req = urllib.request.Request(cfg["url"], headers={
        "CF-Access-Client-Id": cfg["cf_id"],
        "CF-Access-Client-Secret": cfg["cf_secret"],
        "X-Relay-Token": cfg["relay_token"],
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


_screen = None


def push_to_screen(image):
    """送圖到 USB 螢幕（screen.py，Rev A 系協定，實機驗證中）。"""
    global _screen
    if _screen is None:
        from screen import Screen
        _screen = Screen()
    _screen.show(image)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true", help="只存 preview.png")
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    while True:
        try:
            img = render(fetch(cfg))
            if args.preview:
                img.save(Path(__file__).parent / "preview.png")
                print("saved preview.png")
            else:
                push_to_screen(img)
        except Exception as e:
            print("refresh failed:", e)  # 保留上一幀，不假裝即時
        if args.once:
            break
        time.sleep(REFRESH)


if __name__ == "__main__":
    main()
