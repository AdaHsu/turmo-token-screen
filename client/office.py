"""橫式大辦公室模式：480x320，一個大空間 5x3 共 15 格。
三家各一排，每排前 4 格坐人（第一格主工程師，照原主管角色與狀態規則），
第 5 格是該家自己的 +x（第 5 人起計數）。其餘 session/sub 依序坐後面座位，
不跨排溢出。一定有一個主工程師：多 session 時第一個 session 閒置逾
10 分鐘就移出，第二個 session 升到主工程師。全員白襯衫紅領帶。
顏色用 Okabe-Ito 色盲友善色盤：Claude 橘、Codex 天藍、Antigravity 黃，
不靠紅綠分辨。

使用額度留在工程師標示上：標籤兩行，第一行做什麼，第二行
「@帳號 剩餘%」（以帳號分，不以地點分；沒填帳號才退回位置代號）。
上方圖例只標三家名字，不塞額度。"""
import random

from PIL import Image, ImageDraw

from production import NAMES, _font

W, H = 480, 320
COLORS = {"claude_code": (230, 159, 0), "codex": (86, 180, 233),
          "antigravity": (240, 228, 66)}
AWAY = ["翹班中", "上廁所", "請假了", "發呆中", "買咖啡"]
# 大包（main provider）的主工程師永遠在場，閒置只抽在場標籤
MAIN_IDLE = ["發呆中", "放空中", "摸魚中", "想事情"]
PRESENT = {"待命中", "發呆中"}
# 辦公桌一直都在：有人沒人同一張桌子，不淡化；顏色配合該家 agent
_idle_labels = {}
_was_waiting = set()  # client 自己記誰在等你：舊 collector 逾時只說 idle


def idle_label(name, idle_sec, main_provider=False):
    if idle_sec < 300:
        return "待命中"
    if name not in _idle_labels:
        _idle_labels[name] = random.choice(
            MAIN_IDLE if main_provider else AWAY)
    return _idle_labels[name]


def note_active(name):
    _idle_labels.pop(name, None)


def _person(d, cx, base, color, r=8, state="working", tick=0):
    bob = 1 if state == "working" and tick % 2 else 0
    top = base - 14 - 2 * r + bob
    d.ellipse([cx - r, top, cx + r, top + 2 * r], outline=color, width=2)
    ey = top + r
    if state == "idle":
        # 摸魚閉目養神
        d.line([cx - 6, ey, cx - 2, ey], fill=(230, 237, 243), width=2)
        d.line([cx + 2, ey, cx + 6, ey], fill=(230, 237, 243), width=2)
    elif state == "sleeping":
        # 等太久睡著了：U U
        d.arc([cx - 6, ey - 3, cx - 1, ey + 3], 0, 180,
              fill=(230, 237, 243), width=2)
        d.arc([cx + 1, ey - 3, cx + 6, ey + 3], 0, 180,
              fill=(230, 237, 243), width=2)
    elif state == "waiting":
        # 等你的人瞪著你看：眼睛睜大
        d.ellipse([cx - 6, ey - 3, cx - 1, ey + 2], fill=(230, 237, 243))
        d.ellipse([cx + 1, ey - 3, cx + 6, ey + 2], fill=(230, 237, 243))
    else:
        d.ellipse([cx - 5, ey - 2, cx - 2, ey + 1], fill=(230, 237, 243))
        d.ellipse([cx + 2, ey - 2, cx + 5, ey + 1], fill=(230, 237, 243))
    d.polygon([(cx - 7, base), (cx + 7, base), (cx, base - 14)],
              fill=(235, 238, 242))
    d.polygon([(cx - 2, base - 13), (cx + 2, base - 13), (cx, base - 3)],
              fill=(200, 40, 50))
    _desk(d, cx, base, color)


def _desk(d, cx, base, color):
    d.line([cx - 30, base, cx + 30, base], fill=color, width=4)


