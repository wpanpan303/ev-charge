"""统一配置入口：base模型/运行参数 + data数据参数 + 本机非敏感覆盖。

相对路径固定以项目根目录解析。读取.env不污染进程环境；不返回或输出ACN_TOKEN。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "base.yaml"
BASE_KEYS = {"data_config", "site_id", "data_mode", "timestamp_timezone", "site_timezone",
             "control_period_seconds", "max_vehicle_power_kw", "capacity_kw", "efficiency",
             "strategy", "solver", "energy_tolerance_kwh", "power_tolerance_kw",
             "reply_timeout_wall_seconds", "seed", "enforce_site_cap", "mqtt", "api", "dashboard", "paths"}
DATA_KEYS = {"acn", "cleaning"}
PATH_KEYS = {"raw_data", "processed_events", "audit_csv", "manifest", "selection", "historical_sessions",
             "audit_summary", "audit_report", "database", "runs_dir", "edge_log_dir", "mosquitto_dir"}
ENV_OVERRIDES = {
    "EV_MQTT_HOST": ("mqtt", "host", str), "EV_MQTT_PORT": ("mqtt", "port", int),
    "EV_API_HOST": ("api", "host", str), "EV_API_PORT": ("api", "port", int),
    "EV_DASHBOARD_HOST": ("dashboard", "host", str), "EV_DASHBOARD_PORT": ("dashboard", "port", int),
    "EV_MOSQUITTO_DIR": ("paths", "mosquitto_dir", str),
    "EV_RAW_DATA_PATH": ("paths", "raw_data", str),
    "EV_DATASET_PATH": ("paths", "processed_events", str),
    "EV_DB_PATH": ("paths", "database", str), "EV_HISTORY_PATH": ("paths", "historical_sessions", str),
    "EV_MANIFEST_PATH": ("paths", "manifest", str), "EV_SELECTION_PATH": ("paths", "selection", str),
    "EV_AUDIT_PATH": ("paths", "audit_csv", str),
}


def _keys(value: Any, keys: set[str], name: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{name}必须是键值映射")
    if set(value) != keys:
        # 不回显未知键或值，避免把误放入配置的凭据打印出来。
        missing = keys - set(value)
        detail = "缺少字段：" + ", ".join(sorted(missing)) if missing else "包含不支持的字段"
        raise ValueError(f"{name}{detail}")


def _text(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}必须是非空字符串")


def _number(value: Any, name: str, *, allow_zero: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}必须是数值")
    if not math.isfinite(value) or (value < 0 if allow_zero else value <= 0):
        raise ValueError(f"{name}必须是有限{'非负' if allow_zero else '正'}数")


def _integer(value: Any, name: str, *, minimum: int = 1, maximum: int | None = None) -> None:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"{name}必须是范围内的整数")


def _utc(value: Any, name: str) -> datetime:
    _text(value, name)
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name}必须是带UTC时区的ISO时间") from exc
    if moment.tzinfo is None or moment.utcoffset() != timezone.utc.utcoffset(moment):
        raise ValueError(f"{name}必须明确使用UTC")
    return moment


def validate_config(config: dict[str, Any]) -> None:
    """校验合并后的原始配置。仅检查数据与单位，不连接网络或下载数据。"""
    _keys(config, BASE_KEYS | DATA_KEYS, "配置")
    for name in ("site_id", "data_config", "solver", "site_timezone", "data_mode", "strategy"):
        _text(config[name], name)
    if config["data_mode"] not in {"real", "fixture"}:
        raise ValueError("data_mode必须是real或fixture")
    if config["timestamp_timezone"] != "UTC":
        raise ValueError("timestamp_timezone必须为UTC")
    try:
        ZoneInfo(config["site_timezone"])
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("site_timezone必须是有效IANA时区，Windows环境需tzdata") from exc
    _integer(config["control_period_seconds"], "control_period_seconds")
    for name in ("max_vehicle_power_kw", "efficiency", "energy_tolerance_kwh", "power_tolerance_kw",
                 "reply_timeout_wall_seconds"):
        _number(config[name], name)
    _number(config["capacity_kw"], "capacity_kw", allow_zero=True)
    if config["efficiency"] > 1:
        raise ValueError("efficiency不得大于1")
    if config["strategy"] not in {"rolling_lp", "equal_share", "edf", "asap_reference"}:
        raise ValueError("strategy不是已约定的策略")
    if type(config["enforce_site_cap"]) is not bool:
        raise ValueError("enforce_site_cap必须是布尔值")
    if config["strategy"] != "asap_reference" and not config["enforce_site_cap"]:
        raise ValueError("受限策略不得关闭站级限额")
    if config["strategy"] == "asap_reference" and config["enforce_site_cap"]:
        raise ValueError("ASAP参考必须显式关闭站级限额，单独离线运行")
    _integer(config["seed"], "seed", minimum=0)
    _keys(config["mqtt"], {"host", "port", "keepalive_seconds", "telemetry_qos", "command_qos", "command_retain", "topics"}, "mqtt")
    _keys(config["api"], {"host", "port"}, "api")
    _keys(config["dashboard"], {"host", "port", "refresh_wall_seconds"}, "dashboard")
    for section in ("mqtt", "api", "dashboard"):
        _integer(config[section]["port"], section + ".port", maximum=65535)
        if config[section]["host"] != "127.0.0.1":
            raise ValueError(f"基础版{section}.host固定为127.0.0.1")
    if len({config[s]["port"] for s in ("mqtt", "api", "dashboard")}) != 3:
        raise ValueError("MQTT、API和看板端口不能相同")
    _integer(config["mqtt"]["keepalive_seconds"], "mqtt.keepalive_seconds", maximum=65535)
    if config["mqtt"]["command_retain"] is not False:
        raise ValueError("mqtt.command_retain必须为false")
    for name in ("telemetry_qos", "command_qos"):
        _integer(config["mqtt"][name], "mqtt." + name, minimum=0, maximum=2)
    topics = config["mqtt"]["topics"]
    _keys(topics, {"telemetry", "command", "ack", "heartbeat"}, "mqtt.topics")
    for name, topic in topics.items():
        _text(topic, "mqtt.topics." + name)
        if any(char in topic for char in ("+", "#", "\x00", "\r", "\n")) or topic != topic.strip():
            raise ValueError("MQTT发布主题不能含通配符、控制字符或首尾空格")
    if len(set(topics.values())) != 4:
        raise ValueError("四个MQTT主题必须互不相同")
    _number(config["dashboard"]["refresh_wall_seconds"], "dashboard.refresh_wall_seconds")
    _keys(config["paths"], PATH_KEYS, "paths")
    for name, value in config["paths"].items():
        _text(value, "paths." + name)
        if "${" in value or "\x00" in value or "\n" in value or "\r" in value:
            raise ValueError(f"paths.{name}包含未展开变量或非法字符")
    acn = config["acn"]
    _keys(acn, {"source_url", "api_base_url", "start_time_utc", "end_time_utc", "minimum_energy_kwh", "include_timeseries", "request_timeout_wall_seconds"}, "acn")
    for name in ("source_url", "api_base_url"):
        _text(acn[name], "acn." + name)
        url = urlparse(acn[name])
        if url.scheme != "https" or not url.netloc or url.username or url.password:
            raise ValueError(f"acn.{name}必须是无内嵌凭据的HTTPS地址")
    start, end = (_utc(acn[name], "acn." + name) for name in ("start_time_utc", "end_time_utc"))
    if end <= start:
        raise ValueError("acn.end_time_utc必须晚于start_time_utc")
    _number(acn["minimum_energy_kwh"], "acn.minimum_energy_kwh", allow_zero=True)
    _number(acn["request_timeout_wall_seconds"], "acn.request_timeout_wall_seconds")
    if type(acn["include_timeseries"]) is not bool:
        raise ValueError("acn.include_timeseries必须是布尔值")
    _keys(config["cleaning"], {"early_input_tolerance_seconds"}, "cleaning")
    _number(config["cleaning"]["early_input_tolerance_seconds"], "cleaning.early_input_tolerance_seconds", allow_zero=True)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("缺少配置依赖PyYAML，请按requirements-lock.txt安装") from exc

    class UniqueLoader(yaml.SafeLoader):
        pass

    def unique_mapping(loader, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError("YAML键必须是唯一字符串，不能重复或使用合并覆盖")
            result[key] = loader.construct_object(value_node, deep=deep)
        return result

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)
    try:
        result = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"YAML格式错误：{path.name}；请检查缩进与字段") from exc
    if not isinstance(result, dict):
        raise ValueError(f"{path.name}顶层必须是键值映射")
    return result


def _path(value: str | Path) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def load_config(config_path: str | Path | None = None, *, env_path: str | Path | None = None) -> dict[str, Any]:
    """进程非空EV变量 > 项目.env非空EV变量 > YAML；每次独立读取，无环境副作用。"""
    try:
        from dotenv import dotenv_values
    except ImportError as exc:
        raise RuntimeError("缺少python-dotenv，请按requirements-lock.txt安装") from exc
    config_file = _path(config_path if config_path is not None else "config/base.yaml")
    config = _read_yaml(config_file)
    _keys(config, BASE_KEYS, "base配置")
    _text(config["data_config"], "data_config")
    data_file = _path(config["data_config"])
    if config_file == data_file:
        raise ValueError("data_config不能指向base配置本身")
    data = _read_yaml(data_file)
    _keys(data, DATA_KEYS, "data配置")
    config.update(data)
    # 只使用明确支持的EV键；不插值、不写os.environ，不将令牌纳入返回值。
    local = dotenv_values(_path(env_path) if env_path is not None else PROJECT_ROOT / ".env",
                          encoding="utf-8-sig", interpolate=False)
    for env_name, (section, key, convert) in ENV_OVERRIDES.items():
        process_value = os.environ.get(env_name)
        value = process_value if process_value and process_value.strip() else local.get(env_name)
        if value is not None and value.strip():
            if not isinstance(config.get(section), dict):
                raise ValueError(f"{section}必须是键值映射")
            try:
                config[section][key] = convert(value.strip())
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{env_name}格式错误，请检查类型；未回显配置值") from exc
    validate_config(config)
    for key, value in config["paths"].items():
        config["paths"][key] = _path(value)
    config["project_root"] = PROJECT_ROOT
    config["config_file"] = config_file
    config["data_config_file"] = data_file
    return config


def config_summary(config: dict[str, Any]) -> dict[str, Any]:
    """供命令行与入口复用的白名单摘要，不打印全部环境变量。"""
    return {"project_root": str(config["project_root"]), "config_file": str(config["config_file"]),
            "data_config_file": str(config["data_config_file"]), "site_id": config["site_id"],
            "data_mode": config["data_mode"], "site_timezone": config["site_timezone"],
            "control_period_seconds": config["control_period_seconds"], "capacity_kw": config["capacity_kw"],
            "strategy": config["strategy"], "solver": config["solver"],
            "mqtt": f'{config["mqtt"]["host"]}:{config["mqtt"]["port"]}',
            "api": f'http://{config["api"]["host"]}:{config["api"]["port"]}',
            "dashboard": f'http://{config["dashboard"]["host"]}:{config["dashboard"]["port"]}',
            "paths": {name: str(value) for name, value in config["paths"].items()},
            "raw_data_status": "已存在" if config["paths"]["raw_data"].is_file() else "待下载，不自动改为人工数据"}


def main() -> None:
    parser = argparse.ArgumentParser(description="统一配置检查，不启动业务、不输出令牌")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--require-data", action="store_true")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.require_data and not config["paths"]["raw_data"].is_file():
            raise ValueError("原始数据文件不存在，请按配置下载或修正路径")
        print("配置检查通过")
        print(json.dumps(config_summary(config), ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"配置检查失败：{exc}\n")


if __name__ == "__main__":
    main()
