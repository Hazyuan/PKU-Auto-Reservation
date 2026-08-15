import base64
import os
import stat
import tempfile
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import yaml

import main as cli


def appointment_date(days_from_today=7):
    return (date.today() + timedelta(days=days_from_today)).strftime("%Y%m%d")


def make_appointment(*, days_from_today=7, visitor_suffix="001"):
    return {
        "yyrq": appointment_date(days_from_today),
        "yyxm": "东南门",
        "yysj": "10:00",
        "yysy": "线下测试",
        "mode": "燕园",
        "visitors": [
            {
                "name": f"测试访客{visitor_suffix}",
                "id": f"110000200001010{visitor_suffix}",
                "phone": f"13900000{visitor_suffix}",
            }
        ],
    }


def make_config(*, appointments=None):
    return {
        "username": "2" + "0" * 9,
        "password": "offline-test-password",
        "phone": "138" + "0" * 8,
        "bark": None,
        "auto": False,
        "confirm_real_submission": True,
        "totp_mode": "shortcut",
        "totp_secret": "",
        "appointments": (
            [make_appointment()] if appointments is None else appointments
        ),
    }


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_config(self, data, name="config.yaml", mode=0o600):
        path = self.root / name
        path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        path.chmod(mode)
        return path

    def assert_local_only(self, argv):
        with (
            patch.object(cli, "Session") as session_class,
            patch.object(cli, "BarkNotifier") as notifier_class,
            patch.object(cli, "configure_logging") as configure_logging,
        ):
            result = cli.main(argv)
        session_class.assert_not_called()
        notifier_class.assert_not_called()
        configure_logging.assert_not_called()
        return result


class ArgumentTests(CliTestCase):
    def test_config_and_exactly_one_action_are_required(self):
        self.assertEqual(cli.main([]), cli.EXIT_USAGE)
        self.assertEqual(cli.main(["--validate-only"]), cli.EXIT_USAGE)

        config_path = self.write_config(make_config())
        self.assertEqual(cli.main(["--config", str(config_path)]), cli.EXIT_USAGE)
        self.assertEqual(
            cli.main(
                [
                    "--config",
                    str(config_path),
                    "--validate-only",
                    "--run",
                ]
            ),
            cli.EXIT_USAGE,
        )


