import unittest
from unittest.mock import patch

from session import Session


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def make_config(**overrides):
    config = {
        "username": "redacted",
        "password": "redacted",
        "phone": "redacted",
        "yyrq": "20990101",
        "yyxm": "东南门",
        "yysj": "10:00",
        "yysy": "offline-test",
        "mode": "燕园",
        "auto": True,
        "appointments": [],
        "totp_mode": "secret",
        "totp_secret": "TEST_ONLY_NOT_A_REAL_TOTP_SECRET",
    }
    config.update(overrides)
    return config


class LoginPayloadTests(unittest.TestCase):
    @patch("session.pyotp.TOTP")
    def test_secret_mode_sends_fresh_otp_code(self, totp_cls):
        totp_cls.return_value.now.return_value = "012345"
        client = Session(config=make_config())

        with patch.object(
            client,
            "post",
            return_value=FakeResponse(
                {"success": False, "errors": {"code": "OFFLINE", "msg": "stop"}}
            ),
        ) as post:
            with self.assertRaises(AssertionError):
                client.login()

        payload = post.call_args.kwargs["data"]
        self.assertEqual(payload["otpCode"], "012345")
        self.assertNotIn("optCode", payload)
        totp_cls.return_value.now.assert_called_once_with()

    @patch("session.pyotp.TOTP")
    def test_shortcut_mode_leaves_login_otp_empty(self, totp_cls):
        client = Session(config=make_config(totp_mode="shortcut", totp_secret=""))

        with patch.object(
            client,
            "post",
            return_value=FakeResponse(
                {"success": False, "errors": {"code": "OFFLINE", "msg": "stop"}}
            ),
        ) as post:
            with self.assertRaises(AssertionError):
                client.login()

        payload = post.call_args.kwargs["data"]
        self.assertEqual(payload["otpCode"], "")
        self.assertNotIn("optCode", payload)
        totp_cls.assert_not_called()

    def test_secret_mode_requires_secret_before_network(self):
        client = Session(config=make_config(totp_secret=""))
        with patch.object(client, "post") as post:
            with self.assertRaisesRegex(ValueError, "totp_secret is required"):
                client.login()
        post.assert_not_called()


class ReservationCodeTests(unittest.TestCase):
    @patch("session.pyotp.TOTP")
    def test_secret_mode_preserves_leading_zero(self, totp_cls):
        totp_cls.return_value.now.return_value = "012345"
        client = Session(config=make_config())
        client.params.update({"sid": "redacted-sid", "_sk": "redacted"})

        with (
            patch.object(client, "save_request", return_value="request-id"),
            patch.object(client, "request_2fa_code") as request_code,
            patch.object(
                client, "get", return_value=FakeResponse({"success": True, "msg": "ok"})
            ) as get,
            patch("session.logger.success"),
        ):
            client.submit_request({"byyrxm": "redacted"})

        request_code.assert_called_once_with("request-id")
        self.assertEqual(get.call_args.kwargs["params"]["code"], "012345")

    def test_manual_mode_has_student_id_and_preserves_code(self):
        client = Session(config=make_config(auto=False, totp_mode="shortcut"))
        client.params.update({"sid": "redacted-sid", "_sk": "redacted"})

        with (
            patch.object(client, "save_request", return_value="request-id"),
            patch.object(client, "request_2fa_code"),
            patch("builtins.input", return_value="012345") as input_mock,
            patch.object(
                client, "get", return_value=FakeResponse({"success": True, "msg": "ok"})
            ) as get,
            patch("session.logger.success"),
        ):
            client.submit_request({"byyrxm": "redacted"})

        self.assertIn("redacted", input_mock.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"]["code"], "012345")


if __name__ == "__main__":
    unittest.main()
