"""生產線渲染：三家主線 + sub agent 小工站 + 交付包裹。320×480。
狀態資料格式（collector 之後照這個給）：
{"providers": [{"name","status": working|waiting|idle|handoff_out|handoff_in,
  "task","quota_pct","subs":[{"label","active"}]}],
 "handoff": {"from","to","label","progress":0-1} | None,
 "output": {"claude_code":12,...}}"""
from PIL import Image, ImageDraw, ImageFont

W, H = 320, 480
COLORS = {"claude_code": (217, 119, 87), "codex": (88, 166, 255),
          "antigravity": (63, 185, 80)}
NAMES = {"claude_code": "Claude Code", "codex": "Codex",
         "antigravity": "Antigravity"}
STATUS_TXT = {"working": "運轉中", "waiting": "待料", "idle": "停機",
              "handoff_out": "交付中", "handoff_in": "接收中"}


def _font(size):
    for p in ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
              "C:/Windows/Fonts/msjh.ttc",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_production(state: dict, tick: int = 0) -> Image.Image:
    img = Image.new("RGB", (W, H), (18, 22, 30))
    d = ImageDraw.Draw(img)
    d.text((16, 10), "Agent 生產線", font=_font(20), fill=(230, 237, 243))
    if state.get("demo"):
        d.text((W - 64, 14), "DEMO", font=_font(12), fill=(248, 81, 73))
    fetched = state.get("fetched_at") or ""
    if fetched:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
            label = dt.astimezone().strftime("%H:%M:%S")
        except ValueError:
            label = str(fetched)[-8:]
        d.text((W - 64, 14), label, font=_font(12), fill=(139, 148, 158))
    providers = state.get("providers", [])
    y = 50
    tops = {}
    for p in providers:
        name, color = p["name"], COLORS.get(p["name"], (200, 200, 200))
        status = p.get("status", "idle")
        active = status in ("working", "handoff_out", "handoff_in")
        tops[name] = y
        d.rounded_rectangle([16, y, 304, y + 110], 10, fill=(28, 34, 46),
                            outline=color if active else (60, 70, 88), width=2)
        d.text((28, y + 8), NAMES.get(name, name), font=_font(18), fill=color)
        lc = (63, 185, 80) if status == "working" else \
            (210, 153, 34) if status != "idle" else (120, 130, 145)
        if status == "waiting" and tick % 2:
            lc = (90, 70, 30)
        d.ellipse([W - 104, y + 11, W - 90, y + 25], fill=lc)
        d.text((W - 84, y + 10), STATUS_TXT.get(status, status),
               font=_font(14), fill=(230, 237, 243))
        d.rectangle([28, y + 40, 292, y + 52], fill=(45, 52, 66))
        off = (tick * 6) % 24 if active else 0
        for x in range(28 + off, 292, 24):
            d.ellipse([x, y + 43, x + 9, y + 51], fill=(90, 100, 118))
        if active:
            for k in range(2):
                x = 50 + ((tick * 10 + k * 110) % 200)
                d.rectangle([x, y + 24, x + 28, y + 40], fill=color)
                d.rectangle([x + 4, y + 28, x + 24, y + 32], fill=(255, 255, 255))
        x = 28
        for sub in p.get("subs", [])[:3]:
            c = color if sub.get("active") else (90, 100, 118)
            d.rounded_rectangle([x, y + 58, x + 72, y + 84], 6,
                                fill=(22, 27, 38), outline=c, width=2)
            d.ellipse([x + 7, y + 66, x + 16, y + 75],
                      fill=(63, 185, 80) if sub.get("active") else (90, 100, 118))
            d.text((x + 21, y + 62), sub.get("label", ""), font=_font(13),
                   fill=(230, 237, 243))
            x += 80
        d.text((28, y + 88), p.get("task", ""), font=_font(14),
               fill=(200, 210, 220))
        q = p.get("quota_pct")
        if q is not None:
            d.text((W - 64, y + 88), f"{q:.0f}%", font=_font(14),
                   fill=(248, 81, 73) if q < 20 else (139, 148, 158))
        y += 126
    ho = state.get("handoff")
    if ho and ho["from"] in tops and ho["to"] in tops:
        y0, y1 = tops[ho["from"]] + 110, tops[ho["to"]]
        d.line([262, y0, 262, y1], fill=(210, 153, 34), width=4)
        py = int(y0 + (y1 - y0 - 18) * ho.get("progress", 0))
        d.rectangle([246, py, 278, py + 18], fill=COLORS.get(ho["from"], (200,) * 3))
        d.text((110, y0 + 2), f"交付 {ho.get('label','')} → {NAMES.get(ho['to'], ho['to'])}",
               font=_font(13), fill=(210, 153, 34))
    out = state.get("output") or {}
    d.rectangle([0, H - 34, W, H], fill=(13, 17, 23))
    d.text((12, H - 27),
           f"今日產出  Claude {out.get('claude_code',0)} · Codex {out.get('codex',0)} · Antigrav. {out.get('antigravity',0)}",
           font=_font(14), fill=(200, 210, 220))
    return img
