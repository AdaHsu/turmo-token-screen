"""橫式大辦公室模式：480x320，一個大空間 6x3 共 18 格。
三家各一排，每排前 5 格坐人（第一格主工程師，照原主管角色與狀態規則），
第 6 格是該家自己的 +x（第 6 人起計數）。其餘 session/sub 依序坐後面座位，
不跨排溢出。一定有一個主工程師：多 session 時第一個 session 閒置逾
10 分鐘就移出，第二個 session 升到主工程師。全員白襯衫紅領帶。
顏色用 Okabe-Ito 色盲友善色盤：Claude 橘、Codex 天藍、Antigravity 黃，
不靠紅綠分辨。"""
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


def _person(d, cx, base, color, r=8, state="working", tick=0):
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
        return [dict(s) for s in p["seats"]]
    main = {"label": p.get("task", ""), "status": p.get("status", "idle"),
            "main": True, "last_active_sec": p.get("last_active_sec") or 0}
    subs = [{"label": s.get("label", "sub"), "status": "working"}
            for s in p.get("subs", []) if s.get("active")]
    return [main] + subs


def _idle_too_long(s):
    """閒置逾 10 分鐘。waiting 等逾 10 分鐘也算閒置（舊 collector 相容）；
    working 永不逾期。沒有 last_active_sec 的 sub 不算。"""
    age = s.get("last_active_sec")
    if age is None or age <= 600:
        return False
    return s.get("status") in ("idle", "waiting")


def select_seats(people):
    """挑出這一排要坐的人。一定有一個主工程師：
    - 非主工程師閒置逾 10 分鐘就離開座位
    - 多 session 時第一個閒置逾 10 分鐘就移出，第二個升主工程師
    - 只剩一個人時他就是主工程師，閒置再久也留著顯示待命/翹班"""
    people = [dict(s) for s in people]
    if not people:
        return [{"label": "閒置", "status": "idle", "main": True,
                 "last_active_sec": 0}]
    people = [people[0]] + [s for s in people[1:]
                            if not _idle_too_long(s)]
    while len(people) > 1 and _idle_too_long(people[0]):
        people = people[1:]
    for i, s in enumerate(people):
        s["main"] = i == 0
    return people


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
    # 圖例：色點 + 家名 + @帳號 剩餘%；太長自動換第二行
    SHORT = {"claude_code": "Claude", "codex": "Codex",
             "antigravity": "Agy"}
    x, y = 150, 15
    for name in order[:3]:
        label = SHORT.get(name, NAMES.get(name, name))
        qs = [q for q in providers.get(name, {}).get("quotas", [])
              if q.get("pct") is not None]
        if qs:
            label += " " + " ".join(
                f"@{q.get('account') or q.get('tag') or '?'} "
                f"{q['pct']:.0f}%" for q in qs)
        w = 18 + d.textlength(label, font=_font(11)) + 8
        if x + w > W - 14 and x > 150:
            x, y = 20, 38
        d.ellipse([x, y + 3, x + 12, y + 15], outline=COLORS.get(name),
                  width=3)
        d.text((x + 16, y), label, font=_font(11), fill=(220, 228, 238))
        x += w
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
        people = select_seats(_seats_for(providers.get(name,
                                                       {"name": name})))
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
                    state=status if status in ("waiting", "idle")
                    else "working",
                    tick=tick + i)
            if status == "waiting":
                label = "等你!"
        if label:
            # 兩行：第一行做什麼，第二行 @位置（@ 後面拆下來）
            lines = label.split("@", 1)
            if len(lines) == 2:
                lines = [lines[0], "@" + lines[1]]
            for j, line in enumerate(lines):
                tw = d.textlength(line, font=_font(12))
                d.text((cx - tw / 2, base + 8 + j * 15), line,
                       font=_font(12),
                       fill=(210, 153, 34) if label == "等你!"
                       else (230, 237, 243))
    return img
