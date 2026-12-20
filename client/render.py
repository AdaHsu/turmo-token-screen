"""320×480 三區版面渲染（Pillow）。剩餘% + bar + 重置倒數，右上角資料新鮮度。
抓不到的區變灰並標最後同步，不假裝即時。"""
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFont

W, H = 320, 480
BG = (13, 17, 23)
FG = (230, 237, 243)
MUTED = (139, 148, 158)
COLORS = {"claude_code": (217, 119, 87), "codex": (88, 166, 255),
          "antigravity": (63, 185, 80)}
NAMES = {"claude_code": "Claude Code", "codex": "Codex",
         "antigravity": "Antigravity"}


def _font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "C:/Windows/Fonts/segoeuib.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _countdown(resets_at):
    if not resets_at:
        return ""
    try:
        t = datetime.fromisoformat(str(resets_at).replace("Z", "+00:00"))
    except ValueError:
        return ""
    secs = (t - datetime.now(timezone.utc)).total_seconds()
    if secs <= 0:
        return "reset soon"
    d, h, m = int(secs // 86400), int(secs % 86400 // 3600), int(secs % 3600 // 60)
    return f"{d}d {h}h" if d else f"{h}h {m}m"


def _bar(d, x, y, w, pct, color):
    d.rounded_rectangle([x, y, x + w, y + 14], 7, fill=(33, 38, 45))
    if pct is not None:
        fill = (248, 81, 73) if pct < 20 else (210, 153, 34) if pct < 50 else color
        d.rounded_rectangle([x, y, x + max(14, w * pct / 100), y + 14], 7, fill=fill)


def _window_row(d, x, y, w, label, win, color, grey):
    pct = win.get("remaining_pct") if win else None
    d.text((x, y), label, font=_font(15), fill=MUTED if grey else FG)
    txt = "--%" if pct is None else f"{pct:.0f}%"
    d.text((x + w - 52, y - 2), txt, font=_font(20), fill=MUTED if grey else FG)
    _bar(d, x, y + 21, w, pct, color)
    cd = _countdown(win.get("resets_at")) if win else ""
    if cd:
        d.text((x + 62, y + 1), cd, font=_font(12), fill=MUTED)
    return y + 36


def render(snap: dict) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    fetched = snap.get("fetched_at", "")
    age = ""
    try:
        t = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
        mins = int((datetime.now(timezone.utc) - t).total_seconds() // 60)
        age = f"{mins}m ago"
    except ValueError:
        pass
    d.text((W - 70, 8), age, font=_font(13), fill=MUTED)

    providers = {p["name"]: p for p in snap.get("providers", [])}
    y = 20
    for name in ("claude_code", "codex", "antigravity"):
        p = providers.get(name, {"status": "error", "windows": [], "pools": []})
        grey = p.get("status") != "ok"
        d.text((16, y), NAMES[name], font=_font(22),
               fill=MUTED if grey else COLORS[name])
        y += 27
        if name == "antigravity" and p.get("pools"):
            for pool in p["pools"]:
                d.text((16, y), pool.get("name", "?"), font=_font(14), fill=MUTED)
                y += 16
                wins = {w["label"]: w for w in pool.get("windows", [])}
                for label in ("5h", "weekly"):
                    y = _window_row(d, 16, y, W - 32, label, wins.get(label),
                                    COLORS[name], grey)
        else:
            wins = {w["label"]: w for w in p.get("windows", [])}
            for label in ("5h", "weekly"):
                y = _window_row(d, 16, y, W - 32, label, wins.get(label),
                                COLORS[name], grey)
        y += 2
        d.line([16, y, W - 16, y], fill=(33, 38, 45))
        y += 6
    return img
