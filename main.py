#!/usr/bin/env python
# -*- encoding: utf-8 -*-

import argparse
import base64
import binascii
import errno
import fcntl
import os
import re
import schedule
import stat
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date as calendar_date
from datetime import datetime, timedelta
from pathlib import Path

import yaml
from loguru import logger
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table
from rich.text import Text

from session import ApiResponseError, BarkNotifier, Session


console = Console()

EXIT_OK = 0
EXIT_STARTUP_ERROR = 1
EXIT_USAGE = 2
EXIT_ALREADY_RUNNING = 3
EXIT_TASK_FAILURE = 4
EXIT_INTERRUPTED = 130

MODE_GATES = {
    "燕园": {
        "西南门",
        "西侧门",
        "东侧门",
        "东南门",
        "小东门",
        "南门",
        "万柳",
        "畅春新园",
    },
    "新燕园": {"东门", "南门"},
    "燕东新园": {"燕东新园南门", "燕东新园西门", "燕东新园西南门"},
}

PLACEHOLDER_RE = re.compile(
    r"^(?:REPLACE_WITH(?:_[A-Z0-9]+)+|YOUR(?:_[A-Z0-9]+)+|CHANGE_ME|CHANGEME|<[A-Z0-9_]+>)$",
    re.IGNORECASE,
)


class ConfigValidationError(ValueError):
    """Raised when a private configuration is unsafe or malformed."""


class AlreadyRunningError(RuntimeError):
    """Raised when another process already owns a configuration lock."""


@dataclass
class RunTracker:
    successes: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)

    def record_success(self) -> None:
        self.successes += 1

    def record_failure(self, task_tag: str, reason: str) -> None:
        self.failures.append((task_tag, reason))

    @property
    def failed(self) -> bool:
        return bool(self.failures)


def _mask_identifier(value) -> str:
    text = str(value)
    return f"****{text[-4:]}" if len(text) > 4 else "****"


def _is_placeholder(value: str) -> bool:
    return bool(PLACEHOLDER_RE.fullmatch(value.strip()))


def _reject_placeholders(value, field_path: str = "config") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            _reject_placeholders(nested, f"{field_path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _reject_placeholders(nested, f"{field_path}[{index}]")
    elif isinstance(value, str) and _is_placeholder(value):
        raise ConfigValidationError(f"{field_path} 仍是占位符，请填写真实值")


def _required_text(value, field_path: str, *, allow_integer: bool = False) -> str:
    if isinstance(value, bool) or value is None:
        raise ConfigValidationError(f"{field_path} 必须是非空文本")
    if isinstance(value, int) and allow_integer:
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ConfigValidationError(f"{field_path} 必须是非空文本")
    if not text:
        raise ConfigValidationError(f"{field_path} 不能为空")
    if _is_placeholder(text):
        raise ConfigValidationError(f"{field_path} 仍是占位符，请填写真实值")
    return text


def _required_digits(value, field_path: str, pattern: str, description: str) -> str:
    text = _required_text(value, field_path, allow_integer=True)
    if not re.fullmatch(pattern, text):
        raise ConfigValidationError(f"{field_path} {description}")
    return text


def _normalize_time_text(value, field_path: str) -> str:
    """Accept quoted HH:MM or PyYAML's legacy sexagesimal minute integer."""
    if isinstance(value, bool) or value is None:
        raise ConfigValidationError(f"{field_path} 必须使用 HH:MM（24 小时制）")
    if isinstance(value, (int, float)):
        if value != int(value) or not 0 <= int(value) < 24 * 60:
            raise ConfigValidationError(f"{field_path} 必须使用 HH:MM（24 小时制）")
        hours, minutes = divmod(int(value), 60)
        return f"{hours:02d}:{minutes:02d}"

    text = _required_text(value, field_path)
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text):
        raise ConfigValidationError(f"{field_path} 必须使用 HH:MM（24 小时制）")
    return text


