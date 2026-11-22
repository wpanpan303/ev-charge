"""生成A的离线汇报HTML；只读取通过验收的现有产物，不启动任何服务。

运行：python -m scripts.render_A_report
前提：先运行python -m src.edge.check_model --check。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from html import escape
import hashlib
import json
import math
from pathlib import Path

from src.common.config import PROJECT_ROOT, load_config
from src.data.normalize import strict_loads
from ui.a_components import make_energy_figure, make_power_figure, session_rows, trace_series


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _read(path: Path):
    return strict_loads(path.read_text(encoding="utf-8-sig"))


def _rows(path: Path) -> list[dict]:
    return [strict_loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def validate_sources(config: dict, *, project_root: Path = PROJECT_ROOT) -> dict:
    """验证当前原始文件、清洗版本、数据产物、模型验收与展示产物属于同一批次。

这里只返回展示需要的白名单摘要；不会返回源用户对象、私有事件或真实ID。
    """
    paths = config["paths"]
    chapter = paths["runs_dir"] / "chapter9"
    manifest, audit = _read(paths["manifest"]), _read(paths["audit_summary"])
    model = _read(chapter / "model_check.json")
    _require(manifest.get("status") == "complete", "数据清单尚未完成，请先重新清洗")
    _require(model.get("status") == "passed", "A模型验收未通过，请先运行src.edge.check_model --check")
    _require(_sha(paths["raw_data"]) == manifest["source_sha256"], "当前原始JSON与来源哈希不一致")
    _require(_sha(project_root / "src/data/normalize.py") == manifest["normalizer_sha256"], "清洗程序已变化，请先重新清洗并验收")
    mapping = {"audit_summary.json": "audit_summary", "audit.csv": "audit_csv", "events.jsonl": "processed_events",
               "history.jsonl": "historical_sessions", "selection.json": "selection", "audit_report.md": "audit_report"}
    _require(set(manifest["outputs"]) == set(mapping), "清洗清单缺少完整的输出哈希，请重新清洗")
    for name, spec in manifest["outputs"].items():
        _require(name in mapping, "来源清单包含当前报告不支持的输出，请更新报告读取契约")
        _require(_sha(paths[mapping[name]]) == spec["sha256"], "清洗产物哈希不符，请重新清洗并验收")
    _require(manifest["summary"] == audit, "审计摘要与数据清单不属于同一批次")
    # 清单内可能保存迁移前的绝对路径；比较四个明确文件的内容哈希，不去读取旧路径。
    protected = model.get("protected_sha256", {})
    protected_by_name = {}
    for name, digest in protected.items():
        basename = name.replace("\\", "/").rsplit("/", 1)[-1]
        _require(basename not in protected_by_name, "模型验收的受保护文件名重复")
        protected_by_name[basename] = digest
    for file in (paths["raw_data"], config["config_file"], config["data_config_file"], project_root / "requirements-lock.txt"):
        _require(protected_by_name.get(file.name) == _sha(file), "数据、配置或依赖锁已改变，请重新执行A模型验收")
    checked = datetime.fromisoformat(model["checked_at_utc"].replace("Z", "+00:00"))
    _require(checked.tzinfo is not None, "模型验收时间缺少时区")
    # 旧验收报告没有绑定全体源码哈希。文件在验收后有改动时保守地要求重跑，避免展示旧的通过状态。
    code_files = [p for folder in ("src", "tests", "ui", "scripts")
                  for p in (project_root / folder).rglob("*.py")]
    _require(all(p.stat().st_mtime <= checked.timestamp() + 1 for p in code_files),
             "源码或测试比验收报告新，请先重新运行src.edge.check_model --check")
    tests = model["unit_tests"]
    _require(type(tests["run"]) is int and tests["run"] > 0 and tests["errors"] == 0 and tests["failures"] == 0,
             "验收报告没有有效的全通过测试记录")
    cases = {}
    for mode in ("fixture", "real"):
        folder = chapter / mode
        summary = _read(folder / "summary.json")
        _require(summary == model[mode], "单场景摘要与总验收报告不一致，请重新验收")
        _require(summary["data_mode"] == mode and summary["status"] == "passed", "人工与真实模式标签不符")
        _require(summary.get("energy_conservation_passed") is True, "场景未通过能量守恒验证")
        _require(set(summary["artifacts_sha256"]) == {"trace.jsonl", "sessions.jsonl", "execution_reports.jsonl", "commands.jsonl", "decisions.jsonl"},
                 "场景缺少完整的产物哈希，请重新验收")
        for name, digest in summary["artifacts_sha256"].items():
            _require(name in {"trace.jsonl", "sessions.jsonl", "execution_reports.jsonl", "commands.jsonl", "decisions.jsonl"},
                     "场景产物包含不支持的文件")
            _require(_sha(folder / name) == digest, "模型轨迹或结果已变化，请重新验收")
        trace, sessions = _rows(folder / "trace.jsonl"), _rows(folder / "sessions.jsonl")
        reports = _rows(folder / "execution_reports.jsonl")
        _require(len(reports) == summary["telemetry_count"] and bool(reports), "执行报告数量与摘要不符")
        _require(len(sessions) == summary["session_count"], "封存会话数量与摘要不符")
        series = trace_series(trace)
        total = math.fsum(row["delivered_energy_kwh"] for row in sessions)
        _require(math.isclose(total, summary["total_delivered_energy_kwh"], abs_tol=1e-8, rel_tol=1e-10)
                 and math.isclose(total, series["delivered_energy_kwh"][-1], abs_tol=1e-8, rel_tol=1e-10),
                 "展示轨迹、会话结果与已验收总电量不一致")
        _require(not reports[-1]["vehicles"], "最后执行报告仍有连接车辆，不能当作完整回放结果")
        if mode == "real":
            _require(summary["source_sha256"] == manifest["source_sha256"], "真实回放与当前原始数据不是同一版本")
            _require(summary.get("repeatability_passed") is True, "真实回放未通过重复性验证")
            _require(summary["event_count"] == audit["event_count"]
                     and summary["session_count"] == audit["accepted_session_count"], "真实回放和审计样本数量不一致")
            _require(summary["signal"] == "fixed_power_probe_physics_only_not_B_strategy_or_benchmark",
                     "当前报告仅支持A固定测试功率回放，请勿混作正式算法结果")
        else:
            _require(summary["source_sha256"] == _sha(project_root / "data/fixtures/three_cars.json"), "人工样例已变化，请重新验收")
            _require(summary["signal"] == "manual_device_acceptance_plan_not_algorithm", "人工验收信号标签错误")
        cases[mode] = {"summary": summary, "trace": trace, "vehicles": session_rows(sessions)}
    # MQTT只读取白名单摘要；旧的loopback成功不能冒充本次模型验收后的链路证据。
    mqtt = {"status": "not_run", "checked_at_utc": None, "conclusion": "本批次没有设备MQTT回环验证记录。"}
    mqtt_path = paths["runs_dir"] / "A_report/mqtt_check.json"
    if mqtt_path.is_file():
        try:
            candidate = _read(mqtt_path)
            mqtt_time = datetime.fromisoformat(candidate["checked_at_utc"].replace("Z", "+00:00"))
            fresh = mqtt_time.tzinfo is not None and mqtt_time.timestamp() >= checked.timestamp()
            mqtt = {"status": "passed" if candidate.get("status") == "passed" and fresh else "not_currently_passed",
                    "checked_at_utc": candidate["checked_at_utc"],
                    "conclusion": str(candidate.get("conclusion", "仅验证A设备到本机broker及独立订阅者。"))}
            if not fresh:
                mqtt["conclusion"] = "MQTT记录早于本次模型验收或时间无效，不能视为当前批次通过。"
        except (OSError, ValueError, TypeError, KeyError):
            mqtt = {"status": "invalid", "checked_at_utc": None, "conclusion": "MQTT验证记录缺失有效字段，当前未确认通过。"}
    # 返回对象中的trace只在Python里传给纯图表函数，HTML只接收站级聚合曲线和匿名表。
    return {"checked_at_utc": model["checked_at_utc"], "tests": tests["run"], "cases": cases,
            "audit": {key: audit[key] for key in ("source_record_count", "accepted_session_count", "main_candidate_session_count", "event_count", "excluded_record_count", "sessions_without_user_inputs")},
            "source_sha256": manifest["source_sha256"], "model_report_sha256": _sha(chapter / "model_check.json"),
            "remote_export_completeness": manifest.get("remote_export_completeness", "not_recorded"), "mqtt": mqtt}


def _table(rows: list[dict]) -> str:
    headers = ("匿名车辆", "最终状态", "最终目标 kWh", "本次交付 kWh", "目标完成度")
    body = []
    for row in rows:
        target, completion = row["target_energy_kwh"], row["target_completion_percent"]
        cells = (row["vehicle"], row["state"], "未申报" if target is None else f"{target:.3f}",
                 f"{row['delivered_energy_kwh']:.3f}", "不适用" if completion is None else f"{completion:.1f}%")
        body.append("<tr>" + "".join("<td>" + escape(cell) + "</td>" for cell in cells) + "</tr>")
    return '<div class="table-wrap"><table><thead><tr>' + "".join("<th>" + name + "</th>" for name in headers) + "</tr></thead><tbody>" + "".join(body) + "</tbody></table></div>"


def render_html(evidence: dict) -> str:
    cases, audit = evidence["cases"], evidence["audit"]
    cards = (("官方历史会话", audit["source_record_count"]), ("有效正需求候选", audit["main_candidate_session_count"]),
             ("标准化事件", audit["event_count"]), ("通过的单元测试", evidence["tests"]))
    cards_html = "".join(f'<div class="card"><strong>{value}</strong><span>{label}</span></div>' for label, value in cards)
    blocks = []
    for index, mode in enumerate(("fixture", "real")):
        case = cases[mode]
        title = "人工三车手算验收" if mode == "fixture" else "真实历史会话 · 设备功率测试"
        note = ("人工构造的三车和手算功率计划，用于核对模型行为。" if mode == "fixture" else
                "采用官方历史事件和固定测试功率发生器，验证执行、停充与电量守恒；本图不代表EDF、均分或LP的调度表现，也不是站点历史实测功率。")
        summary = case["summary"]
        chart_config = {"displaylogo": False, "responsive": True}
        power = make_power_figure(case["trace"]).to_html(full_html=False, include_plotlyjs=True if index == 0 else False,
                                                         config=chart_config, div_id="power_" + mode)
        energy = make_energy_figure(case["trace"]).to_html(full_html=False, include_plotlyjs=False,
                                                           config=chart_config, div_id="energy_" + mode)
        stats = (f"封存 {summary['session_count']} 个会话 · 模型实际交付 {summary['total_delivered_energy_kwh']:.3f} kWh"
                 f" · 实际峰值 {summary['peak_power_kw']:.3f} kW · 模型容量 {summary['assumptions']['capacity_kw']:g} kW")
        blocks.append(f'<section><h2>{title}</h2><p class="explain">{note}</p><p class="stats">{stats}</p>'
                      f'<div class="charts">{power}{energy}</div><h3>已完成回放的匿名车辆结果</h3>'
                      + _table(case["vehicles"]) + '<p class="small">完成度是本次模型交付量相对最终申报目标的比例，不是电池SOC；不同场景的匿名编号互不对应。无申报会话仍保留占桩，但不虚构需求。</p></section>')
    generated = datetime.now(timezone.utc).isoformat()
    mqtt = evidence.get("mqtt", {"status": "not_run", "checked_at_utc": None, "conclusion": "当前无验证记录。"})
    mqtt_status = "本批次已通过" if mqtt["status"] == "passed" else "本批次尚未确认通过"
    mqtt_html = ('<section><h2>设备MQTT传输验证：' + mqtt_status + '</h2><p>'
                 + escape(mqtt["conclusion"]) + '</p><p>范围：A设备 → 本机MQTT代理 → 独立临时订阅者。'
                 '这项验证不包含正式B网关、C云端入库或完整控制闭环。</p><p class="small">验证时间（UTC）：'
                 + escape(str(mqtt["checked_at_utc"] or "未记录")) + '</p></section>')
    remote = ("远端导出完整性已记录" if evidence["remote_export_completeness"] == "verified_all_pages" else
              "当前网页导出的远端完整性未独立验证；文件内记录数和本地数据链已核验，不能宣称已取到该站点全部历史数据。")
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>A 数据与设备模型进度报告</title><style>
*{box-sizing:border-box}body{margin:0;background:#eff3f7;color:#1c2b3a;font:15px/1.65 "Microsoft YaHei",Arial,sans-serif}.page{max-width:1240px;margin:auto;padding:30px 24px 46px}header{border-top:5px solid #1c67a0;padding:22px 26px;background:#112f4b;color:white;border-radius:8px}.eyebrow{letter-spacing:2px;font-size:12px;color:#a9cced}h1{font-size:30px;margin:7px 0 10px}h2{font-size:21px;margin:0 0 8px}h3{font-size:16px;margin-top:24px}.notice{background:#fff2d5;border-left:4px solid #cf8a1b;padding:15px 20px;margin:20px 0;border-radius:4px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:15px;margin:20px 0}.card{background:white;border:1px solid #dce5ed;padding:18px 22px;border-radius:8px}.card strong{display:block;color:#195d8b;font-size:34px;line-height:1.3}.card span{color:#53687b}section{background:white;border:1px solid #dce5ed;border-radius:8px;padding:24px;margin:20px 0}.charts{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}.charts>div{min-width:0}.stats{background:#eaf4f0;color:#1d624f;padding:10px 14px;border-radius:4px}.explain{color:#53687b}.small{font-size:12px;color:#607385}.table-wrap{max-height:410px;overflow:auto;border:1px solid #e2e8ef}table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:9px 12px;border-bottom:1px solid #e8edf2;text-align:left}th{background:#edf3f8;position:sticky;top:0}tbody tr:nth-child(even){background:#f8fafc}.proof{display:grid;grid-template-columns:1fr 1fr;gap:15px}.proof p{margin:4px 0}code{overflow-wrap:anywhere;font-size:12px;background:#edf3f8;padding:2px 5px}a{color:#1b669c}header a{color:#c9e5ff}footer{color:#607385;font-size:12px}@media(max-width:900px){.cards,.charts,.proof{grid-template-columns:1fr 1fr}.charts{grid-template-columns:1fr}.page{padding:16px}h1{font-size:25px}}@media(max-width:500px){.cards,.proof{grid-template-columns:1fr}}
</style></head><body><main class="page"><header><div class="eyebrow">传感网与物联网课程 · A阶段交付</div><h1>真实数据进入模型，执行结果可核对</h1><div>园区充电桩有序充电与削峰调度系统</div></header>
<div class="notice"><strong>这是A的离线证据与演示保底页。</strong>双击即可查看，图表脚本已包含在文件中。明日完整项目网页演示仍需正式B策略/网关与C云端共同联调；此页不能替代完整网页或证明全组闭环通过。</div>
<div class="cards">''' + cards_html + '''</div><section><h2>已经验证的部分</h2><div class="proof"><div><p>✓ 数据清洗、异常审计、原始文件与产物哈希核对</p><p>✓ 当前公开快照与未来私有事件隔离</p><p>✓ 唯一仿真时钟、拔枪停充、目标完成截断</p></div><div><p>✓ 人工三车手算与设备执行一致</p><p>✓ 轨迹增量与最终交付量守恒</p><p>✓ 真实场景两次独立回放结果一致</p></div></div><p class="small">单测验证的是已实现模块，不等于完整系统已经验收。电量取自模型实际执行记录，没有把历史最终电量当作当前策略交付量。</p></section>''' + mqtt_html + "".join(blocks) + f'''
<section><h2>来源和可复现记录</h2><p>真实数据：<a href="https://ev.caltech.edu/dataset.html">Caltech ACN-Data 官方数据页</a>；源码：<a href="https://github.com/wpanpan303/ev-charge">ev-charge 私有仓库</a>。</p>
<p>当前接受 {audit['accepted_session_count']} 个会话，排除 {audit['excluded_record_count']} 条记录，其中 {audit['sessions_without_user_inputs']} 个会话没有用户需求申报。</p><p>{escape(remote)}</p>
<p>原始文件 SHA256：<code>{escape(evidence['source_sha256'])}</code></p><p>A验收报告 SHA256：<code>{escape(evidence['model_report_sha256'])}</code></p>
<p>模型验收时间（UTC）：{escape(evidence['checked_at_utc'])}<br>本HTML生成时间（UTC）：{escape(generated)}</p>
<p>更新顺序：重新清洗 → <code>python -m src.edge.check_model --check</code> → <code>python -m scripts.render_A_report</code>。</p>
<p class="small">7 kW单车上限、60 kW常规容量等属于模型配置，并非Caltech实测电气参数。报告不包含原始用户信息、真实会话/桩编号或完整私有事件队列。</p></section>
<section><h2>A接下来做什么</h2><p>与正式B策略/网关、C云端共同冻结消息接口并验收完整控制闭环；将车辆表和功率图组件接到C的只读页面；扩大并冻结正式日期队列，独立核查能量结果和完成报告章节。</p><p>C已在远程分支提交云端、看板和三车联调候选，尚待与正式B网关/策略联合验收。</p><p class="small">B负责正式算法、网关及降级；C负责云端接入、唯一写库、API、页面骨架和实验编排。A的离线页与独立MQTT回环均不等于上述全链路通过。</p></section>
<footer>本文件是生成时刻的静态证据快照。数据、配置或源码改变后需要重新运行验收和生成命令；打开旧HTML不会自动连接或刷新任何服务。</footer></main></body></html>'''


def build_report(config: dict, *, output: Path | None = None, project_root: Path = PROJECT_ROOT) -> dict:
    output = output if output is not None else config["paths"]["runs_dir"] / "A_report/A_progress.html"
    evidence = validate_sources(config, project_root=project_root)
    html = render_html(evidence)
    # 绘图期间若有并行更新，拒绝发布混合批次。
    current = validate_sources(config, project_root=project_root)
    _require(current["model_report_sha256"] == evidence["model_report_sha256"]
             and current["source_sha256"] == evidence["source_sha256"], "生成期间数据或验收已变化，请重试")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    return {"status": "passed", "output": str(output), "tests": evidence["tests"],
            "sessions": evidence["audit"]["accepted_session_count"], "html_bytes": output.stat().st_size}


def main() -> None:
    parser = argparse.ArgumentParser(description="生成A的可双击打开的离线进度报告，不启动C页面")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = None
    try:
        config = load_config(args.config)
        output = args.output if args.output is not None else config["paths"]["runs_dir"] / "A_report/A_progress.html"
        if not output.is_absolute():
            output = PROJECT_ROOT / output
        print(json.dumps(build_report(config, output=output), ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError) as exc:
        # 用明确的失败页替换旧的成功HTML，避免误把先前版本当作本次生成结果。
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>A报告生成失败</title>'
                              '<body style="font-family:Microsoft YaHei;padding:40px;background:#fff0f0">'
                              '<h1>A报告生成失败，当前资料尚未通过核验</h1><p>' + escape(str(exc))
                              + '</p><p>请重新清洗并运行模型验收，然后再次生成。本页不代表通过状态。</p></body></html>', encoding="utf-8")
        parser.exit(1, "A报告生成失败：" + str(exc) + "\n")


if __name__ == "__main__":
    main()
