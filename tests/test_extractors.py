import json
import os
import shutil
import tempfile
import unittest

from tests import helpers  # noqa: F401  (sets sys.path)
from evidence_vault import extractors as ex
from evidence_vault import synthetic as syn


def locs(extraction):
    return [p.locator for p in extraction.passages]


class TextFormatTests(unittest.TestCase):
    def test_markdown_line_ranges(self):
        e = ex.extract_bytes(b"# Title\n\nFirst para\nsecond line\n\nThird\n", ".md")
        self.assertEqual(locs(e), ["line 1-1", "line 3-4", "line 6-6"])

    def test_utf8_replacement_is_flagged(self):
        e = ex.extract_bytes(b"caf\xe9 au lait\n", ".txt")
        self.assertTrue(any("replacement" in w.lower() for w in e.warnings))

    def test_csv_rows(self):
        e = ex.extract_bytes(b"film,amount\nNorth Star,150\n", ".csv")
        self.assertEqual(locs(e), ["row 1", "row 2"])
        self.assertIn("North Star", e.passages[1].text)

    def test_tsv_rows(self):
        e = ex.extract_bytes(b"a\tb\nc\td\n", ".tsv")
        self.assertEqual(locs(e), ["row 1", "row 2"])

    def test_json_key_paths(self):
        data = json.dumps({"fund": {"films": [{"title": "North Star", "amount": 5}]}}).encode()
        e = ex.extract_bytes(data, ".json")
        self.assertIn("$.fund.films[0].title", locs(e))

    def test_jsonl_line_and_path(self):
        e = ex.extract_bytes(b'{"a": "x"}\n{"b": {"c": "y"}}\n', ".jsonl")
        self.assertIn("line 2 $.b.c", locs(e))

    def test_html_text_and_links(self):
        html = b'<html><body><p>The <b>fund</b>ing decision <a href="https://example.org/d">here</a></p><script>bad()</script></body></html>'
        e = ex.extract_bytes(html, ".html")
        self.assertIn("funding decision", e.full_text())
        self.assertNotIn("bad()", e.full_text())
        self.assertIn("https://example.org/d", e.all_links())


class OoxmlTests(unittest.TestCase):
    def test_xlsx_second_sheet_locator(self):
        data = syn.build_xlsx([("Summary", [["t"]]), ("Allocations", [["Film", "Amount"], ["North Star", 150000000]])])
        e = ex.extract_bytes(data, ".xlsx")
        hit = [p for p in e.passages if "North Star" in p.text][0]
        self.assertEqual(hit.locator, 'sheet 2 ("Allocations") row 2')
        self.assertEqual(hit.ref_type, "sheet")

    def test_xlsx_inline_strings(self):
        data = syn.build_xlsx([("S", [["inline value"]])], use_shared_strings=False)
        self.assertIn("inline value", ex.extract_bytes(data, ".xlsx").full_text())

    def test_docx_paragraph_table_notes(self):
        data = syn.build_docx(["Body text"], table=[["a", "b"]], footnotes={1: "Foot"}, endnotes={2: "End"})
        e = ex.extract_bytes(data, ".docx")
        self.assertEqual(locs(e), ["para 1", "table 1 row 1 col 1", "table 1 row 1 col 2", "footnote 1", "endnote 2"])

    def test_docx_hyperlinks_resolved_from_rels(self):
        data = syn.build_docx([("Linked", "https://example.org/a")], footnotes={1: ("Fn", "https://example.org/fn")})
        e = ex.extract_bytes(data, ".docx")
        self.assertEqual(e.passages[0].links, ["https://example.org/a"])
        self.assertEqual(e.passages[1].links, ["https://example.org/fn"])

    def test_docx_separator_notes_skipped(self):
        data = syn.build_docx(["x"], footnotes={1: "Real"})
        self.assertNotIn("---", ex.extract_bytes(data, ".docx").full_text())


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="evpdf-")
        self.path = os.path.join(self.tmp, "doc.pdf")
        with open(self.path, "wb") as handle:
            handle.write(syn.build_pdf([["Page one block one", "Page one block two"], ["Second page text"]]))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop("EVIDENCE_VAULT_NO_PDFTOTEXT", None)

    def test_stdlib_reader_page_blocks(self):
        os.environ["EVIDENCE_VAULT_NO_PDFTOTEXT"] = "1"
        e = ex.extract_path(self.path)
        self.assertEqual(locs(e), ["p. 1 block 1", "p. 1 block 2", "p. 2 block 1"])
        self.assertTrue(any("stdlib" in w for w in e.warnings))

    def test_stdlib_reader_uncompressed(self):
        e = ex.extract_bytes(syn.build_pdf([["Plain stream"]], compress=False), ".pdf")
        self.assertEqual(e.passages[0].text, "Plain stream")

    def test_not_a_pdf_raises(self):
        with self.assertRaises(Exception):
            ex.extract_bytes(b"hello", ".pdf")

    @unittest.skipUnless(ex.pdftotext_available(), "pdftotext not installed")
    def test_pdftotext_page_locators(self):
        e = ex.extract_path(self.path)
        self.assertTrue(locs(e)[0].startswith("p. 1"))
        self.assertTrue(any(l.startswith("p. 2") for l in locs(e)))
        self.assertTrue(any("pdftotext" in w for w in e.warnings))


