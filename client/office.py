"""橫式大辦公室模式：480x320，一個大空間 5x3 共 15 張座位。
三排預設三家各一排，第一個是主工程師（原主管角色與狀態規則），
其餘 session/sub 按需求塞進剩餘座位，坐滿後溢到其他排，
超過 15 人最後一格寫 +x。全員白襯衫紅領帶。
顏色用 Okabe-Ito 色盲友善色盤：Claude 橘、Codex 天藍、Antigravity 黃。"""
import random

from PIL import Image, ImageDraw

from production import NAMES, _font

W, H = 480, 320
COLORS = {"claude_code": (230, 159, 0), "codex": (86, 180, 233),
          "antigravity": (240, 228, 66)}
AWAY = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]
PRESENT = {"待命中", "發呆中"}
_idle_labels = {}


def idle_label(name, idle_sec):
    if idle_sec < 300:
        return "待命中"
    if name not in _idle_labels:
        _idle_labels[name] = random.choice(AWAY)
    return _idle_labels[name]


def note_active(name):
    _idle_labels.pop(name, None)


def _person(d, cx, base, color, r=11, state="working", tick=0):
    bob = 1 if state == "working" and tick % 2 else 0
    top = base - 14 - 2 * r + bob
    d.ellipse([cx - r, top, cx + r, top + 2 * r], outline=color, width=2)
    ey = top + r
    if state in ("idle", "waiting"):
        d.line([cx - 6, ey, cx - 2, ey], fill=(230, 237, 243), width=2)
        d.line([cx + 2, ey, cx + 6, ey], fill=(230, 237, 243), width=2)
    else:
        d.ellipse([cx - 5, ey - 2, cx - 2, ey + 1], fill=(230, 237, 243))
        d.ellipse([cx + 2, ey - 2, cx + 5, ey + 1], fill=(230, 237, 243))
    d.polygon([(cx - 7, base), (cx + 7, base), (cx, base - 14)],
              fill=(235, 238, 242))
    d.polygon([(cx - 2, base - 13), (cx + 2, base - 13), (cx, base - 3)],
              fill=(200, 40, 50))
    d.line([cx - 30, base, cx + 30, base], fill=(160, 60, 70), width=4)


def _empty_desk(d, cx, base):
    d.line([cx - 20, base, cx + 20, base], fill=(90, 60, 65), width=4)


def _seats_for(p):
    if p.get("seats"):
        return p["seats"]
    main = {"label": p.get("task", ""), "status": p.get("status", "idle"),
            "main": True, "last_active_sec": p.get("last_active_sec") or 0}
    subs = [{"label": s.get("label", "sub"), "status": "working"}
            for s in p.get("subs", []) if s.get("active")]
    return [main] + subs


def render_office(state, tick=0, main="claude_code",
                  subs_order=("codex", "antigravity")):
    img = Image.new("RGB", (W, H), (24, 28, 42))
    d = ImageDraw.Draw(img)
    providers = {p["name"]: p for p in state.get("providers", [])}
    order = [main] + [n for n in subs_order if n != main]
    order += [n for n in providers if n not in order]
    d.rounded_rectangle([8, 8, W - 8, H - 8], 10, fill=(30, 36, 52),
                        outline=(90, 110, 140), width=2)
    d.text((20, 14), "Agent 辦公室", font=_font(16), fill=(230, 237, 243))
    x = 236
    for name in order[:3]:
        d.ellipse([x, 18, x + 12, 30], outline=COLORS.get(name), width=3)
        label = NAMES.get(name, name)
        d.text((x + 16, 15), label, font=_font(11), fill=(220, 228, 238))
        x += 18 + d.textlength(label, font=_font(11)) + 8
    fetched = state.get("fetched_at") or ""
    if fetched:
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
            d.text((W - 70, H - 26), dt.astimezone().strftime("%H:%M:%S"),
                   font=_font(12), fill=(160, 170, 185))
        except ValueError:
            pass
    # 6x3：三家各一排，每排 5 個座位 + 最後一格 +x（該家第 6 人起計數）
    grid = [None] * 18
    for row, name in enumerate(order[:3]):
        people = _seats_for(providers.get(name, {"name": name}))
        # 主工程師閒置過久（>10 分鐘）且後面有人在忙：升第二格上來
        if (len(people) > 1 and people[0].get("status") == "idle"
                and (people[0].get("last_active_sec") or 0) > 600):
            busy = [s for s in people[1:] if s.get("status") == "working"]
            if busy:
                promoted = {**busy[0], "main": True,
                            "last_active_sec": 0}
                rest = [s for s in people if s is not busy[0]]
                rest[0] = {**rest[0], "main": False}
                people = [promoted] + rest
        for i, s in enumerate(people[:5]):
            grid[row * 6 + i] = (name, s)
        if len(people) > 5:
            grid[row * 6 + 5] = ("overflow",
                                 {"label": f"+{len(people) - 5}"})
    for i, cell in enumerate(grid):
        cx = 48 + (i % 6) * 78
        base = 104 + (i // 6) * 84
        if cell is None:
            _empty_desk(d, cx, base)
            continue
        name, s = cell
        if name == "overflow":
            d.text((cx - 14, base - 34), s["label"], font=_font(20),
                   fill=(230, 237, 243))
            d.text((cx - 26, base + 10), "後面忙碌", font=_font(11),
                   fill=(160, 170, 185))
            _empty_desk(d, cx, base)
            continue
        color = COLORS.get(name, (200, 200, 200))
        status = s.get("status", "idle")
        label = s.get("label", "")
        if s.get("main"):
            if label == "下班了":
                note_active(name)
                _empty_desk(d, cx, base)
            elif status == "working":
                note_active(name)
                _person(d, cx, base, color, tick=tick + i)
            elif status == "waiting":
                note_active(name)
                label = "等你!"
                _person(d, cx, base, color, state="waiting", tick=tick + i)
            else:
                label = idle_label(name, s.get("last_active_sec") or 0)
                if label in PRESENT:
                    _person(d, cx, base, color, state="idle", tick=tick + i)
                else:
                    _empty_desk(d, cx, base)
        else:
            _person(d, cx, base, color,
                    state="waiting" if status == "waiting" else "working",
                    tick=tick + i)
            if status == "waiting":
                label = "等你!"
        if label:
            tw = d.textlength(label, font=_font(12))
            d.text((cx - tw / 2, base + 10), label, font=_font(12),
                   fill=(210, 153, 34) if label == "等你!"
                   else (230, 237, 243))
    return img
