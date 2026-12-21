"""历史比赛抓取的离线回归测试（模拟官方 HTML / JSON）。"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sources import atcoder, codeforces

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
CUTOFF = NOW - timedelta(days=30)
HOUR = timedelta(hours=1)


def at_row(slug, start, duration="01:00", name=None):
    return (
        f"<tr><td class='text-center'><time class='fixtime fixtime-full'>"
        f"{start:%Y-%m-%d %H:%M:%S%z}</time></td>"
        f'<td ><span data-toggle=\'tooltip\' data-placement=\'top\' title="Algorithm">A</span>'
        f'<a href="/contests/{slug}">{name or slug}</a></td>'
        f'<td class="text-center">{duration}</td><td class="text-center"> - 1999</td></tr>'
    )


def at_table(rows, name=None):
    div = f'<div id="contest-table-{name}">' if name else ""
    return div + "<table><tbody>" + "".join(rows) + "</tbody></table>" + ("</div>" if name else "")


class SourceHistoryTests(unittest.TestCase):
    def test_atcoder_recent_covers_window_and_merges_with_active_and_future(self):
        page = (
            at_table([at_row("future", NOW + HOUR)], "upcoming")
            + at_table([at_row("running", NOW - HOUR, "02:00")], "active")
            + at_table([at_row("weekday", NOW + HOUR)], "daily")
            + at_table([at_row("finished", NOW - 2 * HOUR),
                        at_row("boundary", CUTOFF - HOUR),
                        at_row("expired", CUTOFF - HOUR - timedelta(seconds=1))], "recent")
        )
        with patch.object(atcoder, "_get", return_value=page) as get:
            contests = atcoder.fetch(since=CUTOFF)
        self.assertEqual({event.name for event in contests},
                         {"future", "running", "finished", "boundary"})
        get.assert_called_once_with(atcoder.INDEX_URL)

    def test_atcoder_archive_paginates_and_deduplicates(self):
        index = (at_table([at_row("future", NOW + HOUR, name="Fresh title")], "upcoming")
                 + at_table([at_row("recent", NOW - 2 * HOUR)], "recent"))
        page1 = (at_table([at_row("recent", NOW - 2 * HOUR, name="Old title"),
                           at_row("month", CUTOFF + HOUR)])
                 + "<a href='/contests/archive?lang=en&amp;page=2'>2</a>")
        page2 = at_table([at_row("boundary", CUTOFF - HOUR),
                          at_row("old", CUTOFF - 2 * timedelta(days=1))])
        with patch.object(atcoder, "_get", side_effect=[index, page1, page2]) as get:
            contests = atcoder.fetch(since=CUTOFF)
        self.assertEqual({e.name for e in contests}, {"Fresh title", "recent", "month", "boundary"})
        self.assertEqual(len(contests), 4)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         [atcoder.INDEX_URL, atcoder.ARCHIVE_URL.format(page=1),
                          atcoder.ARCHIVE_URL.format(page=2)])

    def test_atcoder_archive_failure_is_not_silently_ignored(self):
        index = at_table([at_row("recent", NOW - 2 * HOUR)], "recent")
        with patch.object(atcoder, "_get", side_effect=[index, "<html>Error</html>"]):
            with self.assertRaises(RuntimeError):
                atcoder.fetch(since=CUTOFF)

    def test_codeforces_all_relevant_phases_and_boundary(self):
        def entry(i, phase, start, duration=3600):
            return dict(id=i, name=f"contest-{i}", phase=phase, type="CF",
                        startTimeSeconds=int(start.timestamp()), durationSeconds=duration)
        payload = {"result": [
            entry(1, "BEFORE", NOW + HOUR),
            entry(2, "CODING", NOW - HOUR, 7200),
            entry(3, "PENDING_SYSTEM_TEST", NOW - 2 * HOUR),
            entry(4, "SYSTEM_TEST", NOW - 3 * HOUR),
            entry(5, "FINISHED", CUTOFF - HOUR),
            entry(6, "FINISHED", CUTOFF - HOUR - timedelta(seconds=1)),
            entry(7, "UNKNOWN", NOW),
            dict(id=8, phase="FINISHED", name="no start time"),
        ]}
        with patch.object(codeforces, "_get", return_value=payload):
            contests = codeforces.fetch(since=CUTOFF)
        self.assertEqual({e.name for e in contests}, {f"contest-{i}" for i in range(1, 6)})


if __name__ == "__main__":
    unittest.main()
