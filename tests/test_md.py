import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from olfconv import correct, mineru

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"


class TestMineruHelpers(unittest.TestCase):
    def test_error_hint_attached(self):
        err = mineru.MineruError("-60018", "quota")
        self.assertIn("quota", str(err))
        self.assertIn("daily task quota", str(err))

    def test_rewrite_image_links(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "images"
            src.mkdir()
            (src / "a.jpg").write_bytes(b"x")
            md = "text\n\n![fig](images/a.jpg)\n\nmore"
            out = mineru.rewrite_image_links(md, src, Path(td) / "assets" / "out")
            self.assertIn("![fig](out/a.jpg)", out)
            self.assertTrue((Path(td) / "assets" / "out" / "a.jpg").exists())


class TestFigureValidator(unittest.TestCase):
    def test_no_refs_is_noop(self):
        out, dropped = correct.validate_figure_refs("just text", "still text")
        self.assertEqual(dropped, [])

    def test_dropped_ref_is_reinserted(self):
        original = "para\n\n![fig](images/a.jpg)\n\n![fig2](images/b.jpg)\n"
        corrected = "para fixed\n\n![fig2](images/b.jpg)\n"
        out, dropped = correct.validate_figure_refs(original, corrected)
        self.assertEqual(dropped, ["images/a.jpg"])
        self.assertIn("](images/a.jpg)", out)
        # the surviving reference is not duplicated
        self.assertEqual(out.count("images/b.jpg"), 1)

    def test_all_refs_present_passes(self):
        original = "![f](images/a.jpg)"
        corrected = "![f](images/a.jpg)"
        out, dropped = correct.validate_figure_refs(original, corrected)
        self.assertEqual(dropped, [])
        self.assertEqual(out, corrected)


class TestConfig(unittest.TestCase):
    def test_env_file_parse(self):
        from olfconv import config
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ".env.local"
            p.write_text("A=1\n# comment\nB = two \n\n")
            vals = config.load_env_file(p)
        self.assertEqual(vals, {"A": "1", "B": "two"})

    def test_require_reports_missing(self):
        from olfconv import config
        with self.assertRaises(KeyError) as ctx:
            config.require(["NOPE_XYZ"], file_values={})
        self.assertIn("NOPE_XYZ", str(ctx.exception))

    def test_default_env_files_merge_with_local_override(self):
        from olfconv import config
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".env").write_text("A=base\nB=base\n")
            (root / ".env.local").write_text("B=local\nC=local\n")
            with chdir(root):
                vals = config.load_env_file()
        self.assertEqual(vals, {"A": "base", "B": "local", "C": "local"})

    def test_mineru_key_from_dotenv_is_accepted(self):
        from olfconv import mdpath
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".env").write_text("MINERU_API_KEY=key-from-dotenv\n")
            env = os.environ.copy()
            env.pop("MINERU_API_KEY", None)
            env.pop("MINERU_API_TOKEN", None)
            with patch.dict(os.environ, env, clear=True), chdir(root):
                self.assertEqual(mdpath._mineru_token(), "key-from-dotenv")

    def test_mineru_token_wins_over_legacy_key(self):
        from olfconv import mdpath
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".env").write_text(
                "MINERU_API_KEY=legacy\nMINERU_API_TOKEN=canonical\n"
            )
            env = os.environ.copy()
            env.pop("MINERU_API_KEY", None)
            env.pop("MINERU_API_TOKEN", None)
            with patch.dict(os.environ, env, clear=True), chdir(root):
                self.assertEqual(mdpath._mineru_token(), "canonical")

    def test_mineru_token_from_environment_is_accepted(self):
        from olfconv import mdpath
        env = os.environ.copy()
        env["MINERU_API_TOKEN"] = "token-from-env"
        env.pop("MINERU_API_KEY", None)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(mdpath._mineru_token(), "token-from-env")


