"""ACN官方历史会话下载：保留分页原文和来源凭证，不覆盖、不改配置。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from dotenv import dotenv_values
import requests

from src.common.config import config_summary, load_config

VERSION = "1.0.0"
MAX_PAGES = 10000


class DownloadError(ValueError):
    """可安全显示的错误，不包含令牌、响应正文或底层异常。"""


def _time(value: Any) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        try:
            result = parsedate_to_datetime(value)
        except (AttributeError, TypeError, ValueError, OverflowError):
            raise DownloadError("数据或查询中的时间格式无效") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise DownloadError("数据或查询中的时间必须明确包含时区")
    return result.astimezone(timezone.utc)


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _output_path(config: dict, output: str | Path | None) -> Path:
    result = Path(output) if output is not None else Path(config["paths"]["raw_data"])
    return (result if result.is_absolute() else Path(config["project_root"]) / result).resolve()


def query_plan(config: dict, output: str | Path | None = None) -> dict:
    """白名单查询计划：不读令牌，不联网，时间窗口为[start,end)。"""
    acn = config["acn"]
    base = acn["api_base_url"].rstrip("/") + "/"
    parsed = urlsplit(base)
    try:
        official_endpoint = (parsed.scheme == "https" and parsed.hostname == "ev.caltech.edu"
                             and parsed.port in (None, 443) and parsed.path == "/api/v1/"
                             and not parsed.username and not parsed.password
                             and not parsed.query and not parsed.fragment)
    except ValueError:
        official_endpoint = False
    if not official_endpoint:
        raise DownloadError("只允许ACN官方HTTPS根地址https://ev.caltech.edu/api/v1")
    site = config["site_id"]
    if site not in {"caltech", "jpl", "office001"}:
        raise DownloadError("不支持的ACN站点")
    start, end = (_time(acn[key]) for key in ("start_time_utc", "end_time_utc"))
    if end <= start:
        raise DownloadError("查询结束时刻必须晚于开始时刻")
    if start.microsecond or end.microsecond:
        raise DownloadError("ACN查询窗口只支持整秒，请勿使用微秒时间")
    minimum = acn["minimum_energy_kwh"]
    if (isinstance(minimum, bool) or not isinstance(minimum, (int, float))
            or not math.isfinite(minimum) or minimum < 0):
        raise DownloadError("最低电量必须是有限非负数")
    where = (f'connectionTime >= "{format_datetime(start, usegmt=True)}" and '
             f'connectionTime < "{format_datetime(end, usegmt=True)}" and '
             f'kWhDelivered >= {minimum:g}')
    endpoint = base + "sessions/" + site + ("/ts" if acn["include_timeseries"] else "")
    return {"api_base_url": base, "endpoint": endpoint, "site": site,
            "start_time_utc": _utc(start), "end_time_utc": _utc(end),
            "connection_time_interval": "[start,end)", "minimum_energy_kwh": minimum,
            "include_timeseries": acn["include_timeseries"],
            "parameters": {"where": where, "sort": "connectionTime",
                           "max_results": "1" if acn["include_timeseries"] else "25"},
            "output": str(_output_path(config, output))}


def load_token(project_root: Path) -> str:
    process = os.environ.get("ACN_TOKEN", "")
    if process.strip():
        token = process.strip()
    else:
        local = dotenv_values(project_root / ".env", encoding="utf-8-sig", interpolate=False)
        token = (local.get("ACN_TOKEN") or "").strip()
    if not token:
        raise DownloadError("未配置ACN_TOKEN；请在本机.env填写官方API令牌后重试")
    if any(char in token for char in ("\r", "\n", "\x00")):
        raise DownloadError("ACN_TOKEN格式无效；未回显令牌")
    return token


def _next_url(href: Any, plan: dict) -> tuple[str, int]:
    if not isinstance(href, str) or not href or any(c in href for c in "\r\n\x00"):
        raise DownloadError("分页链接格式无效")
    result = urljoin(plan["api_base_url"], href)
    parsed, expected = urlsplit(result), urlsplit(plan["endpoint"])
    try:
        same_origin = (parsed.hostname == expected.hostname
                       and (parsed.port or 443) == (expected.port or 443))
        args = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise DownloadError("分页链接格式无效") from None
    if (parsed.scheme != "https" or not same_origin or parsed.username or parsed.password
            or parsed.fragment or parsed.path.rstrip("/") != expected.path.rstrip("/")):
        raise DownloadError("拒绝跨域、降级或跳转到其他端点的分页链接")
    expected_args = {key: [str(value)] for key, value in plan["parameters"].items()}
    # 官方next链接会省略默认max_results；始终补回原计划值，避免换页时改变查询规模。
    required = (set(expected_args) - {"max_results"}) | {"page"}
    allowed = set(expected_args) | {"page"}
    if (not required <= set(args) <= allowed
            or any(args.get(key) != value for key, value in expected_args.items() if key in args)
            or len(args.get("page", [])) != 1 or not args["page"][0].isdigit()
            or int(args["page"][0]) < 1):
        raise DownloadError("分页链接改变了查询条件或页码格式无效")
    page = int(args["page"][0])
    canonical = plan["endpoint"] + "?" + urlencode({**plan["parameters"], "page": page})
    return canonical, page


def _payload(content: bytes) -> dict:
    def reject_constant(_value: str) -> None:
        raise ValueError("nonfinite JSON")
    try:
        payload = json.loads(content.decode("utf-8-sig"), parse_constant=reject_constant)
    except (UnicodeError, ValueError):
        raise DownloadError("接口返回的内容不是有效JSON；未保存响应正文") from None
    if (not isinstance(payload, dict) or not isinstance(payload.get("_items"), list)
            or not isinstance(payload.get("_meta"), dict)
            or not isinstance(payload.get("_links", {}), dict)):
        raise DownloadError("接口响应缺少会话列表、分页元数据或链接对象")
    return payload


def _check_row(row: Any, plan: dict, seen: set[str]) -> None:
    if not isinstance(row, dict) or not isinstance(row.get("sessionID"), str) or not row["sessionID"]:
        raise DownloadError("接口会话缺少有效sessionID，不能验证分页完整性")
    if row["sessionID"] in seen:
        raise DownloadError("分页出现重复sessionID；已停止，未静默丢弃记录")
    arrival = _time(row.get("connectionTime"))
    if not _time(plan["start_time_utc"]) <= arrival < _time(plan["end_time_utc"]):
        raise DownloadError("接口返回了查询窗口以外的会话")
    energy = row.get("kWhDelivered")
    if (isinstance(energy, bool) or not isinstance(energy, (int, float))
            or not math.isfinite(energy) or energy < plan["minimum_energy_kwh"]):
        raise DownloadError("接口返回了不符合最低电量条件的会话")
    seen.add(row["sessionID"])


def _publish(stage: Path, target: Path, bundle: Path, source: Path) -> None:
    """独占创建：旧文件不覆盖，提交失败移除本次自己创建的文件。"""
    created: list[Path] = []
    owns_bundle = False
    try:
        bundle.mkdir()  # 已有来源凭证也不能覆盖。
        owns_bundle = True
        for page in (stage / "pages").iterdir():
            shutil.copyfile(page, bundle / page.name)
        # 同目录临时文件与目标在同一卷；hard link原子发布且拒绝覆盖。
        os.link(stage / "source.json", source)
        created.append(source)
        os.link(stage / "aggregate.json", target)
        created.append(target)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        if owns_bundle:
            shutil.rmtree(bundle)
        raise DownloadError("保存失败或目标已被占用；未覆盖既有文件，请使用新的输出文件名") from None


def download(config: dict, output: str | Path | None = None, *,
             session: Any = None, max_pages: int = MAX_PAGES) -> dict:
    plan = query_plan(config, output)
    target = Path(plan["output"])
    bundle = target.with_name(target.name + ".pages")
    source = target.with_name(target.name + ".source.json")
    if any(os.path.lexists(path) for path in (target, bundle, source)):
        raise DownloadError("输出文件或其来源凭证已存在；拒绝覆盖，请用--output指定新的文件名")
    token = load_token(Path(config["project_root"]))
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise DownloadError("最大页数必须是正整数")
    target.parent.mkdir(parents=True, exist_ok=True)
    client = session if session is not None else requests.Session()
    try:
        with tempfile.TemporaryDirectory(prefix=".acn-download-", dir=target.parent) as temporary:
            stage = Path(temporary)
            (stage / "pages").mkdir()
            rows: list[dict] = []
            pages: list[dict] = []
            seen: set[str] = set()
            visited: set[int] = set()
            url, page, parameters = plan["endpoint"], 1, plan["parameters"]
            expected_total = None
            for _index in range(max_pages):
                if page in visited:
                    raise DownloadError("分页链接发生循环；下载未提交")
                visited.add(page)
                response = None
                try:
                    response = client.get(url, params=parameters, auth=(token, ""),
                                          timeout=config["acn"]["request_timeout_wall_seconds"],
                                          allow_redirects=False)
                    if response.status_code != 200:
                        if response.status_code in (401, 403):
                            raise DownloadError("官方API认证未通过，请检查本机ACN_TOKEN")
                        raise DownloadError("官方API未返回成功状态；未保存或回显错误响应正文")
                    content = response.content
                except requests.RequestException:
                    raise DownloadError("官方API网络请求失败或超时；请稍后重试，既有数据不受影响") from None
                finally:
                    if response is not None:
                        response.close()
                payload = _payload(content)
                total = payload["_meta"].get("total")
                actual_page = payload["_meta"].get("page")
                if (isinstance(total, bool) or not isinstance(total, int) or total < 0
                        or isinstance(actual_page, bool) or not isinstance(actual_page, int)
                        or actual_page != page):
                    raise DownloadError("接口分页总数或当前页码无效")
                if expected_total is None:
                    expected_total = total
                if total != expected_total:
                    raise DownloadError("下载期间接口总记录数发生变化，请重新下载")
                for row in payload["_items"]:
                    _check_row(row, plan, seen)
                    rows.append(row)
                if len(rows) > expected_total:
                    raise DownloadError("取得记录数超过接口声明总数，分页校验失败")
                filename = f"page_{page:06d}.json"
                (stage / "pages" / filename).write_bytes(content)
                request_url = url + "?" + urlencode(parameters) if parameters else url
                pages.append({"page": page, "filename": filename, "sha256": _digest(content),
                              "bytes": len(content), "record_count": len(payload["_items"]),
                              "request_url": request_url})
                next_link = payload.get("_links", {}).get("next")
                if next_link is None:
                    break
                if not payload["_items"] or not isinstance(next_link, dict):
                    raise DownloadError("接口下一页链接或空页异常，分页校验失败")
                next_url, next_page = _next_url(next_link.get("href"), plan)
                if next_page != page + 1:
                    raise DownloadError("分页未顺序前进，可能循环或遗漏页面")
                url, page, parameters = next_url, next_page, None
            else:
                raise DownloadError("分页超过保护上限；下载未提交，请缩小查询窗口")
            if len(rows) != expected_total:
                raise DownloadError("取得记录数与接口声明总数不一致，未保存不完整数据")
            if not rows:
                raise DownloadError("查询返回0条会话，请调整查询窗口；未生成空样本")
            downloaded_at = _utc(datetime.now(timezone.utc))
            aggregate = {"_items": rows, "_meta": {
                "site": plan["site"], "start": plan["start_time_utc"], "end": plan["end_time_utc"],
                "total": len(rows), "minimum_energy_kwh": plan["minimum_energy_kwh"],
                "include_timeseries": plan["include_timeseries"],
                "connection_time_interval": "[start,end)", "downloaded_at_utc": downloaded_at,
                "pagination_complete": True, "original_pages_directory": bundle.name}}
            aggregate_bytes = _json_bytes(aggregate)
            receipt = {"schema_version": 1, "downloader_version": VERSION, "status": "complete",
                       "source_url": config["acn"]["source_url"], "endpoint": plan["endpoint"],
                       "query": {key: value for key, value in plan.items()
                                 if key not in {"api_base_url", "endpoint", "output"}},
                       "downloaded_at_utc": downloaded_at, "record_count": len(rows),
                       "remote_total": expected_total, "page_count": len(pages),
                       "pagination_complete": True, "raw_file": target.name,
                       "raw_sha256": _digest(aggregate_bytes), "raw_bytes": len(aggregate_bytes),
                       "page_directory": bundle.name, "pages": pages,
                       "data_kind": "official_historical_sessions_not_live_charger_telemetry"}
            (stage / "aggregate.json").write_bytes(aggregate_bytes)
            (stage / "source.json").write_bytes(_json_bytes(receipt))
            _publish(stage, target, bundle, source)
        return {"status": "complete", "record_count": len(rows), "page_count": len(pages),
                "raw_file": str(target), "source_file": str(source), "pages_directory": str(bundle),
                "raw_sha256": receipt["raw_sha256"]}
    finally:
        if session is None:
            client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ACN官方历史会话下载；不覆盖旧文件，不自动清洗")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, help="另存JSON，相对路径以项目根目录解析")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check-config", action="store_true", help="只检查统一配置，不读令牌或联网")
    modes.add_argument("--dry-run", action="store_true", help="仅显示查询计划，不读令牌或联网")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.check_config:
            result = config_summary(config)
        elif args.dry_run:
            result = query_plan(config, args.output)
        else:
            result = download(config, args.output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except DownloadError as exc:
        print(f"下载失败：{exc}", file=sys.stderr)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        print("下载失败：配置、依赖或文件操作异常；未回显配置值或底层响应", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
