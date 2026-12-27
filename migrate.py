#!/usr/bin/env python3
"""設定檔遷移：用目前範本（含最新說明）重新生成 ~/.turmo-report.ini，
把舊設定值搬過去；舊檔更名備份保存，不刪除。

做的轉換：
- [collector] 區段改名 [report]（[report] 已有值優先）
- host 填了中文地點名且沒填 place → 搬到 place，host 清空
- 舊 key 轉新名：account（舊標籤）→ label、account_id（舊身分）
  → account；已移除的舊名不保留。只在舊格式（有 [collector]
  或 account_id）才把 account 當舊標籤；新格式的 account 是身分，
  重跑 migrate 不得搬走（冪等）
- 已知 section 大小寫正規化（[Claude] → [claude]），
  [DEFAULT] 原樣保留、不複製進每個 section
- 範本沒有的舊 section/key 原樣保留在新檔尾端，不丟設定

用法：python3 migrate.py [--check] [ini 路徑]
--check 只印會做什麼，不動檔案。
"""
import configparser
import os
import re
import socket
import sys
from datetime import datetime
from pathlib import Path

TEMPLATE = Path(__file__).parent / "hooks" / ".turmo-report.example.ini"


KNOWN_SECTIONS = {"report", "collector", "claude", "codex", "antigravity"}


def load_values(path):
    """回傳 (values, old_format)。old_format = 舊版 ini（有 [collector]
    或 account_id），這時 account 才是舊標籤；新格式 account 是身分。"""
    c = configparser.ConfigParser(interpolation=None, strict=False)
    c.read(path, encoding="utf-8-sig")
    defaults = {k: v.strip() for k, v in c.defaults().items()}
    values = {}
    if defaults:
        values["DEFAULT"] = dict(defaults)
    old_format = False
    for section in c.sections():
        lowered = section.lower()
        if lowered == "collector":
            old_format = True
        target = ("report" if lowered == "collector"
                  else lowered if lowered in KNOWN_SECTIONS else section)
        bucket = values.setdefault(target, {})
        for key, value in c.items(section):
            value = value.strip()
            # [DEFAULT] 的值不複製進每個 section（原樣保留在 DEFAULT）
            if defaults.get(key) == value:
                continue
            # [report] 優先於舊 [collector]
            if lowered == "collector" and key in bucket:
                continue
            bucket[key] = value
    if any("account_id" in values.get(s, {})
           for s in ("claude", "codex", "antigravity")):
        old_format = True
    return values, old_format


def transform(values, old_format=True):
    """回傳 (values, 轉換說明 list)。"""
    notes = []
    report = values.get("report", {})
    host = report.get("host", "")
    if host and not report.get("place") and host != socket.gethostname() \
            and any(ord(ch) > 127 for ch in host):
        report["place"] = host
        report["host"] = ""
        notes.append(f"host 的地點名「{host}」搬到 place，host 清空"
                     "（留空用主機名稱）")
    # 舊 key 轉新名（v0.7.57：account 舊標籤→label、
    # account_id 舊身分→account）。遷移就是要把舊名換掉，
    # 不是原樣保留。
    for sec in ("claude", "codex", "antigravity"):
        kv = values.get(sec)
        if not kv:
            continue
        old_id = kv.pop("account_id", "")
        if old_id:
            if kv.get("label"):
                kv.setdefault("account", old_id)
            elif kv.get("account"):
                kv["label"] = kv["account"]
                kv["account"] = old_id
            else:
                kv["account"] = old_id
            notes.append(f"[{sec}] account_id 改名 account")
        elif old_format and kv.get("account") and not kv.get("label"):
            # 新格式的 account 是身分（Antigravity 手填代號），
            # 重跑 migrate 不能把它搬成 label，帳號會散掉
            kv["label"] = kv.pop("account")
            notes.append(f"[{sec}] account（舊標籤）改名 label")
    report = values.get("report", {})
    if report.get("account") and not report.get("label"):
        report["label"] = report.pop("account")
        notes.append("[report] account（舊共同標籤）改名 label")
    for key in list(report):
        if key.startswith("account_"):
            notes.append(f"[report] {key} 是舊寫法，移除"
                         "（改填各家 section 的 label）")
            report.pop(key)
    return values, notes


