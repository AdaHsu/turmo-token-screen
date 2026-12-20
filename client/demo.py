"""生產線顯示效果示範程式（假資料，真送畫面）。

  uv sync
  uv run python client/demo.py            # 自動找 1a86:5722，循環播放示範劇情到螢幕
  uv run python client/demo.py COM3       # 手動指定埠
  uv run python client/demo.py --preview  # 不送畫面，存 demo.gif

劇情：一輪約 11 秒，Claude 交付 patch 給 Codex、sub agent 亮滅、
Claude 最後變待料閃燈。Ctrl+C 結束。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from production import render_production  # noqa: E402

CYCLE = 48


def state_at(tick: int) -> dict:
    t = tick % CYCLE
    if t < 16:
        st = [("working", "改 code"), ("idle", "閒置"), ("working", "跑測試")]
        ho = None
    elif t < 24:
        st = [("handoff_out", "交付 patch"), ("handoff_in", "接收 patch"),
              ("working", "跑測試")]
        ho = {"from": "claude_code", "to": "codex", "label": "patch",
              "progress": (t - 16) / 7}
    elif t < 40:
        st = [("working", "寫文件"), ("working", "review patch"), ("idle", "閒置")]
        ho = None
    else:
        st = [("waiting", "等你確認"), ("working", "review patch"),
              ("working", "整理報告")]
        ho = None
    subs = [[{"label": "探索", "active": True}, {"label": "測試", "active": True}]
            if t < 24 else [{"label": "文件", "active": True}],
            [{"label": "檢查", "active": True}] if t >= 16 else [],
            [{"label": "驗證", "active": True}] if t < 24 or t >= 40 else []]
    names = ["claude_code", "codex", "antigravity"]
    quotas = [72, 18, 88]
    return {"demo": True, "handoff": ho,
            "output": {"claude_code": 12, "codex": 5, "antigravity": 8},
            "providers": [{"name": n, "status": s, "task": task,
                           "quota_pct": q, "subs": sb}
                          for n, (s, task), q, sb in zip(names, st, quotas, subs)]}


def main():
    args = [a for a in sys.argv[1:]]
    if "--preview" in args:
        frames = [render_production(state_at(t), t).resize((640, 960), 0)
                  for t in range(CYCLE)]
        out = Path(__file__).parent / "demo.gif"
        frames[0].save(out, save_all=True, append_images=frames[1:],
                       duration=220, loop=0)
        print("saved", out)
        return
    from screen import Screen, find_port
    port = next((a for a in args if not a.startswith("-")), None)
    if port is None:
        port, seen = find_port()
        print("序列埠清單：\n" + seen)
        if port is None:
            print("找不到螢幕：檢查線（要能傳資料）、USB 孔、裝置管理員。")
            return
    scr = Screen(port)
    print(f"送畫面中：{port}，Ctrl+C 結束")
    tick = 0
    try:
        while True:
            scr.show(render_production(state_at(tick), tick))
            tick += 1
            time.sleep(0.22)
    except KeyboardInterrupt:
        print("結束")


if __name__ == "__main__":
    main()
