#!/usr/bin/env python
# -*- encoding: utf-8 -*-
# @Author  :   Arthals
# @File    :   session.py
# @Time    :   2024/08/10 03:06:47
# @Contact :   zhuozhiyongde@126.com
# @Software:   Visual Studio Code


import base64
import random
import re
import subprocess
import tempfile
import textwrap
import time
from functools import wraps
from urllib import parse

import pyotp
import requests
from loguru import logger


class ApiResponseError(RuntimeError):
    """A remote API rejected an operation; only safe code/message fields are kept."""


def _require_success(payload, operation: str):
    if isinstance(payload, dict) and payload.get("success") is True:
        return payload

    code = None
    message = None
    if isinstance(payload, dict):
        errors = payload.get("errors")
        if isinstance(errors, dict):
            code = errors.get("code")
            message = errors.get("msg")
        code = code if code is not None else payload.get("code")
        message = message if message is not None else payload.get("msg")

    safe_parts = [f"{operation} failed"]
    if code is not None:
        safe_parts.append(f"code={code}")
    if message:
        safe_parts.append(f"msg={message}")
    raise ApiResponseError("; ".join(safe_parts))


class Session(requests.Session):
    DEFAULT_TIMEOUT_SECONDS = 30
    IAAA_URL = "https://iaaa.pku.edu.cn"
    PORTAL_CALLBACK = "https://portal.pku.edu.cn/portal2017/ssoLogin.do"

    def __init__(self, config, notifier=None, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._config = config
        self._config["yysj"] = self._normalize_time(self._config["yysj"])
        self._notifier = notifier
        self.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/80.0.3987.149 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.9",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Accept-Encoding": "gzip, deflate",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
                "Cache-Control": "max-age=0",
                "TE": "Trailers",
                "Pragma": "no-cache",
                "Referer": f"https://simso.pku.edu.cn/pages/sadEpiVisitorAppt.html?_sk={self._config['username']}",
            }
        )
        self._base_url = "https://simso.pku.edu.cn/ssapi/"

        if self._config["mode"] not in ["燕园", "新燕园", "燕东新园"]:
            raise ValueError("Invalid mode")
        if self._config["mode"] == "燕园":
            self._base_url += "stuaffair/epiVisitorAppt"
        elif self._config["mode"] == "新燕园":
            self._base_url += "bwb/cpVisitorAppt"
        elif self._config["mode"] == "燕东新园":
            self._base_url += "bwb/ydxyVisitorAppt"

    def __del__(self):
        self.close()

    def _normalize_time(self, time_value):
        if isinstance(time_value, str):
            return time_value
        elif isinstance(time_value, (int, float)):
            hours = int(time_value // 60)
            minutes = int(time_value % 60)
            return f"{hours:02d}:{minutes:02d}"
        else:
            return str(time_value)

    def _get_login_otp_code(self) -> str:
        """Generate the IAAA mobile-token code for secret mode."""
        if self._config.get("totp_mode") != "secret":
            return ""

        secret = str(self._config.get("totp_secret") or "").replace(" ", "").strip()
        if not secret:
            raise ValueError("totp_secret is required when totp_mode is 'secret'")

        return pyotp.TOTP(secret).now()

    def get(self, url, *args, **kwargs):
        """重写 get 方法，验证状态码，转化为 json"""
        kwargs.setdefault("timeout", self.DEFAULT_TIMEOUT_SECONDS)
        res = super().get(url, *args, **kwargs)
        res.raise_for_status()
        return res

    def post(self, url, *args, **kwargs):
        """重写 post 方法，验证状态码，转化为 json"""
        kwargs.setdefault("timeout", self.DEFAULT_TIMEOUT_SECONDS)
        res = super().post(url, *args, **kwargs)
        res.raise_for_status()

        return res

    def _prepare_iaaa_login(self):
        page = self.get(
            f"{self.IAAA_URL}/iaaa/oauth.jsp",
            params={"appID": "portal2017", "redirectUrl": self.PORTAL_CALLBACK},
            allow_redirects=False,
        )
        if page.status_code != 200:
            raise ApiResponseError("IAAA login page unavailable")
        payload = self.get(
            f"{self.IAAA_URL}/iaaa/getPublicKey.do",
            headers={"Referer": page.url},
            allow_redirects=False,
        ).json()
        _require_success(payload, "IAAA public key")
        key, version = payload.get("key"), payload.get("version")
        if not isinstance(key, str) or not key.strip() or version is None:
            raise ApiResponseError("IAAA public key or version is missing")
        key = key.strip()
        if not key.startswith("-----BEGIN "):
            body = "\n".join(textwrap.wrap("".join(key.split()), 64))
            key = f"-----BEGIN PUBLIC KEY-----\n{body}\n-----END PUBLIC KEY-----\n"
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="ascii") as public_key:
                public_key.write(key)
                public_key.flush()
                result = subprocess.run(
                    ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey",
                     public_key.name, "-pkeyopt", "rsa_padding_mode:pkcs1"],
                    input=self._config["password"].encode("utf-8"),
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
        except (OSError, UnicodeError, subprocess.SubprocessError):
            raise ApiResponseError("IAAA password encryption failed; check OpenSSL") from None
        return base64.b64encode(result.stdout).decode("ascii"), version, page.url

    def login(self) -> bool:
        """登录门户，重定向出入校申请"""
        encrypted_password, key_version, login_page = self._prepare_iaaa_login()
        # IAAA 的当前前端字段名为 otpCode。动态码必须在 POST 前即时生成，
        # 避免把即将过期的验证码提前缓存。
        otp_code = self._get_login_otp_code()

        # IAAA 登录
        response_data = self.post(
            f"{self.IAAA_URL}/iaaa/oauthlogin.do",
            headers={
                "Origin": self.IAAA_URL,
                "Referer": login_page,
                "X-Requested-With": "XMLHttpRequest",
            },
            allow_redirects=False,
            data={
                "userName": self._config["username"],
                "appid": "portal2017",
                "password": encrypted_password,
                "keyVersion": key_version,
                "redirUrl": self.PORTAL_CALLBACK,
                "randCode": "",
                "smsCode": "",
                "otpCode": otp_code,
                "remTrustChk": "false",
            },
        ).json()
        _require_success(response_data, "IAAA login")

        # 门户 token 验证
        self.get(
            "https://portal.pku.edu.cn/portal2017/ssoLogin.do",
            params={"_rand": random.random(), "token": response_data["token"]},
        )

        # 学生出入校重定向
        res = self.get(
            "https://portal.pku.edu.cn/portal2017/util/appSysRedir.do?appId=simso-biz&p1=sadEpiVisitorAppt"
        )
        redir = parse.parse_qs(parse.urlparse(res.url).query)
        token = redir["token"][0]

        # 登录学生出入校
        response_data = self.get(
            "https://simso.pku.edu.cn/ssapi/simsoLogin", params={"token": token}
        ).json()
        _require_success(response_data, "simso login")
        sid = response_data["sid"]

        # 设置请求参数
        self.params["sid"] = sid
        self.params["_sk"] = self._config["username"]
        self.cookies.set("sid", sid, domain="simso.pku.edu.cn")

        # 获取出入校申请时段信息
        return self.login_check()

    def login_check(self):
        """检查是否已登录"""
        json = self.get(
            "https://simso.pku.edu.cn/ssapi/stuaffair/epiApply/getJrsqxx"
        ).json()
        return json["success"] and json["row"]["sfyxsq"] == "y"

    @wraps(login_check)
    def login_check_wrapper(func):
        def wrapper(self, *args, **kwargs):
            if not self.login_check():
                raise Exception("You should login first to use this method")
            return func(self, *args, **kwargs)

        return wrapper

    @login_check_wrapper
    def status(self):
        """获取申请状态（当前是否可申请）"""
        """
        GET:
        https://simso.pku.edu.cn/ssapi/stuaffair/epiVisitorAppt/checkSqrq?sid=ae14f8b3-7b29-4cd8-933e-ab92c3572f1d2110000000&_sk=2110000000&sqrq=20240101
        
        Return:
        {
            "code": 1,
            "row": null,
            "success": true,
            "msg": "成功",
            "timestamp": 1723230066512
        }
        """
        response_data = self.get(
            f"{self._base_url}/checkSqrq",
            params={
                "sid": self.params["sid"],
                "_sk": self.params["_sk"],
                "sqrq": self._config["yyrq"],
            },
        ).json()
        _require_success(response_data, "check reservation date")
        return response_data

    def save_request(self, appointment):
        # 检查是否可申请
        self.status()

        """尝试保存出入校信息"""
        """
        {
            "lxdh": "16666666666",
            "yyrq": "20240101",
            "yyxm": "东侧门",
            "yysy": "游览",
            "yysj": "10:00"
            "byyrxm": "张三",
            "byyrlxdh": "11111111111",
            "byyrzjh": "110101200001011111",
        }
        """
        template = {
            "lxdh": self._config["phone"],
            "yyrq": self._config["yyrq"],
            "yyxm": self._config["yyxm"],
            "yysj": self._config["yysj"],
            "yysy": self._config["yysy"],
        }
        template.update(appointment)

        """
        POST:
        https://simso.pku.edu.cn/ssapi/stuaffair/epiVisitorAppt/saveSqxx?sid=ae14f8b3-7b29-4cd8-933e-ab92c3572f1d2110000000&_sk=2110000000
        
        Return:
        {
            "code": 1,
            "row": "sqxx20240101000001",
            "success": true,
            "msg": "success",
            "timestamp": 1704038401000
        }
        """
        res = self.post(
            f"{self._base_url}/saveSqxx",
            params={"sid": self.params["sid"], "_sk": self.params["_sk"]},
            json=template,
        ).json()
        _require_success(res, "save reservation")

        return res["row"]

    def request_2fa_code(self, sqxxid):
        """
        GET:
        https://simso.pku.edu.cn/ssapi/stuaffair/epiVisitorAppt/sendEcyzCode?sid=ae14f8b3-7b29-4cd8-933e-ab92c3572f1d2110000000&_sk=2110000000&sqxxid=sqxx20240101000001

        Return:
        {
          "code": 1,
          "row": {
            "flag": true,
            "errmsg": "",
            "type": "opt"
          },
          "success": true,
          "msg": "操作成功！",
          "timestamp": 1704038401001
        }
        """
        res = self.get(
            f"{self._base_url}/sendEcyzCode",
            params={
                "sid": self.params["sid"],
                "_sk": self.params["_sk"],
                "sqxxid": sqxxid,
            },
        ).json()
        _require_success(res, "request verification code")
        return

    def submit_request(self, appointment) -> bool:
        sqxxid = self.save_request(appointment)
        student_id = self._config["username"]

        # 基于 secret 的 totp 获取
        if self._config["auto"] and self._config["totp_mode"] == "secret":
            self.request_2fa_code(sqxxid)
            totp = pyotp.TOTP(self._config["totp_secret"])
            code = totp.now()
        # 基于捷径的 totp 获取
        else:
            # shortcut 自动模式先清空旧文件，避免把上一次短信当成本次验证码。
            # secret 和手动模式不需要创建含学号的临时文件。
            code_file = f"{student_id}.txt"
            if self._config["auto"]:
                with open(code_file, "w") as f:
                    f.write("")

            self.request_2fa_code(sqxxid)

            # 自动获取 2FA code
            if self._config["auto"]:
                # 不断尝试获取学号特定的验证码文件内容，如果为空则等待 1s
                code = ""
                for i in range(60):  # 增加等待时间到60秒以支持多学生验证
                    try:
                        with open(code_file, "r") as f:
                            code = f.read().strip()
                        if code:
                            break
                    except FileNotFoundError:
                        # 如果文件不存在，创建一个空文件
                        with open(code_file, "w") as f:
                            f.write("")

                    if i % 10 == 0:  # 每10秒输出一次等待信息
                        logger.info(
                            f"Waiting for code for student {student_id}... ({i + 1}/60s)"
                        )
                    time.sleep(1)

                # 清空验证码文件
                with open(code_file, "w") as f:
                    f.write("")

            # 手动输入 2FA code
            else:
                code = input(f"Please input the 2FA code for {student_id}: ")

        code_match = re.search(r"(?<!\d)(\d{6})(?!\d)", str(code))
        if not code_match:
            raise ValueError("Invalid 2FA code: expected exactly 6 digits")
        # 保留字符串类型，避免以 0 开头的六位验证码丢失前导 0。
        code = code_match.group(1)

        """
        GET:
        https://simso.pku.edu.cn/ssapi/stuaffair/epiVisitorAppt/submitSqxx?sid=ae14f8b3-7b29-4cd8-933e-ab92c3572f1d2110000000&_sk=2110000000&sqxxid=sqxx20240101000001&code=123456
        
        Return:
        {
            "code": 1,
            "row": "sqxx20240101000001",
            "success": true,
            "msg": "success",
            "timestamp": 1704038401002
        }
        """
        res = self.get(
            f"{self._base_url}/submitSqxx",
            params={
                "sid": self.params["sid"],
                "_sk": self.params["_sk"],
                "sqxxid": sqxxid,
                "code": code,
            },
        ).json()
        _require_success(res, "submit reservation")
        logger.success("Visitor reservation submitted")
        return

    def submit_all(self):
        """提交所有申请"""
        # 兼容新旧配置格式 - appointments是新格式传入的visitors数组
        appointments = self._config.get("appointments", [])

        for appointment in appointments:
            converted_data = {
                "byyrxm": appointment["name"],
                "byyrzjh": appointment["id"],
                "byyrlxdh": appointment["phone"],
            }
            self.submit_request(converted_data)


class BarkNotifier:
    def __init__(self, token):
        self._token = token
        self.valid = True if token else False

    def send(self, body):
        if self._token:
            response = requests.post(
                f"https://api.day.app/{self._token}",
                data={
                    "title": "PKU-Auto-Reservation",
                    "body": body,
                    "icon": "https://cdn.arthals.ink/pku.jpg",
                    "level": "timeSensitive",
                },
                timeout=10,
            )
            response.raise_for_status()
        else:
            print(f"Notification: {body}")
