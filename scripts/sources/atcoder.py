"""AtCoder 比赛源。

数据来自官网的 Upcoming / Active / Recent Contests 表格及比赛归档。
没有使用第三方 API，保证和官网展示完全一致。
"""

from __future__ import annotations

import html
import re
import urllib.request
from datetime import datetime, timedelta, timezone

from model import Contest
from settings import KEEP_AFTER_END, MAX_DURATION

SOURCE = "atcoder"
LABEL = "AtCoder"
INDEX_URL = "https://atcoder.jp/contests/"
BASE_URL = "https://atcoder.jp"
ARCHIVE_URL = BASE_URL + "/contests/archive?lang=en&page={page}"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

TAG_RE = re.compile(r"<[^>]+>")
TIME_RE = re.compile(r"<time class='fixtime fixtime-full'>([^<]+)</time>")
LINK_RE = re.compile(r"href=\"/contests/([^\"/?]+)\"[^>]*>(.*?)</a>", re.S)
NAME_CELL_RE = re.compile(r"<td\s*>(.*?)</td>\s*\n?\s*<td class=\"text-center\">(\d+):(\d{2})</td>", re.S)
RATED_RE = re.compile(r"<td class=\"text-center\">([^<]*\d[^<]*|[^<]*All[^<]*)</td>\s*</tr>")
KIND_RE = re.compile(r"data-toggle='tooltip' data-placement='top' title=\"([^\"]+)\"")


def _get(url: str, attempts: int = 3) -> str:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8", "replace")
        except Exception as error:  # noqa: BLE001 - 网络异常统一重试
            last_error = error
            if attempt < attempts:
                continue
    raise RuntimeError(f"抓取 {url} 失败：{last_error}")


def _plain(fragment: str) -> str:
    return html.unescape(TAG_RE.sub("", fragment)).strip()


def _duration(hours: str, minutes: str) -> timedelta:
    return timedelta(hours=int(hours), minutes=int(minutes))


def _parse_rows(block: str) -> list[Contest]:
    contests: list[Contest] = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", block, re.S):
        if not re.search(r"<td\b", row):
            continue
        time_match = TIME_RE.search(row)
        link_match = LINK_RE.search(row)
        cell_match = NAME_CELL_RE.search(row)
        if not (time_match and link_match and cell_match):
            raise RuntimeError("AtCoder 比赛行解析失败，可能页面结构已变化")

        start_at = datetime.strptime(time_match.group(1).strip(), "%Y-%m-%d %H:%M:%S%z")
        contest_id = link_match.group(1)
        name = _plain(link_match.group(2))
        duration = _duration(cell_match.group(2), cell_match.group(3))

        kind_match = KIND_RE.search(row)
        kind = html.unescape(kind_match.group(1)) if kind_match else ""
        rated_match = RATED_RE.search(row)
        rated = rated_match.group(1).strip() if rated_match else ""

        detail_parts = []
        if kind:
            detail_parts.append(f"赛制：{kind}")
        if rated:
            detail_parts.append(f"Rated 范围：{rated}")

        contests.append(
            Contest(
                source=SOURCE,
                source_label=LABEL,
                uid=f"{SOURCE}-{contest_id}@cp-competitions",
                name=name,
                start=start_at.astimezone(timezone.utc),
                duration=duration,
                url=f"{BASE_URL}/contests/{contest_id}",
                detail="\n".join(detail_parts),
                categories=[LABEL] + ([kind] if kind else []),
            )
        )

    return contests


def _section(page: str, name: str) -> str | None:
    start = page.find(f'id="contest-table-{name}"')
    if start < 0:
        return None
    end = page.find("</table>", start)
    if end < 0:
        raise RuntimeError(f"AtCoder 页面结构变化：{name} 区块缺少表格")
    return page[start:end]


def _archive(since: datetime) -> list[Contest]:
    """按开始时间倒序翻页，直到所有可能写入日历的历史比赛均已覆盖。"""
    contests: dict[str, Contest] = {}
    page_number = 1
    while True:
        page = _get(ARCHIVE_URL.format(page=page_number))
        # 归档页面只有一个赛事表格；明确定位 tbody，避免解析其它区块。
        table = re.search(r"<tbody\b[^>]*>(.*?)</tbody>", page, re.S)
        if not table:
            raise RuntimeError("AtCoder 页面结构变化：找不到归档赛事表格")
        rows = _parse_rows(table.group(1))
        if not rows:
            raise RuntimeError("AtCoder 归档未解析到任何比赛")
        if all(contest.uid in contests for contest in rows):
            raise RuntimeError("AtCoder 归档分页重复")
        for contest in rows:
            contests[contest.uid] = contest

        # 归档按开始时间倒序；更早开始且时长不超过 MAX_DURATION 的比赛
        # 不可能在 since 后结束。首页 Recent 表格还覆盖最近结束的超长比赛。
        if min(contest.start for contest in rows) < since - MAX_DURATION:
            break
        pages = re.findall(r"[?&]page=(\d+)", html.unescape(page))
        if not any(int(number) > page_number for number in pages):
            break
        page_number += 1
    return [contest for contest in contests.values() if contest.end >= since]


def fetch(*, since: datetime | None = None) -> list[Contest]:
    if since is None:
        since = datetime.now(timezone.utc) - KEEP_AFTER_END
    page = _get(INDEX_URL)

    recent_block = _section(page, "recent")
    recent = _parse_rows(recent_block) if recent_block is not None else []
    # Recent 按结束时间倒序。若首页未覆盖整个窗口，再查询归档分页。
    by_uid = {}
    if not recent or min(contest.end for contest in recent) >= since:
        by_uid.update((contest.uid, contest) for contest in _archive(since))
    by_uid.update((contest.uid, contest) for contest in recent if contest.end >= since)

    # 保持原来的范围：不加入 Permanent / Daily 等单独的比赛分类。
    for name in ("upcoming", "active", "action", "ongoing"):
        block = _section(page, name)
        if block is not None:
            by_uid.update((contest.uid, contest) for contest in _parse_rows(block)
                          if contest.end >= since)
    if not by_uid:
        raise RuntimeError("AtCoder 未解析到窗口内任何比赛，可能页面结构已变化")
    return list(by_uid.values())