def resolve_config_path(config_file: str) -> Path:
    """Resolve and enforce private ownership/permissions without reading contents."""
    requested_path = Path(config_file).expanduser()
    try:
        config_path = requested_path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConfigValidationError(f"配置文件不存在: {requested_path}") from exc
    except OSError as exc:
        raise ConfigValidationError(f"无法解析配置文件路径: {requested_path}") from exc

    try:
        file_stat = config_path.stat()
    except OSError as exc:
        raise ConfigValidationError(f"无法读取配置文件属性: {config_path}") from exc

    if not stat.S_ISREG(file_stat.st_mode):
        raise ConfigValidationError(f"配置路径不是普通文件: {config_path}")
    if file_stat.st_uid != os.getuid():
        raise ConfigValidationError("配置文件必须归当前用户所有")

    mode = stat.S_IMODE(file_stat.st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigValidationError(
            f"配置文件权限过宽 ({mode:04o})；请执行 chmod 600 {config_path}"
        )
    return config_path


def load_config(config_file: str | Path):
    """Load YAML from an already approved private path."""
    try:
        with Path(config_file).open("r", encoding="utf-8") as config_handle:
            return yaml.safe_load(config_handle)
    except yaml.YAMLError as exc:
        raise ConfigValidationError("配置文件不是有效的 YAML") from exc
    except OSError as exc:
        raise ConfigValidationError("无法读取配置文件") from exc


def validate_config(data, *, for_run: bool = False):
    """Perform complete local validation. This function never creates sessions."""
    if not isinstance(data, dict):
        raise ConfigValidationError("配置文件顶层必须是 YAML 映射")

    required_top_level = {
        "username",
        "password",
        "phone",
        "auto",
        "totp_mode",
        "confirm_real_submission",
        "appointments",
    }
    missing = sorted(required_top_level.difference(data))
    if missing:
        raise ConfigValidationError(f"配置文件缺少字段: {', '.join(missing)}")

    _reject_placeholders(data)

    _required_digits(data["username"], "username", r"\d{10}", "必须是 10 位学号")
    _required_text(data["password"], "password")
    _required_digits(
        data["phone"], "phone", r"1[3-9]\d{9}", "必须是有效的 11 位手机号"
    )

    if not isinstance(data["auto"], bool):
        raise ConfigValidationError("auto 必须是 true 或 false")
    if not isinstance(data["confirm_real_submission"], bool):
        raise ConfigValidationError("confirm_real_submission 必须是 true 或 false")
    if for_run and data["confirm_real_submission"] is not True:
        raise ConfigValidationError(
            "正式运行要求 confirm_real_submission: true；请先逐项核对真实预约"
        )

    totp_mode = _required_text(data["totp_mode"], "totp_mode")
    if totp_mode not in {"secret", "shortcut"}:
        raise ConfigValidationError("totp_mode 必须是 secret 或 shortcut")

    totp_secret = data.get("totp_secret")
    if totp_secret is not None and not isinstance(totp_secret, str):
        raise ConfigValidationError("totp_secret 必须是文本")
    if totp_mode == "secret":
        secret = _required_text(totp_secret, "totp_secret").replace(" ", "")
        if not re.fullmatch(r"[A-Z2-7]+=*", secret, re.IGNORECASE):
            raise ConfigValidationError("totp_secret 必须是 Base32 文本")
        try:
            decoded_secret = base64.b32decode(
                secret.upper() + "=" * (-len(secret) % 8), casefold=True
            )
        except (binascii.Error, ValueError) as exc:
            raise ConfigValidationError("totp_secret 不是有效的 Base32 密钥") from exc
        if len(decoded_secret) < 10:
            raise ConfigValidationError("totp_secret 长度不足")

    bark = data.get("bark")
    if bark is not None:
        _required_text(bark, "bark")

    appointments = data["appointments"]
    if not isinstance(appointments, list):
        raise ConfigValidationError("appointments 必须是列表")
    if for_run and not appointments:
        raise ConfigValidationError("正式运行要求 appointments 至少包含一条预约")

    visitors_seen_on_date: set[tuple[str, str]] = set()
    for appointment_index, appointment in enumerate(appointments):
        path = f"appointments[{appointment_index}]"
        if not isinstance(appointment, dict):
            raise ConfigValidationError(f"{path} 必须是映射")

        required_appointment = {"yyrq", "yyxm", "yysj", "yysy", "mode", "visitors"}
        missing_appointment = sorted(required_appointment.difference(appointment))
        if missing_appointment:
            raise ConfigValidationError(
                f"{path} 缺少字段: {', '.join(missing_appointment)}"
            )

        date_text = _required_digits(
            appointment["yyrq"], f"{path}.yyrq", r"\d{8}", "必须使用 YYYYMMDD"
        )
        try:
            appointment_date = datetime.strptime(date_text, "%Y%m%d").date()
        except ValueError as exc:
            raise ConfigValidationError(f"{path}.yyrq 不是有效日期") from exc
        if for_run and appointment_date < calendar_date.today():
            raise ConfigValidationError(f"{path}.yyrq 已经过期，正式运行已拒绝")

        appointment["yysj"] = _normalize_time_text(
            appointment["yysj"], f"{path}.yysj"
        )

        mode = _required_text(appointment["mode"], f"{path}.mode")
        if mode not in MODE_GATES:
            raise ConfigValidationError(
                f"{path}.mode 必须是 {' / '.join(MODE_GATES)}"
            )
        gate = _required_text(appointment["yyxm"], f"{path}.yyxm")
        if gate not in MODE_GATES[mode]:
            raise ConfigValidationError(f"{path}.yyxm 与 mode={mode} 不匹配")
        _required_text(appointment["yysy"], f"{path}.yysy")

        visitors = appointment["visitors"]
        if not isinstance(visitors, list) or not visitors:
            raise ConfigValidationError(f"{path}.visitors 必须是非空列表")

        for visitor_index, visitor in enumerate(visitors):
            visitor_path = f"{path}.visitors[{visitor_index}]"
            if not isinstance(visitor, dict):
                raise ConfigValidationError(f"{visitor_path} 必须是映射")
            missing_visitor = sorted({"name", "id", "phone"}.difference(visitor))
            if missing_visitor:
                raise ConfigValidationError(
                    f"{visitor_path} 缺少字段: {', '.join(missing_visitor)}"
                )
            _required_text(visitor["name"], f"{visitor_path}.name")
            visitor_id = _required_digits(
                visitor["id"],
                f"{visitor_path}.id",
                r"\d{17}[\dXx]",
                "必须是 18 位证件号",
            ).upper()
            _required_digits(
                visitor["phone"],
                f"{visitor_path}.phone",
                r"1[3-9]\d{9}",
                "必须是有效的 11 位手机号",
            )

            duplicate_key = (date_text, visitor_id)
            if duplicate_key in visitors_seen_on_date:
                raise ConfigValidationError(
                    f"{visitor_path} 与同日另一条访客记录重复"
                )
            visitors_seen_on_date.add(duplicate_key)

    validation_table = Table()
    validation_table.add_column("类型", style="cyan")
    validation_table.add_column("数量", style="magenta")
    validation_table.add_column("状态", style="green")
    validation_table.add_row("学生", "1", "✓ 验证成功")
    validation_table.add_row("预约", str(len(appointments)), "✓ 验证成功")
    console.print(Panel(validation_table, title="[bold green]✓ 配置验证结果[/bold green]"))
    return data


def lock_path_for(config_path: Path) -> Path:
    return config_path.with_name(f".{config_path.name}.lock")


@contextmanager
def acquire_config_lock(config_path: Path):
    """Hold a non-blocking advisory lock for one normalized config path."""
    lock_path = lock_path_for(config_path)
    flags = os.O_RDWR | os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        lock_fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise ConfigValidationError(f"无法创建单实例锁: {lock_path}") from exc

    try:
        lock_stat = os.fstat(lock_fd)
        if not stat.S_ISREG(lock_stat.st_mode) or lock_stat.st_uid != os.getuid():
            raise ConfigValidationError("单实例锁文件不安全")
        os.fchmod(lock_fd, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN}:
                raise AlreadyRunningError(
                    "同一配置已有运行实例；本次启动未发起任何网络请求"
                ) from exc
            raise

        os.ftruncate(lock_fd, 0)
        os.write(lock_fd, str(os.getpid()).encode("ascii"))
        os.fsync(lock_fd)
        try:
            yield lock_path
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def configure_logging(config_path: Path) -> int:
    """Create a private log beside the private config, only for online actions."""
    log_path = config_path.parent / "reservation.log"
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0)
    log_fd = os.open(log_path, flags, 0o600)
    try:
        os.fchmod(log_fd, 0o600)
    finally:
        os.close(log_fd)

    logger.remove()

    def private_opener(path, open_flags):
        safe_flags = open_flags | getattr(os, "O_NOFOLLOW", 0)
        return os.open(path, safe_flags, 0o600)

    handler_id = logger.add(
        str(log_path),
        rotation="1 day",
        retention="7 days",
        level="DEBUG",
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | <cyan>{name}</cyan>:"
            "<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
        ),
        opener=private_opener,
    )
    os.chmod(log_path, 0o600)
    return handler_id


