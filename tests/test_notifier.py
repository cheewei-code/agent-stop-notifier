from __future__ import annotations

import json
import os
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

import codex_dispatcher
import configure
import install
import notifier


class FakeResponse:
    def __init__(self, body: bytes = b'{"ok": true}') -> None:
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self.body


class NotifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "config.json"
        self.config.write_text(
            json.dumps({"bot_token": "SECRET_TOKEN", "chat_id": "123456"}),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_message_mapping_and_fallback(self) -> None:
        self.assertEqual(
            notifier.message_for("claude"),
            "Claude Code has stopped. Please check your computer.",
        )
        self.assertEqual(
            notifier.message_for("codex"),
            "Codex has stopped. Please check your computer.",
        )
        self.assertEqual(
            notifier.message_for("test"),
            "The test program has stopped. Please check your computer.",
        )
        self.assertEqual(
            notifier.message_for("other"),
            "The AI coding agent has stopped. Please check your computer.",
        )

    def test_config_read_success(self) -> None:
        self.assertEqual(
            notifier.load_config(self.config),
            {"bot_token": "SECRET_TOKEN", "chat_id": "123456"},
        )

    def test_missing_and_invalid_config(self) -> None:
        with self.assertRaisesRegex(notifier.NotificationError, "missing"):
            notifier.load_config(self.root / "missing.json")
        self.config.write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(notifier.NotificationError, "invalid JSON"):
            notifier.load_config(self.config)

    @patch("notifier.urlopen")
    def test_payload_has_only_chat_and_fixed_message(self, mocked_open) -> None:
        mocked_open.return_value = FakeResponse()
        notifier.send_notification("codex", config_path=self.config)
        request = mocked_open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(
            payload,
            {
                "chat_id": "123456",
                "text": "Codex has stopped. Please check your computer.",
            },
        )
        serialized = request.data.decode()
        for forbidden in ("repository", "branch", "prompt", "event", "task"):
            self.assertNotIn(forbidden, serialized.lower())
        self.assertEqual(mocked_open.call_args.kwargs["timeout"], 10)

    @patch("notifier.urlopen", return_value=FakeResponse())
    def test_http_success(self, _mocked_open) -> None:
        notifier.send_notification("test", config_path=self.config)

    def test_timeout_http_and_api_errors(self) -> None:
        failures = [
            (TimeoutError(), "timed out"),
            (HTTPError("safe-url", 500, "error", {}, None), "HTTP error"),
            (URLError("offline"), "request failed"),
        ]
        for error, message in failures:
            with self.subTest(message=message), patch("notifier.urlopen", side_effect=error):
                with self.assertRaisesRegex(notifier.NotificationError, message):
                    notifier.send_notification("test", config_path=self.config)
        with patch("notifier.urlopen", return_value=FakeResponse(b'{"ok": false}')):
            with self.assertRaisesRegex(notifier.NotificationError, "rejected"):
                notifier.send_notification("test", config_path=self.config)

    def test_log_does_not_leak_token_or_uncontrolled_reason(self) -> None:
        log = self.root / "notify.log"
        notifier.append_safe_log("SECRET_TOKEN https://api.telegram.org/botSECRET_TOKEN", log)
        content = log.read_text(encoding="utf-8")
        self.assertNotIn("SECRET_TOKEN", content)
        self.assertIn("unexpected notification failure", content)
        self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)

    @patch("notifier.send_notification", side_effect=notifier.NotificationError("network request failed"))
    @patch("notifier.append_safe_log")
    def test_normal_failure_returns_zero_and_strict_returns_one(self, _log, _send) -> None:
        self.assertEqual(notifier.main(["codex"]), 0)
        self.assertEqual(notifier.main(["test", "--strict"]), 1)

    @patch("notifier.send_notification")
    @patch("notifier.schedule_codex_notification")
    def test_codex_event_is_debounced(self, schedule, send) -> None:
        event = (
            '{"type":"agent-turn-complete","thread-id":"private",'
            '"prompt":"private","repository":"secret"}'
        )
        self.assertEqual(notifier.main(["codex", event]), 0)
        schedule.assert_called_once()
        self.assertEqual(schedule.call_args.args[0]["thread-id"], "private")
        send.assert_not_called()

    def test_codex_event_key_does_not_expose_thread_id(self) -> None:
        key = notifier.codex_event_key(
            {"type": "agent-turn-complete", "thread-id": "private-thread"}
        )
        self.assertEqual(len(key), 24)
        self.assertNotIn("private", key)

    @patch("notifier.cancel_codex_notification")
    @patch("sys.stdin", new_callable=StringIO)
    def test_codex_prompt_hook_cancels_pending_alert(self, stdin, cancel) -> None:
        stdin.write(
            '{"hook_event_name":"UserPromptSubmit","session_id":"private-thread",'
            '"prompt":"private"}'
        )
        stdin.seek(0)
        self.assertEqual(notifier.main(["codex-cancel"]), 0)
        cancel.assert_called_once()
        self.assertEqual(cancel.call_args.args[0]["session_id"], "private-thread")

    @patch("notifier.schedule_claude_notification")
    @patch("sys.stdin", new_callable=StringIO)
    def test_claude_stop_hook_schedules_alert(self, stdin, schedule) -> None:
        stdin.write(
            '{"hook_event_name":"Stop","session_id":"private-session",'
            '"last_assistant_message":"private"}'
        )
        stdin.seek(0)
        self.assertEqual(notifier.main(["claude-stop"]), 0)
        schedule.assert_called_once()
        self.assertEqual(schedule.call_args.args[0]["session_id"], "private-session")

    @patch("notifier.cancel_claude_notification")
    @patch("sys.stdin", new_callable=StringIO)
    def test_claude_prompt_hook_cancels_pending_alert(self, stdin, cancel) -> None:
        stdin.write(
            '{"hook_event_name":"UserPromptSubmit","session_id":"private-session",'
            '"prompt":"private"}'
        )
        stdin.seek(0)
        self.assertEqual(notifier.main(["claude-cancel"]), 0)
        cancel.assert_called_once()
        self.assertEqual(cancel.call_args.args[0]["session_id"], "private-session")

    @patch("notifier.cancel_claude_notification")
    @patch("sys.stdin", new_callable=StringIO)
    def test_claude_tool_activity_cancels_pending_alert(self, stdin, cancel) -> None:
        stdin.write(
            '{"hook_event_name":"PreToolUse","session_id":"private-session",'
            '"tool_name":"Bash","tool_input":{"command":"private"}}'
        )
        stdin.seek(0)
        self.assertEqual(notifier.main(["claude-cancel"]), 0)
        cancel.assert_called_once()
        self.assertEqual(cancel.call_args.args[0]["session_id"], "private-session")

    @patch("notifier.send_notification")
    @patch("notifier.time.sleep")
    @patch("notifier.codex_pending_path")
    def test_codex_worker_sends_only_for_latest_token(
        self,
        pending_path,
        _sleep,
        send,
    ) -> None:
        state = self.root / "pending.token"
        pending_path.return_value = state
        state.write_text("latest", encoding="utf-8")
        self.assertEqual(notifier.run_codex_worker("a" * 24, "stale"), 0)
        send.assert_not_called()
        self.assertTrue(state.exists())

        self.assertEqual(notifier.run_codex_worker("a" * 24, "latest"), 0)
        send.assert_called_once_with("codex")
        self.assertFalse(state.exists())

    @patch("notifier.subprocess.Popen")
    @patch("notifier.codex_pending_path")
    def test_codex_scheduler_stores_only_random_token(
        self,
        pending_path,
        popen,
    ) -> None:
        state = self.root / "pending.token"
        pending_path.return_value = state
        event = {
            "type": "agent-turn-complete",
            "thread-id": "private-thread",
            "input-messages": ["private prompt"],
        }
        notifier.schedule_codex_notification(event, executable=self.root / "notifier")
        stored = state.read_text(encoding="utf-8")
        self.assertNotIn("private", stored)
        self.assertEqual(os.stat(state).st_mode & 0o777, 0o600)
        worker_args = popen.call_args.args[0]
        self.assertEqual(worker_args[2], "_codex-worker")
        self.assertEqual(worker_args[-1], stored)


class InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_installer_preserves_config_and_is_idempotent(self) -> None:
        config_dir = self.root / "config"
        config_dir.mkdir()
        config = config_dir / "config.json"
        original = '{"bot_token":"REAL","chat_id":"42"}'
        config.write_text(original, encoding="utf-8")
        install.ensure_config_directory(config_dir)
        install.ensure_config_directory(config_dir)
        self.assertEqual(config.read_text(encoding="utf-8"), original)
        self.assertEqual(os.stat(config).st_mode & 0o777, 0o600)

        source = self.root / "source"
        destination = self.root / "bin" / "notifier"
        source.write_text("program", encoding="utf-8")
        self.assertEqual(install.install_executable(source, destination), "installed")
        self.assertEqual(install.install_executable(source, destination), "unchanged")
        self.assertEqual(destination.read_text(encoding="utf-8"), "program")

    def test_installer_refuses_executable_symlink(self) -> None:
        source = self.root / "source"
        target = self.root / "target"
        destination = self.root / "notifier"
        source.write_text("new", encoding="utf-8")
        target.write_text("keep", encoding="utf-8")
        destination.symlink_to(target)
        with self.assertRaises(install.InstallError):
            install.install_executable(source, destination)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_claude_merge_preserves_fields_and_avoids_duplicate(self) -> None:
        path = self.root / "settings.json"
        path.write_text(
            json.dumps(
                {
                    "theme": "dark",
                    "hooks": {
                        "Stop": [
                            {
                                "hooks": [
                                    {"type": "command", "command": "/existing"},
                                ]
                            }
                        ],
                        "Notification": [
                            {
                                "matcher": "agent_completed",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": (
                                            "/home/user/.local/bin/"
                                            "agent-stop-notifier claude"
                                        ),
                                    }
                                ],
                            }
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )
        executable = "/home/user/.local/bin/agent-stop-notifier"
        self.assertEqual(install.merge_claude_settings(path, executable), "installed")
        self.assertEqual(install.merge_claude_settings(path, executable), "unchanged")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "dark")
        stop_commands = [
            hook["command"]
            for group in data["hooks"]["Stop"]
            for hook in group["hooks"]
            if hook.get("type") == "command"
        ]
        self.assertIn("/existing", stop_commands)
        self.assertEqual(
            stop_commands.count(f"{executable} claude-stop"),
            1,
        )
        cancel_commands = [
            hook["command"]
            for group in data["hooks"]["UserPromptSubmit"]
            for hook in group["hooks"]
            if hook.get("type") == "command"
        ]
        self.assertEqual(
            cancel_commands.count(f"{executable} claude-cancel"),
            1,
        )
        for event in ("PreToolUse", "SubagentStart", "PostToolBatch"):
            event_commands = [
                hook["command"]
                for group in data["hooks"][event]
                for hook in group["hooks"]
                if hook.get("type") == "command"
            ]
            self.assertEqual(
                event_commands.count(f"{executable} claude-cancel"),
                1,
            )
        self.assertNotIn("Notification", data["hooks"])

    def test_invalid_claude_json_is_not_modified(self) -> None:
        path = self.root / "settings.json"
        original = "{invalid"
        path.write_text(original, encoding="utf-8")
        with self.assertRaises(install.InstallError):
            install.merge_claude_settings(path, "/command")
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_conflicting_codex_notify_is_not_overwritten(self) -> None:
        path = self.root / "config.toml"
        original = 'notify = ["/existing"]\nmodel = "example"\n'
        path.write_text(original, encoding="utf-8")
        with self.assertRaises(install.ConfigConflict):
            install.merge_codex_config(path, "/new")
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_codex_merge_preserves_existing_config_and_is_idempotent(self) -> None:
        path = self.root / "config.toml"
        path.write_text('[projects."/tmp/example"]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.assertEqual(install.merge_codex_config(path, "/notifier"), "installed")
        self.assertEqual(install.merge_codex_config(path, "/notifier"), "unchanged")
        self.assertIn('projects."/tmp/example"', path.read_text(encoding="utf-8"))

    def test_codex_dispatcher_merge_preserves_previous_notify(self) -> None:
        path = self.root / "config.toml"
        previous_path = self.root / "private" / "codex-previous-notify.json"
        path.write_text(
            'notify = ["/existing/notifier", "turn-ended"]\nmodel = "example"\n',
            encoding="utf-8",
        )
        result = install.merge_codex_config(
            path,
            "/telegram-notifier",
            dispatcher="/dispatcher",
            previous_notify_path=previous_path,
        )
        self.assertEqual(result, "installed")
        self.assertEqual(
            json.loads(previous_path.read_text(encoding="utf-8")),
            ["/existing/notifier", "turn-ended"],
        )
        self.assertEqual(os.stat(previous_path).st_mode & 0o777, 0o600)
        self.assertIn('notify = ["/dispatcher"]', path.read_text(encoding="utf-8"))
        self.assertIn('model = "example"', path.read_text(encoding="utf-8"))
        self.assertEqual(
            install.merge_codex_config(
                path,
                "/telegram-notifier",
                dispatcher="/dispatcher",
                previous_notify_path=previous_path,
            ),
            "unchanged",
        )

    def test_codex_dispatcher_refuses_ambiguous_multiline_notify(self) -> None:
        path = self.root / "config.toml"
        previous_path = self.root / "private" / "codex-previous-notify.json"
        original = 'notify = [\n  "/existing/notifier",\n  "turn-ended",\n]\n'
        path.write_text(original, encoding="utf-8")
        with self.assertRaises(install.ConfigConflict):
            install.merge_codex_config(
                path,
                "/telegram-notifier",
                dispatcher="/dispatcher",
                previous_notify_path=previous_path,
            )
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertFalse(previous_path.exists())

    def test_codex_prompt_hook_merge_preserves_existing_hooks(self) -> None:
        path = self.root / "hooks.json"
        path.write_text(
            json.dumps(
                {
                    "description": "keep",
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Bash",
                                "hooks": [
                                    {"type": "command", "command": "/existing"}
                                ],
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        command = "/notifier codex-cancel"
        self.assertEqual(install.merge_codex_hooks(path, command), "installed")
        self.assertEqual(install.merge_codex_hooks(path, command), "unchanged")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["description"], "keep")
        self.assertEqual(
            data["hooks"]["PreToolUse"][0]["hooks"][0]["command"],
            "/existing",
        )
        commands = [
            hook["command"]
            for group in data["hooks"]["UserPromptSubmit"]
            for hook in group["hooks"]
        ]
        self.assertEqual(commands.count(command), 1)


class CredentialStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "config" / "config.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_creates_private_atomic_configuration(self) -> None:
        self.assertEqual(
            configure.atomic_write_config(self.path, "TOKEN_VALUE", "-100123"),
            "created",
        )
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            {"bot_token": "TOKEN_VALUE", "chat_id": "-100123"},
        )
        self.assertEqual(os.stat(self.path.parent).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_existing_configuration_requires_explicit_overwrite(self) -> None:
        self.path.parent.mkdir()
        original = '{"bot_token":"KEEP","chat_id":"42"}'
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(configure.ConfigurationExists):
            configure.atomic_write_config(self.path, "NEW", "99")
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_explicit_overwrite_keeps_private_backup(self) -> None:
        self.path.parent.mkdir()
        self.path.write_text('{"bot_token":"OLD","chat_id":"1"}', encoding="utf-8")
        self.assertEqual(
            configure.atomic_write_config(self.path, "NEW", "2", overwrite=True),
            "updated",
        )
        backups = list(self.path.parent.glob("config.json.backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(os.stat(backups[0]).st_mode & 0o777, 0o600)
        self.assertIn('"OLD"', backups[0].read_text(encoding="utf-8"))

    def test_rejects_symlink_and_invalid_values(self) -> None:
        target = self.root / "target.json"
        target.write_text("keep", encoding="utf-8")
        self.path.parent.mkdir()
        self.path.symlink_to(target)
        with self.assertRaises(configure.ConfigurationError):
            configure.atomic_write_config(self.path, "TOKEN", "1", overwrite=True)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")
        with self.assertRaises(configure.ConfigurationError):
            configure.atomic_write_config(self.root / "other.json", "has space", "1")

    def test_rejects_symlinked_configuration_directory(self) -> None:
        real_directory = self.root / "real"
        linked_directory = self.root / "linked"
        real_directory.mkdir()
        linked_directory.symlink_to(real_directory, target_is_directory=True)
        with self.assertRaises(configure.ConfigurationError):
            configure.atomic_write_config(linked_directory / "config.json", "TOKEN", "1")
        self.assertFalse((real_directory / "config.json").exists())


class CodexDispatcherTests(unittest.TestCase):
    @patch("codex_dispatcher.run_quietly")
    @patch(
        "codex_dispatcher.load_previous_notify",
        return_value=["/existing/notifier", "turn-ended"],
    )
    @patch(
        "codex_dispatcher.telegram_notifier_path",
        return_value=Path("/telegram-notifier"),
    )
    def test_preserves_event_for_existing_notifier_only(
        self,
        _telegram_path,
        _load_previous,
        run_quietly,
    ) -> None:
        event = '{"type":"agent-turn-complete","input-messages":["private"]}'
        self.assertEqual(codex_dispatcher.main([event]), 0)
        self.assertEqual(
            run_quietly.call_args_list,
            [
                call(["/existing/notifier", "turn-ended", event]),
                call(["/telegram-notifier", "codex", event]),
            ],
        )

    @patch("codex_dispatcher.run_quietly")
    @patch("codex_dispatcher.load_previous_notify", return_value=None)
    @patch(
        "codex_dispatcher.telegram_notifier_path",
        return_value=Path("/telegram-notifier"),
    )
    def test_missing_previous_config_still_notifies_telegram(
        self,
        _telegram_path,
        _load_previous,
        run_quietly,
    ) -> None:
        self.assertEqual(codex_dispatcher.main(["private-event"]), 0)
        run_quietly.assert_called_once_with(
            ["/telegram-notifier", "codex", "private-event"]
        )


if __name__ == "__main__":
    unittest.main()
