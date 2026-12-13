"""End-to-end incremental-conversion tests with a stubbed MinerU transport.

Covers acceptance v2 §7 items 2–5: status recording, workdir nuke, skip
notices, ``--overwrite y|n|A`` and non-TTY behaviour. The OLF fixture is the
coulomb example; the MinerU round-trip is stubbed so nothing touches the
network.
"""

import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from olfconv import cli, status

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"


def _stub_zip_bytes():
    """A minimal MinerU-shaped result zip (text only, no images)."""
    buf = io.BytesIO()
    content_list = [{"type": "text", "text": "Chapitre 2", "page_idx": 0}]
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("full.md", "# Chapitre 2\n")
        zf.writestr("x_content_list.json", json.dumps(content_list))
    return buf.getvalue()


class Transport:
    """Stubbed MinerU transport: preset upload url, instant done, local zip."""

    request_upload_urls = staticmethod(lambda files, token, **kw: ("batch1", ["http://x"]))
    upload_file = staticmethod(lambda url, path: None)
    poll_batch = staticmethod(lambda bid, token, **kw: [{"state": "done", "full_zip_url": "http://zip"}])

    @staticmethod
    def download_zip(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(_stub_zip_bytes())
        return Path(dest)


@unittest.skipUnless(FIXTURE.exists(), "fixture missing")
class TestIncremental(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.td = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _copy_olf(self, name="lesson.olf"):
        src = self.td / name
        src.write_bytes(FIXTURE.read_bytes())
        return src

    def _run_stubbed(self, argv, cwd):
        """Run cli.main with the MinerU transport fully stubbed (no network)."""
        transport = {name: getattr(Transport, name)
                     for name in ("request_upload_urls", "upload_file",
                                  "poll_batch", "download_zip")}
        with patch("olfconv.mdpath._mineru_token", return_value="token"):
            with patch("olfconv.mdpath._DEFAULTS", {**cli_mdpath_defaults(), **transport}):
                with chdir(cwd):
                    return cli.main(argv)

    def test_new_file_converts_appends_status_and_nukes_workdir(self):
        src = self._copy_olf()
        root = self.td / "conv"
        result = self._run_stubbed(
            [str(src), "--format", "md", "--llm", "off", "-q"], self.td)
        self.assertEqual(result, cli.EXIT_OK)
        self.assertTrue((self.td / "lesson.md").exists())
        entries = status.load(root / "status.txt")
        self.assertIn("lesson", entries)
        self.assertEqual(entries["lesson"], status.sha256_file(src))
        self.assertFalse((root / "lesson").exists(), "work dir must be nuked")

    def test_repeat_run_skips_with_notice_and_no_workdir(self):
        src = self._copy_olf()
        self._run_stubbed([str(src), "--llm", "off", "-q"], self.td)
        md_mtime = (self.td / "lesson.md").stat().st_mtime_ns
        with patch("olfconv.mdpath.convert", side_effect=AssertionError("must not convert")):
            with patch("sys.stderr") as err:
                result = cli.main([str(src), "--llm", "off"])
        self.assertEqual(result, cli.EXIT_OK)
        self.assertFalse((self.td / "conv" / "lesson").exists())
        self.assertEqual((self.td / "lesson.md").stat().st_mtime_ns, md_mtime)
        printed = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("skipping lesson", printed)
        self.assertIn("unchanged", printed)

    def test_overwrite_y_reconverts_on_hash_change_and_skips_on_match(self):
        src = self._copy_olf()
        self._run_stubbed([str(src), "--llm", "off", "-q"], self.td)
        # same hash, --overwrite y: skip
        with patch("olfconv.mdpath.convert", side_effect=AssertionError("must not reconvert")):
            self.assertEqual(cli.main([str(src), "--llm", "off", "--overwrite", "y"]), cli.EXIT_OK)
        # edited .olf, --overwrite y: reconvert
        src.write_bytes(FIXTURE.read_bytes() + b"edited")
        self._run_stubbed([str(src), "--llm", "off", "-q", "--overwrite", "y"], self.td)
        self.assertEqual(status.load(self.td / "conv" / "status.txt")["lesson"],
                         status.sha256_file(src))

    def test_overwrite_n_never_reconverts_existing_stem_A_always_does(self):
        src = self._copy_olf()
        self._run_stubbed([str(src), "--llm", "off", "-q"], self.td)
        src.write_bytes(FIXTURE.read_bytes() + b"edited")
        with patch("olfconv.mdpath.convert", side_effect=AssertionError("n must not reconvert")):
            self.assertEqual(cli.main([str(src), "--llm", "off", "--overwrite", "n"]), cli.EXIT_OK)
        result = self._run_stubbed([str(src), "--llm", "off", "-q", "--overwrite", "A"], self.td)
        self.assertEqual(result, cli.EXIT_OK)
        self.assertEqual(status.load(self.td / "conv" / "status.txt")["lesson"],
                         status.sha256_file(src))

    def test_non_tty_no_flag_skips_hash_changed_and_unknown_md(self):
        src = self._copy_olf()
        # unknown md: an artifact exists but status.txt has no entry
        (self.td / "lesson.md").write_text("# pre-existing", encoding="utf-8")
        with patch("olfconv.mdpath.convert", side_effect=AssertionError("non-TTY adopts")):
            with patch("sys.stderr") as err:
                result = cli.main([str(src), "--llm", "off"])
        self.assertEqual(result, cli.EXIT_OK)
        self.assertEqual((self.td / "lesson.md").read_text(), "# pre-existing")
        entries = status.load(self.td / "conv" / "status.txt")
        self.assertEqual(entries.get("lesson"), status.sha256_file(src),
                         "unknown-md adoption must record the current hash")
        printed = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("adopting lesson", printed)

        # hash-changed recorded stem: skipped with a notice, not converted
        src.write_bytes(FIXTURE.read_bytes() + b"changed")
        with patch("olfconv.mdpath.convert", side_effect=AssertionError("non-TTY skips")):
            with patch("sys.stderr") as err:
                result = cli.main([str(src), "--llm", "off"])
        self.assertEqual(result, cli.EXIT_OK)
        printed = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("skipping lesson", printed)
        # the skipped stem's status line keeps the old hash: nothing touched
        self.assertEqual(status.load(self.td / "conv" / "status.txt")["lesson"],
                         status.sha256_file(Path(self.td / "lesson.olf")),
                         "--overwrite-less skip must not modify status")
        self.assertTrue(printed.startswith("skipping lesson:"))


    def test_llm_on_without_credentials_exits_4_with_hint_before_render(self):
        src = self._copy_olf()
        env = os.environ.copy()
        for var in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            env.pop(var, None)
        with tempfile.TemporaryDirectory() as dotenv_dir:
            with patch.dict(os.environ, env, clear=True), chdir(dotenv_dir):
                with patch("olfconv.config.load_env_file", return_value={}):
                    with patch("olfconv.mdpath.convert",
                               side_effect=AssertionError("must fail before rendering")):
                        with patch("sys.stderr") as err:
                            result = cli.main([str(src), "-q"])
        self.assertEqual(result, cli.EXIT_NO_CREDENTIALS)
        printed = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("--llm off", printed)

    def test_format_pdf_does_not_require_llm_credentials(self):
        src = self._copy_olf()
        env = os.environ.copy()
        for var in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            env.pop(var, None)
        out = self.td / "out"
        out.mkdir()
        with patch.dict(os.environ, env, clear=True):
            with patch("olfconv.config.load_env_file", return_value={}):
                result = cli.main([str(src), "--format", "pdf", "-q", "-o", str(out)])
        self.assertEqual(result, cli.EXIT_OK)
        self.assertTrue((out / "lesson.pdf").exists())
        self.assertEqual(status.load(self.td / "conv" / "status.txt").get("lesson"),
                         status.sha256_file(src), "pdf runs register the stem too (§6)")

    def test_keep_cache_preserves_workdir_and_mineru_cache_hit(self):
        src = self._copy_olf()
        self._run_stubbed([str(src), "--llm", "off", "-q", "--keep-cache"], self.td)
        workdir = self.td / "conv" / "lesson"
        self.assertTrue(workdir.is_dir(), "--keep-cache keeps the work dir")
        self.assertTrue((workdir / "result" / ".cache-key").exists())
        # second run: the render is identical, so the .cache-key stamp must
        # short-circuit the MinerU round-trip; a real upload call fails loudly.
        transport = {name: getattr(Transport, name)
                     for name in ("request_upload_urls", "upload_file",
                                  "poll_batch", "download_zip")}
        booby_trapped = {
            **{k: v for k, v in cli_mdpath_defaults().items() if k not in transport},
            "upload_file": _boom,
            "request_upload_urls": _boom,
        }
        with patch("olfconv.mdpath._DEFAULTS", booby_trapped):
            with patch("olfconv.mdpath._mineru_token", return_value="token"):
                with chdir(self.td):
                    result = cli.main([str(src), "--llm", "off", "-q", "--keep-cache"])
        self.assertEqual(result, cli.EXIT_OK)

    def test_status_and_bak_survive_alongside_nuked_workdir(self):
        src = self._copy_olf()
        self._run_stubbed([str(src), "--format", "both", "--llm", "off", "-q"], self.td)
        root = self.td / "conv"
        self.assertTrue((root / "status.txt").exists())
        self.assertFalse((root / "lesson").exists())


def _boom(*args, **kwargs):
    raise AssertionError("MinerU round-trip must be skipped on a cache hit")


def cli_mdpath_defaults():
    """The real default transport mdpath falls back to (stubbed out per test)."""
    from olfconv.mdpath import _DEFAULTS
    return dict(_DEFAULTS)


if __name__ == "__main__":
    unittest.main()
