#!/usr/bin/env python3
"""TURMO 連線診斷：一步步檢查這台機器能不能把回報送到 collector。

只做診斷、不改任何設定。檢查順序：
1. ~/.turmo-report.ini 存不存在、解不解析得了、url／帳號填了沒
   （token 只顯示有沒有填，絕不印出內容）
2. TCP 連不連得到 collector 的 host:port（分得清 refused／timeout／DNS）
3. HTTP GET /state：200 通、401 relay token 不對、403 Cloudflare
   Access 擋、404 collector 太舊或路徑不對
4. 三家各送一則 Hello 回報（跟 init hello 同一件事，不動狀態）
5. PlanUsage API：探索清單（只回 metadata）＋抽查第一個帳號的
   單帳號查詢，驗 5h／weekly 分窗、stale／error 欄位
6. 三家 hooks 設定檔裡 turmo hook 的註冊數、~/.turmo/report.py
   複本在不在、跟這包的 hooks/report.py 一不一致

用法：python doctor.py（Windows 用 doctor.cmd，Linux 用 doctor.sh）
"""
import configparser
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROVIDERS = {"claude_code": ("claude", Path.home() / ".claude" / "settings.json"),
             "codex": ("codex", Path.home() / ".codex" / "hooks.json"),
             "antigravity": ("antigravity",
                             Path.home() / ".gemini" / "config" / "hooks.json")}

fails = []


def ok(msg):
    print(f"[OK]   {msg}")


def fail(msg, hint):
    """FAIL 必帶下一步建議：只講壞了不講怎麼辦，診斷只做一半。"""
    fails.append(msg)
    print(f"[FAIL] {msg}")
    print(f"       -> {hint}")


def warn(msg):
    print(f"[注意] {msg}")


def load_cfg():
    """讀 ~/.turmo-report.ini，回傳 (cfg, error)。cfg 只含診斷需要的欄位。"""
    path = Path.home() / ".turmo-report.ini"
    if not path.exists():
        return None, f"找不到 {path}（先跑 init 建立）"
    c = configparser.ConfigParser(interpolation=None)
    try:
        c.read(path, encoding="utf-8-sig")
    except Exception as e:
        return None, f"{path} 解析失敗：{str(e).replace(chr(10), '；')}"
    # 區段叫 [report]（這台機器回報用的設定，collector 不讀此檔）；
    # 舊名 [collector] 相容讀取，[report] 優先
    def g(k, d=""):
        return (c.get("report", k, fallback="").strip()
                or c.get("collector", k, fallback=d).strip())
    url = g("url") or "http://127.0.0.1:8765/hook"
    if not url.rstrip("/").endswith("/hook"):
        url = url.rstrip("/") + "/hook"
    cfg = {"url": url, "host": g("host") or socket.gethostname(),
           "relay_token": g("relay_token"), "cf_id": g("cf_access_client_id"),
           "cf_secret": g("cf_access_client_secret"), "accounts": {}}
    for provider, (section, _) in PROVIDERS.items():
        cfg["accounts"][provider] = (
            c.get(section, "label", fallback="").strip()
            or c.get(section, "account", fallback="").strip()
            or g(f"account_{provider}") or g("label") or g("account"))
    return cfg, ""


def state_url(hook_url):
    """由 /hook 網址推 /state 網址（Tunnel 的 /agents 前綴保留）。"""
    return hook_url.rstrip("/")[: -len("/hook")] + "/state"


def headers(cfg):
    h = {"Content-Type": "application/json", "User-Agent": "turmo-doctor/1"}
    if cfg["relay_token"]:
        h["X-Relay-Token"] = cfg["relay_token"]
    if cfg["cf_id"]:
        h["CF-Access-Client-Id"] = cfg["cf_id"]
        h["CF-Access-Client-Secret"] = cfg["cf_secret"]
    return h