class LocalValidationTests(CliTestCase):
    def test_validate_only_is_inert_and_creates_no_log_or_lock(self):
        config_path = self.write_config(make_config())
        result = self.assert_local_only(
            ["--config", str(config_path), "--validate-only"]
        )

        self.assertEqual(result, cli.EXIT_OK)
        self.assertFalse((self.root / "reservation.log").exists())
        self.assertFalse(cli.lock_path_for(config_path.resolve()).exists())

    def test_validate_only_and_run_reject_empty_appointments(self):
        config_path = self.write_config(make_config(appointments=[]))
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )
        self.assertEqual(
            self.assert_local_only(["--config", str(config_path), "--run"]),
            cli.EXIT_STARTUP_ERROR,
        )

    def test_readiness_validation_requires_real_submission_confirmation(self):
        config = make_config()
        config["confirm_real_submission"] = False
        config_path = self.write_config(config, "not-armed.yaml")

        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )
        self.assertEqual(
            self.assert_local_only(["--config", str(config_path), "--run"]),
            cli.EXIT_STARTUP_ERROR,
        )

    def test_validate_only_and_run_reject_past_date(self):
        config_path = self.write_config(
            make_config(appointments=[make_appointment(days_from_today=-1)])
        )
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )
        self.assertEqual(
            self.assert_local_only(["--config", str(config_path), "--run"]),
            cli.EXIT_STARTUP_ERROR,
        )

    def test_private_config_permissions_are_required(self):
        config_path = self.write_config(make_config(), mode=0o644)
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )

    def test_secret_mode_requires_a_locally_valid_secret(self):
        missing_secret = make_config()
        missing_secret["totp_mode"] = "secret"
        missing_path = self.write_config(missing_secret, "missing-secret.yaml")
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(missing_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )

        valid_secret = make_config()
        valid_secret["totp_mode"] = "secret"
        valid_secret["totp_secret"] = base64.b32encode(
            b"offline-only-test-seed"
        ).decode("ascii")
        valid_path = self.write_config(valid_secret, "valid-secret.yaml")
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(valid_path), "--validate-only"]
            ),
            cli.EXIT_OK,
        )

    def test_yaml_and_required_field_errors_are_local(self):
        malformed = self.root / "malformed.yaml"
        malformed.write_text("appointments: [", encoding="utf-8")
        malformed.chmod(0o600)
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(malformed), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )

        missing_field = make_config()
        del missing_field["phone"]
        missing_path = self.write_config(missing_field, "missing.yaml")
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(missing_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )

    def test_placeholder_date_time_gate_and_visitors_are_rejected(self):
        cases = {}

        placeholder = make_config()
        placeholder["password"] = "REPLACE_WITH_IAAA_PASSWORD"
        cases["placeholder"] = placeholder

        invalid_date = make_config()
        invalid_date["appointments"][0]["yyrq"] = "20261340"
        cases["date"] = invalid_date

        invalid_time = make_config()
        invalid_time["appointments"][0]["yysj"] = "24:00"
        cases["time"] = invalid_time

        mismatched_gate = make_config()
        mismatched_gate["appointments"][0]["mode"] = "新燕园"
        mismatched_gate["appointments"][0]["yyxm"] = "东南门"
        cases["gate"] = mismatched_gate

        empty_visitors = make_config()
        empty_visitors["appointments"][0]["visitors"] = []
        cases["visitors"] = empty_visitors

        missing_visitor_field = make_config()
        del missing_visitor_field["appointments"][0]["visitors"][0]["phone"]
        cases["visitor-field"] = missing_visitor_field

        for name, config in cases.items():
            with self.subTest(name=name):
                config_path = self.write_config(config, f"{name}.yaml")
                self.assertEqual(
                    self.assert_local_only(
                        ["--config", str(config_path), "--validate-only"]
                    ),
                    cli.EXIT_STARTUP_ERROR,
                )

    def test_unquoted_yaml_time_is_normalized_without_network(self):
        config_path = self.write_config(make_config(), "legacy-time.yaml")
        raw = config_path.read_text(encoding="utf-8").replace(
            "yysj: '10:00'", "yysj: 10:00"
        )
        config_path.write_text(raw, encoding="utf-8")
        config_path.chmod(0o600)

        loaded = cli.load_config(config_path)
        self.assertIsInstance(loaded["appointments"][0]["yysj"], int)
        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_OK,
        )

    def test_duplicate_visitor_on_same_day_is_rejected(self):
        first = make_appointment(visitor_suffix="001")
        duplicate = deepcopy(first)
        duplicate["yyxm"] = "西南门"
        config_path = self.write_config(
            make_config(appointments=[first, duplicate]), "duplicate.yaml"
        )

        self.assertEqual(
            self.assert_local_only(
                ["--config", str(config_path), "--validate-only"]
            ),
            cli.EXIT_STARTUP_ERROR,
        )


class LockAndLoggingTests(CliTestCase):
    def test_second_instance_exits_before_logging_or_network(self):
        config_path = self.write_config(make_config(appointments=[])).resolve()

        with cli.acquire_config_lock(config_path):
            with (
                patch.object(cli, "test_logins") as test_logins,
                patch.object(cli, "configure_logging") as configure_logging,
                patch.object(cli, "Session") as session_class,
            ):
                result = cli.main(
                    ["--config", str(config_path), "--check-login"]
                )

        self.assertEqual(result, cli.EXIT_ALREADY_RUNNING)
        test_logins.assert_not_called()
        configure_logging.assert_not_called()
        session_class.assert_not_called()

    def test_normalized_alias_uses_the_same_lock(self):
        config_path = self.write_config(make_config(appointments=[])).resolve()
        alias_path = self.root / "config-alias.yaml"
        alias_path.symlink_to(config_path)

        with cli.acquire_config_lock(config_path):
            with patch.object(cli, "test_logins") as test_logins:
                result = cli.main(
                    ["--config", str(alias_path), "--check-login"]
                )

        self.assertEqual(result, cli.EXIT_ALREADY_RUNNING)
        test_logins.assert_not_called()

    def test_online_log_and_lock_are_private_and_beside_config(self):
        config_path = self.write_config(make_config(appointments=[])).resolve()
        with patch.object(cli, "test_logins", return_value=True):
            result = cli.main(
                ["--config", str(config_path), "--check-login"]
            )

        self.assertEqual(result, cli.EXIT_OK)
        log_path = self.root / "reservation.log"
        lock_path = cli.lock_path_for(config_path)
        self.assertTrue(log_path.exists())
        self.assertTrue(lock_path.exists())
        self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(lock_path.stat().st_mode), 0o600)


