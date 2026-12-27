import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "init_hooks", ROOT / "hooks" / "init_hooks.py")
init_hooks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(init_hooks)

HOOK = Path("/home/ada/.turmo/report.py")
PYTHON = "/usr/bin/python3"


def command(path, provider):
    return {"type": "command",
            "command": f'"{PYTHON}" "{path}" {provider}',
            "timeout": 5}


def turmo_commands(cfg, provider):
    target = cfg["turmo" if provider == "antigravity" else "hooks"]
    found = []
    for event, handlers in target.items():
        if event == "enabled":
            continue
        for entry in handlers:
            nested = entry.get("hooks", [entry]) \
                if isinstance(entry, dict) else []
            for handler in nested:
                cmd = handler.get("command") \
                    if isinstance(handler, dict) else None
                if init_hooks._is_turmo_command(cmd, provider):
                    found.append((event, cmd))
    return found


def test_codex_old_workspace_registration_is_migrated_and_deduped():
    canonical = {"matcher": "", "hooks": [command(HOOK, "codex")]}
    old = {"matcher": "", "hooks": [command(
        "/home/ada/workspaces/muse/turmo-token-screen/hooks/report.py",
        "codex")]}
    unrelated = {"matcher": "Bash", "hooks": [{
        "type": "command", "command": "echo keep-me", "timeout": 5}]}
    cfg = {"hooks": {"PreToolUse": [old, canonical, unrelated]}}

    added, removed, warnings = init_hooks.sync_provider_config(
        cfg, "codex", ["PreToolUse"], HOOK, PYTHON)

    assert (added, removed, warnings) == (0, 1, [])
    assert cfg["hooks"]["PreToolUse"] == [canonical, unrelated]
    assert turmo_commands(cfg, "codex") == [
        ("PreToolUse", canonical["hooks"][0]["command"])]


def test_codex_only_old_registration_is_replaced_with_canonical():
    cfg = {"hooks": {"Stop": [{"hooks": [command(
        "/home/ada/workspaces/muse/turmo-token-screen/hooks/report.py",
        "codex")]}]}}

    added, removed, _ = init_hooks.sync_provider_config(
        cfg, "codex", ["Stop"], HOOK, PYTHON)

    assert (added, removed) == (1, 1)
    assert cfg["hooks"]["Stop"] == [
        {"hooks": [command(HOOK, "codex")]}]


def test_existing_canonical_codex_hook_is_preserved_for_trust():
    existing = {"matcher": "", "hooks": [{
        "type": "command",
        "command": "python3 /home/ada/.turmo/report.py codex",
        "timeout": 5,
    }]}
    cfg = {"hooks": {"PreToolUse": [existing]}}

    added, removed, _ = init_hooks.sync_provider_config(
        cfg, "codex", ["PreToolUse"], HOOK, PYTHON)

    assert (added, removed) == (0, 0)
    assert cfg["hooks"]["PreToolUse"] == [existing]


def test_canonical_hook_with_dead_python_is_rewritten():
    existing = {"matcher": "", "hooks": [{
        "type": "command",
        "command": ('"/nonexistent/Downloads/turmo-token-screen/.venv/'
                    'Scripts/python.exe" "/home/ada/.turmo/report.py" codex'),
        "timeout": 5,
    }]}
    cfg = {"hooks": {"PreToolUse": [existing]}}

    added, removed, _ = init_hooks.sync_provider_config(
        cfg, "codex", ["PreToolUse"], HOOK, PYTHON)

    assert (added, removed) == (1, 1)
    assert cfg["hooks"]["PreToolUse"] == [
        {"matcher": "", "hooks": [command(HOOK, "codex")]}]


def test_antigravity_non_tool_events_are_flat_command_objects():
    wrong = {"hooks": [command(HOOK, "antigravity")]}
    old_tool = {"matcher": "", "hooks": [command(
        "/home/ada/workspaces/muse/turmo-token-screen/hooks/report.py",
        "antigravity")]}
    cfg = {"turmo": {
        "SessionStart": [wrong],
        "PreInvocation": [wrong],
        "PreToolUse": [old_tool],
        "Stop": [wrong],
    }}
    events = ["SessionStart", "PreInvocation", "PreToolUse", "Stop"]

    added, removed, warnings = init_hooks.sync_provider_config(
        cfg, "antigravity", events, HOOK, PYTHON)

    assert (added, removed, warnings) == (4, 4, [])
    for event in ("SessionStart", "PreInvocation", "Stop"):
        assert cfg["turmo"][event] == [command(HOOK, "antigravity")]
    assert cfg["turmo"]["PreToolUse"] == [
        {"matcher": "", "hooks": [command(HOOK, "antigravity")]}]
    assert len(turmo_commands(cfg, "antigravity")) == 4


def test_claude_dedupe_preserves_other_hooks_in_same_group():
    canonical = command(HOOK, "claude_code")
    old = command(
        "/home/ada/workspaces/muse/turmo-token-screen/hooks/report.py",
        "claude_code")
    unrelated = {"type": "command", "command": "echo keep-me"}
    cfg = {"hooks": {"PreToolUse": [
        {"matcher": "", "hooks": [old, unrelated]},
        {"matcher": "", "hooks": [canonical]},
    ]}}

    added, removed, _ = init_hooks.sync_provider_config(
        cfg, "claude_code", ["PreToolUse"], HOOK, PYTHON)

    assert (added, removed) == (0, 1)
    assert cfg["hooks"]["PreToolUse"] == [
        {"matcher": "", "hooks": [unrelated]},
        {"matcher": "", "hooks": [canonical]},
    ]


def test_windows_old_registration_is_recognized():
    old = (r'"C:\Users\ada\AppData\Local\Programs\Python\python.exe" '
           r'"C:\Users\ada\turmo-token-screen\hooks\report.py" codex')
    assert init_hooks._is_turmo_command(old, "codex")
    assert not init_hooks._is_turmo_command(
        r'"C:\Users\ada\my-tools\report.py" codex', "codex")


def test_codex_registers_full_lifecycle_events():
    events = init_hooks.EVENTS["codex"][1]
    assert events == [
        "SessionStart", "SessionEnd", "UserPromptSubmit",
        "PreToolUse", "PermissionRequest", "PostToolUse",
        "PreCompact", "PostCompact",
        "SubagentStart", "SubagentStop", "Stop", "Interrupt",
    ]
    cfg = {}
    added, removed, _ = init_hooks.sync_provider_config(
        cfg, "codex", events, HOOK, PYTHON)
    assert (added, removed) == (len(events), 0)
    assert cfg["hooks"]["PermissionRequest"][0]["matcher"] == ""
    assert cfg["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3
    assert cfg["hooks"]["Interrupt"][0]["hooks"][0]["timeout"] == 3


def test_claude_registers_session_end_and_permission_request():
    events = init_hooks.EVENTS["claude_code"][1]
    for event in ("SessionStart", "SessionEnd", "PermissionRequest",
                  "PostToolUseFailure", "PostCompact"):
        assert event in events


def test_antigravity_disabled_group_warns_without_reenabling():
    cfg = {"turmo": {"enabled": False}}

    _, _, warnings = init_hooks.sync_provider_config(
        cfg, "antigravity", ["SessionStart"], HOOK, PYTHON)

    assert cfg["turmo"]["enabled"] is False
    assert len(warnings) == 1
    assert "enabled=false" in warnings[0]