class ZipTests(unittest.TestCase):
    def test_safe_member_extracted(self):
        e = ex.extract_bytes(syn.build_zip([("docs/a.txt", "inside")]), ".zip")
        self.assertIn("inside", e.full_text())
        self.assertTrue(e.passages[0].locator.startswith('zip member "docs/a.txt"'))

    def test_traversal_members_refused(self):
        for name in ("../evil.txt", "/abs.txt", "C:/drive.txt", "a/../../b.txt"):
            e = ex.extract_bytes(syn.build_zip([(name, "x"), ("ok.txt", "fine")]), ".zip")
            self.assertTrue(any("refused" in w for w in e.warnings), name)
            self.assertNotIn("x\n", e.full_text())

    def test_duplicate_members_refused(self):
        e = ex.extract_bytes(syn.build_zip([("a.txt", "one"), ("a.txt", "two")]), ".zip")
        self.assertTrue(any("duplicate" in w for w in e.warnings))

    def test_nested_archive_not_opened(self):
        inner = syn.build_zip([("deep.txt", "deep secret")])
        e = ex.extract_bytes(syn.build_zip([("inner.zip", inner)]), ".zip")
        self.assertNotIn("deep secret", e.full_text())
        self.assertTrue(any("nested" in w for w in e.warnings))

    def test_oversize_member_refused(self):
        big = b"A" * (8 * 1024 * 1024 + 1)
        e = ex.extract_bytes(syn.build_zip([("big.txt", big), ("small.txt", "ok")]), ".zip")
        self.assertTrue(any("big.txt" in w for w in e.warnings))
        self.assertIn("ok", e.full_text())

    def test_aggregate_cap(self):
        chunk = b"B" * (7 * 1024 * 1024)
        members = [(f"m{i}.txt", chunk) for i in range(6)]
        e = ex.extract_bytes(syn.build_zip(members), ".zip")
        self.assertTrue(any("aggregate" in w.lower() for w in e.warnings))

    def test_unsafe_member_reason(self):
        self.assertIsNone(ex.unsafe_member_reason("a/b.txt"))
        self.assertIsNotNone(ex.unsafe_member_reason("../x"))


class UrlTests(unittest.TestCase):
    def test_find_urls_strips_trailing_punctuation(self):
        self.assertEqual(ex.find_urls("see https://example.org/a)."), ["https://example.org/a"])


if __name__ == "__main__":
    unittest.main()