def _send_notification_safely(notifier: BarkNotifier | None, message: str) -> None:
    if notifier is None or not notifier.valid:
        return
    try:
        notifier.send(message)
    except Exception as exc:
        logger.warning(f"通知发送失败（{type(exc).__name__}），预约流程不重试")


def make_reservation(
    appointment_config,
    student_config,
    task_tag: str | None = None,
    result_tracker: RunTracker | None = None,
):
    """Execute one appointment and propagate a definite success/failure result."""
    date_value = appointment_config["yyrq"]
    masked_student = _mask_identifier(student_config["username"])
    task_tag = task_tag or f"appointment_{date_value}_0"

    target_day = datetime.strptime(str(date_value), "%Y%m%d")
    open_time = (target_day - timedelta(days=3)).replace(
        hour=8, minute=0, second=1, microsecond=0
    )
    current_time = datetime.now()
    if current_time < open_time:
        return None
    if current_time.date() > target_day.date():
        logger.error(f"预约日期 {date_value} 已过；任务在联网前停止")
        console.print(
            f"[bold red]✗ 预约日期 {date_value} 已过；未登录、未提交[/bold red]"
        )
        schedule.clear(task_tag)
        if result_tracker is not None:
            result_tracker.record_failure(task_tag, "expired_before_execution")
        return False

    logger.info(f"开始执行预约 - 学生: {masked_student}, 日期: {date_value}")
    console.print(
        f"[bold blue]🔄 正在为学生 {masked_student} 执行预约任务...[/bold blue]"
    )

    notifier = None
    try:
        notifier = BarkNotifier(student_config.get("bark"))
        session_config = {
            "username": student_config["username"],
            "password": student_config["password"],
            "phone": student_config["phone"],
            "yyrq": appointment_config["yyrq"],
            "yyxm": appointment_config["yyxm"],
            "yysj": appointment_config["yysj"],
            "yysy": appointment_config["yysy"],
            "mode": appointment_config["mode"],
            "auto": student_config["auto"],
            "appointments": appointment_config["visitors"],
            "totp_mode": student_config.get("totp_mode", "shortcut"),
            "totp_secret": student_config.get("totp_secret"),
        }
        reservation_session = Session(config=session_config, notifier=None)

        if not reservation_session.login():
            logger.error(f"学生 {masked_student}: 登录验证失败")
            console.print(
                f"[bold red]✗ 学生 {masked_student}: 登录验证失败，请检查配置[/bold red]"
            )
            _send_notification_safely(notifier, "预约失败：登录验证未通过")
            schedule.clear(task_tag)
            if result_tracker is not None:
                result_tracker.record_failure(task_tag, "login_failed")
            return False

        logger.info(f"学生 {masked_student} 登录成功，开始提交预约")
        reservation_session.submit_all()
        logger.success(f"学生 {masked_student}: 所有预约提交成功")
        console.print(
            f"[bold green]✓ 学生 {masked_student} ({date_value}): 所有预约提交成功[/bold green]"
        )
        _send_notification_safely(notifier, "预约任务全部成功")
        schedule.clear(task_tag)
        if result_tracker is not None:
            result_tracker.record_success()
        return True
    except Exception as exc:
        error_type = type(exc).__name__
        logger.error(
            f"学生 {masked_student}: 预约失败或结果不明确（{error_type}）；不会自动重试"
        )
        console.print(
            f"[bold red]✗ 学生 {masked_student} ({date_value}): "
            f"预约失败或结果不明确（{error_type}），请检查官方页面[/bold red]"
        )
        _send_notification_safely(notifier, "预约失败或结果不明确，请检查官方页面")
        schedule.clear(task_tag)
        if result_tracker is not None:
            result_tracker.record_failure(task_tag, error_type)
        return False