def check_tcp(url):
    """TCP 連通性。回傳 True/False，失敗原因直接印出來。"""
    parts = urllib.parse.urlparse(url)
    host = parts.hostname
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=5):
            pass
    except socket.gaierror as e:
        fail(f"DNS 解析不到 {host}（{e}）", "檢查 ini 的 url 主機名有沒有打錯")
        return False
    except ConnectionRefusedError:
        fail(f"TCP {host}:{port} 被拒絕（refused）",
             "主機活著但那個 port 沒人在聽：collector 沒跑、只綁 "
             "127.0.0.1、或 VM 的 IP 換了。去 VM 看 "
             "systemctl status turmo-collector 與 ss -ltn | grep 8765")
        return False
    except (TimeoutError, socket.timeout):
        fail(f"TCP {host}:{port} 連線逾時（timeout）",
             "多半是路由／防火牆擋住，或兩邊不同網段不互通；"
             "先確認這台 ping 得到那個 IP")
        return False
    except OSError as e:
        fail(f"TCP {host}:{port} 連不上（{e}）",
             "先確認 ini 的 url IP／port 沒寫錯、這台 ping 得到那個 IP；"
             "都對還連不上就查兩邊防火牆與網段路由")
        return False
    ok(f"TCP 連得到 {host}:{port}")
    return True


def check_http(cfg):
    url = state_url(cfg["url"])
    req = urllib.request.Request(url, headers=headers(cfg))
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        hint = {401: "relay token 不對（ini 的 relay_token 跟 collector 的不一致）",
                403: "Cloudflare Access 擋下來了（cf_access_client_id/secret "
                     "不對，或 Access policy 不是 Service Auth）",
                404: "collector 太舊沒有這個路徑，或 ini url 路徑寫錯"}.get(
                    e.code, "看 VM 上 collector 的 log"
                            "（journalctl -u turmo-collector），"
                            "並確認 ini url 路徑正確")
        fail(f"GET {url} 回 HTTP {e.code}", hint)
        return False
    except Exception as e:
        fail(f"GET {url} 失敗（{e}）",
             "TCP 通但 HTTP 失敗：看 VM 上 collector 的 log"
             "（journalctl -u turmo-collector）；走 Tunnel 的話"
             "確認 cloudflared 還活著")
        return False
    try:
        state = json.loads(body)
        names = [p.get("provider") or p.get("name") or "?"
                 for p in state.get("providers", [])]
        ok(f"GET {url} 200，collector 有回狀態"
           + (f"（providers: {', '.join(names)}）" if names else ""))
    except Exception:
        warn(f"GET {url} 200，但回的不是預期的 JSON，collector 版本可能很舊")
    return True


def _get_json(cfg, url):
    """GET JSON，回傳 (data, error_message)。"""
    req = urllib.request.Request(url, headers=headers(cfg))
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()), ""
    except urllib.error.HTTPError as e:
        hint = {401: "relay token 不對",
                403: "Cloudflare Access 擋下來了",
                404: "collector 太舊（v0.7.44 前沒有 PlanUsage API）"
                     "或路徑不對"}.get(e.code, "")
        return None, f"HTTP {e.code}" + (f"（{hint}）" if hint else "")
    except Exception as e:
        return None, str(e)


def plan_usage_base(hook_url):
    """由 /hook 網址推 PlanUsage 探索網址（Tunnel /agents 前綴保留）。"""
    return hook_url.rstrip("/")[: -len("/hook")] + "/plan-usage/accounts"


def check_plan_usage(cfg, provider=None):
    """驗 PlanUsage 兩支 endpoint：探索只回 metadata，單帳號只查一個。

    照規範的用法抽查第一個帳號就好，不一次抓全部帳號的使用率；
    指定 provider（如 doctor.cmd antigravity）就逐一查該家的帳號，
    一次還是只查一個。"""
    base = plan_usage_base(cfg["url"])
    data, error = _get_json(cfg, base)
    if data is None:
        fail(f"PlanUsage 探索 GET {base} 失敗：{error}",
             "VM 的 collector 先更新到最新版（bash update.sh）；"
             "401／403 則查 ini 的 relay_token 與 CF Access 設定")
        return
    accounts = data.get("accounts") or []
    if not accounts:
        warn("PlanUsage 探索清單是空的（collector 還沒收到任何帳號回報）")
        return
    listing = "、".join(
        f"{a.get('provider')} @{a.get('label') or '?'}"
        + (f"（{a['plan']}）" if a.get("plan") else "")
        for a in accounts)
    ok(f"PlanUsage 探索清單 {len(accounts)} 個帳號：{listing}")
    if provider:
        targets = [a for a in accounts if a.get("provider") == provider]
        if not targets:
            fail(f"PlanUsage 探索清單裡沒有 {provider} 帳號"
                 "（該家還沒回報過，或 label/account 沒填）",
                 f"用一下 {provider} 觸發 hook 後重跑 doctor；"
                 "還是沒有就重跑 init"
                 + ("，並確認 ini [antigravity] label/account 已手填"
                    if provider == "antigravity" else ""))
            return
    else:
        targets = accounts[:1]
    for first in targets:
        _check_one_account(cfg, base, first)


