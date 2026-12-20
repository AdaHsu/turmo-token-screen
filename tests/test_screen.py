import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "client"))
from PIL import Image  # noqa: E402
from screen import encode_coords, rgb565_le  # noqa: E402


def test_encode_full_frame():
    # 0,0 -> 319,479 打包後解回來要一致（10 bits x4）
    b = encode_coords(0, 0, 319, 479)
    v = int.from_bytes(b, "big")
    assert (v >> 30, (v >> 20) & 0x3FF, (v >> 10) & 0x3FF, v & 0x3FF) == (0, 0, 319, 479)


def test_rgb565():
    img = Image.new("RGB", (3, 1))
    img.putdata([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    data = rgb565_le(img)
    vals = [data[i] | data[i + 1] << 8 for i in range(0, 6, 2)]
    assert vals == [0xF800, 0x07E0, 0x001F]


def test_frame_size():
    assert len(rgb565_le(Image.new("RGB", (320, 480)))) == 320 * 480 * 2