class TestPageSplit(unittest.TestCase):
    """MinerU's content_list keys text by block type; dropping a type drops a page."""

    def _extracted(self, td, blocks):
        root = Path(td) / "result"
        root.mkdir()
        (root / "x_content_list.json").write_text(json.dumps(blocks))
        return root

    def test_table_and_code_payloads_are_read(self):
        from olfconv.mdpath import _pages_from_content_list
        blocks = [
            {"type": "text", "text": "p0", "page_idx": 0},
            {"type": "table", "table_body": "<table>x</table>", "page_idx": 1},
            {"type": "equation", "text": "$$y$$", "page_idx": 2},
            {"type": "code", "code_body": "code on page 3", "page_idx": 3},
        ]
        with tempfile.TemporaryDirectory() as td:
            pages = _pages_from_content_list(self._extracted(td, blocks), 4)
        self.assertEqual(len(pages), 4)
        self.assertIn("<table>x</table>", pages[1])
        self.assertIn("code on page 3", pages[3])

    def test_code_only_page_is_not_lost(self):
        # A page whose sole block is code used to yield "" and shorten the list.
        from olfconv.mdpath import _pages_from_content_list
        blocks = [
            {"type": "text", "text": "p0", "page_idx": 0},
            {"type": "code", "code_body": "only block", "page_idx": 1},
        ]
        with tempfile.TemporaryDirectory() as td:
            pages = _pages_from_content_list(self._extracted(td, blocks), 2)
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[1], "only block")

    def test_missing_page_is_empty_slot_not_shift(self):
        from olfconv.mdpath import _pages_from_content_list
        blocks = [{"type": "text", "text": "p2", "page_idx": 2}]
        with tempfile.TemporaryDirectory() as td:
            pages = _pages_from_content_list(self._extracted(td, blocks), 3)
        self.assertEqual(pages, ["", "", "p2"])

    def test_more_pages_than_rendered_is_unusable(self):
        from olfconv.mdpath import _pages_from_content_list
        blocks = [{"type": "text", "text": "p5", "page_idx": 5}]
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(_pages_from_content_list(self._extracted(td, blocks), 2))


