import queue
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "client"))
import client  # noqa: E402


def state(*statuses):
    return {"providers": [
        {"name": f"p{i}", "status": status,
         "seats": [{"status": status}], "subs": []}
        for i, status in enumerate(statuses)]}


def test_waiting_is_not_quiet_but_sleeping_is():
    assert not client.office_is_quiet(state("idle", "waiting", "idle"))
    assert client.office_is_quiet(state("idle", "sleeping", "idle"))
    assert not client.office_is_quiet(state("idle", "working", "idle"))
    assert not client.office_is_quiet(None)


def test_auto_off_after_sleeping_quiet_10_minutes_and_wakes_on_work():
    power = client.DisplayPower(10)
    sleeping = state("idle", "sleeping", "idle")
    assert not power.update(sleeping, 1000)
    assert not power.update(sleeping, 1000 + 599)
    assert power.update(sleeping, 1000 + 600)
    # 額度/時鐘變化不喚醒；有人工作或新等你才亮
    assert power.update(sleeping, 1000 + 900)
    assert not power.update(state("working", "sleeping", "idle"), 2000)
    assert not power.update(state("idle", "waiting", "idle"), 2001)


def test_manual_off_old_work_no_wake_new_work_wakes():
    power = client.DisplayPower(10)
    commands = queue.Queue()
    assert not power.update(state("working", "idle"), 50)
    commands.put("off")
    client.handle_commands(commands, None, power, now=100)
    # off 當下就在做的舊工作繼續做，不喚醒
    assert power.update(state("working", "idle"), 200)
    assert power.update(state("working", "idle"), 300)
    # 新工作進來（另一家開始工作）→ 自動亮
    assert not power.update(state("working", "working"), 400)
    # 亮了之後回到一般規則：安靜滿 10 分鐘自動關
    assert not power.update(state("sleeping", "sleeping"), 500)
    assert power.update(state("sleeping", "sleeping"), 1100)


def test_manual_off_waiting_turns_working_is_new_work():
    power = client.DisplayPower(10)
    commands = queue.Queue()
    assert not power.update(state("waiting"), 50)
    commands.put("off")
    client.handle_commands(commands, None, power, now=100)
    assert power.update(state("waiting"), 200)       # 還在等你，舊的
    assert not power.update(state("working"), 300)   # 開始做事，新工作


def test_manual_on_resets_quiet_timer():
    power = client.DisplayPower(10)
    commands = queue.Queue()
    assert not power.update(state("working"), 50)
    commands.put("off")
    client.handle_commands(commands, None, power, now=100)
    assert power.update(state("working"), 200)
    commands.put("on")
    client.handle_commands(commands, None, power, now=300)
    assert not power.update(state("sleeping"), 300)
    assert not power.update(state("sleeping"), 899)
    assert power.update(state("sleeping"), 900)


def test_auto_off_zero_disables():
    power = client.DisplayPower(0)
    assert not power.update(state("sleeping"), 0)
    assert not power.update(state("sleeping"), 999999)


def test_brightness_level_goes_in_x_reversed():
    # 協定：brightness level 放 x 欄位，0 最亮、255 背光關。
    # 之前放 payload、x=0，off 反而最亮（實機回報）。
    import screen as screen_mod
    sent = []
    scr = screen_mod.Screen.__new__(screen_mod.Screen)
    scr.brightness = 25
    scr.ser = type("S", (), {"write": lambda self, b: sent.append(b),
                             "flush": lambda self: None})()
    scr.set_brightness(0)
    packet = sent[-1]
    assert packet[5] == screen_mod.CMD_BRIGHTNESS
    assert packet[:5] == screen_mod.encode_coords(255, 0, 0, 0)
    scr.set_brightness(100)
    assert sent[-1][:5] == screen_mod.encode_coords(0, 0, 0, 0)
    scr.turn_off()
    assert sent[-1][5] == screen_mod.CMD_SCREEN_OFF



def test_on_off_message_not_duplicated(capsys):
    # 指令處理不印結果，主迴圈切換背光時印一次；已是該狀態才回一句。
    power = client.DisplayPower(10)
    commands = queue.Queue()
    commands.put("off")
    client.handle_commands(commands, None, power, now=1, screen_off=False)
    assert capsys.readouterr().out == ""
    commands.put("off")
    client.handle_commands(commands, None, power, now=2, screen_off=True)
    assert capsys.readouterr().out.count("已經關閉") == 1
    commands.put("on")
    client.handle_commands(commands, None, power, now=3, screen_off=True)
    assert capsys.readouterr().out == ""


def test_sleeping_seat_beats_provider_working_fallback():
    # Agy 睡著後彙總 status 被檔案掃描復活成 working 時，
    # 有 seats 就以 seats 為準，不然永遠不自動關
    st = {"providers": [{"name": "antigravity", "status": "working",
                         "seats": [{"status": "sleeping"}], "subs": []}]}
    assert client.office_is_quiet(st)
    # 沒 seats（舊 collector）才看彙總
    st["providers"][0]["seats"] = []
    assert not client.office_is_quiet(st)


def test_auto_off_inline_comment_and_bad_value_warns(capsys):
    assert client._float("0 # 停用", 10, "auto_off_minutes") == 0
    assert client._float("off", 10, "auto_off_minutes") == 10
    assert "看不懂" in capsys.readouterr().out
