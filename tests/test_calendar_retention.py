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
    def test_refreshes_keep_both_sources_through_six_hour_cutoff(self):
        agc = contest(atcoder, "agc080")
        cf = contest(codeforces, "round", duration=2 * HOUR)
        withdrawn = contest(atcoder, "withdrawn", START + 24 * HOUR)
        next_at = contest(atcoder, "next", START + 48 * HOUR)
        next_cf = contest(codeforces, "next", START + 48 * HOUR)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            docs = root / "docs"
            state_file = root / "data" / "state.json"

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
                            stamp = (START - HOUR).strftime("%Y%m%dT%H%M%SZ")
                            self.assertIn(f"UID:{event.uid}\nDTSTAMP:{stamp}\n", data)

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
