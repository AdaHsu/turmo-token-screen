#!/usr/bin/env python3
"""三家 agent 共用 hook：讀 stdin 事件 JSON，POST 到 collector /hook。
永遠快速回 allow、不擋事；只送事件類型與工具名，不送 prompt 內容。
用法（設定檔裡）：report.py claude_code|codex|antigravity"""
import configparser
import json
import socket
import sys
import urllib.request
from pathlib import Path


def _cfg():
    """跨主機回報設定 ~/.turmo-report.ini：
    [collector] url / host / relay_token / cf_access_client_id /
    cf_access_client_secret。沒設定檔 = 本機 collector（VM 現況）。"""
    c = configparser.ConfigParser()
    c.read(Path.home() / ".turmo-report.ini", encoding="utf-8-sig")
    g = lambda k, d="": c.get("collector", k, fallback=d).strip()
    return {"url": g("url", "http://127.0.0.1:8765/hook"),
            "host": g("host", socket.gethostname()),
            "relay_token": g("relay_token"),
            "cf_id": g("cf_access_client_id"),
            "cf_secret": g("cf_access_client_secret")}


def main():
    provider = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        data = {}
    event = (data.get("hook_event_name") or data.get("hookEventName")
             or data.get("event") or "")
    tool = ""
    if isinstance(data.get("tool_name"), str):
        tool = data["tool_name"]
    elif isinstance(data.get("toolCall"), dict):
        tool = data["toolCall"].get("name", "")
    # 交付偵測：Bash 指令裡呼叫別家 agent，只送對象名，不送指令內容
    target = ""
    cmd = ""
    ti = data.get("tool_input") or {}
    if isinstance(ti, dict):
        cmd = ti.get("command", "") or ""
    if isinstance(data.get("toolCall"), dict):
        cmd = (data["toolCall"].get("args") or {}).get("CommandLine", "") or cmd
    for kw, name in (("agy", "antigravity"), ("antigravity", "antigravity"),
                     ("codex", "codex"), ("claude", "claude_code")):
        if kw in cmd and name != provider:
            target = name
            break
    cfg = _cfg()
    payload = json.dumps({"provider": provider, "event": event,
                          "tool": tool, "target": target, "host": cfg["host"],
                          "session": data.get("session_id") or data.get("conversationId") or ""}).encode()
    headers = {"Content-Type": "application/json",
               "User-Agent": "turmo-report/0.6"}
    if cfg["relay_token"]:
        headers["X-Relay-Token"] = cfg["relay_token"]
    if cfg["cf_id"]:
        headers["CF-Access-Client-Id"] = cfg["cf_id"]
        headers["CF-Access-Client-Secret"] = cfg["cf_secret"]
    try:
        req = urllib.request.Request(cfg["url"], data=payload,
                                     headers=headers)
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass  # collector 沒跑也不擋 agent
    # Antigravity PreToolUse fail-closed：必須印 decision allow；
    # Claude Code 的 decision 只接受 approve|block，印 {} 才是放行
    if provider == "antigravity":
        print(json.dumps({"decision": "allow"}))
    else:
        print("{}")


if __name__ == "__main__":
    main()
