#!/usr/bin/env python3
"""Install agent-stop-notifier and merge user-level agent configuration."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - guarded by the Python version check
    tomllib = None  # type: ignore[assignment]


class InstallError(Exception):
    pass


class ConfigConflict(InstallError):
    pass


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def backup_path(path: Path) -> Path:
    candidate = path.with_name(f"{path.name}.backup-{timestamp()}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.backup-{timestamp()}-{counter}")
        counter += 1
    return candidate


def atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def install_executable(source: Path, destination: Path) -> str:
    destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    source_bytes = source.read_bytes()
    if destination.is_symlink():
        raise InstallError("executable destination must not be a symbolic link")
    if destination.exists() and not destination.is_file():
        raise InstallError("executable destination must be a regular file")
    if destination.exists() and destination.read_bytes() == source_bytes:
        destination.chmod(0o755)
        return "unchanged"
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(source_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        temp_path.chmod(0o755)
        os.replace(temp_path, destination)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
    return "installed"


def ensure_config_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    config = path / "config.json"
    if config.exists():
        config.chmod(0o600)


def command_hook(command: str) -> dict[str, Any]:
    return {"hooks": [{"type": "command", "command": command}]}


def remove_commands_from_hook_event(
    hooks: dict[str, Any],
    event: str,
    commands_to_remove: set[str],
) -> bool:
    groups = hooks.get(event)
    if groups is None:
        return False
    if not isinstance(groups, list):
        raise InstallError(f"Claude hooks.{event} must be a JSON array")
    changed = False
    retained_groups = []
    for entry in groups:
        if not isinstance(entry, dict):
            raise InstallError(f"Claude hooks.{event} contains an unsupported entry")
        commands = entry.get("hooks")
        if not isinstance(commands, list):
            raise InstallError(f"Claude hooks.{event} entry has no valid hooks array")
        retained_commands = []
        for hook in commands:
            if not isinstance(hook, dict):
                raise InstallError(f"Claude hooks.{event} contains an unsupported hook")
            if (
                hook.get("type") == "command"
                and hook.get("command") in commands_to_remove
            ):
                changed = True
            else:
                retained_commands.append(hook)
        if retained_commands:
            retained_entry = dict(entry)
            retained_entry["hooks"] = retained_commands
            retained_groups.append(retained_entry)
    if retained_groups:
        hooks[event] = retained_groups
    else:
        del hooks[event]
    return changed


def ensure_command_hook(
    hooks: dict[str, Any],
    event: str,
    command: str,
) -> bool:
    groups = hooks.get(event)
    if groups is None:
        groups = []
        hooks[event] = groups
    if not isinstance(groups, list):
        raise InstallError(f"Claude hooks.{event} must be a JSON array")
    for entry in groups:
        if not isinstance(entry, dict):
            raise InstallError(f"Claude hooks.{event} contains an unsupported entry")
        commands = entry.get("hooks")
        if not isinstance(commands, list):
            raise InstallError(f"Claude hooks.{event} entry has no valid hooks array")
        for hook in commands:
            if not isinstance(hook, dict):
                raise InstallError(f"Claude hooks.{event} contains an unsupported hook")
            if hook.get("type") == "command" and hook.get("command") == command:
                return False
    groups.append(command_hook(command))
    return True


def merge_claude_settings(path: Path, executable: str) -> str:
    if path.is_symlink():
        raise InstallError("Claude settings must not be a symbolic link")
    existed = path.exists()
    if existed:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InstallError("Claude settings JSON is invalid or unreadable") from exc
        if not isinstance(data, dict):
            raise InstallError("Claude settings root must be a JSON object")
    else:
        data = {}

    hooks = data.get("hooks")
    if hooks is None:
        hooks = {}
        data["hooks"] = hooks
    if not isinstance(hooks, dict):
        raise InstallError("Claude hooks must be a JSON object")
    legacy_command = f"{executable} claude"
    stop_command = f"{executable} claude-stop"
    cancel_command = f"{executable} claude-cancel"
    changed = remove_commands_from_hook_event(
        hooks,
        "Notification",
        {legacy_command, stop_command, cancel_command},
    )
    changed = (
        remove_commands_from_hook_event(hooks, "Stop", {legacy_command})
        or changed
    )
    changed = ensure_command_hook(hooks, "Stop", stop_command) or changed
    for event in ("UserPromptSubmit", "PreToolUse", "SubagentStart", "PostToolBatch"):
        changed = ensure_command_hook(hooks, event, cancel_command) or changed
    if not changed:
        return "unchanged"

    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    json.loads(rendered)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if existed:
        shutil.copy2(path, backup_path(path))
    atomic_write(path, rendered)
    json.loads(path.read_text(encoding="utf-8"))
    return "installed"


def codex_prompt_hook(command: str) -> dict[str, Any]:
    return {"hooks": [{"type": "command", "command": command}]}


def merge_codex_hooks(path: Path, command: str) -> str:
    if path.is_symlink():
        raise InstallError("Codex hooks must not be a symbolic link")
    existed = path.exists()
    if existed:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InstallError("Codex hooks JSON is invalid or unreadable") from exc
        if not isinstance(data, dict):
            raise InstallError("Codex hooks root must be a JSON object")
    else:
        data = {}

    hooks = data.get("hooks")
    if hooks is None:
        hooks = {}
        data["hooks"] = hooks
    if not isinstance(hooks, dict):
        raise InstallError("Codex hooks must be a JSON object")
    prompt_hooks = hooks.get("UserPromptSubmit")
    if prompt_hooks is None:
        prompt_hooks = []
        hooks["UserPromptSubmit"] = prompt_hooks
    if not isinstance(prompt_hooks, list):
        raise InstallError("Codex hooks.UserPromptSubmit must be a JSON array")

    for entry in prompt_hooks:
        if not isinstance(entry, dict):
            raise InstallError(
                "Codex hooks.UserPromptSubmit contains an unsupported entry"
            )
        commands = entry.get("hooks")
        if not isinstance(commands, list):
            raise InstallError(
                "Codex hooks.UserPromptSubmit entry has no valid hooks array"
            )
        for hook in commands:
            if not isinstance(hook, dict):
                raise InstallError(
                    "Codex hooks.UserPromptSubmit contains an unsupported hook"
                )
            if hook.get("type") == "command" and hook.get("command") == command:
                return "unchanged"

    prompt_hooks.append(codex_prompt_hook(command))
    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    json.loads(rendered)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if existed:
        shutil.copy2(path, backup_path(path))
    atomic_write(path, rendered)
    json.loads(path.read_text(encoding="utf-8"))
    return "installed"


def _notify_value(command: str) -> list[str]:
    return [command, "codex"]


def store_previous_notify(path: Path, command: list[str]) -> str:
    if path.is_symlink():
        raise InstallError("Codex previous-notify config must not be a symbolic link")
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InstallError("Codex previous-notify config is invalid") from exc
        if existing == command:
            path.chmod(0o600)
            return "unchanged"
        raise ConfigConflict("Codex previous-notify config already stores another command")
    atomic_write(path, json.dumps(command, ensure_ascii=False, indent=2) + "\n")
    return "stored"


def replace_top_level_notify(original: str, assignment: str) -> str:
    table_match = re.search(r"(?m)^[ \t]*\[", original)
    top_level_end = table_match.start() if table_match else len(original)
    top_level = original[:top_level_end]
    matches = list(
        re.finditer(r"(?m)^[ \t]*notify[ \t]*=[^\r\n]*(?:\r?\n|$)", top_level)
    )
    if len(matches) != 1:
        raise ConfigConflict(
            "Codex top-level notify is not a safely replaceable single-line setting"
        )
    match = matches[0]
    try:
        single_line_value = tomllib.loads(match.group())
    except tomllib.TOMLDecodeError as exc:
        raise ConfigConflict(
            "Codex top-level notify is not a safely replaceable single-line setting"
        ) from exc
    if "notify" not in single_line_value:
        raise ConfigConflict(
            "Codex top-level notify is not a safely replaceable single-line setting"
        )
    return original[: match.start()] + assignment + original[match.end() :]


def merge_codex_config(
    path: Path,
    command: str,
    *,
    dispatcher: str | None = None,
    previous_notify_path: Path | None = None,
) -> str:
    if tomllib is None:
        raise InstallError("Python 3.11+ is required to validate Codex TOML")
    if path.is_symlink():
        raise InstallError("Codex config must not be a symbolic link")
    existed = path.exists()
    if existed:
        try:
            original = path.read_text(encoding="utf-8")
            parsed = tomllib.loads(original)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise InstallError("Codex config TOML is invalid or unreadable") from exc
    else:
        original = ""
        parsed = {}

    desired = _notify_value(command)
    had_notify = "notify" in parsed
    if had_notify:
        if parsed["notify"] == desired:
            return "unchanged"
        if (
            dispatcher is None
            or previous_notify_path is None
            or not isinstance(parsed["notify"], list)
            or not parsed["notify"]
            or not all(isinstance(item, str) and item for item in parsed["notify"])
        ):
            raise ConfigConflict("Codex already has a conflicting top-level notify setting")
        dispatcher_value = [dispatcher]
        if parsed["notify"] == dispatcher_value:
            return "unchanged"
        if parsed["notify"][0] in {command, dispatcher}:
            raise ConfigConflict("Codex notify cannot be safely wrapped without recursion")
        replace_top_level_notify(
            original,
            f"notify = {json.dumps(dispatcher_value)}\n",
        )
        store_previous_notify(previous_notify_path, parsed["notify"])
        desired = dispatcher_value

    assignment = f"notify = {json.dumps(desired)}\n"
    rendered = (
        replace_top_level_notify(original, assignment)
        if had_notify
        else assignment + original
    )
    tomllib.loads(rendered)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if existed:
        shutil.copy2(path, backup_path(path))
    atomic_write(path, rendered)
    tomllib.loads(path.read_text(encoding="utf-8"))
    return "installed"


def main() -> int:
    if sys.version_info < (3, 11):
        print("ERROR: Python 3.11 or newer is required.")
        return 1

    home = Path.home()
    merge_codex_notify = "--merge-codex-notify" in sys.argv[1:]
    unknown_args = [
        argument
        for argument in sys.argv[1:]
        if argument != "--merge-codex-notify"
    ]
    if unknown_args:
        print("ERROR: unsupported installer argument.")
        return 1
    source = Path(__file__).with_name("notifier.py")
    configure_source = Path(__file__).with_name("configure.py")
    dispatcher_source = Path(__file__).with_name("codex_dispatcher.py")
    executable = home / ".local" / "bin" / "agent-stop-notifier"
    configure_executable = home / ".local" / "bin" / "agent-stop-notifier-configure"
    dispatcher_executable = (
        home / ".local" / "bin" / "agent-stop-notifier-codex-dispatcher"
    )
    config_dir = home / ".config" / "agent-stop-notifier"
    previous_notify = config_dir / "codex-previous-notify.json"
    claude_settings = home / ".claude" / "settings.json"
    codex_config = home / ".codex" / "config.toml"
    codex_hooks = home / ".codex" / "hooks.json"
    command = str(executable)

    try:
        executable_result = install_executable(source, executable)
        configure_result = install_executable(configure_source, configure_executable)
        dispatcher_result = install_executable(
            dispatcher_source,
            dispatcher_executable,
        )
        ensure_config_directory(config_dir)
        claude_result = merge_claude_settings(claude_settings, command)
        try:
            codex_result = merge_codex_config(
                codex_config,
                command,
                dispatcher=str(dispatcher_executable) if merge_codex_notify else None,
                previous_notify_path=previous_notify if merge_codex_notify else None,
            )
            codex_hook_result = merge_codex_hooks(
                codex_hooks,
                f"{command} codex-cancel",
            )
        except ConfigConflict as exc:
            codex_result = f"CONFLICT — {exc}"
            codex_hook_result = "not installed because Codex notify conflicts"
    except InstallError as exc:
        print(f"ERROR: {exc}")
        return 1
    except OSError:
        print("ERROR: installation failed due to a local filesystem error.")
        return 1

    print(f"Executable: {executable_result} — {executable}")
    print(f"Credential helper: {configure_result} — {configure_executable}")
    print(f"Codex dispatcher: {dispatcher_result} — {dispatcher_executable}")
    print(f"Config directory: ready — {config_dir}")
    print(f"Claude completion hook: {claude_result} — {claude_settings}")
    print(f"Codex notify: {codex_result} — {codex_config}")
    print(f"Codex prompt hook: {codex_hook_result} — {codex_hooks}")
    if not (config_dir / "config.json").exists():
        print(f"Credentials: not configured — run {configure_executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
