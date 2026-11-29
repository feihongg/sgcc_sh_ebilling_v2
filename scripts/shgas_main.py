"""上海燃气专用入口。

该文件放在上游项目的 ``scripts`` 目录中，或通过 ``SGCC_SCRIPTS_DIR``
指向包含 ``data_fetcher.py``、``sensor_updator.py`` 和 ``const.py`` 的目录。
它刻意不调用上游 ``main.py``，因此不会查询国网或浦东威立雅水费。

上游的 ``SensorUpdator.update`` 会吞掉 HTTP 异常，也不会根据状态码报错。
这里仍使用它的公开接口，但在每次调用期间捕获响应、补上请求超时、校验
HTTP 状态码，并临时修正上游的 ``application-json`` Content-Type 拼写。
"""

from __future__ import annotations

import importlib
import hashlib
import inspect
import logging
import os
import re
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse


LOGGER = logging.getLogger("sgcc_shgas")

DEFAULTS = {
    # DataFetcher.__init__ currently parses these values even though this
    # entrypoint never calls the Selenium electricity path.
    "DRIVER_IMPLICITY_WAIT_TIME": "60",
    "RETRY_TIMES_LIMIT": "5",
    "LOGIN_EXPECTED_TIME": "60",
    "RETRY_WAIT_TIME_OFFSET_UNIT": "10",
    "ENABLE_DATABASE_STORAGE": "false",
    "JOB_START_TIME": "07:00",
    "LOG_LEVEL": "INFO",
    "HA_REQUEST_TIMEOUT": "15",
}

REQUIRED_ENV = ("SHRQ_PHONE_NUMBER", "SHRQ_PASSWORD", "HASS_URL", "DB_NAME")


class ConfigurationError(ValueError):
    """用户配置不完整或格式不正确。"""


def _load_dotenv() -> None:
    """尽量加载 .env；缺少 python-dotenv 时仍允许 import/配置检查。"""

    try:
        dotenv = importlib.import_module("dotenv")
    except ImportError:
        return
    load_dotenv = getattr(dotenv, "load_dotenv", None)
    if callable(load_dotenv):
        # 支持从任意工作目录启动，同时不输出文件内容。
        env_file = os.getenv("SHGAS_ENV_FILE")
        load_dotenv(dotenv_path=env_file or Path.cwd() / ".env", override=False)


def _set_safe_defaults() -> None:
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, value)


def _uses_supervisor_api() -> bool:
    """Whether HA's internal Supervisor endpoint should supply the token."""
    parsed = urlparse(os.getenv("HASS_URL", "").strip())
    return (parsed.hostname or "").lower() == "supervisor"


def _ha_token() -> str:
    name = "SUPERVISOR_TOKEN" if _uses_supervisor_api() else "HASS_TOKEN"
    return os.getenv(name, "").strip()


