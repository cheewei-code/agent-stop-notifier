#!/usr/bin/env python3
"""Interactively store Telegram credentials without exposing them in argv."""

from __future__ import annotations

import getpass
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path


class ConfigurationError(Exception):
    pass


class ConfigurationExists(ConfigurationError):
    pass


def default_config_path() -> Path:
    return Path.home() / ".config" / "agent-stop-notifier" / "config.json"


def validate_value(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ConfigurationError(f"{name} must not be empty")
    if any(character.isspace() or ord(character) < 32 for character in cleaned):
        raise ConfigurationError(f"{name} must not contain whitespace or control characters")
    return cleaned


def backup_path(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.backup-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.backup-{stamp}-{counter}")
        counter += 1
    return candidate


def atomic_write_config(
    path: Path,
    bot_token: str,
    chat_id: str,
    *,
    overwrite: bool = False,
) -> str:
    token = validate_value("bot_token", bot_token)
    recipient = validate_value("chat_id", chat_id)
    if path.parent.is_symlink():
        raise ConfigurationError("configuration directory must not be a symbolic link")
    if path.is_symlink():
        raise ConfigurationError("configuration path must not be a symbolic link")
    if path.exists() and not path.is_file():
        raise ConfigurationError("configuration path must be a regular file")
    if path.exists() and not overwrite:
        raise ConfigurationExists("configuration already exists")

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    rendered = json.dumps(
        {"bot_token": token, "chat_id": recipient},
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    json.loads(rendered)

    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        temp_path.chmod(0o600)
        if path.exists():
            backup = backup_path(path)
            shutil.copy2(path, backup)
            backup.chmod(0o600)
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass

    path.chmod(0o600)
    return "updated" if overwrite else "created"


def main() -> int:
    if not sys.stdin.isatty():
        print("ERROR: credential configuration requires an interactive terminal.")
        return 1
    path = default_config_path()
    overwrite = False
    if path.exists() or path.is_symlink():
        answer = input(
            f"Configuration already exists at {path}. Replace it and keep a backup? [y/N] "
        )
        if answer.strip().lower() not in {"y", "yes"}:
            print("Configuration unchanged.")
            return 0
        overwrite = True

    print("Credentials are read with hidden input and are never printed.")
    try:
        bot_token = getpass.getpass("Telegram Bot token: ")
        chat_id = getpass.getpass("Telegram chat ID: ")
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration cancelled.")
        return 1
    try:
        result = atomic_write_config(
            path,
            bot_token,
            chat_id,
            overwrite=overwrite,
        )
    except ConfigurationError as exc:
        print(f"ERROR: {exc}")
        return 1
    finally:
        bot_token = ""
        chat_id = ""

    print(f"Configuration {result} securely at {path} (mode 600).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