def schedule_appointment(
    appointment_config,
    student_config,
    appointment_index: int = 0,
    result_tracker: RunTracker | None = None,
):
    """Schedule one appointment with a per-entry unique tag."""
    masked_student = _mask_identifier(student_config["username"])
    target_day = datetime.strptime(str(appointment_config["yyrq"]), "%Y%m%d")
    now = datetime.now()
    open_time = (target_day - timedelta(days=3)).replace(
        hour=8, minute=0, second=1, microsecond=0
    )
    time_diff = (open_time - now).total_seconds()
    task_tag = f"appointment_{appointment_config['yyrq']}_{appointment_index}"

    schedule_table = Table(show_header=False, box=None, padding=(0, 1))
    schedule_table.add_column("字段", style="cyan")
    schedule_table.add_column("值", style="white")
    schedule_table.add_row("学生ID", masked_student)
    schedule_table.add_row("预约日期", target_day.strftime("%Y-%m-%d"))
    schedule_table.add_row("开放时间", open_time.strftime("%Y-%m-%d %H:%M:%S"))

    notifier = BarkNotifier(student_config.get("bark"))
    if time_diff > 0:
        schedule_table.add_row("等待时间", f"{time_diff / 3600:.1f}小时")
        schedule_table.add_row("状态", "[yellow]已调度[/yellow]")
        console.print(Panel(schedule_table, title="[bold blue]📅 预约调度信息[/bold blue]"))
        logger.info(
            f"学生 {masked_student} - 调度成功，将在 "
            f"{open_time.strftime('%Y-%m-%d %H:%M:%S')} 执行"
        )
        _send_notification_safely(
            notifier,
            f"已安排自动预约任务，将在 {open_time.strftime('%Y-%m-%d %H:%M:%S')} 开始",
        )
        schedule.every().day.at(open_time.strftime("%H:%M:%S")).do(
            make_reservation,
            appointment_config,
            student_config,
            task_tag=task_tag,
            result_tracker=result_tracker,
        ).tag(task_tag)
        return None

    schedule_table.add_row("状态", "[green]立即执行[/green]")
    console.print(Panel(schedule_table, title="[bold green]⚡ 立即执行[/bold green]"))
    logger.info(f"学生 {masked_student} - 预约开放时间已到，立即执行")
    return make_reservation(
        appointment_config,
        student_config,
        task_tag=task_tag,
        result_tracker=result_tracker,
    )