def _empty_desk(d, cx, base, color):
    # 人不在，桌子還在：跟有人時同一張桌子，不縮短、不淡化
    _desk(d, cx, base, color)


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
    return s.get("status") in ("idle", "waiting", "sleeping")


def _apply_sleeping(name, people):
    """等你逾 10 分鐘 = 在座位上睡著了 U U，人還在，不是空位。
    新 collector 直接給 sleeping；舊 collector 逾時只說 idle，
    client 自己記誰在等你（key 不含 main，升主工程師後還認得），
    那種 idle 逾 10 分鐘也算睡著。挑座位前先套用，睡著的人
    才不會在挑座位時被當閒置清掉。"""
    people = [dict(s) for s in people]
    for s in people:
        wkey = (name, s.get("account", ""), s.get("host", ""))
        age = s.get("last_active_sec") or 0
        if s.get("status") == "waiting":
            _was_waiting.add(wkey)
            if age > 600:
                s["status"] = "sleeping"
        elif s.get("status") == "idle" and age > 600 \
                and wkey in _was_waiting:
            s["status"] = "sleeping"
        elif s.get("status") == "working":
            _was_waiting.discard(wkey)
    return people


def select_seats(people):
    """挑出這一排要坐的人。一定有一個主工程師：
    - 非主工程師閒置（idle）逾 10 分鐘就離開座位；等你逾 10 分鐘
      是睡著了，人留座位上，不清掉
    - 多 session 時第一個閒置逾 10 分鐘就移出，第二個升主工程師
    - 只剩一個人時他就是主工程師，閒置再久也留著顯示待命/翹班"""
    people = [dict(s) for s in people]
    if not people:
        return [{"label": "閒置", "status": "idle", "main": True,
                 "last_active_sec": 0}]
    people = [people[0]] + [s for s in people[1:]
                            if not (s.get("status") == "idle"
                                    and _idle_too_long(s))]
    while len(people) > 1 and _idle_too_long(people[0]):
        people = people[1:]
    for i, s in enumerate(people):
        s["main"] = i == 0
    return people


def _split_label(seat):
    """座位標籤拆成 (做什麼, 帳號或位置代號)。
    新 collector 直接給 account 欄位；舊 collector 把帳號接在
    label 後面（改 code@公司），兩種都認。"""
    label = seat.get("label", "") or ""
    task, _, suffix = label.partition("@")
    account = (seat.get("account") or suffix or "").strip()
    return task, account


def quota_line(seat, provider):
    """工程師標示第二行：「@帳號 剩餘%」。
    額度以帳號對應（同帳號多個工程師就重複顯示同一份額度）；
    沒填帳號的座位退回以 host 對應、標示位置代號；檔案掃描的
    主工程師（沒有 host/account）用 VM 那份額度。
    查不到額度就只標帳號，連帳號都沒有就回空字串（sub 不標）。"""
    _, account = _split_label(seat)
    quotas = [q for q in provider.get("quotas", [])
              if q.get("pct") is not None]
    match = None
    if account:
        match = next((q for q in quotas
                      if (q.get("account") or "") == account), None)
    if match is None and seat.get("host"):
        match = next((q for q in quotas
                      if q.get("host") == seat["host"]), None)
    if match is None and seat.get("main") and not account \
            and not seat.get("host"):
        match = next((q for q in quotas
                      if q.get("local") or q.get("host") == "vm"),
                     quotas[0] if quotas else None)
        if match is None and provider.get("quota_pct") is not None:
            match = {"pct": provider["quota_pct"]}
    name = account or (match or {}).get("account") \
        or (match or {}).get("tag") or seat.get("tag") or ""
    if match is not None:
        return f"@{name} {match['pct']:.0f}%" if name \
            else f"{match['pct']:.0f}%"
    return f"@{name}" if name else ""


