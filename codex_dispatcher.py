#!/usr/bin/env python3
"""Preserve an existing Codex notifier and add the Telegram notifier."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


PROCESS_TIMEOUT_SECONDS = 30


def previous_notify_path() -> Path:
    return (
        Path.home()
        / ".config"
        / "agent-stop-notifier"
        / "codex-previous-notify.json"
    )


def telegram_notifier_path() -> Path:
    return Path(__file__).with_name("agent-stop-notifier")


def load_previous_notify(path: Path | None = None) -> list[str] | None:
    config_path = path or previous_notify_path()
    try:
        value: Any = json.loads(config_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        return None
    return value


def run_quietly(argv: list[str]) -> None:
    try:
        subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def main(argv: list[str] | None = None) -> int:
    event_arguments = list(sys.argv[1:] if argv is None else argv)
    previous = load_previous_notify()
    if previous:
        # Preserve the original Codex event arguments for the existing notifier.
        # Their contents are never parsed, printed, or written to a log.
        run_quietly([*previous, *event_arguments])
    run_quietly([str(telegram_notifier_path()), "codex", *event_arguments])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