def test_logins(data):
    """Perform one explicitly requested online login check."""
    masked_student = _mask_identifier(data["username"])
    console.print("[bold blue]🔍 正在验证登录配置...[/bold blue]")
    login_success = False
    login_message = "登录验证失败"

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task(f"验证学生 {masked_student}...", total=None)
        test_config = {
            "username": data["username"],
            "password": data["password"],
            "phone": data["phone"],
            "yyrq": "20990101",
            "yyxm": "东南门",
            "yysj": "10:00",
            "yysy": "登录检查",
            "mode": "燕园",
            "auto": data["auto"],
            "appointments": [],
            "totp_mode": data.get("totp_mode", "shortcut"),
            "totp_secret": data.get("totp_secret"),
        }
        try:
            notifier = BarkNotifier(data.get("bark"))
            login_success = bool(Session(config=test_config, notifier=notifier).login())
            if login_success:
                login_message = "登录验证成功"
            else:
                login_message = "登录链返回不可用状态"
        except ApiResponseError as exc:
            logger.error(f"登录检查失败（{type(exc).__name__}）")
            login_message = str(exc)
            login_success = False
        except Exception as exc:
            logger.error(f"登录检查失败（{type(exc).__name__}）")
            login_message = f"本地或网络错误: {type(exc).__name__}"
            login_success = False
        finally:
            progress.remove_task(task)

    result_table = Table()
    result_table.add_column("学生ID", style="cyan")
    result_table.add_column("状态", style="bold")
    result_table.add_column("说明")
    result_table.add_row(
        masked_student,
        "[green]✓ 成功[/green]" if login_success else "[red]✗ 失败[/red]",
        login_message,
    )
    color = "green" if login_success else "red"
    console.print(
        Panel(result_table, title=f"[bold {color}]登录检查结果[/bold {color}]")
    )
    return login_success


def _student_config(data):
    return {
        "username": data["username"],
        "password": data["password"],
        "phone": data["phone"],
        "bark": data.get("bark"),
        "auto": data["auto"],
        "totp_mode": data.get("totp_mode", "shortcut"),
        "totp_secret": data.get("totp_secret"),
    }


