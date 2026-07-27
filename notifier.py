#!/usr/bin/env python3
"""Send a privacy-preserving agent stop notification through Telegram."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MESSAGES = {
    "claude": "Claude Code has stopped. Please check your computer.",
    "codex": "Codex has stopped. Please check your computer.",
    "test": "The test program has stopped. Please check your computer.",
}
FALLBACK_MESSAGE = "The AI coding agent has stopped. Please check your computer."
REQUEST_TIMEOUT_SECONDS = 10
CODEX_QUIET_SECONDS = 10
CLAUDE_QUIET_SECONDS = 30
CLAUDE_ACTIVITY_EVENTS = {
    "UserPromptSubmit",
    "PreToolUse",
    "SubagentStart",
    "PostToolBatch",
}


class NotificationError(Exception):
    """A safe-to-report notification failure without credential details."""


def message_for(agent: str) -> str:
    return MESSAGES.get(agent, FALLBACK_MESSAGE)


def default_config_path() -> Path:
    return Path.home() / ".config" / "agent-stop-notifier" / "config.json"


def default_log_path() -> Path:
    return Path.home() / ".config" / "agent-stop-notifier" / "notify.log"


def codex_pending_path(key: str) -> Path:
    return (
        Path.home()
        / ".config"
        / "agent-stop-notifier"
        / f"codex-pending-{key}.token"
    )


def claude_pending_path(key: str) -> Path:
    return (
        Path.home()
        / ".config"
        / "agent-stop-notifier"
        / f"claude-pending-{key}.token"
    )


def codex_event(args: list[str]) -> dict[str, Any] | None:
    for argument in args:
        if argument == "--strict":
            continue
        try:
            value: Any = json.loads(argument)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(value, dict) and value.get("type") == "agent-turn-complete":
            return value
    return None


def codex_event_key(event: dict[str, Any]) -> str:
    session_id = event.get("thread-id", event.get("session_id"))
    identity = (
        session_id
        if isinstance(session_id, str) and session_id
        else "unknown-thread"
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def store_pending_token(path: Path, token: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise NotificationError("notification state cannot be written")
    os.chmod(path.parent, 0o700)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".codex-pending-",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(token)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, path)
    except OSError as exc:
        if temporary_name is not None:
            try:
                Path(temporary_name).unlink()
            except OSError:
                pass
        raise NotificationError("notification state cannot be written") from exc


def schedule_codex_notification(
    event: dict[str, Any],
    *,
    executable: Path | None = None,
) -> None:
    key = codex_event_key(event)
    token = secrets.token_urlsafe(24)
    state_path = codex_pending_path(key)
    store_pending_token(state_path, token)
    program = executable or Path(__file__).resolve()
    try:
        subprocess.Popen(
            [sys.executable, str(program), "_codex-worker", key, token],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        try:
            if state_path.read_text(encoding="utf-8") == token:
                state_path.unlink()
        except OSError:
            pass
        raise NotificationError("notification worker cannot be started") from exc


def cancel_codex_notification(event: dict[str, Any]) -> None:
    state_path = codex_pending_path(codex_event_key(event))
    try:
        state_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise NotificationError("notification state cannot be removed") from exc


def schedule_claude_notification(
    event: dict[str, Any],
    *,
    executable: Path | None = None,
) -> None:
    key = codex_event_key(event)
    token = secrets.token_urlsafe(24)
    state_path = claude_pending_path(key)
    store_pending_token(state_path, token)
    program = executable or Path(__file__).resolve()
    try:
        subprocess.Popen(
            [sys.executable, str(program), "_claude-worker", key, token],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        try:
            if state_path.read_text(encoding="utf-8") == token:
                state_path.unlink()
        except OSError:
            pass
        raise NotificationError("notification worker cannot be started") from exc


def cancel_claude_notification(event: dict[str, Any]) -> None:
    state_path = claude_pending_path(codex_event_key(event))
    try:
        state_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise NotificationError("notification state cannot be removed") from exc


def run_codex_worker(
    key: str,
    token: str,
    *,
    quiet_seconds: int = CODEX_QUIET_SECONDS,
) -> int:
    if len(key) != 24 or any(character not in "0123456789abcdef" for character in key):
        return 0
    time.sleep(quiet_seconds)
    state_path = codex_pending_path(key)
    try:
        if state_path.read_text(encoding="utf-8") != token:
            return 0
    except OSError:
        return 0
    try:
        send_notification("codex")
    except NotificationError as exc:
        append_safe_log(str(exc))
    except Exception:
        append_safe_log("unexpected notification failure")
    finally:
        try:
            if state_path.read_text(encoding="utf-8") == token:
                state_path.unlink()
        except OSError:
            pass
    return 0


def run_claude_worker(
    key: str,
    token: str,
    *,
    quiet_seconds: int = CLAUDE_QUIET_SECONDS,
) -> int:
    if len(key) != 24 or any(character not in "0123456789abcdef" for character in key):
        return 0
    time.sleep(quiet_seconds)
    state_path = claude_pending_path(key)
    try:
        if state_path.read_text(encoding="utf-8") != token:
            return 0
    except OSError:
        return 0
    try:
        send_notification("claude")
    except NotificationError as exc:
        append_safe_log(str(exc))
    except Exception:
        append_safe_log("unexpected notification failure")
    finally:
        try:
            if state_path.read_text(encoding="utf-8") == token:
                state_path.unlink()
        except OSError:
            pass
    return 0


def read_hook_event(expected_name: str | set[str]) -> dict[str, Any] | None:
    try:
        value: Any = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    expected_names = (
        {expected_name} if isinstance(expected_name, str) else expected_name
    )
    if isinstance(value, dict) and value.get("hook_event_name") in expected_names:
        return value
    return None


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
        "notification state cannot be written",
        "notification state cannot be removed",
        "notification worker cannot be started",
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
    if agent == "_codex-worker":
        if len(args) != 3:
            return 0
        return run_codex_worker(args[1], args[2])
    if agent == "_claude-worker":
        if len(args) != 3:
            return 0
        return run_claude_worker(args[1], args[2])
    if agent == "codex-cancel":
        try:
            event = read_hook_event("UserPromptSubmit")
            if event is not None:
                cancel_codex_notification(event)
        except NotificationError as exc:
            append_safe_log(str(exc))
        except Exception:
            append_safe_log("unexpected notification failure")
        return 0
    if agent in {"claude-stop", "claude-cancel"}:
        try:
            expected_name: str | set[str] = (
                "Stop" if agent == "claude-stop" else CLAUDE_ACTIVITY_EVENTS
            )
            event = read_hook_event(expected_name)
            if event is not None:
                if agent == "claude-stop":
                    schedule_claude_notification(event)
                else:
                    cancel_claude_notification(event)
        except NotificationError as exc:
            append_safe_log(str(exc))
        except Exception:
            append_safe_log("unexpected notification failure")
        return 0
    # Codex may append event JSON. Only the explicit flag is inspected; all other
    # trailing arguments are deliberately kept private and never logged.
    strict = "--strict" in args[1:]
    try:
        event = codex_event(args[1:]) if agent == "codex" else None
        if event is not None and not strict:
            schedule_codex_notification(event)
            return 0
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