def _check_one_account(cfg, base, first):
    url = base + "/" + urllib.parse.quote(str(first.get("id", "")), safe="")
    data, error = _get_json(cfg, url)
    if data is None:
        fail(f"PlanUsage 單帳號查詢失敗（{first.get('provider')} "
             f"@{first.get('label') or '?'}）：{error}",
             "先重跑 doctor（帳號列可能剛被清理）；持續 404 就把 VM "
             "collector 更新到最新版（bash update.sh）再試")
        return
    account = data.get("account") or {}
    windows = account.get("windows") or []
    labels = {(w.get("group"), w.get("label")) for w in windows}
    groups = {g for g, _ in labels}
    missing = [(g, label) for g in groups for label in ("5h", "weekly")
               if (g, label) not in labels]
    summary = "、".join(
        f"{(w.get('group') + ' ') if w.get('group') else ''}{w.get('label')} "
        f"{'--' if w.get('remaining_pct') is None else str(round(w['remaining_pct'])) + '%'}"
        for w in windows)
    empty = all(w.get("remaining_pct") is None for w in windows)
    if missing:
        fail(f"PlanUsage 帳號 {first.get('provider')} windows 缺窗：{missing}"
             "（5h／weekly 必須分開、缺的回 null 不能省略）",
             "這是 collector 的問題不是裝置的：VM 更新到最新版"
             "（bash update.sh）後重跑 doctor")
    elif empty:
        provider = account.get("provider")
        if provider == "antigravity":
            hint = ("先在這台跑 agy usage --json 確認抓得到額度；"
                    "抓得到就用一下 Antigravity 觸發 hook，等 5 分鐘"
                    "額度收集回報後重跑 doctor；ini 的 [antigravity] "
                    "label/account 與 [report] place 要手填"
                    "（agy 不提供登入資訊），填完重跑 init")
        else:
            hint = (f"用一下 {provider} 觸發 hook，等 5 分鐘額度收集"
                    "回報後重跑 doctor；還是不行就重跑 init 更新 "
                    "report.py，並確認該家已登入")
        fail(f"PlanUsage 單帳號查詢有回應但沒收到額度"
             f"（{provider} @{account.get('label') or '?'}）："
             f"{summary}，fetched_at={account.get('fetched_at')}，"
             f"error={account.get('error')}", hint)
    else:
        ok(f"PlanUsage 單帳號查詢正常（{account.get('provider')} "
           f"@{account.get('label') or '?'}）：{summary}")
    if account.get("stale") and not empty:
        warn(f"該帳號資料 stale（fetched_at={account.get('fetched_at')}，"
             f"error={account.get('error')}）——PlanUsage 畫面應變灰標年齡")


def check_hello(cfg):
    for provider in PROVIDERS:
        payload = {"provider": provider, "event": "Hello",
                   "host": cfg["host"], "account": cfg["accounts"][provider]}
        req = urllib.request.Request(
            cfg["url"], data=json.dumps(payload).encode(),
            headers=headers(cfg))
        try:
            urllib.request.urlopen(req, timeout=10).read()
            acct = cfg["accounts"][provider]
            ok(f"{provider} Hello 送達" + (f"，@{acct}" if acct
                                           else "，但帳號未填（畫面顯示位置代號）"))
        except Exception as e:
            fail(f"{provider} Hello 送不到（{e}）",
                 "上面 /state 通、這裡不通，多半是 relay_token／"
                 "CF Access 只擋寫入或 collector log 有錯；"
                 "查 ini token 與 journalctl -u turmo-collector")


def count_turmo_hooks(path):
    """數設定檔裡指向 turmo report.py 的 hook 註冊數；讀不到回 None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    count = 0

    def walk(node):
        nonlocal count
        if isinstance(node, dict):
            cmd = node.get("command")
            if isinstance(cmd, str) and "report.py" in cmd \
                    and "turmo" in cmd.lower():
                count += 1
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return count


def turmo_commands(path):
    """設定檔裡所有 turmo hook command 字串。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    found = []

    def walk(node):
        if isinstance(node, dict):
            cmd = node.get("command")
            if isinstance(cmd, str) and "report.py" in cmd:
                found.append(cmd)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return found