def _validate_config() -> None:
    missing = [key for key in REQUIRED_ENV if not os.getenv(key, "").strip()]
    if not _ha_token():
        missing.append("SUPERVISOR_TOKEN" if _uses_supervisor_api() else "HASS_TOKEN")
    if missing:
        # 只列变量名，绝不回显手机号、密码、令牌或数据库值。
        raise ConfigurationError("缺少必要配置: " + ", ".join(missing))

    password = os.getenv("SHRQ_PASSWORD", "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{32}", password):
        raise ConfigurationError("SHRQ_PASSWORD 必须是 32 位十六进制 MD5 值")

    parsed = urlparse(os.getenv("HASS_URL", "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigurationError("HASS_URL 必须是带 http/https 的 HA 地址")

    try:
        datetime.strptime(os.getenv("JOB_START_TIME", "07:00"), "%H:%M")
    except ValueError as exc:
        raise ConfigurationError("JOB_START_TIME 必须是 HH:MM 格式") from exc

    try:
        timeout = float(os.getenv("HA_REQUEST_TIMEOUT", "15"))
    except ValueError as exc:
        raise ConfigurationError("HA_REQUEST_TIMEOUT 必须是正数") from exc
    if timeout <= 0:
        raise ConfigurationError("HA_REQUEST_TIMEOUT 必须是正数")


def _load_upstream() -> tuple[Any, Any, Any, Any]:
    """加载上游类，并检查本入口依赖的最小接口。"""

    candidates: list[Path] = []
    configured = os.getenv("SGCC_SCRIPTS_DIR")
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.extend((Path(__file__).resolve().parent, Path.cwd()))

    scripts_dir: Path | None = None
    for candidate in candidates:
        if (candidate / "data_fetcher.py").is_file() and (candidate / "sensor_updator.py").is_file():
            scripts_dir = candidate.resolve()
            break
    if scripts_dir is None:
        raise RuntimeError("找不到上游 scripts 目录，请设置 SGCC_SCRIPTS_DIR")

    scripts_dir_text = str(scripts_dir)
    if scripts_dir_text not in sys.path:
        sys.path.insert(0, scripts_dir_text)

    _install_gas_import_stubs()
    try:
        fetcher_module = importlib.import_module("data_fetcher")
        updater_module = importlib.import_module("sensor_updator")
        const_module = importlib.import_module("const")
    except ImportError as exc:
        # 不输出导入路径中的环境细节，避免把部署信息误当成凭证日志。
        raise RuntimeError("上游依赖未安装或 scripts 目录不完整") from exc

    data_fetcher = getattr(fetcher_module, "DataFetcher", None)
    sensor_updator = getattr(updater_module, "SensorUpdator", None)
    if data_fetcher is None or sensor_updator is None:
        raise RuntimeError("上游缺少 DataFetcher 或 SensorUpdator")

    fetch_params = inspect.signature(data_fetcher.__init__).parameters
    expected_fetch_params = {"username", "password", "shrq_username", "shrq_password", "pdwly_id"}
    if not expected_fetch_params.issubset(fetch_params):
        raise RuntimeError("上游 DataFetcher 构造函数接口不兼容")

    update_params = inspect.signature(sensor_updator.update).parameters
    expected_update_params = {"sensorName", "present_date", "sensorState", "sensorUnit", "month"}
    if not expected_update_params.issubset(update_params):
        raise RuntimeError("上游 SensorUpdator.update 接口不兼容")

    return data_fetcher, sensor_updator, updater_module, const_module


def _build_sensor_updator(sensor_updator: Any) -> Any:
    """Construct either generation of the upstream HA updater.

    The original fork accepted ``(HASS_URL, HASS_TOKEN)``. PR#2 moved both
    values back to the environment and changed the constructor to no args.
    """
    params = inspect.signature(sensor_updator).parameters
    if len(params) == 0:
        return sensor_updator()
    hass_url = os.environ["HASS_URL"]
    host = hass_url.split("://", 1)[-1].split("/", 1)[0].lower()
    token = os.getenv("SUPERVISOR_TOKEN", "") if host == "supervisor" else os.getenv("HASS_TOKEN", "")
    return sensor_updator(hass_url, token)


def _get_requests() -> Any:
    try:
        return importlib.import_module("requests")
    except ImportError as exc:
        raise RuntimeError("缺少 requests 依赖") from exc


def _install_gas_import_stubs() -> None:
    """让仅燃气入口不因国网专用 uc/ONNX 依赖而无法导入 fetcher。

    ``data_fetcher.py`` 在模块导入阶段就 import ``undetected_chromedriver``，
    而 ARM64 镜像未必包含它。燃气路径不会创建 Selenium driver，因此以一个
    只会在误调用国网路径时失败的 stub 满足导入接口。``onnx`` 也按同样方式
    处理：部分基础镜像只有 onnxruntime，没有上游代码所写的 ``onnx.ONNX``。
    """

    try:
        importlib.import_module("undetected_chromedriver")
    except Exception:
        uc_stub = types.ModuleType("undetected_chromedriver")

        def unsupported_chrome(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("燃气专用入口未启用 Selenium 国网路径")

        uc_stub.Chrome = unsupported_chrome  # type: ignore[attr-defined]
        sys.modules["undetected_chromedriver"] = uc_stub

    try:
        onnx_module = importlib.import_module("onnx")
        if not hasattr(onnx_module, "ONNX"):
            raise ImportError("onnx.ONNX is not provided")
    except Exception:
        onnx_stub = types.ModuleType("onnx")

        class UnsupportedOnnx:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError("燃气专用入口未启用国网 ONNX 验证码路径")

        onnx_stub.ONNX = UnsupportedOnnx  # type: ignore[attr-defined]
        sys.modules["onnx"] = onnx_stub


def _check_home_assistant() -> None:
    """在查询燃气前确认 HA 地址和令牌可用。"""

    requests = _get_requests()
    base_url = os.environ["HASS_URL"].rstrip("/")
    headers = {"Authorization": "Bearer " + _ha_token()}
    try:
        response = requests.get(
            base_url + "/api/config",
            headers=headers,
            timeout=float(os.environ["HA_REQUEST_TIMEOUT"]),
        )
    except Exception as exc:
        raise RuntimeError("无法连接 Home Assistant REST API") from exc
    if not 200 <= int(getattr(response, "status_code", 0)) < 300:
        raise RuntimeError(
            "Home Assistant REST API 鉴权或地址检查失败 "
            f"(HTTP {getattr(response, 'status_code', 'unknown')})"
        )


def _call_upstream_update(
    updater: Any,
    updater_module: Any,
    sensor_name: str,
    present_date: str | None,
    state: float,
    unit: str,
    *,
    month: bool = False,
) -> None:
    """调用上游 update，同时补足其缺失的 HTTP 状态检查。

    上游方法只记录 response.status_code，不返回 response，也不调用
    raise_for_status。单线程定时任务中临时包裹其 requests.post，可以保留
    上游的请求体/实体接口，又能让本入口在 4xx/5xx 时失败而不是误报成功。
    """

    requests_module = getattr(updater_module, "requests", None)
    original_post = getattr(requests_module, "post", None)
    if requests_module is None or not callable(original_post):
        raise RuntimeError("上游 SensorUpdator 没有可用的 requests.post")

    captured: dict[str, Any] = {}

    def checked_post(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", float(os.environ["HA_REQUEST_TIMEOUT"]))
        headers = kwargs.get("headers")
        if isinstance(headers, Mapping) and headers.get("Content-Type") == "application-json":
            # 上游拼写少了斜杠；requests 的 json 参数仍保留不变。
            headers = dict(headers)
            headers["Content-Type"] = "application/json"
            kwargs["headers"] = headers
        response = original_post(*args, **kwargs)
        captured["response"] = response
        return response

    requests_module.post = checked_post
    try:
        # 使用上游 SensorUpdator 的精确接口，不自行重建 HA 请求体。
        updater.update(sensor_name, present_date, state, unit, month=month)
    finally:
        requests_module.post = original_post

    response = captured.get("response")
    if response is None:
        raise RuntimeError(f"Home Assistant 更新 {sensor_name} 未获得 HTTP 响应")
    status_code = int(getattr(response, "status_code", 0))
    if not 200 <= status_code < 300:
        raise RuntimeError(f"Home Assistant 更新 {sensor_name} 失败 (HTTP {status_code})")


def _as_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _at(values: Any, index: int) -> Any:
    if isinstance(values, Sequence) and not isinstance(values, (str, bytes)) and index < len(values):
        return values[index]
    return None


def _account_id(account: Any, index: int) -> str:
    if isinstance(account, Mapping):
        value = account.get("accountId") or account.get("customerId") or account.get("userId")
    else:
        value = account
    text = str(value or index + 1).strip().lower()
    text = re.sub(r"[^a-z0-9_]+", "_", text).strip("_")
    return text or str(index + 1)


def _account_suffixes(accounts: Sequence[Any]) -> list[str]:
    """Preserve suffixes and hash sanitization collisions independent of order."""
    values = list(accounts or [])
    multiple = len(values) > 1
    identities: dict[str, int] = {}
    raw_values: list[str] = []
    for index, account in enumerate(values):
        if isinstance(account, Mapping):
            value = account.get("accountId") or account.get("customerId") or account.get("userId")
        else:
            value = account
        identity = str(value).strip() if value is not None else ""
        raw_values.append(identity or str(index + 1))
        if identity:
            if identity in identities:
                raise ValueError("同一数据源返回了重复户号，已停止写入以避免实体互相覆盖")
            identities[identity] = index

    suffixes = ["_" + _account_id(account, index) if multiple else ""
                for index, account in enumerate(values)]
    positions: dict[str, list[int]] = {}
    for index, suffix in enumerate(suffixes):
        positions.setdefault(suffix.casefold(), []).append(index)
    for indexes in positions.values():
        if len(indexes) > 1:
            for index in indexes:
                digest = hashlib.sha256(raw_values[index].encode("utf-8")).hexdigest()[:8]
                suffixes[index] = f"{suffixes[index]}_{digest}"
    return suffixes


def sync_once(fetcher: Any, updater: Any, updater_module: Any, const_module: Any) -> int:
    """执行一次燃气查询并写入 HA，返回成功更新的实体数量。"""

    result = fetcher.fetch_shrq()
    if not result or not isinstance(result, (tuple, list)) or len(result) != 5:
        raise RuntimeError("上海燃气查询未返回完整数据")

    account_list, yearly_usage_list, month_usage_list, month_charge_list, month_list = result
    if not isinstance(account_list, Sequence) or isinstance(account_list, (str, bytes)):
        raise RuntimeError("上海燃气账户列表格式不正确")

    balance_entity = getattr(const_module, "SHRQ_BALANCE_SENSOR_NAME", "sensor.shrq_charge_balance")
    usage_entity = getattr(const_module, "SHRQ_MONTHLY_USAGE_SENSOR_NAME", "sensor.last_shrq_usage")
    yearly_entity = getattr(const_module, "SHRQ_YEARLY_USAGE_SENSOR_NAME", "sensor.yearly_shrq_usage")
    balance_unit = getattr(const_module, "BALANCE_UNIT", "CNY")
    usage_unit = getattr(const_module, "USAGE_UNIT_CUBE", "m³")

    updated = 0
    suffixes = _account_suffixes(account_list)
    for index, account in enumerate(account_list):
        suffix = suffixes[index]
        charge = _as_number(_at(month_charge_list, index))
        usage = _as_number(_at(month_usage_list, index))
        yearly_usage = _as_number(_at(yearly_usage_list, index))
        bill_month = _at(month_list, index)

        # 修正上游 main.py 的错配：费用写 balance，用量写 usage。
        if charge is not None:
            _call_upstream_update(
                updater,
                updater_module,
                balance_entity + suffix,
                None,
                charge,
                balance_unit,
            )
            updated += 1
        if usage is not None:
            _call_upstream_update(
                updater,
                updater_module,
                usage_entity + suffix,
                str(bill_month) if bill_month else None,
                usage,
                usage_unit,
                month=True,
            )
            updated += 1
        if yearly_usage is not None:
            _call_upstream_update(
                updater,
                updater_module,
                yearly_entity + suffix,
                None,
                yearly_usage,
                usage_unit,
                month=False,
            )
            updated += 1

    if not updated:
        raise RuntimeError("上海燃气没有可写入的账单数值")
    return updated


def _build_fetcher(data_fetcher: Any) -> Any:
    # 不给国网或水费路径任何真实凭证；该入口从不调用对应 fetch 方法。
    gas_username = os.environ["SHRQ_PHONE_NUMBER"]
    gas_password = os.environ["SHRQ_PASSWORD"]
    try:
        return data_fetcher("", "", gas_username, gas_password, "[]")
    except Exception as exc:
        # The legacy constructor eagerly initialized the national-grid ONNX
        # model/browser.  Gas-only mode may skip only those known bootstrap
        # failures; configuration/database errors must remain visible.
        error_text = f"{type(exc).__name__}: {exc}".lower()
        known_bootstrap_error = any(
            marker in error_text
            for marker in ("onnx", "chromium", "undetected", "captcha", "webdriver", "browser")
        )
        if not known_bootstrap_error:
            raise
        LOGGER.warning("已跳过国网专用初始化（异常类型：%s），仅使用上海燃气路径", type(exc).__name__)
        # 原构造函数无条件加载 captcha.onnx，并在 Linux 查询 chromium 版本；
        # 这些是国网路径的依赖，燃气 _get_shrq_data 并不使用。保留原类和
        # 原方法，只初始化它们实际读取的字段，以支持没有 uc/chromium 的 ARM64。
        fetcher = data_fetcher.__new__(data_fetcher)
        fetcher._username = ""
        fetcher._password = ""
        fetcher.shrq_username = gas_username
        fetcher.shrq_password = gas_password
        fetcher.pdwly_id = "[]"
        fetcher.shrq_token = None
        fetcher.shrq_userid = None
        fetcher.connect = None
        fetcher.db_name_shrq_bill = None
        fetcher.RETRY_TIMES_LIMIT = int(os.environ["RETRY_TIMES_LIMIT"])
        fetcher.RETRY_WAIT_TIME_OFFSET_UNIT = int(os.environ["RETRY_WAIT_TIME_OFFSET_UNIT"])
        fetcher.DRIVER_IMPLICITY_WAIT_TIME = int(os.environ["DRIVER_IMPLICITY_WAIT_TIME"])
        fetcher.LOGIN_EXPECTED_TIME = int(os.environ["LOGIN_EXPECTED_TIME"])
        try:
            fetcher.REQUEST_TIMEOUT = max(1, int(os.getenv("REQUEST_TIMEOUT", "30")))
        except (TypeError, ValueError):
            fetcher.REQUEST_TIMEOUT = 30
        fetcher.enable_database_storage = False
        fetcher.header = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": "https://www.shgas.com.cn",
            "Referer": "https://www.shgas.com.cn/",
            "User-Agent": "Mozilla/5.0",
            "token": "",
            "Content-Type": "application/json;charset=UTF-8",
        }
        LOGGER.info("已跳过国网专用 DataFetcher 初始化，仅使用上海燃气路径")
        return fetcher


def _scheduled_sync(fetcher: Any, updater: Any, updater_module: Any, const_module: Any) -> None:
    """A failed job must return normally so schedule can plan its next run."""
    try:
        updated = sync_once(fetcher, updater, updater_module, const_module)
        LOGGER.info("上海燃气同步完成，更新 %d 个实体", updated)
    except Exception as exc:
        LOGGER.error("本次上海燃气定时同步失败：%s；将等待下次执行", type(exc).__name__)


def main() -> int:
    _load_dotenv()
    _set_safe_defaults()
    try:
        _validate_config()
        data_fetcher, sensor_updator, updater_module, const_module = _load_upstream()
        _check_home_assistant()
        fetcher = _build_fetcher(data_fetcher)
        updater = _build_sensor_updator(sensor_updator)

        once_only = os.getenv("SHGAS_RUN_ONCE", "false").strip().lower() == "true"
        updated = sync_once(fetcher, updater, updater_module, const_module)
        LOGGER.info("上海燃气同步完成，更新 %d 个实体", updated)
        if once_only:
            return 0

        schedule = importlib.import_module("schedule")
        start_time = os.environ["JOB_START_TIME"]
        next_time = (datetime.strptime(start_time, "%H:%M") + timedelta(hours=12)).strftime("%H:%M")
        schedule.every().day.at(start_time).do(_scheduled_sync, fetcher, updater, updater_module, const_module)
        schedule.every().day.at(next_time).do(_scheduled_sync, fetcher, updater, updater_module, const_module)
        while True:
            schedule.run_pending()
            # Keep the loop dependency-free and responsive to schedule changes.
            import time

            time.sleep(1)
    except ConfigurationError as exc:
        LOGGER.error("配置检查失败：%s", exc)
        return 2
    except KeyboardInterrupt:
        LOGGER.info("上海燃气同步已停止")
        return 0
    except Exception as exc:
        # 不打印 traceback，避免第三方异常文本意外带出请求细节或令牌。
        LOGGER.error("上海燃气同步失败：%s", exc)
        return 1


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s [%(levelname)s] %(message)s")
    raise SystemExit(main())