def _draw_centered(d, cx, y, text, fill, max_w=88):
    """置中畫一行字；太寬就縮字級，縮到 10 還太寬就截斷。"""
    size = 12
    while size > 10 and d.textlength(text, font=_font(size)) > max_w:
        size -= 1
    while text and d.textlength(text, font=_font(size)) > max_w:
        text = text[:-1]
    tw = d.textlength(text, font=_font(size))
    d.text((cx - tw / 2, y), text, font=_font(size), fill=fill)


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
    # 圖例只標三家名字；額度在各工程師標示上，不塞這裡
    SHORT = {"claude_code": "Claude", "codex": "Codex",
             "antigravity": "Agy"}
    x = 170
    for name in order[:3]:
        label = SHORT.get(name, NAMES.get(name, name))
        d.ellipse([x, 18, x + 12, 30], outline=COLORS.get(name), width=3)
        d.text((x + 16, 15), label, font=_font(11), fill=(220, 228, 238))
        x += 16 + d.textlength(label, font=_font(11)) + 18
    fetched = state.get("fetched_at") or ""
    if fetched:
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
            d.text((W - 70, 14), dt.astimezone().strftime("%H:%M:%S"),
                   font=_font(12), fill=(160, 170, 185))
        except ValueError:
            pass
    # 5x3：三家各一排，每排 4 個座位 + 最後一格 +x（該家第 5 人起計數）
    grid = [None] * 15
    for row, name in enumerate(order[:3]):
        people = select_seats(_apply_sleeping(
            name, _seats_for(providers.get(name, {"name": name}))))
        for i, s in enumerate(people[:4]):
            grid[row * 5 + i] = (name, s)
        if len(people) > 4:
            grid[row * 5 + 4] = ("overflow",
                                 {"label": f"+{len(people) - 4}"})
    for i, cell in enumerate(grid):
        cx = 56 + (i % 5) * 92
        base = 100 + (i // 5) * 84
        row_color = COLORS.get(order[i // 5], (200, 200, 200))
        if cell is None:
            _empty_desk(d, cx, base, row_color)
            continue
        name, s = cell
        if name == "overflow":
            d.text((cx - 14, base - 34), s["label"], font=_font(20),
                   fill=(230, 237, 243))
            _draw_centered(d, cx, base + 10, "後面忙碌", (160, 170, 185))
            _empty_desk(d, cx, base, row_color)
            continue
        color = COLORS.get(name, (200, 200, 200))
        status = s.get("status", "idle")
        label, _ = _split_label(s)
        if s.get("main"):
            if label == "下班了":
                note_active(name)
                _empty_desk(d, cx, base, color)
            elif status == "working":
                note_active(name)
                _person(d, cx, base, color, tick=tick + i)
            elif status == "waiting":
                note_active(name)
                label = "等你!"
                _person(d, cx, base, color, state="waiting", tick=tick + i)
            elif status == "sleeping":
                # 等太久在座位上睡著，人還在，不是空位
                label = "睡著了"
                _person(d, cx, base, color, state="sleeping", tick=tick + i)
            else:
                label = idle_label(name, s.get("last_active_sec") or 0,
                                   main_provider=(name == main))
                if name == main or label in PRESENT:
                    _person(d, cx, base, color, state="idle", tick=tick + i)
                else:
                    _empty_desk(d, cx, base, color)
        else:
            _person(d, cx, base, color,
                    state=status if status in
                    ("waiting", "idle", "sleeping") else "working",
                    tick=tick + i)
            if status == "waiting":
                label = "等你!"
            elif status == "sleeping":
                label = "睡著了"
        if label:
            _draw_centered(d, cx, base + 8, label,
                           (210, 153, 34) if label == "等你!"
                           else (230, 237, 243))
            # 第二行：@帳號 剩餘%（下班了不標額度）
            if label != "下班了":
                qline = quota_line(s, providers.get(name, {}))
                if qline:
                    _draw_centered(d, cx, base + 23, qline,
                                   (170, 182, 198))
    return img
