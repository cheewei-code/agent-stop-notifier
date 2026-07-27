#!/usr/bin/env python3
"""Install agent-stop-notifier and merge user-level agent configuration."""

from __future__ import annotations

import json
import os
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


def claude_hook(command: str) -> dict[str, Any]:
    return {"hooks": [{"type": "command", "command": command}]}


def merge_claude_settings(path: Path, command: str) -> str:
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
    stop_hooks = hooks.get("Stop")
    if stop_hooks is None:
        stop_hooks = []
        hooks["Stop"] = stop_hooks
    if not isinstance(stop_hooks, list):
        raise InstallError("Claude hooks.Stop must be a JSON array")

    for entry in stop_hooks:
        if not isinstance(entry, dict):
            raise InstallError("Claude hooks.Stop contains an unsupported entry")
        commands = entry.get("hooks")
        if not isinstance(commands, list):
            raise InstallError("Claude hooks.Stop entry has no valid hooks array")
        for hook in commands:
            if not isinstance(hook, dict):
                raise InstallError("Claude hooks.Stop contains an unsupported hook")
            if hook.get("type") == "command" and hook.get("command") == command:
                return "unchanged"

    stop_hooks.append(claude_hook(command))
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


def merge_codex_config(path: Path, command: str) -> str:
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
    if "notify" in parsed:
        if parsed["notify"] == desired:
            return "unchanged"
        raise ConfigConflict("Codex already has a conflicting top-level notify setting")

    assignment = f"notify = {json.dumps(desired)}\n"
    rendered = assignment + original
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
    source = Path(__file__).with_name("notifier.py")
    configure_source = Path(__file__).with_name("configure.py")
    executable = home / ".local" / "bin" / "agent-stop-notifier"
    configure_executable = home / ".local" / "bin" / "agent-stop-notifier-configure"
    config_dir = home / ".config" / "agent-stop-notifier"
    claude_settings = home / ".claude" / "settings.json"
    codex_config = home / ".codex" / "config.toml"
    command = str(executable)

    try:
        executable_result = install_executable(source, executable)
        configure_result = install_executable(configure_source, configure_executable)
        ensure_config_directory(config_dir)
        claude_result = merge_claude_settings(claude_settings, f"{command} claude")
        try:
            codex_result = merge_codex_config(codex_config, command)
        except ConfigConflict as exc:
            codex_result = f"CONFLICT — {exc}"
    except InstallError as exc:
        print(f"ERROR: {exc}")
        return 1
    except OSError:
        print("ERROR: installation failed due to a local filesystem error.")
        return 1

    print(f"Executable: {executable_result} — {executable}")
    print(f"Credential helper: {configure_result} — {configure_executable}")
    print(f"Config directory: ready — {config_dir}")
    print(f"Claude Stop hook: {claude_result} — {claude_settings}")
    print(f"Codex notify: {codex_result} — {codex_config}")
    if not (config_dir / "config.json").exists():
        print(f"Credentials: not configured — run {configure_executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