def parse_hook_command(command):
    """拆 hook command 的 python 與 report.py 路徑（引號或空白分隔）。"""
    parts = re.findall(r'"([^"]+)"|(\S+)', command)
    tokens = [a or b for a, b in parts]
    return (tokens[0] if tokens else "",
            tokens[1] if len(tokens) > 1 else "")


def check_hook_runs(provider, path):
    """實際跑一次這家註冊的 hook command（假事件、暫時家目錄，
    不送 collector、不動狀態），驗 exit code 與 allow 回覆。
    註冊數對但 python 路徑已死時，agent 只會看到 hook failed。"""
    commands = turmo_commands(path)
    if not commands:
        return
    exe, script = parse_hook_command(commands[0])
    for label, p in (("python", exe), ("report.py", script)):
        if ("/" in p or "\\" in p) and not Path(p).exists():
            fail(f"{provider} hook 的 {label} 路徑不存在：{p}",
                 "重跑 init 重新註冊（舊 command 指向已刪的資料夾）")
            return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HOME": tmp, "USERPROFILE": tmp,
                   "TURMO_DOCTOR": "1"}  # 假事件不觸發額度收集子程序
            r = subprocess.run(
                [exe, script, provider],
                input='{"hook_event_name": "DoctorPing"}',
                text=True, capture_output=True, timeout=10, env=env)
    except Exception as e:
        fail(f"{provider} hook command 跑不起來：{e}",
             "重跑 init 重新註冊")
        return
    if r.returncode != 0:
        fail(f"{provider} hook exit code {r.returncode}"
             f"（stderr：{r.stderr.strip()[:160]}）",
             "把這行貼回來查；重跑 init 可先排除舊複本問題")
    else:
        ok(f"{provider} hook command 實跑正常（exit 0，"
           f"回覆 {r.stdout.strip()[:40]}）")


def check_hooks():
    for provider, (_, path) in PROVIDERS.items():
        n = count_turmo_hooks(path)
        if n is None:
            warn(f"{provider} 設定檔讀不到或不是 JSON：{path}"
                 "（這家沒裝的話可忽略）")
        elif n == 0:
            fail(f"{provider} 設定檔裡沒有 turmo hook：{path}",
                 "重跑 init 註冊")
        else:
            ok(f"{provider} 已註冊 {n} 支 turmo hook")
            check_hook_runs(provider, path)
    copy = Path.home() / ".turmo" / "report.py"
    bundled = Path(__file__).resolve().parent / "hooks" / "report.py"
    if not copy.exists():
        fail(f"找不到 {copy}", "重跑 init 複製")
    elif bundled.exists():
        same = hashlib.sha256(copy.read_bytes()).hexdigest() == \
            hashlib.sha256(bundled.read_bytes()).hexdigest()
        if same:
            ok("~/.turmo/report.py 與這包的版本一致")
        else:
            warn("~/.turmo/report.py 跟這包的 hooks/report.py 不同"
                 "（舊版複本，重跑 init 更新）")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    provider = argv[0].lower() if argv else None
    if provider == "claude":
        provider = "claude_code"
    if provider and provider not in PROVIDERS:
        print(f"用法：doctor [claude|codex|antigravity]"
              f"（指定要抽查 PlanUsage 哪一家的帳號）")
        return 2
    print("TURMO 連線診斷")
    print("=" * 40)
    cfg, error = load_cfg()
    if cfg is None:
        fail(error, "先跑 init 建立 ini" if "找不到" in error else
             "照上面指的行修 ini；修不好就跑 migrate 重新產生，"
             "再重跑 init")
        return 1
    ok(f"ini 解析正常，collector url = {cfg['url']}，host = {cfg['host']}")
    print(f"       relay_token：{'有填' if cfg['relay_token'] else '未填'}；"
          f"CF Access：{'有填' if cfg['cf_id'] else '未填'}")
    for provider, acct in cfg["accounts"].items():
        if not acct:
            warn(f"{provider} label 未填（自動標籤拿不到時畫面顯示位置代號）")
    if check_tcp(cfg["url"]) and check_http(cfg):
        check_hello(cfg)
        check_plan_usage(cfg, provider)
    check_hooks()
    print("=" * 40)
    if fails:
        print(f"結論：{len(fails)} 項失敗，先處理上面第一個 [FAIL]。")
        return 1
    print("結論：全部正常，這台的回報送得到 collector。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
