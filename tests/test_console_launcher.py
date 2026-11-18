from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from quantbrain import fileio
from quantbrain.services import console_launcher
from quantbrain.services.console_launcher import (
    parse_env_file,
    prepare_environment,
    running_environment,
    supervise,
)


class EnvFileTests(unittest.TestCase):
    def test_parses_values_like_shell_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "﻿# comment\n"
                "OANDA_ACCOUNT_ID=101-003-1\n"
                "export OANDA_API_TOKEN='abc def'\n"
                'QB_LOG_DIR="logs dir"\n'
                "QB_MAX_ORDER_UNITS=5000  # cap\n"
                "not a setting\n"
                "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                parse_env_file(path),
                {
                    "OANDA_ACCOUNT_ID": "101-003-1",
                    "OANDA_API_TOKEN": "abc def",
                    "QB_LOG_DIR": "logs dir",
                    "QB_MAX_ORDER_UNITS": "5000",
                },
            )

    def test_demo_uses_env_demo_then_env_and_forces_practice(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / ".env").write_text(
                "OANDA_ENVIRONMENT=live\nQB_CONSOLE_PORT=9000\n", encoding="utf-8"
            )
            environ: dict[str, str] = {}
            self.assertEqual(prepare_environment("demo", project, environ), project / ".env")
            self.assertEqual(environ["OANDA_ENVIRONMENT"], "practice")
            self.assertEqual(environ["QB_INSTANCE_ID"], "demo")
            self.assertEqual(environ["QB_CONSOLE_PORT"], "9000")
            self.assertEqual(environ["QB_LOG_CONSOLE"], "true")

            (project / ".env.demo").write_text("QB_CONSOLE_PORT=8765\n", encoding="utf-8")
            environ = {}
            self.assertEqual(
                prepare_environment("demo", project, environ), project / ".env.demo"
            )
            self.assertEqual(environ["QB_CONSOLE_PORT"], "8765")

    def test_live_requires_env_live_and_isolates_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / ".env").write_text("OANDA_ACCOUNT_ID=demo\n", encoding="utf-8")
            with self.assertRaisesRegex(FileNotFoundError, r"\.env\.live is missing"):
                prepare_environment("live", project, {})

            (project / ".env.live").write_text(
                "OANDA_ENVIRONMENT=practice\nOANDA_ACCOUNT_ID=live-1\n", encoding="utf-8"
            )
            environ: dict[str, str] = {}
            prepare_environment("live", project, environ)
            self.assertEqual(environ["OANDA_ENVIRONMENT"], "live")
            self.assertEqual(environ["OANDA_ACCOUNT_ID"], "live-1")
            self.assertEqual(environ["QB_CONSOLE_PORT"], "8766")
            self.assertEqual(environ["QB_RUNTIME_DIR"], "runtime/live")
            self.assertEqual(environ["QB_LOG_DIR"], "runtime/live")
            self.assertEqual(environ["QB_LOG_CONSOLE"], "true")
            self.assertNotIn("QB_LIVE_TRADING_ALLOWED", environ)


class SuperviseTests(unittest.TestCase):
    def test_restarts_after_failure_and_crash_then_stops_on_clean_exit(self) -> None:
        outcomes = [2, RuntimeError("boom"), 0]

        def run(host: str, port: str) -> int:
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with patch.object(console_launcher, "_run_console", side_effect=run), patch.object(
            console_launcher.time, "sleep"
        ) as sleep, patch("builtins.print"):
            self.assertEqual(supervise("127.0.0.1", "8765"), 0)
        self.assertEqual(outcomes, [])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10.0, 20.0])

    def test_control_c_stops_supervision(self) -> None:
        with patch.object(
            console_launcher, "_run_console", side_effect=KeyboardInterrupt
        ):
            self.assertEqual(supervise("127.0.0.1", "8765"), 0)


class RunningEnvironmentTests(unittest.TestCase):
    def test_prefers_lightweight_identity_endpoint(self) -> None:
        response = MagicMock()
        response.__enter__.return_value.read.return_value = (
            b'{"instance":{"environment":"practice"}}'
        )
        with patch.object(console_launcher.urllib.request, "urlopen", return_value=response) as urlopen:
            self.assertEqual(running_environment("http://127.0.0.1:8765"), "practice")
        urlopen.assert_called_once_with("http://127.0.0.1:8765/api/identity", timeout=2)


class ReplaceFileTests(unittest.TestCase):
    def test_replaces_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / "a.tmp", Path(directory) / "a.json"
            source.write_text("new", encoding="utf-8")
            target.write_text("old", encoding="utf-8")
            fileio.replace_file(source, target)
            self.assertEqual(target.read_text(encoding="utf-8"), "new")
            self.assertFalse(source.exists())

    def test_retries_transient_windows_sharing_violation(self) -> None:
        calls = []

        def flaky_replace(source: Path, target: Path) -> None:
            calls.append(target)
            if len(calls) < 3:
                raise PermissionError("in use")

        with patch.object(fileio.os, "name", "nt"), patch.object(
            fileio.os, "replace", side_effect=flaky_replace
        ), patch.object(fileio.time, "sleep"):
            fileio.replace_file("a.tmp", "a.json")
        self.assertEqual(len(calls), 3)

    def test_does_not_retry_permission_errors_off_windows(self) -> None:
        with patch.object(fileio.os, "name", "posix"), patch.object(
            fileio.os, "replace", side_effect=PermissionError("denied")
        ) as replace:
            with self.assertRaises(PermissionError):
                fileio.replace_file("a.tmp", "a.json")
        self.assertEqual(replace.call_count, 1)


if __name__ == "__main__":
    unittest.main()
