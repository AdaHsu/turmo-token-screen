"""免 VM、免 config 的點亮測試：在插著螢幕的 PC 上跑。

  uv sync
  uv run python client/test_screen.py            # 自動找 1a86:5722，推一張測試圖
  uv run python client/test_screen.py COM3       # 手動指定埠（Linux: /dev/ttyACM0）
  uv run python client/test_screen.py --preview  # 不送畫面，只存 test-preview.png

螢幕插上電不亮是正常的：它沒有開機畫面，要有軟體送圖才亮。
這支就是那個送圖軟體的最小版。跑完把輸出整段貼回聊天室即可判讀：
有亮 = 線/螢幕/協定都通；有埠沒亮 = 可能是新版硬體協定不同；
沒埠 = 線或 USB 孔問題。
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
from render import render, _font  # noqa: E402

SAMPLE = {"fetched_at": "", "providers": [
    {"name": n, "status": "ok", "windows": [
        {"label": "5h", "remaining_pct": p, "resets_at": None},
        {"label": "weekly", "remaining_pct": q, "resets_at": None}],
     "pools": []}
    for n, p, q in [("claude_code", 72, 45), ("codex", 88, 63)]] + [
    {"name": "antigravity", "status": "ok", "windows": [], "pools": [
        {"name": "Gemini", "windows": [
            {"label": "5h", "remaining_pct": 91, "resets_at": None},
            {"label": "weekly", "remaining_pct": 57, "resets_at": None}]},
        {"name": "Claude/GPT", "windows": [
            {"label": "5h", "remaining_pct": 34, "resets_at": None},
            {"label": "weekly", "remaining_pct": 18, "resets_at": None}]}]}]}


def test_image():
    img = render(SAMPLE)
    d = ImageDraw.Draw(img)
    d.text((16, 452), "TEST - sample data", font=_font(16), fill=(248, 81, 73))
    return img


def main():
    args = [a for a in sys.argv[1:]]
    img = test_image()
    if "--preview" in args:
        out = Path(__file__).parent / "test-preview.png"
        img.save(out)
        print("saved", out)
        return
    from screen import Screen, find_port
    try:
        import serial  # noqa: F401
    except ImportError:
        print("缺 pyserial，先跑：uv sync")
        return
    port = next((a for a in args if not a.startswith("-")), None)
    if port is None:
        port, seen = find_port()
        print("序列埠清單：\n" + seen)
        if port is None:
            print("\n找不到 1a86:5722。換能傳資料的線、換 USB 孔再試；"
                  "Windows 看裝置管理員有沒有 USB 序列裝置。")
            return
    print("送圖到", port, "...")
    scr = Screen(port)
    scr.show(img)
    scr.close()
    print("推完了。螢幕應該亮起三家測試版面（底部紅字 TEST）。"
          "沒亮或花屏，把這段輸出貼回來，我判讀是協定版本還是線的問題。")


if __name__ == "__main__":
    main()