def _kv_lines(key, value):
    lines = value.split("\n")
    return [f"{key} = {lines[0]}"] + [f"    {x}" for x in lines[1:]]


def render(template_text, values):
    """把舊值填進範本；範本沒有的舊 key 插回原 section 尾端，
    舊 section 附在檔尾。不能在尾端重開同名 section（解析會炸）。"""
    remaining = {s: dict(kv) for s, kv in values.items()}
    template_sections = re.findall(r"^\[([^\]]+)\]", template_text, re.M)
    out = []
    section = None

    def flush_unknown(sec):
        bucket = remaining.get(sec, {})
        if bucket:
            out.append("; 舊設定保留項目（範本沒有，值原樣保留）")
            for k, v in list(bucket.items()):
                out.extend(_kv_lines(k, bucket.pop(k)))

    for line in template_text.splitlines():
        m = re.match(r"^\[([^\]]+)\]", line)
        if m:
            if section:
                flush_unknown(section)
            section = m.group(1).strip()
            out.append(line)
            continue
        m = re.match(r"^;?\s*([A-Za-z_][\w]*)\s*=", line)
        if section and m:
            key = m.group(1)
            bucket = remaining.get(section, {})
            if key in bucket:
                out += _kv_lines(key, bucket.pop(key))
                continue
        out.append(line)
    if section:
        flush_unknown(section)
    extra = [(s, kv) for s, kv in remaining.items()
             if kv and s not in template_sections]
    if extra:
        out.extend(["", "; ---- 以下為舊設定保留項目（範本沒有，值原樣保留）----"])
        for s, kv in extra:
            out.append(f"[{s}]")
            for k, v in kv.items():
                out += _kv_lines(k, v)
    return "\n".join(out) + "\n"


def migrate(target, check=False):
    if not target.exists():
        print(f"找不到 {target}，先跑 init 建立，或從範本複製：")
        print(f"  cp hooks/.turmo-report.example.ini {target}")
        return 1
    try:
        values, old_format = load_values(target)
    except Exception as e:
        print(f"{target} 解析失敗，先修好再遷移：{e}")
        return 1
    values, notes = transform(values, old_format)
    new_text = render(TEMPLATE.read_text(encoding="utf-8-sig"), values)
    # 驗證新檔可解析、舊值都在（host 轉 place 的除外）
    c = configparser.ConfigParser(interpolation=None)
    try:
        c.read_string(new_text)
    except Exception as e:
        print(f"遷移驗證失敗：新檔解析不了（{e}），舊檔未動")
        return 1
    for section, kv in values.items():
        for key, value in kv.items():
            got = c.get(section, key, fallback=None)
            if got is None or got.strip() != value:
                print(f"遷移驗證失敗：[{section}] {key} 沒搬過去，"
                      "舊檔未動")
                return 1
    if check:
        print(f"[check] 會用範本重新生成 {target}，舊檔更名備份保存")
        for n in notes:
            print(f"  轉換：{n}")
        print("  [collector] 區段改名 [report]，說明文字換最新版，"
              "值全部保留")
        return 0
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = target.with_name(f"{target.name}.bak-{stamp}")
    n = 2
    while backup.exists():  # 同一秒重跑不覆蓋前一份備份
        backup = target.with_name(f"{target.name}.bak-{stamp}-{n}")
        n += 1
    target.rename(backup)
    target.write_text(new_text, encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    print(f"舊設定保存為 {backup}")
    print(f"新設定已生成 {target}（範本說明 + 舊值）")
    for n in notes:
        print(f"  轉換：{n}")
    print("接著重跑 init（bash init.sh / init.cmd）確認 hello 送達")
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--check"]
    target = Path(args[0]).expanduser() if args \
        else Path.home() / ".turmo-report.ini"
    sys.exit(migrate(target, check="--check" in sys.argv))
