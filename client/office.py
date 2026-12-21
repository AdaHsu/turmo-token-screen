"""橫式辦公室模式：480×320 極簡風（圓頭＋桌線，主管白襯衫紅領帶）。
左半大包商（config 設定）：大桌 main＋5 張 sub 小桌，main 閒置發呆。
右邊上下兩個下包：主管桌＋3 張 sub 小桌，下包閒置主管翹班中。
送畫面時由 live.py 旋轉 90 度成 320×480。"""
import random

from PIL import Image, ImageDraw

from production import COLORS, NAMES, _font

W, H = 480, 320


# 閒置標籤：滿 5 分鐘抽一個，固定到下一輪工作/等待才重抽。
# 不能用 idle_sec//3600 輪替（每小時自己換），也不能用 hash(name)
# （Python 字串 hash 每個 process 不同，client 重啟就換標籤）。
_idle_labels: dict[str, str] = {}


def idle_label(name: str, options: list[str], idle_sec: float) -> str:
    if idle_sec < 300:
        return "待命中"
    if name not in _idle_labels:
        _idle_labels[name] = random.choice(options)
    return _idle_labels[name]


def note_active(name: str) -> None:
    """工作中/等你/下班了：清掉閒置標籤，下一輪閒置重新抽。"""
    _idle_labels.pop(name, None)


def _room(d, x, y, w, h, label, color):
    d.rounded_rectangle([x, y, x + w, y + h], 8, fill=(30, 36, 52),
                        outline=(90, 100, 118), width=2)
    d.text((x + 10, y + 6), label, font=_font(15), fill=color)


def _person(d, cx, base, color, r=11, state="working", manager=False, tick=0):
    bob = 1 if state == "working" and tick % 2 else 0
    top = base - 14 - 2 * r + bob
    d.ellipse([cx - r, top, cx + r, top + 2 * r], outline=color, width=2)
    ey = top + r
    if state in ("idle", "waiting"):
        d.line([cx - 6, ey, cx - 2, ey], fill=(230, 237, 243), width=2)
        d.line([cx + 2, ey, cx + 6, ey], fill=(230, 237, 243), width=2)
    else:
        d.ellipse([cx - 6, ey - 2, cx - 2, ey + 2], fill=(230, 237, 243))
        d.ellipse([cx + 2, ey - 2, cx + 6, ey + 2], fill=(230, 237, 243))
    if manager:
        d.polygon([(cx - 7, base - 13), (cx + 7, base - 13), (cx, base)],
                  fill=(240, 243, 247))
        d.polygon([(cx - 2, base - 13), (cx + 2, base - 13), (cx, base - 2)],
                  fill=(200, 50, 60))
    dw = int(r * 5.2)
    d.line([cx - dw // 2, base, cx + dw // 2, base], fill=(160, 60, 70), width=4)


def _empty_desk(d, cx, base, half=20):
    d.line([cx - half, base, cx + half, base], fill=(90, 60, 65), width=4)


def render_office(state: dict, tick: int = 0,
                  main: str = "claude_code",
                  subs_order=("codex", "antigravity")) -> Image.Image:
    img = Image.new("RGB", (W, H), (24, 28, 42))
    d = ImageDraw.Draw(img)
    providers = {p["name"]: p for p in state.get("providers", [])}
    order = [n for n in subs_order if n in providers and n != main]
    order += [n for n in providers if n != main and n not in order]
    mp = providers.get(main, {})
    color = COLORS.get(main, (200, 200, 200))
    # 左半：大包商
    _room(d, 8, 8, 228, 304, NAMES.get(main, main), color)
    status = mp.get("status", "idle")
    if mp.get("task") == "下班了":
        _empty_desk(d, 122, 150, half=34)
    else:
        _person(d, 122, 150, color, 13, status, manager=True, tick=tick)
    if status != "idle" or mp.get("task") == "下班了":
        note_active(main)
    if status == "working":
        d.text((150, 104), mp.get("task", ""), font=_font(14),
               fill=(230, 237, 243))
    elif status == "waiting":
        d.text((150, 104), "等你!", font=_font(15), fill=(210, 153, 34))
    else:
        if mp.get("task") != "下班了":
            d.text((150, 104), "...", font=_font(20), fill=(200, 210, 220))
        away = ["發呆中", "放空中", "摸魚中", "想事情"]
        idle_sec = mp.get("last_active_sec") or 0
        label = mp.get("task") if mp.get("task") == "下班了" else \
            idle_label(main, away, idle_sec)
        d.text((96, 168), label, font=_font(13),
               fill=(160, 170, 185))
    subs = mp.get("subs", [])
    for i in range(5):
        cx, base = 34 + i * 44, 268
        if i < len(subs) and subs[i].get("active"):
            _person(d, cx, base, color, 8, "working", tick=tick + i)
            label = subs[i].get("label", "")
            if label and label != "sub":
                tw = d.textlength(label, font=_font(12))
                d.text((cx - tw / 2, base + 12), label, font=_font(12),
                       fill=(230, 237, 243))
        else:
            _empty_desk(d, cx, base)
    # 右邊上下：下包
    for idx, name in enumerate(order[:2]):
        p = providers[name]
        c = COLORS.get(name, (200, 200, 200))
        y = 8 + idx * 156
        _room(d, 244, y, 228, 148, NAMES.get(name, name), c)
        st = p.get("status", "idle")
        base = y + 84
        if st == "idle":
            away = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]
            idle_sec = p.get("last_active_sec") or 0
            # 在場狀態：待命、發呆（人在桌前）；離席：翹班/上廁所/請假/買咖啡/下班
            if p.get("task") == "下班了":
                note_active(name)
                label = p.get("task")
            else:
                label = idle_label(name, away, idle_sec)
            if label in ("待命中", "發呆中"):
                _person(d, 330, base, c, 11, "waiting", manager=True, tick=tick)
            else:
                _empty_desk(d, 330, base, half=28)
            d.text((368, y + 54), label, font=_font(15),
                   fill=(200, 210, 220))
        else:
            note_active(name)
            _person(d, 330, base, c, 11, st, manager=True, tick=tick)
            label = "等你!" if st == "waiting" else p.get("task", "")
            d.text((368, y + 54), label, font=_font(14),
                   fill=(210, 153, 34) if st == "waiting" else (230, 237, 243))
        ssubs = p.get("subs", [])
        for i in range(3):
            cx, sbase = 292 + i * 56, y + 132
            if i < len(ssubs) and ssubs[i].get("active"):
                _person(d, cx, sbase, c, 8, "working", tick=tick + i)
            else:
                _empty_desk(d, cx, sbase)
    # 更新時間
    fetched = state.get("fetched_at") or ""
    if fetched:
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
            label = dt.astimezone().strftime("%H:%M:%S")
        except ValueError:
            label = str(fetched)[-8:]
        d.text((W - 64, 6), label, font=_font(12), fill=(160, 170, 185))
    return img
