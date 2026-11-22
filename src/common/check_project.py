"""第7章目录与统一配置验收，不启动尚未实现的业务服务。"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from src.common.broker import render_broker_config
from src.common.config import PROJECT_ROOT, config_summary, load_config

REQUIRED_DIRS = ("config", "data/raw", "data/processed", "src/common", "src/data", "src/edge",
                 "src/algorithms", "src/cloud", "src/experiments", "ui", "tests", "runs")
REQUIRED_FILES = ("config/base.yaml", "config/data.yaml", "config/mosquitto.conf",
                  "src/common/config.py", "src/common/schemas.py", "src/data/download.py", "src/data/normalize.py",
                  "src/edge/main.py", "src/edge/engine.py", "src/edge/gateway.py", "src/edge/device.py",
                  "src/algorithms/equal_share.py", "src/algorithms/edf.py", "src/algorithms/rolling_lp.py",
                  "src/cloud/main.py", "src/cloud/store.py", "src/experiments/run.py", "src/experiments/metrics.py",
                  "ui/app.py", "ui/components.py", ".env.example", ".gitignore", "requirements-lock.txt", "README.md")
PACKAGES = ("src", "src/common", "src/data", "src/edge", "src/algorithms", "src/cloud", "src/experiments", "ui")
ENTRY_MODULES = ("src.data.download", "src.data.normalize", "src.edge.main", "src.cloud.main", "src.experiments.run", "ui.app")


def check(config: dict, *, broker_smoke_test: bool = False) -> dict:
    missing = ([name for name in REQUIRED_DIRS if not (PROJECT_ROOT / name).is_dir()]
               + [name for name in REQUIRED_FILES if not (PROJECT_ROOT / name).is_file()]
               + [name + "/__init__.py" for name in PACKAGES if not (PROJECT_ROOT / name / "__init__.py").is_file()])
    if missing:
        raise ValueError("目录或模块缺失：" + ", ".join(missing))
    lock = PROJECT_ROOT / "requirements-lock.txt"
    lock_hash = hashlib.sha256(lock.read_bytes()).hexdigest()
    raw_file = config["paths"]["raw_data"]
    raw_hash = hashlib.sha256(raw_file.read_bytes()).hexdigest() if raw_file.is_file() else None
    summary = config_summary(config)
    entries = []
    for module in ENTRY_MODULES:
        process = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", module, "--config",
                                  str(config["config_file"]), "--check-config"], cwd=PROJECT_ROOT,
                                 capture_output=True, text=True, encoding="utf-8", timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if process.returncode:
            raise ValueError(f"{module}配置入口失败：{process.stderr[-1200:]}")
        try:
            actual = json.loads(process.stdout)
        except ValueError as exc:
            raise ValueError(f"{module}没有返回配置摘要") from exc
        if actual != summary:
            raise ValueError(f"{module}读取配置与公共入口不一致")
        entries.append({"module": module, "check_config": "passed", "business_started": False})
    broker_text = render_broker_config(config)
    if f'listener {config["mqtt"]["port"]} {config["mqtt"]["host"]}\n' not in broker_text:
        raise ValueError("有效MQTT端口与代理渲染结果不一致")
    log = io.StringIO()
    with redirect_stderr(log):
        suite = unittest.defaultTestLoader.discover(str(PROJECT_ROOT / "tests"), pattern="test_*.py")
        result = unittest.TextTestRunner(stream=log, verbosity=1).run(suite)
    if not result.wasSuccessful():
        raise ValueError("项目回归测试失败：\n" + log.getvalue())
    if hashlib.sha256(lock.read_bytes()).hexdigest() != lock_hash:
        raise ValueError("验收不应修改依赖锁定文件")
    if raw_hash is not None and hashlib.sha256(raw_file.read_bytes()).hexdigest() != raw_hash:
        raise ValueError("验收前后原始数据哈希不一致")
    smoke = {"status": "not_requested", "note": "未启动代理；只验证有效配置与渲染"}
    if broker_smoke_test:
        from scripts.check_environment import mqtt_check
        output = config["paths"]["runs_dir"] / "chapter7"
        smoke = mqtt_check(PROJECT_ROOT, config, output)
    return {"status": "passed", "chapter": "7 项目目录和统一配置",
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "layout": {"required_directories": len(REQUIRED_DIRS), "required_files": len(REQUIRED_FILES),
                       "package_init_count": len(PACKAGES), "missing": []},
            "configuration": summary, "entries": entries,
            "broker_listener": broker_text.splitlines()[0], "broker_static_template_used_for_start": False,
            "unit_tests": {"run": result.testsRun, "errors": len(result.errors), "failures": len(result.failures)},
            "mqtt_smoke_test": smoke, "raw_sha256": raw_hash, "raw_unchanged": raw_hash is not None,
            "requirements_lock_sha256": lock_hash, "requirements_lock_unchanged": True,
            "business_status": "目录与配置验收完成；下载器、边缘/云端业务、看板与实验功能仍按后续章节实现"}


def main() -> None:
    parser = argparse.ArgumentParser(description="第7章目录与统一配置验收")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--broker-smoke-test", action="store_true", help="额外启动自身代理短暂验证hello后关闭")
    args = parser.parse_args()
    output = None
    try:
        config = load_config(args.config)
        output = config["paths"]["runs_dir"] / "chapter7"
        output.mkdir(parents=True, exist_ok=True)
        (output / "chapter7_check.json").write_text('{"status":"in_progress"}\n', encoding="utf-8")
        report = check(config, broker_smoke_test=args.broker_smoke_test)
        (output / "chapter7_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        text = ("# 第7章项目目录和统一配置验收\n\n"
                "- 状态：passed。方案要求的目录、模块及包初始化文件均齐全。\n"
                "- base.yaml保存模型与运行参数，data.yaml保存数据查询与清洗参数。\n"
                "- 六个程序的--check-config入口读取结果一致，未启动业务服务。\n"
                f"- MQTT有效监听：`{report['broker_listener']}`，启动器从统一配置生成运行文件。\n"
                f"- 回归测试：{report['unit_tests']['run']}项全部通过。\n"
                f"- MQTT实收发：{report['mqtt_smoke_test']['status']}。\n"
                f"- 原始数据SHA256：`{report['raw_sha256']}`，验收前后不变。\n"
                "- requirements-lock.txt未改变；验收未安装或升级依赖。\n\n"
                "三人操作与文件同步说明见docs/chapter7_setup.md。\n"
                "完整业务服务仍由后续章节实现；--check-config成功只代表配置可读且一致。\n")
        (output / "chapter7_check.md").write_text(text, encoding="utf-8")
        print(json.dumps({"status": "passed", "tests": report["unit_tests"]["run"],
                          "mqtt_smoke_test": report["mqtt_smoke_test"]["status"],
                          "report": str(output / "chapter7_check.md")}, ensure_ascii=True))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        if output is not None:
            (output / "chapter7_check.json").write_text(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False) + "\n", encoding="utf-8")
        parser.exit(1, f"第7章验收失败：{exc}\n")


if __name__ == "__main__":
    main()
