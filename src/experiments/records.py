"""Run package serialization shared by the online service and batch runner."""
import csv
import hashlib
import io
import json
import platform
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import plotly.graph_objects as go
import yaml

from src.common.schemas import utc_time


def power_figure(rows):
    figure = go.Figure()
    points = sorted(rows, key=lambda row: (utc_time(row["sim_time_utc"]), row["execution_seq"]))
    times = [row["sim_time_utc"] for row in points]
    for key, label in (("site_power_kw", "实际功率"), ("capacity_kw", "容量")):
        figure.add_scatter(x=times, y=[row[key] for row in points], name=label, line_shape="hv")
    figure.update_layout(xaxis_title="仿真时间 (UTC)", yaxis_title="功率 (kW)")
    return figure


def make_bundle(config, run_id, mode, records, *, cohort=None, provenance=None, metrics=None):
    public_config = {key: config[key] for key in (
        "site_id", "control_period_seconds", "capacity_kw", "max_vehicle_power_kw",
        "efficiency", "strategy", "solver", "seed", "enforce_site_cap")}
    public_config.update(data_mode=mode)
    public_config.update({key: config[key] for key in ("scenario", "capacity_ratio", "scenario_parameters") if key in config})
    config_text = yaml.safe_dump(public_config, allow_unicode=True)
    reports = records.get("execution", [])
    provenance = dict(provenance or {})
    if mode == "fixture":
        fixture = config["project_root"] / "data/fixtures/three_cars.json"
        case = fixture.with_name("three_cars_case.json")
        provenance.setdefault("source_sha256", hashlib.sha256(fixture.read_bytes()).hexdigest())
        provenance.setdefault("fixture_case_sha256", hashlib.sha256(case.read_bytes()).hexdigest())
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=config["project_root"], text=True,
            stderr=subprocess.DEVNULL, timeout=3,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    tree = hashlib.sha256()
    for path in sorted(config["project_root"].glob("src/**/*.py")):
        tree.update(path.relative_to(config["project_root"]).as_posix().encode() + b"\0" + path.read_bytes())
    manifest = dict(provenance, run_id=run_id, data_mode=mode, strategy=public_config["strategy"],
                    config_sha256=hashlib.sha256(config_text.encode()).hexdigest(),
                    code_commit=commit, source_tree_sha256=tree.hexdigest(),
                    first_sim_time=reports[0]["sim_time_utc"] if reports else None,
                    last_sim_time=reports[-1]["sim_time_utc"] if reports else None)
    if cohort is None:
        cohort = {"kind": "observed_sessions", "session_ids": sorted({
            v["session_id"] for row in records.get("snapshot", []) for v in row["vehicles"]
        } | {row["session"]["session_id"] for row in records.get("session", [])})}
    columns = ["run_id", "snapshot_seq", "execution_seq", "sim_time_utc", "command_id",
               "site_power_kw", "capacity_kw", "vehicles"]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(dict(row, vehicles=json.dumps(row["vehicles"], ensure_ascii=False)) for row in reports)

    def jsonify(data):
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    bundle = {
        "config.yaml": config_text, "manifest.json": jsonify(manifest), "cohort.json": jsonify(cohort),
        "telemetry.csv": output.getvalue(), "metrics.json": jsonify(metrics or {"status": "unavailable"}),
        "software_versions.txt": "\n".join(
            [f"Python {platform.python_version()}"]
            + [f"{name}=={version(name)}" for name in ("fastapi", "paho-mqtt", "streamlit", "cvxpy", "plotly")]
        ) + "\n",
        "figures/power.html": power_figure(reports).to_html(include_plotlyjs=True),
    }
    for key, filename in {
        "snapshot": "snapshots.jsonl", "execution": "execution_reports.jsonl",
        "command": "commands.jsonl", "ack": "acknowledgements.jsonl",
        "event": "events.jsonl", "trace": "trace.jsonl", "session": "sessions.jsonl",
        "solver": "solver_records.jsonl",
    }.items():
        bundle[filename] = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
                                   for row in records.get(key, []))
    return bundle


def archive(bundle):
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as zipfile:
        for name, contents in bundle.items():
            zipfile.writestr(name, contents.encode("utf-8"))
    return output.getvalue()


def save_bundle(root, run_id, bundle):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as directory:
        staging = Path(directory) / run_id
        for name, contents in bundle.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8", newline="")
        staging.rename(root / run_id)
