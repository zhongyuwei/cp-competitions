import contextlib
import io
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build
from model import Contest
from sources import atcoder, codeforces


START = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
SECOND = timedelta(seconds=1)


def contest(source, slug, start=START, duration=3 * HOUR):
    return Contest(
        source.SOURCE,
        source.LABEL,
        f"{source.SOURCE}-{slug}@cp-competitions",
        f"{source.LABEL} {slug}",
        start,
        duration,
        f"https://example.test/{slug}",
    )


class CalendarRetentionTests(unittest.TestCase):
    def test_refreshes_keep_both_sources_through_thirty_day_cutoff(self):
        agc = contest(atcoder, "agc080")
        cf = contest(codeforces, "round", duration=2 * HOUR)
        withdrawn = contest(atcoder, "withdrawn", START + 24 * HOUR)
        next_at = contest(atcoder, "next", START + timedelta(days=60))
        next_cf = contest(codeforces, "next", START + timedelta(days=60))

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            docs = root / "docs"
            state_file = root / "data" / "state.json"

            stamps = {}

            def refresh(now, at_rows, cf_rows, expected):
                with (
                    patch.object(build, "ROOT", root),
                    patch.object(build, "DOCS_DIR", docs),
                    patch.object(build, "STATE_FILE", state_file),
                    patch.object(build, "site_url", return_value="https://example.test"),
                    patch.object(build, "datetime", wraps=datetime) as clock,
                    patch.object(atcoder, "fetch", return_value=at_rows),
                    patch.object(codeforces, "fetch", return_value=cf_rows),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    clock.now.return_value = now
                    self.assertEqual(build.main(), 0)
                feeds = sorted(docs.glob("*.ics"))
                self.assertEqual(len(feeds), 4)
                index = (docs / "index.html").read_text(encoding="utf-8")
                state = json.loads(state_file.read_text(encoding="utf-8"))
                cached_uids = {
                    row["uid"]
                    for source in state["sources"].values()
                    for row in source["contests"]
                }
                for event in (agc, cf, withdrawn, next_at, next_cf):
                    present = event in expected
                    self.assertEqual(event.uid in cached_uids, present)
                    self.assertEqual(event.url in index, present)
                    for path in feeds:
                        data = path.read_text(encoding="utf-8")
                        self.assertEqual(data.count(f"UID:{event.uid}\n"), int(present))
                        if present:
                            active = event.end > now
                            if event.uid not in stamps or stamps[event.uid][0] != active:
                                stamps[event.uid] = (active, now)
                            stamp = stamps[event.uid][1].strftime("%Y%m%dT%H%M%SZ")
                            self.assertIn(f"UID:{event.uid}\nDTSTAMP:{stamp}\n", data)
                            event_text = data.split(f"UID:{event.uid}\n", 1)[1].split("END:VEVENT", 1)[0]
                            self.assertEqual(event_text.count("BEGIN:VALARM"),
                                             (3 if path.name == "cp-competitions.ics" else 1) if active else 0)

            refresh(START - HOUR, [agc, withdrawn, next_at], [cf, next_cf],
                    [agc, cf, withdrawn, next_at, next_cf])
            # AtCoder no longer lists AGC080; Codeforces still reports CODING.
            refresh(START + timedelta(minutes=4), [next_at], [cf, next_cf],
                    [agc, cf, next_at, next_cf])
            # Codeforces has now stopped reporting CODING too.
            refresh(cf.end, [next_at], [next_cf], [agc, cf, next_at, next_cf])
            refresh(cf.end + build.KEEP_AFTER_END, [next_at], [next_cf],
                    [agc, cf, next_at, next_cf])
            refresh(cf.end + build.KEEP_AFTER_END + SECOND, [next_at], [next_cf],
                    [agc, next_at, next_cf])
            refresh(agc.end + build.KEEP_AFTER_END, [next_at], [next_cf],
                    [agc, next_at, next_cf])
            refresh(agc.end + build.KEEP_AFTER_END + SECOND, [next_at], [next_cf],
                    [next_at, next_cf])

    def test_first_build_historical_events_and_duration_filter(self):
        now = START
        cutoff = now - timedelta(days=30)
        boundary = contest(atcoder, "boundary", cutoff - HOUR, HOUR)
        expired = contest(codeforces, "expired", cutoff - HOUR - SECOND, HOUR)
        ended = contest(codeforces, "ended", START - timedelta(days=5), HOUR)
        long = contest(atcoder, "long", START - timedelta(days=2), timedelta(hours=13))
        future = contest(atcoder, "future", START + HOUR)
        ongoing = contest(codeforces, "ongoing", START - HOUR, 2 * HOUR)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (
                patch.object(build, "ROOT", root),
                patch.object(build, "DOCS_DIR", root / "docs"),
                patch.object(build, "STATE_FILE", root / "data" / "state.json"),
                patch.object(build, "site_url", return_value="https://example.test"),
                patch.object(build, "datetime", wraps=datetime) as clock,
                patch.object(atcoder, "fetch", return_value=[boundary, long, future]),
                patch.object(codeforces, "fetch", return_value=[expired, ended, ongoing]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                clock.now.return_value = now
                self.assertEqual(build.main(), 0)
            for path in (root / "docs").glob("*.ics"):
                data = path.read_text(encoding="utf-8")
                for event in (boundary, ended, future, ongoing):
                    self.assertEqual(data.count(f"UID:{event.uid}\n"), 1)
                for event in (expired, long):
                    self.assertNotIn(event.uid, data)
                self.assertEqual(data.count("BEGIN:VALARM"),
                                 2 * (3 if path.name == "cp-competitions.ics" else 1))
            index = (root / "docs" / "index.html").read_text(encoding="utf-8")
            self.assertIn("过去 30 天已结束的比赛（2 场）", index)
            self.assertIn("下一场 <b>2026-12-13 21:00</b>", index)
            self.assertLess(index.index(future.url), index.index(ended.url))
            self.assertLess(index.index(ended.url), index.index(boundary.url))
            self.assertNotIn(expired.url, index)
            self.assertIn(long.url, index)

    def test_failed_fetch_prunes_expired_cache(self):
        cutoff = START - timedelta(days=30)
        boundary = contest(atcoder, "boundary", cutoff - HOUR, HOUR)
        expired = contest(atcoder, "expired", cutoff - HOUR - SECOND, HOUR)
        state = {"sources": {atcoder.SOURCE: {"contests": [
            boundary.to_dict(), expired.to_dict()
        ]}}}
        with (
            patch.object(build, "SOURCES", (atcoder,)),
            patch.object(atcoder, "fetch", side_effect=RuntimeError("offline")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            contests, failures, source_state = build.collect(state, START)
        self.assertEqual(contests, [boundary])
        self.assertEqual(source_state[atcoder.SOURCE]["contests"], [boundary.to_dict()])
        self.assertTrue(failures)

    def test_fresh_record_wins_for_same_uid(self):
        for source in (atcoder, codeforces):
            with self.subTest(source=source.SOURCE):
                old = contest(source, "moved")
                fresh = replace(old, start=START + 24 * HOUR, name="New start time")
                state = {"sources": {source.SOURCE: {"contests": [old.to_dict()]}}}
                now = START + HOUR
                with (
                    patch.object(build, "SOURCES", (source,)),
                    patch.object(source, "fetch", return_value=[fresh]),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    contests, failures, source_state = build.collect(state, now)
                self.assertEqual(failures, [])
                self.assertEqual(contests, [fresh])
                self.assertEqual(source_state[source.SOURCE]["contests"], [fresh.to_dict()])

    def test_failed_fetch_still_falls_back_to_cached_future_events(self):
        future = contest(codeforces, "future", START + HOUR)
        state = {"sources": {codeforces.SOURCE: {"contests": [future.to_dict()]}}}
        with (
            patch.object(build, "SOURCES", (codeforces,)),
            patch.object(codeforces, "fetch", side_effect=RuntimeError("offline")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            contests, failures, source_state = build.collect(state, START)
        self.assertEqual(contests, [future])
        self.assertEqual(failures, ["Codeforces: offline"])
        self.assertEqual(source_state, state["sources"])


if __name__ == "__main__":
    unittest.main()
