"""One reader for a brief's mode. Field briefs carry it in the title as often as on a line of its own, and two readers
that disagreed left most rounds of a week without a mode: no accepted slice, no first-pass rate, no cost estimate."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402

BRIEFS = [  # (brief, the whole mode text, its first word)
    ("Mode: IMPLEMENT\nPlan: x\n", "IMPLEMENT", "IMPLEMENT"),
    ("Task\nMode: TESTS-ONLY then IMPLEMENT\n", "TESTS-ONLY then IMPLEMENT", "TESTS-ONLY"),
    ("Mode: FIX (round 02 findings)\n", "FIX (round 02 findings)", "FIX"),
    ("Mode: **FIX**. Work in the same worktree\n", "FIX. Work in the same worktree", "FIX"),
    ("**Mode:** QA then FIX\n", "QA then FIX", "QA"),
    ("# slice-a, round 01 (Mode: IMPLEMENT)\n\nChange one file.\n", "IMPLEMENT", "IMPLEMENT"),
    ("# slice-a round 04 — Mode: FIX (small). HARD STOP 05:00\n", "FIX (small). HARD STOP 05:00", "FIX"),
    ("# slice-a, Mode TESTS-ONLY (round 01): a test per city\n", "TESTS-ONLY (round 01): a test per city", "TESTS-ONLY"),
    ("# Brief: page parity, slice B (frontend only), IMPLEMENT\n\nText.\n", "IMPLEMENT", "IMPLEMENT"),
    ("# Brief 02 (FIX): statement re-extraction, write path\n", "FIX): statement re-extraction, write path", "FIX"),
]
NO_MODE = ["Do the work.\n", "", "# Dark mode for the page\n\nModel: x\n", "Text\n\nThe fix is in Mode handling.\n",
           "Dispatch: storage reuse\n\nDo not IMPLEMENT anything else.\n"]


class OneModeReader(unittest.TestCase):
    def test_every_field_shape_gives_the_mode(self):
        for brief, whole, first in BRIEFS:
            with self.subTest(brief=brief):
                self.assertEqual(keryx.mode_text(brief), whole)
                self.assertEqual(keryx.brief_mode(brief), first)

    def test_a_brief_without_a_mode_stays_unknown(self):
        for brief in NO_MODE:
            with self.subTest(brief=brief):
                self.assertEqual(keryx.brief_mode(brief), "UNKNOWN")
                self.assertEqual(keryx.mode_text(brief), "")

    def test_a_mode_line_wins_over_a_title(self):
        self.assertEqual(keryx.brief_mode("# round 02, IMPLEMENT the rest\nMode: FIX\n"), "FIX")

    def test_a_slice_with_its_modes_in_the_titles_is_counted(self):
        with tempfile.TemporaryDirectory() as d:
            slug = Path(d) / "slice-a"
            for name, brief in (("01", "# slice-a round 01 — Mode: IMPLEMENT\n"), ("02", "# slice-a round 02, Mode FIX\n")):
                (slug / "rounds" / name).mkdir(parents=True)
                (slug / "rounds" / name / "prompt.md").write_text(brief)
                (slug / "rounds" / name / "run.json").write_text(json.dumps({"runner": "codex-a", "status": "FINISHED"}))
            totals = {}
            keryx._fold_slug(slug, totals)
            self.assertEqual((totals["codex-a"]["slices"], totals["codex-a"]["first_pass"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