def _run_scheduler(data) -> int:
    appointments = data["appointments"]
    student_config = _student_config(data)
    tracker = RunTracker()
    immediate_tasks = 0
    scheduled_tasks = 0
    schedule.clear()

    overview_table = Table()
    overview_table.add_column("项目", style="cyan")
    overview_table.add_column("数值", style="white")
    overview_table.add_row("学生数量", "1")
    overview_table.add_row("预约任务", str(len(appointments)))
    overview_table.add_row("自动模式", "✓ 开启" if data["auto"] else "✗ 关闭")
    console.print(Panel(overview_table, title="[bold magenta]📈 系统概览[/bold magenta]"))

    with console.status("[bold blue]正在安排预约任务..."):
        for appointment_index, appointment in enumerate(appointments):
            target_day = datetime.strptime(str(appointment["yyrq"]), "%Y%m%d")
            open_time = (target_day - timedelta(days=3)).replace(
                hour=8, minute=0, second=1, microsecond=0
            )
            if datetime.now() >= open_time:
                immediate_tasks += 1
            else:
                scheduled_tasks += 1
            schedule_appointment(
                appointment,
                student_config,
                appointment_index=appointment_index,
                result_tracker=tracker,
            )

    logger.info(
        f"调度初始化完成 - 立即执行: {immediate_tasks}, 定时任务: {scheduled_tasks}"
    )

    if scheduled_tasks:
        console.print(
            Panel(
                f"[green]✓ 调度器启动成功，正在监控 {scheduled_tasks} 个预约任务...[/green]\n"
                "[yellow]⚠️ 请保持程序运行，按 Ctrl+C 停止[/yellow]",
                title="[bold green]🚀 系统运行中[/bold green]",
            )
        )
        while schedule.jobs:
            schedule.run_pending()
            time.sleep(1)

    if tracker.failed:
        logger.error(
            f"运行结束：{len(tracker.failures)} 个任务失败或结果不明确，禁止自动重试"
        )
        console.print(
            Panel(
                "[red]至少一个任务失败或结果不明确。请先检查官方页面，不要直接重试。[/red]",
                title="[bold red]运行未确认成功[/bold red]",
            )
        )
        return EXIT_TASK_FAILURE

    logger.info(f"所有任务明确完成，共成功 {tracker.successes} 个")
    console.print(
        Panel(
            "[green]✓ 所有预约任务已明确完成[/green]",
            title="[bold green]🎉 任务完成[/bold green]",
        )
    )
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="北京大学自动预约系统")
    parser.add_argument(
        "-f", "--config", required=True, help="私密配置文件的绝对或相对路径"
    )
    action_group = parser.add_mutually_exclusive_group(required=True)
    action_group.add_argument(
        "--validate-only",
        action="store_true",
        help="只做纯本地配置验证，保证零外部请求",
    )
    action_group.add_argument(
        "--check-login",
        action="store_true",
        help="只执行一次真实登录链检查，不安排或提交预约",
    )
    action_group.add_argument(
        "--run",
        action="store_true",
        help="正式调度并在开放时间执行真实预约",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code)

    try:
        config_path = resolve_config_path(args.config)
        data = load_config(config_path)
        validate_config(data, for_run=args.run or args.validate_only)
    except ConfigValidationError as exc:
        console.print(f"[bold red]✗ 配置预检失败: {exc}[/bold red]")
        return EXIT_STARTUP_ERROR

    if args.validate_only:
        console.print("[bold green]✓ 纯本地验证通过；未创建会话或日志[/bold green]")
        return EXIT_OK

    handler_id = None
    run_started = False
    try:
        with acquire_config_lock(config_path):
            handler_id = configure_logging(config_path)
            console.print(
                Panel(
                    Text("🎓 北京大学自动预约系统", style="bold blue", justify="center"),
                    subtitle=(
                        f"[italic]v2.0 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                        "[/italic]"
                    ),
                )
            )
            if args.check_login:
                if test_logins(data):
                    logger.info("登录检查通过；未安排或提交预约")
                    console.print(
                        "[bold green]✓ 登录检查通过；未安排或提交任何预约[/bold green]"
                    )
                    return EXIT_OK
                logger.error("登录检查失败")
                return EXIT_STARTUP_ERROR

            run_started = True
            return _run_scheduler(data)
    except AlreadyRunningError as exc:
        console.print(f"[bold yellow]⚠ {exc}[/bold yellow]")
        return EXIT_ALREADY_RUNNING
    except KeyboardInterrupt:
        console.print(
            "\n[bold yellow]程序已由用户中断；如已到开放时间，请检查官方页面确认状态[/bold yellow]"
        )
        if handler_id is not None:
            logger.warning("程序被用户中断；运行结果可能不明确")
        return EXIT_INTERRUPTED
    except Exception as exc:
        error_type = type(exc).__name__
        console.print(f"[bold red]✗ 系统错误（{error_type}）[/bold red]")
        if handler_id is not None:
            logger.error(f"系统错误（{error_type}）；不会自动重试")
        return EXIT_TASK_FAILURE if run_started else EXIT_STARTUP_ERROR
    finally:
        if args.run:
            schedule.clear()
        if handler_id is not None:
            logger.remove(handler_id)


if __name__ == "__main__":
    raise SystemExit(main())
