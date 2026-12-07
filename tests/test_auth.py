import unittest
from types import SimpleNamespace
from unittest.mock import patch

from session import ApiResponseError, Session

LEADING_ZERO_CODE = "0" + "12345"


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
        totp_cls.return_value.now.return_value = LEADING_ZERO_CODE
        client = Session(config=make_config())

        login_page = SimpleNamespace(status_code=200, url="https://iaaa.pku.edu.cn/iaaa/oauth.jsp")
        public_key = FakeResponse({"success": True, "key": "offline-public-key", "version": "v1"})
        with patch.object(client, "get", side_effect=[login_page, public_key]), patch(
            "session.subprocess.run", return_value=SimpleNamespace(stdout=b"ciphertext")
        ) as encrypt, patch.object(
            client,
            "post",
            return_value=FakeResponse(
                {"success": False, "errors": {"code": "OFFLINE", "msg": "stop"}}
            ),
        ) as post:
            with self.assertRaisesRegex(ApiResponseError, "code=OFFLINE"):
                client.login()

        payload = post.call_args.kwargs["data"]
        self.assertEqual(payload["otpCode"], LEADING_ZERO_CODE)
        self.assertEqual(payload["password"], "Y2lwaGVydGV4dA==")
        self.assertEqual(payload["keyVersion"], "v1")
        self.assertEqual(encrypt.call_args.kwargs["input"], b"redacted")
        self.assertNotIn("optCode", payload)
        totp_cls.return_value.now.assert_called_once_with()

    @patch("session.pyotp.TOTP")
    def test_shortcut_mode_leaves_login_otp_empty(self, totp_cls):
        client = Session(config=make_config(totp_mode="shortcut", totp_secret=""))

        with patch.object(
            client, "_prepare_iaaa_login", return_value=("ciphertext", "v1", "https://iaaa.pku.edu.cn/")
        ), patch.object(
            client,
            "post",
            return_value=FakeResponse(
                {"success": False, "errors": {"code": "OFFLINE", "msg": "stop"}}
            ),
        ) as post:
            with self.assertRaisesRegex(ApiResponseError, "code=OFFLINE"):
                client.login()

        payload = post.call_args.kwargs["data"]
        self.assertEqual(payload["otpCode"], "")
        self.assertNotIn("optCode", payload)
        totp_cls.assert_not_called()

    def test_secret_mode_requires_secret_before_authentication_post(self):
        client = Session(config=make_config(totp_secret=""))
        with patch.object(
            client, "_prepare_iaaa_login", return_value=("ciphertext", "v1", "https://iaaa.pku.edu.cn/")
        ), patch.object(client, "post") as post:
            with self.assertRaisesRegex(ValueError, "totp_secret is required"):
                client.login()
        post.assert_not_called()


class ReservationCodeTests(unittest.TestCase):
    @patch("session.pyotp.TOTP")
    def test_secret_mode_preserves_leading_zero(self, totp_cls):
        totp_cls.return_value.now.return_value = LEADING_ZERO_CODE
        client = Session(config=make_config())
        client.params.update({"sid": "redacted-sid", "_sk": "redacted"})

        with (
            patch.object(client, "save_request", return_value="request-id"),
            patch.object(client, "request_2fa_code") as request_code,
            patch("builtins.open") as file_open,
            patch.object(
                client, "get", return_value=FakeResponse({"success": True, "msg": "ok"})
            ) as get,
            patch("session.logger.success"),
        ):
            client.submit_request({"byyrxm": "redacted"})

        request_code.assert_called_once_with("request-id")
        file_open.assert_not_called()
        self.assertEqual(get.call_args.kwargs["params"]["code"], LEADING_ZERO_CODE)

    def test_manual_mode_has_student_id_and_preserves_code(self):
        client = Session(config=make_config(auto=False, totp_mode="shortcut"))
        client.params.update({"sid": "redacted-sid", "_sk": "redacted"})

        with (
            patch.object(client, "save_request", return_value="request-id"),
            patch.object(client, "request_2fa_code"),
            patch("builtins.input", return_value=LEADING_ZERO_CODE) as input_mock,
            patch.object(
                client, "get", return_value=FakeResponse({"success": True, "msg": "ok"})
            ) as get,
            patch("session.logger.success"),
        ):
            client.submit_request({"byyrxm": "redacted"})

        self.assertIn("redacted", input_mock.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"]["code"], LEADING_ZERO_CODE)

    @patch("session.pyotp.TOTP")
    def test_submit_rejection_cannot_be_reported_as_success(self, totp_cls):
        totp_cls.return_value.now.return_value = LEADING_ZERO_CODE
        client = Session(config=make_config())
        client.params.update({"sid": "redacted-sid", "_sk": "redacted"})

        with (
            patch.object(client, "save_request", return_value="request-id"),
            patch.object(client, "request_2fa_code"),
            patch.object(
                client,
                "get",
                return_value=FakeResponse(
                    {"success": False, "code": "OFFLINE", "msg": "rejected"}
                ),
            ),
        ):
            with self.assertRaisesRegex(ApiResponseError, "submit reservation failed"):
                client.submit_request({"byyrxm": "redacted"})


if __name__ == "__main__":
    unittest.main()