class RunResultTests(CliTestCase):
    def make_immediate_config(self, *, two_appointments=False):
        appointments = [make_appointment(days_from_today=0, visitor_suffix="001")]
        if two_appointments:
            appointments.append(
                make_appointment(days_from_today=0, visitor_suffix="002")
            )
        return make_config(appointments=appointments)

    def test_session_failure_propagates_to_nonzero_exit(self):
        config_path = self.write_config(self.make_immediate_config())
        with (
            patch.object(cli, "Session") as session_class,
            patch.object(cli, "BarkNotifier") as notifier_class,
        ):
            notifier_class.return_value.valid = False
            session_class.return_value.login.return_value = True
            session_class.return_value.submit_all.side_effect = RuntimeError(
                "offline ambiguous result"
            )
            result = cli.main(["--config", str(config_path), "--run"])

        self.assertEqual(result, cli.EXIT_TASK_FAILURE)
        session_class.return_value.login.assert_called_once_with()
        session_class.return_value.submit_all.assert_called_once_with()

    def test_successful_immediate_task_returns_zero(self):
        config_path = self.write_config(self.make_immediate_config())
        with (
            patch.object(cli, "Session") as session_class,
            patch.object(cli, "BarkNotifier") as notifier_class,
        ):
            notifier_class.return_value.valid = False
            session_class.return_value.login.return_value = True
            session_class.return_value.submit_all.return_value = None
            result = cli.main(["--config", str(config_path), "--run"])

        self.assertEqual(result, cli.EXIT_OK)

    def test_notification_failure_does_not_change_successful_result(self):
        config = self.make_immediate_config()
        config["bark"] = "offline-notification-token"
        config_path = self.write_config(config, "notification.yaml")
        with (
            patch.object(cli, "Session") as session_class,
            patch.object(cli, "BarkNotifier") as notifier_class,
        ):
            session_class.return_value.login.return_value = True
            session_class.return_value.submit_all.return_value = None
            notifier_class.return_value.valid = True
            notifier_class.return_value.send.side_effect = RuntimeError(
                "offline notification failure"
            )
            result = cli.main(["--config", str(config_path), "--run"])

        self.assertEqual(result, cli.EXIT_OK)

    def test_expired_scheduled_task_stops_before_session(self):
        appointment = make_appointment(days_from_today=-1)
        tracker = cli.RunTracker()
        student_config = cli._student_config(make_config())

        with (
            patch.object(cli, "Session") as session_class,
            patch.object(cli, "BarkNotifier") as notifier_class,
        ):
            result = cli.make_reservation(
                appointment,
                student_config,
                task_tag="expired-offline-task",
                result_tracker=tracker,
            )

        self.assertFalse(result)
        self.assertTrue(tracker.failed)
        session_class.assert_not_called()
        notifier_class.assert_not_called()

    def test_same_day_appointments_have_unique_indexed_tags(self):
        config_path = self.write_config(
            self.make_immediate_config(two_appointments=True)
        )
        seen_tags = []

        def fake_reservation(
            appointment_config,
            student_config,
            task_tag=None,
            result_tracker=None,
        ):
            seen_tags.append(task_tag)
            result_tracker.record_success()
            return True

        with (
            patch.object(cli, "make_reservation", side_effect=fake_reservation),
            patch.object(cli, "BarkNotifier") as notifier_class,
        ):
            notifier_class.return_value.valid = False
            result = cli.main(["--config", str(config_path), "--run"])

        self.assertEqual(result, cli.EXIT_OK)
        self.assertEqual(len(seen_tags), 2)
        self.assertEqual(len(set(seen_tags)), 2)
        self.assertTrue(seen_tags[0].endswith("_0"))
        self.assertTrue(seen_tags[1].endswith("_1"))

    def test_keyboard_interrupt_returns_130(self):
        config_path = self.write_config(self.make_immediate_config())
        with patch.object(cli, "_run_scheduler", side_effect=KeyboardInterrupt):
            result = cli.main(["--config", str(config_path), "--run"])
        self.assertEqual(result, cli.EXIT_INTERRUPTED)


if __name__ == "__main__":
    unittest.main()
