"""TURMO/Turing 3.5\" (USB 1a86:5722, Rev A 系) 送畫面。

協定（社群逆向，turing-smart-screen-python 同系）：
序列埠 115200，封包 = 5 bytes 座標編碼 + 1 byte 指令 + payload。
座標把 x, y, ex, ey 各 10 bits 打包成 40 bits。
DISPLAY_BITMAP(197) 後接 RGB565 little-endian 像素流，分段送避免塞爆緩衝。
螢幕開機預設直式 320x480，不送方向指令。
注意：新版 V1.1 硬體上游標示不支援，此模組在實機驗證前屬實驗性質。
"""
import time

VID, PID = 0x1A86, 0x5722
CMD_CLEAR, CMD_SCREEN_OFF, CMD_SCREEN_ON, CMD_BRIGHTNESS, CMD_BITMAP = \
    102, 108, 109, 110, 197


def encode_coords(x, y, ex, ey):
    return bytes([
        x >> 2,
        ((x & 0x3) << 6) | (y >> 4),
        ((y & 0xF) << 4) | (ex >> 6),
        ((ex & 0x3F) << 2) | (ey >> 8),
        ey & 0xFF,
    ])


def rgb565_le(image):
    """PIL RGB 圖 -> RGB565 little-endian bytes。"""
    px = image.convert("RGB").tobytes()
    out = bytearray(len(px) // 3 * 2)
    j = 0
    for i in range(0, len(px), 3):
        v = ((px[i] >> 3) << 11) | ((px[i + 1] >> 2) << 5) | (px[i + 2] >> 3)
        out[j], out[j + 1] = v & 0xFF, v >> 8
        j += 2
    return bytes(out)


def find_port():
    """回傳 (port, 說明)；找不到回 (None, 已看到的序列埠清單文字)。"""
    try:
        from serial.tools import list_ports
    except ImportError:
        raise RuntimeError("缺 pyserial，先在專案目錄跑：uv sync，再用 uv run 執行")
    seen = []
    for p in list_ports.comports():
        seen.append(f"{p.device} vid:pid={p.vid and hex(p.vid)}:{p.pid and hex(p.pid)} {p.description or ''} sn={p.serial_number or ''}")
        if (p.vid, p.pid) == (VID, PID) or "USB35INCHIPSV2" in (p.serial_number or ""):
            return p.device, "\n".join(seen)
    return None, "\n".join(seen) or "(沒有任何序列埠)"


class Screen:
    def __init__(self, port=None, brightness=25):
        import serial  # pyserial，延遲載入讓 --preview 不需要它
        if port is None:
            port, seen = find_port()
            if port is None:
                raise RuntimeError(
                    "找不到 1a86:5722 螢幕。看到的序列埠：\n" + seen +
                    "\n檢查：線要能傳資料（不是純充電線）、換 USB 孔、"
                    "Windows 裝置管理員看有沒有多出 USB 序列裝置。")
        self.ser = serial.Serial(port, 115200, timeout=1)
        self.port = port
        self.brightness = max(0, min(100, brightness))
        self.turn_on()
        self._cmd(CMD_CLEAR)

    def _cmd(self, cmd, x=0, y=0, ex=0, ey=0, payload=b""):
        self.ser.write(encode_coords(x, y, ex, ey) + bytes([cmd]) + payload)

    def set_brightness(self, brightness):
        """brightness 是百分比 0-100。協定把 level 放在 x 座標欄位，
        而且是反的：x=0 最亮、x=255 背光關。之前把百分比放在
        payload、x 留 0，等於一直送最亮——off 送 0 反而最亮。"""
        pct = max(0, min(100, int(brightness)))
        raw = round(255 * (100 - pct) / 100)
        self._cmd(CMD_BRIGHTNESS, x=raw)
        self.ser.flush()

    def turn_off(self):
        """關背光（108）並把亮度設到最暗；client 仍持續抓狀態。"""
        self.set_brightness(0)
        self._cmd(CMD_SCREEN_OFF)
        self.ser.flush()

    def turn_on(self):
        self._cmd(CMD_SCREEN_ON)
        # Rev A 高亮度會熱，預設 25%
        self.set_brightness(self.brightness)

    def show(self, image):
        w, h = image.size
        data = rgb565_le(image)
        self._cmd(CMD_BITMAP, 0, 0, w - 1, h - 1)
        row = w * 2
        chunk = row * 8  # 8 列一段，段間 1ms，緩衝小送太快會花屏
        for i in range(0, len(data), chunk):
            self.ser.write(data[i:i + chunk])
            time.sleep(0.001)
        self.ser.flush()

    def close(self):
        self.ser.close()
