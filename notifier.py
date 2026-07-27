#!/usr/bin/env python3
"""Send a privacy-preserving agent stop notification through Telegram."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MESSAGES = {
    "claude": "Claude Code 已停止，请到电脑查看。",
    "codex": "Codex 已停止，请到电脑查看。",
    "test": "测试程序已停止，请到电脑查看。",
}
FALLBACK_MESSAGE = "AI coding agent 已停止，请到电脑查看。"
REQUEST_TIMEOUT_SECONDS = 10


class NotificationError(Exception):
    """A safe-to-report notification failure without credential details."""


def message_for(agent: str) -> str:
    return MESSAGES.get(agent, FALLBACK_MESSAGE)


def default_config_path() -> Path:
    return Path.home() / ".config" / "agent-stop-notifier" / "config.json"


def default_log_path() -> Path:
    return Path.home() / ".config" / "agent-stop-notifier" / "notify.log"


def load_config(path: Path | None = None) -> dict[str, str]:
    config_path = path or default_config_path()
    try:
        raw = config_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise NotificationError("configuration is missing") from exc
    except OSError as exc:
        raise NotificationError("configuration cannot be read") from exc

    try:
        data: Any = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise NotificationError("configuration is invalid JSON") from exc

    if not isinstance(data, dict):
        raise NotificationError("configuration must be a JSON object")
    bot_token = data.get("bot_token")
    chat_id = data.get("chat_id")
    if not isinstance(bot_token, str) or not bot_token.strip():
        raise NotificationError("configuration bot_token is missing")
    if not isinstance(chat_id, (str, int)) or not str(chat_id).strip():
        raise NotificationError("configuration chat_id is missing")
    return {"bot_token": bot_token.strip(), "chat_id": str(chat_id).strip()}


def append_safe_log(reason: str, path: Path | None = None) -> None:
    """Log only a controlled reason string; never log exception or event data."""
    log_path = path or default_log_path()
    safe_reasons = {
        "configuration is missing",
        "configuration cannot be read",
        "configuration is invalid JSON",
        "configuration must be a JSON object",
        "configuration bot_token is missing",
        "configuration chat_id is missing",
        "network request failed",
        "network request timed out",
        "Telegram HTTP error",
        "Telegram response is invalid",
        "Telegram API rejected notification",
        "unexpected notification failure",
    }
    safe_reason = reason if reason in safe_reasons else "unexpected notification failure"
    try:
        log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(log_path.parent, 0o700)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"{timestamp} notification failed: {safe_reason}\n")
        os.chmod(log_path, 0o600)
    except OSError:
        pass


def send_notification(
    agent: str,
    *,
    config_path: Path | None = None,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> None:
    config = load_config(config_path)
    payload = json.dumps(
        {"chat_id": config["chat_id"], "text": message_for(agent)},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{config['bot_token']}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            response_body = response.read()
    except TimeoutError as exc:
        raise NotificationError("network request timed out") from exc
    except HTTPError as exc:
        raise NotificationError("Telegram HTTP error") from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise NotificationError("network request timed out") from exc
        raise NotificationError("network request failed") from exc
    except OSError as exc:
        raise NotificationError("network request failed") from exc

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise NotificationError("Telegram response is invalid") from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise NotificationError("Telegram API rejected notification")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    agent = args[0] if args else ""
    # Codex may append event JSON. Only the explicit flag is inspected; all other
    # trailing arguments are deliberately ignored and never logged.
    strict = "--strict" in args[1:]
    try:
        send_notification(agent)
    except NotificationError as exc:
        append_safe_log(str(exc))
        return 1 if strict else 0
    except Exception:
        append_safe_log("unexpected notification failure")
        return 1 if strict else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
