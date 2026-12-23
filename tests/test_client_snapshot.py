import importlib.util
import queue
from pathlib import Path

from PIL import Image

_spec = importlib.util.spec_from_file_location(
    "turmo_client", Path(__file__).parent.parent / "client" / "client.py")
client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(client)


def test_save_snapshot_default_timestamped_png(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = client.save_snapshot(Image.new("RGB", (480, 320), "black"))
    assert path.parent == tmp_path
    assert path.name.startswith("turmo-snapshot-")
    assert path.suffix == ".png"
    assert Image.open(path).size == (480, 320)


def test_save_snapshot_custom_path_dir_and_collision(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    frame = Image.new("RGB", (320, 480), "white")
    path = client.save_snapshot(frame, "shots/current.png")
    assert path == tmp_path / "shots" / "current.png"
    again = client.save_snapshot(frame, "shots/current.png")
    assert again == tmp_path / "shots" / "current-2.png"
    in_dir = client.save_snapshot(frame, "shots/")
    assert in_dir.parent == tmp_path / "shots"
    assert in_dir.name.startswith("turmo-snapshot-")


def test_handle_snapshot_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    commands = queue.Queue()
    commands.put("snapshot exact.png")
    commands.put("bogus")
    client.handle_snapshot_commands(
        commands, Image.new("RGB", (480, 320), "black"))
    out = capsys.readouterr().out
    assert (tmp_path / "exact.png").exists()
    assert "snapshot 已存" in out
    assert "不認識的指令" in out

    commands.put("snapshot")
    client.handle_snapshot_commands(commands, None)
    assert "還沒有畫面可截" in capsys.readouterr().out


def test_display_frame_rotates_only_for_screen():
    frame = Image.new("RGB", (480, 320), "black")
    assert client.display_frame(frame, {"flipped": False}, True).size == (320, 480)
    assert client.display_frame(frame, {"flipped": True}, True).size == (320, 480)
    portrait = Image.new("RGB", (320, 480), "black")
    assert client.display_frame(portrait, {"flipped": True}, False).size == (320, 480)
