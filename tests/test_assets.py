import tempfile
import unittest
from pathlib import Path

from olfconv.assets import localize_directory, localize_file, localize_markdown


class TestAssets(unittest.TestCase):
    def test_copies_mineru_images_to_assets_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "page_0_image_0.jpg").write_bytes(b"jpeg")
            md = root / "lesson.md"
            md.write_text("![figure](images/page_0_image_0.jpg)\n", encoding="utf-8")

            first = localize_file(md, source_images=source, log=lambda _: None)
            second = localize_file(md, source_images=source, log=lambda _: None)

            asset = root / "assets" / "lesson" / "page_0_image_0.jpg"
            self.assertTrue(asset.exists())
            self.assertEqual(asset.read_bytes(), b"jpeg")
            self.assertEqual(first.copied, 1)
            self.assertEqual(second.skipped, 0)
            self.assertTrue((root / "lesson.md.bak").exists())
            self.assertNotIn("images/page_0_image_0.jpg", md.read_text())
            self.assertIn("assets/lesson/page_0_image_0.jpg", md.read_text())

    def test_same_named_different_local_images_get_distinct_assets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "fig.jpg").write_bytes(b"one")
            md = root / "lesson.md"
            md.write_text("![a](images/fig.jpg)\n", encoding="utf-8")
            localize_file(md, source_images=source, log=lambda _: None)

            (source / "fig.jpg").write_bytes(b"two")
            md.write_text("![a](images/fig.jpg)\n", encoding="utf-8")
            localize_file(md, source_images=source, log=lambda _: None)

            assets = sorted((root / "assets" / "lesson").iterdir())
            self.assertEqual(len(assets), 2)
            self.assertEqual({p.read_bytes() for p in assets}, {b"one", b"two"})

    def test_remote_urls_are_hashed_and_duplicate_links_share_one_file(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return b"png", "png"

        markdown = "![a](https://example.test/a)\n![b](https://example.test/a)\n"
        with tempfile.TemporaryDirectory() as td:
            out, report = localize_markdown(
                markdown, Path(td) / "assets" / "lesson", fetch_image=fetch,
            )
            self.assertEqual(calls, ["https://example.test/a"])
            self.assertEqual(report.downloaded, 1)
            self.assertEqual(out.count("assets/lesson/"), 2)
            self.assertEqual(len(list((Path(td) / "assets" / "lesson").iterdir())), 1)

    def test_failed_remote_download_leaves_link_untouched(self):
        def fetch(_):
            raise ValueError("bad response")

        markdown = "![a](https://example.test/a)"
        with tempfile.TemporaryDirectory() as td:
            out, report = localize_markdown(
                markdown, Path(td) / "assets" / "lesson", fetch_image=fetch,
            )
        self.assertEqual(out, markdown)
        self.assertEqual(report.failed, 1)

    def test_local_missing_image_is_reported(self):
        markdown = "![a](images/nope.png)"
        with tempfile.TemporaryDirectory() as td:
            out, report = localize_markdown(
                markdown, Path(td) / "assets" / "lesson", source_images=Path(td) / "images",
            )
        self.assertEqual(out, markdown)
        self.assertEqual(report.failed, 1)

    def test_html_img_tags_are_not_rewritten(self):
        markdown = '<img src="images/a.jpg">\n![a](images/a.jpg)'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "a.jpg").write_bytes(b"a")
            out, report = localize_markdown(markdown, root / "assets" / "lesson", source_images=source)
        self.assertIn('<img src="images/a.jpg">', out)
        self.assertIn('![a](assets/lesson/a.jpg)', out)
        self.assertEqual(report.copied, 1)

    def test_assets_can_live_elsewhere_with_relative_link_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            md_dir = root / "md"
            md_dir.mkdir()
            source = root / "images"
            source.mkdir()
            (source / "a.jpg").write_bytes(b"a")
            md = md_dir / "lesson.md"
            md.write_text("![a](images/a.jpg)", encoding="utf-8")

            report = localize_file(
                md, source_images=source, assets_root=root / "assets",
                link_prefix="../assets/lesson", log=lambda _: None,
            )

            self.assertEqual(report.copied, 1)
            self.assertTrue((root / "assets" / "lesson" / "a.jpg").exists())
            self.assertIn("![a](../assets/lesson/a.jpg)", md.read_text())

    def test_directory_localization_processes_direct_markdown_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            md_dir = root / "md"
            md_dir.mkdir()
            (md_dir / "a.md").write_text("![a](https://example.test/a)", encoding="utf-8")
            (md_dir / "b.markdown").write_text("![b](https://example.test/b)", encoding="utf-8")
            (md_dir / "nested").mkdir()
            (md_dir / "nested" / "c.md").write_text("![c](https://example.test/c)", encoding="utf-8")

            reports = localize_directory(
                md_dir, assets_root=root / "assets", link_prefix_root="../assets",
                fetch_image=lambda url: (url.encode(), "png"), log=lambda _: None,
            )

            self.assertEqual(len(reports), 2)
            self.assertTrue((root / "assets" / "a" / next((root / "assets" / "a").iterdir()).name).exists())
            self.assertIn("../assets/a/", (md_dir / "a.md").read_text())
            self.assertIn("../assets/b/", (md_dir / "b.markdown").read_text())
            self.assertIn("https://example.test/c", (md_dir / "nested" / "c.md").read_text())

    def test_unsafe_url_extension_is_rejected(self):
        from olfconv.assets import url_extension
        self.assertEqual(url_extension("https://example.test/a.jpg?x=1"), "jpg")
        self.assertEqual(url_extension("https://example.test/a.bad-ext"), "")
        self.assertEqual(url_extension("https://example.test/a.%2fpasswd"), "")

    def test_local_image_reference_cannot_escape_images_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (root / "secret.png").write_bytes(b"secret")
            out, report = localize_markdown(
                "![a](images/../secret.png)", root / "assets" / "lesson", source_images=source,
            )
        self.assertIn("images/../secret.png", out)
        self.assertEqual(report.failed, 1)


if __name__ == "__main__":
    unittest.main()
