"""Tests for ``olfconv.status``: round-trip, robust parsing, decisions."""

import tempfile
import unittest
from pathlib import Path

from olfconv import status


class TestStatusRoundTrip(unittest.TestCase):
    def test_write_load_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "status.txt"
            status.write(p, {"a": "0" * 64, "b": "f" * 64})
            self.assertEqual(status.load(p), {"a": "0" * 64, "b": "f" * 64})

    def test_load_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(status.load(Path(td) / "nope.txt"), {})

    def test_record_replaces_existing_stem_without_duplication(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "status.txt"
            status.record(p, "a", "1" * 64)
            status.record(p, "b", "2" * 64)
            status.record(p, "a", "3" * 64)
            text = p.read_text(encoding="utf-8")
            self.assertEqual(text.count("\n"), 2)
            self.assertEqual(status.load(p), {"a": "3" * 64, "b": "2" * 64})
            # order preserved: 'a' keeps its original line position
            self.assertEqual(text.splitlines()[0].split()[0], "a")

    def test_parse_ignores_malformed_lines(self):
        h = "a" * 64
        entries = status.parse(
            f"good {h}\nbadline\nno-hash {h.upper()}\nshort {h[:10]}\n"
            f"{'a b c'} {h}\n\n  spaced   {h}  \n"
        )
        self.assertEqual(entries, {"good": h, "a b c": h, "spaced": h})

    def test_sha256_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.bin"
            p.write_bytes(b"hello")
            self.assertEqual(status.sha256_file(p),
                             "2cf24dba5fb0a30e26e83b2ac5b9e29e"
                             "1b161e5c1fa7425e73043362938b9824")


class TestDecide(unittest.TestCase):
    """Spec v2 §2 decision table (reconciled with §6), one row per test."""

    def _run(self, **kw):
        sticky = kw.pop("sticky", None)
        action, sticky_out, _ = status.decide("s", sticky=sticky, **kw)
        return action, sticky_out

    def test_no_artifact_no_status_converts_silently(self):
        self.assertEqual(self._run(artifact_exists=False, stored_hash=None,
                                   current_hash="h", overwrite=None),
                         ("convert", None))

    def test_no_artifact_matching_hash_skips_protecting_other_format(self):
        self.assertEqual(self._run(artifact_exists=False, stored_hash="h",
                                   current_hash="h", overwrite=None),
                         ("skip", None))

    def test_no_artifact_overwrite_n_still_converts(self):
        self.assertEqual(self._run(artifact_exists=False, stored_hash=None,
                                   current_hash="h", overwrite="n"),
                         ("convert", None))

    def test_no_artifact_hash_mismatch_converts_even_with_n(self):
        self.assertEqual(self._run(artifact_exists=False, stored_hash="old",
                                   current_hash="h", overwrite="n"),
                         ("convert", None))

    def test_overwrite_A_always_converts(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash="h",
                                   current_hash="h", overwrite="A"),
                         ("convert", None))

    def test_artifact_hash_match_skips_including_overwrite_y(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash="h",
                                   current_hash="h", overwrite="y"),
                         ("skip", None))

    def test_artifact_hash_mismatch_overwrite_y_converts(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash="old",
                                   current_hash="h", overwrite="y"),
                         ("convert", None))

    def test_artifact_overwrite_n_skips(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash="old",
                                   current_hash="h", overwrite="n"),
                         ("skip", None))

    def test_artifact_hash_mismatch_non_tty_skips(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash="old",
                                   current_hash="h", overwrite=None,
                                   interactive=False),
                         ("skip", "N"))

    def test_prompt_answer_y_converts_this_file_only(self):
        calls = []
        action, sticky = self._run(
            artifact_exists=True, stored_hash="old", current_hash="h",
            interactive=True,
            ask=lambda stem, unknown: calls.append(stem) or "y")
        self.assertEqual((action, sticky), ("convert", None))
        self.assertEqual(calls, ["s"])

    def test_prompt_answer_n_skips_this_file_only(self):
        action, sticky = self._run(
            artifact_exists=True, stored_hash="old", current_hash="h",
            interactive=True, ask=lambda s, u: "n")
        self.assertEqual((action, sticky), ("skip", None))

    def test_prompt_answer_A_converts_and_sticks(self):
        action, sticky = self._run(
            artifact_exists=True, stored_hash="old", current_hash="h",
            interactive=True, ask=lambda s, u: "A")
        self.assertEqual((action, sticky), ("convert", "A"))
        # sticky A converts the next file without prompting
        self.assertEqual(self._run(artifact_exists=True, stored_hash="old",
                                   current_hash="h", sticky="A"),
                         ("convert", "A"))

    def test_prompt_answer_N_skips_and_sticks(self):
        action, sticky = self._run(
            artifact_exists=True, stored_hash="old", current_hash="h",
            interactive=True, ask=lambda s, u: "N")
        self.assertEqual((action, sticky), ("skip", "N"))
        # sticky N skips later changed files with no prompt
        self.assertEqual(self._run(artifact_exists=True, stored_hash="old",
                                   current_hash="h", sticky="N"),
                         ("skip", "N"))

    def test_unknown_md_prompt_n_adopts(self):
        # stem absent from status, artifact exists: n means adopt, not skip
        self.assertEqual(self._run(artifact_exists=True, stored_hash=None,
                                   current_hash="h", interactive=True,
                                   ask=lambda s, u: "n"),
                         ("adopt", None))

    def test_unknown_md_non_tty_adopts(self):
        # a non-TTY run counts as answer N, which adopts
        self.assertEqual(self._run(artifact_exists=True, stored_hash=None,
                                   current_hash="h", interactive=False),
                         ("adopt", "N"))

    def test_unknown_md_sticky_N_adopts(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash=None,
                                   current_hash="h", sticky="N"),
                         ("adopt", "N"))

    def test_unknown_md_prompt_y_converts(self):
        self.assertEqual(self._run(artifact_exists=True, stored_hash=None,
                                   current_hash="h", interactive=True,
                                   ask=lambda s, u: "y"),
                         ("convert", None))

    def test_sticky_N_new_file_converts_silently(self):
        # N means "skip all further *prompts*"; plain new files still convert
        self.assertEqual(self._run(artifact_exists=False, stored_hash=None,
                                   current_hash="h", sticky="N"),
                         ("convert", "N"))

    def test_sticky_N_matching_hash_skips(self):
        # a stem already recorded in another format keeps §6 protection
        self.assertEqual(self._run(artifact_exists=False, stored_hash="h",
                                   current_hash="h", sticky="N"),
                         ("skip", "N"))

    def test_invalid_answers_reask_then_default_to_skip(self):
        answers = iter(["maybe", "what"])
        self.assertEqual(self._run(
            artifact_exists=True, stored_hash="old", current_hash="h",
            interactive=True, ask=lambda s, u: next(answers)),
            ("skip", None))


if __name__ == "__main__":
    unittest.main()