@unittest.skipUnless(FIXTURE.exists(), "fixture missing")
class TestMdPipelineWithStub(unittest.TestCase):
    def _stub_zip(self, workdir):
        """Build a MinerU-shaped result zip in memory."""
        buf = io.BytesIO()
        content_list = [
            {"type": "text", "text": "Chapitre 2", "page_idx": 0},
            {"type": "image", "img_path": "images/fig1.jpg", "page_idx": 0},
        ]
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("full.md", "# Chapitre 2\n\n![fig](images/fig1.jpg)\n")
            zf.writestr("x_content_list.json", json.dumps(content_list))
            zf.writestr("images/fig1.jpg", b"jpegbytes")
        buf.seek(0)
        return buf

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.td = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_end_to_end_stubbed(self):
        from olfconv import mdpath

        calls = {"page": 0, "doc": 0}

        class T:
            request_upload_urls = staticmethod(lambda files, token, **kw: ("batch1", ["http://x"]))
            upload_file = staticmethod(lambda url, path: None)
            poll_batch = staticmethod(lambda bid, token, **kw: [
                {"state": "done", "full_zip_url": "http://zip"}
            ])

            @staticmethod
            def download_zip(url, dest):
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                Path(dest).write_bytes(TestMdPipelineWithStub._zip_bytes())
                return Path(dest)

            @staticmethod
            def correct_page(md, png, base, key, model):
                calls["page"] += 1
                # simulate a model that drops the figure
                return "corrected, figure gone", ["images/fig1.jpg"]

            @staticmethod
            def correct_whole_document(md, base, key, model):
                calls["doc"] += 1
                return md + "\n\n(fixed headings)"

        with tempfile.TemporaryDirectory() as td:
            out_md = Path(td) / "out.md"
            mdpath.convert(
                FIXTURE, out_md, dpi=72, use_llm=True,
                workdir=Path(td) / "work", log=lambda m: None, transport=T,
            )
            text = out_md.read_text()
        self.assertEqual(calls["page"], 1)
        self.assertEqual(calls["doc"], 1)
        self.assertIn("fixed headings", text)

    @staticmethod
    def _zip_bytes():
        buf = io.BytesIO()
        content_list = [{"type": "text", "text": "Chapitre 2", "page_idx": 0}]
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("full.md", "# Chapitre 2\n\n![fig](images/fig1.jpg)\n")
            zf.writestr("x_content_list.json", json.dumps(content_list))
            zf.writestr("images/fig1.jpg", b"jpegbytes")
        return buf.getvalue()

    def test_unsplittable_result_skips_correction_without_losing_pages(self):
        """No content_list must not mean 'correct the whole doc against page 1'."""
        from olfconv import mdpath

        calls = {"page": 0}

        class T:
            request_upload_urls = staticmethod(lambda files, token, **kw: ("b", ["http://x"]))
            upload_file = staticmethod(lambda url, path: None)
            poll_batch = staticmethod(lambda bid, token, **kw: [{"state": "done", "full_zip_url": "http://zip"}])

            @staticmethod
            def download_zip(url, dest):
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as zf:
                    zf.writestr("full.md", "PAGE ONE\n\nPAGE SEVEN\n")
                    zf.writestr("images/fig1.jpg", b"jpegbytes")
                Path(dest).write_bytes(buf.getvalue())
                return Path(dest)

            @staticmethod
            def correct_page(md, png, base, key, model):
                calls["page"] += 1
                return "WRONG", []

            @staticmethod
            def correct_whole_document(md, base, key, model):
                return md

        with tempfile.TemporaryDirectory() as td:
            out_md = Path(td) / "out.md"
            mdpath.convert(
                FIXTURE, out_md, dpi=72, use_llm=True,
                workdir=Path(td) / "work", log=lambda m: None, transport=T,
            )
            text = out_md.read_text()
        self.assertEqual(calls["page"], 0, "whole-doc/page-1 pairing must not be used")
        self.assertIn("PAGE ONE", text)
        self.assertIn("PAGE SEVEN", text)

    def test_default_skips_correction(self):
        from olfconv import mdpath

        class T:
            request_upload_urls = staticmethod(lambda files, token, **kw: ("batch1", ["http://x"]))
            upload_file = staticmethod(lambda url, path: None)
            poll_batch = staticmethod(lambda bid, token, **kw: [{"state": "done", "full_zip_url": "http://zip"}])

            @staticmethod
            def download_zip(url, dest):
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                Path(dest).write_bytes(TestMdPipelineWithStub._zip_bytes())
                return Path(dest)

        with tempfile.TemporaryDirectory() as td:
            out_md = Path(td) / "out.md"
            mdpath.convert(
                FIXTURE, out_md, dpi=72,
                workdir=Path(td) / "work", log=lambda m: None, transport=T,
            )
            text = out_md.read_text()
            assets = list((Path(td) / "assets" / "out").glob("*"))
            self.assertEqual(len(assets), 1, "one bundle image must be copied")
            self.assertIn("assets/out/", text)
        self.assertIn("Chapitre 2", text)
        self.assertNotIn("fixed headings", text)

    def test_llm_correction_results_are_cached_per_page(self):
        from olfconv import mdpath

        calls = {"page": 0, "doc": 0}

        class T:
            request_upload_urls = staticmethod(lambda files, token, **kw: ("b", ["http://x"]))
            upload_file = staticmethod(lambda url, path: None)
            poll_batch = staticmethod(lambda bid, token, **kw: [{"state": "done", "full_zip_url": "http://zip"}])

            @staticmethod
            def download_zip(url, dest):
                Path(dest).write_bytes(TestMdPipelineWithStub._zip_bytes())
                return Path(dest)

            @staticmethod
            def correct_page(md, png, base, key, model):
                calls["page"] += 1
                return "cached page", []

            @staticmethod
            def correct_whole_document(md, base, key, model):
                calls["doc"] += 1
                return md + " heading"

        common = dict(dpi=72, use_llm=True,
                      workdir=Path(self.td) / "work", log=lambda m: None, transport=T)
        mdpath.convert(FIXTURE, Path(self.td) / "one.md", **common)
        mdpath.convert(FIXTURE, Path(self.td) / "two.md", **common)
        self.assertEqual(calls["page"], 1)
        self.assertEqual(calls["doc"], 1)
        self.assertIn("cached page", (Path(self.td) / "two.md").read_text())

    def test_default_no_llm_requires_mineru_credentials(self):
        from olfconv import mdpath

        with tempfile.TemporaryDirectory() as td:
            with patch("olfconv.mdpath._mineru_token", return_value="token") as req:
                with patch("olfconv.mdpath._prepare", side_effect=RuntimeError("stop after creds")):
                    with self.assertRaises(RuntimeError):
                        mdpath.convert(FIXTURE, Path(td) / "out.md")
        req.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
