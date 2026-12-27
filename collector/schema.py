"""正規化 JSON schema：三家統一成剩餘% + 重置時間。"""
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone


@dataclass
class Window:
    label: str                 # "5h" / "weekly"
    remaining_pct: float | None  # 0-100，None = 抓不到
    resets_at: str | None = None  # ISO8601 UTC
    group: str | None = None   # Antigravity model pool；其他家 None
    used_pct: float | None = None
    window_seconds: int | None = None


@dataclass
class Provider:
    name: str                  # claude_code / codex / antigravity
    status: str                # ok / stale / error
    windows: list[Window] = field(default_factory=list)
    pools: list[dict] = field(default_factory=list)  # antigravity 兩組池
    error: str | None = None
    plan: str | None = None
    extras: list[dict] = field(default_factory=list)
    reset_credits_available: int | None = None


def snapshot(providers: list[Provider]) -> dict:
    return {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "providers": [asdict(p) for p in providers],
    }
