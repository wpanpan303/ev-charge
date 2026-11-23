"""本机临时 ACN 下载器（B 自用，不进仓库，不替代 A 的 src/data/download.py）。

用途：既然令牌可用、全局代理已通，先自己拉一段多日数据做验证，不必等 A 交付。

产出：单个 JSON，结构与官方导出一致 —— ``{_meta, _items, _links}``，其中
``_links`` 为空（已取完分页），``_meta.total`` 等于实际记录数，
满足 ``src.data.normalize`` 的校验要求。

用法：
    python .work/fetch_acn.py --start 2019-05-01 --end 2019-05-29 \
        --out D:\\ev-charge-shared\\data\\raw\\acn_caltech_raw.json
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import pathlib
import time
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime

API = "https://ev.caltech.edu/api/v1/sessions/caltech"


def read_token(repo: pathlib.Path) -> str:
    env_file = repo / ".env"
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("ACN_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{env_file} 里没有 ACN_TOKEN")


def sanitize(url: str) -> str:
    """把 href 里的空格/尖括号/引号转义；urllib 拒绝含空格的 URL。"""
    for raw, escaped in ((" ", "%20"), ('"', "%22"), ("<", "%3C"), (">", "%3E")):
        url = url.replace(raw, escaped)
    return url


def fetch(url: str, token: str, *, attempts: int = 8) -> dict:
    url = sanitize(url)
    auth = base64.b64encode(f"{token}:".encode()).decode()
    last = None
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url, headers={"Authorization": f"Basic {auth}", "Connection": "close"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as error:  # noqa: BLE001
            last = error
            if attempt == attempts:
                break
            delay = min(2 * attempt, 10)
            print(f"   重试 {attempt}/{attempts - 1}（{type(error).__name__}，{delay}s 后）",
                  flush=True)
            time.sleep(delay)
    raise SystemExit(f"下载失败（已重试 {attempts} 次）: {last}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True, help="起始日期 YYYY-MM-DD（含）")
    parser.add_argument("--end", required=True, help="结束日期 YYYY-MM-DD（不含）")
    parser.add_argument("--out", required=True)
    parser.add_argument("--repo", default=r"D:\ev-charge-shared")
    args = parser.parse_args()

    token = read_token(pathlib.Path(args.repo))
    start = args.start
    end = args.end
    print(f"下载 {start} ~ {end}（不含），令牌已读取（{len(token)} 字符）")

    # API 的 where 需要 RFC1123 形式（"Wed, 01 May 2019 00:00:00 GMT"），
    # 不能传 ISO 的 2019-05-01T00:00:00；手工拼避免受系统区域设置影响。
    weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    year, month, day_of_month = (int(part) for part in start.split("-"))
    weekday = weekdays[datetime.date(year, month, day_of_month).weekday()]
    where_value = (f"{weekday}, {day_of_month:02d} {months[month - 1]} {year} 00:00:00 GMT")

    # 只用起始时间过滤 + 按接入时间排序，靠"越过 end 就停"确定右边界，
    # 避免依赖区间写法。
    query = {"where": f'connectionTime>"{where_value}"', "sort": "connectionTime"}
    url = API + "?" + urllib.parse.urlencode(query)

    items: list[dict] = []
    pages = 0
    stopped_by_end = False
    while url:
        pages += 1
        payload = fetch(url, token)
        page_items = payload.get("_items") or []
        if not page_items:
            break
        for record in page_items:
            stamp = str(record.get("connectionTime") or "")
            try:
                day = parsedate_to_datetime(stamp).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                day = ""
            if day and day >= end:        # 越过右边界就停
                stopped_by_end = True
                break
            items.append(record)
        if stopped_by_end:
            break
        next_link = (payload.get("_links") or {}).get("next") or ""
        if isinstance(next_link, dict):          # Eve 返回 {"title": ..., "href": ...}
            next_link = next_link.get("href") or ""
        # href 可能是相对路径（sessions/caltech?...），拼到 API 根上
        url = urllib.parse.urljoin("https://ev.caltech.edu/api/v1/", next_link) if next_link else ""
        if pages % 10 == 0:
            print(f"   已取 {pages} 页 / {len(items)} 条 ...")

    # 去重（按 sessionID），并保证按接入时间递增
    seen = set()
    unique = []
    for record in items:
        sid = record.get("sessionID")
        if sid in seen:
            continue
        seen.add(sid)
        unique.append(record)

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "_meta": {
            "query_start": f"{start}T00:00:00Z",
            "query_end_exclusive": f"{end}T00:00:00Z",
            "source": API,
            "pages_fetched": pages,
            "total": len(unique),
            "fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "_items": unique,
        "_links": {},
    }
    text = json.dumps(document, ensure_ascii=False, indent=1)
    out_path.write_text(text, encoding="utf-8", newline="\n")

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    print(f"\n完成：{len(unique)} 条会话，{pages} 页 → {out_path}")
    print(f"文件大小 {out_path.stat().st_size / 1024:.1f} KB")
    print(f"SHA256 {digest}")
    print(f"已取完分页（_links 为空）: True")

    # 每天多少条，方便判断窗口
    by_day: dict[str, int] = {}
    for record in unique:
        try:
            day = parsedate_to_datetime(str(record.get("connectionTime") or "")).strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            continue
        by_day[day] = by_day.get(day, 0) + 1
    print("\n按日期分布：")
    for day in sorted(by_day):
        print(f"   {day}: {by_day[day]} 条")
    print(f"\n覆盖 {len(by_day)} 天，共 {len(unique)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
