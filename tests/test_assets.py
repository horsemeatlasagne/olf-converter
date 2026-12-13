import hashlib
import tempfile
import unittest
from pathlib import Path

from olfconv.assets import localize_directory, localize_file, localize_markdown


def short_name(data: bytes, ext: str = ".jpg") -> str:
    """The 8-hex content-hash asset name the localization copy must use."""
    return hashlib.sha256(data).hexdigest()[:8] + ext


def long_name(data: bytes, ext: str = ".jpg") -> str:
    """The collision-suffix asset name (8-hex + '-' + 16-hex)."""
    digest = hashlib.sha256(data).hexdigest()
    return f"{digest[:8]}-{digest[:16]}{ext}"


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

            asset = root / "assets" / "lesson" / short_name(b"jpeg")
            self.assertTrue(asset.exists())
            self.assertEqual(asset.read_bytes(), b"jpeg")
            self.assertEqual(first.copied, 1)
            self.assertEqual(second.copied, 0)
            self.assertEqual(second.skipped, 0)  # links already rewritten: no-op
            self.assertTrue((root / "lesson.md.bak").exists())
            self.assertNotIn("images/page_0_image_0.jpg", md.read_text())
            self.assertIn(f"assets/lesson/{short_name(b'jpeg')}", md.read_text())

    def test_second_identical_copy_reuses_hash_named_asset(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "fig.jpg").write_bytes(b"one")
            markdown = "![a](images/fig.jpg)\n"

            out1, r1 = localize_markdown(markdown, root / "assets" / "lesson", source_images=source)
            out2, r2 = localize_markdown(markdown, root / "assets" / "lesson", source_images=source)

            self.assertEqual(out1, f"![a](assets/lesson/{short_name(b'one')})\n")
            self.assertEqual(out2, out1)
            self.assertEqual(r1.copied, 1)
            self.assertEqual(r2.skipped, 1)
            self.assertEqual(r2.copied, 0)
            self.assertEqual(len(list((root / "assets" / "lesson").iterdir())), 1)

    def test_same_short_name_different_content_gets_digest_suffix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "fig.jpg").write_bytes(b"one")
            assets_dir = root / "assets" / "lesson"
            assets_dir.mkdir(parents=True)
            # Pre-place a different file under the short name b"one" hashes to.
            (assets_dir / short_name(b"one")).write_bytes(b"occupant")

            out, report = localize_markdown(
                "![a](images/fig.jpg)", assets_dir, source_images=source,
            )

            self.assertEqual(report.copied, 1)
            self.assertIn(long_name(b"one"), out)
            self.assertEqual((assets_dir / long_name(b"one")).read_bytes(), b"one")
            self.assertEqual((assets_dir / short_name(b"one")).read_bytes(), b"occupant")
            self.assertEqual(len(list(assets_dir.iterdir())), 2)

    def test_existing_assets_are_untouched_on_re_localization(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy = hashlib.sha256(b"legacy").hexdigest()
            source = root / "images"
            source.mkdir()
            assets_dir = root / "assets" / "lesson"
            assets_dir.mkdir(parents=True)
            (assets_dir / f"{legacy}.jpg").write_bytes(b"legacy")
            (source / "new.jpg").write_bytes(b"new")
            md = root / "lesson.md"
            md.write_text(
                f"![old](assets/lesson/{legacy}.jpg)\n![new](images/new.jpg)\n",
                encoding="utf-8",
            )

            localize_file(md, source_images=source, log=lambda _: None)

            text = md.read_text()
            self.assertIn(f"![old](assets/lesson/{legacy}.jpg)", text)
            self.assertIn(f"![new](assets/lesson/{short_name(b'new')})", text)
            self.assertEqual((root / "assets" / "lesson" / f"{legacy}.jpg").read_bytes(), b"legacy")
            self.assertEqual(
                (root / "assets" / "lesson" / short_name(b"new")).read_bytes(), b"new"
            )

            # A full re-localization of the already-rewritten file is a no-op.
            report = localize_file(md, source_images=source, log=lambda _: None)
            self.assertEqual(report.copied, 0)
            self.assertEqual(report.skipped, 0)
            self.assertEqual(md.read_text(), text)
            self.assertEqual(
                sorted(p.name for p in (root / "assets" / "lesson").iterdir()),
                sorted([f"{legacy}.jpg", short_name(b"new")]),
            )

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
        self.assertIn(f"![a](assets/lesson/{short_name(b'a')})", out)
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
            self.assertTrue((root / "assets" / "lesson" / short_name(b"a")).exists())
            self.assertIn(f"![a](../assets/lesson/{short_name(b'a')})", md.read_text())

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

    def test_backup_dir_receives_write_once_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "a.jpg").write_bytes(b"a")
            md = root / "lesson.md"
            md.write_text("![a](images/a.jpg)", encoding="utf-8")
            backup_dir = root / "conv"

            localize_file(md, source_images=source, backup_dir=backup_dir, log=lambda _: None)

            self.assertTrue((backup_dir / "lesson.md.bak").exists())
            self.assertEqual((backup_dir / "lesson.md.bak").read_text(), "![a](images/a.jpg)")
            self.assertFalse((root / "lesson.md.bak").exists())

            # Write-once: a second run leaves the original backup untouched.
            localize_file(md, source_images=source, backup_dir=backup_dir, log=lambda _: None)
            self.assertEqual((backup_dir / "lesson.md.bak").read_text(), "![a](images/a.jpg)")

    def test_default_backup_still_lands_beside_the_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "images"
            source.mkdir()
            (source / "a.jpg").write_bytes(b"a")
            md = root / "lesson.md"
            md.write_text("![a](images/a.jpg)", encoding="utf-8")

            localize_file(md, source_images=source, log=lambda _: None)

            self.assertTrue((root / "lesson.md.bak").exists())
            self.assertEqual((root / "lesson.md.bak").read_text(), "![a](images/a.jpg)")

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
