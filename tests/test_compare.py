import os

from tests.helpers import VaultCase, syn
from evidence_vault import compare as cmp
from evidence_vault.errors import VaultError

V1 = ("The fund approved 150 million for North Star on 2024-03-01. Details at https://example.org/decision.\n"
      "The minister confirmed the plan. Le fonds a approuvé le projet. Фонд одобрил проект. Growth was 3.5%.\n")
V2 = ("The fund did not approve 15 million for North Star on 2024-03-02.\n"
      "The minister denied the plan. Le fonds n'a pas approuvé le projet. Фонд не одобрил проект. Growth was 35%.\n")


class CompareTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.a = self.write("v1.txt", V1)
        self.b = self.write("v2.txt", V2)
        self.res = cmp.compare(self.a, self.b)

    def test_identical_bytes(self):
        copy = self.write("copy.txt", V1)
        self.assertTrue(cmp.compare(self.a, copy)["identical_bytes"])
        self.assertFalse(self.res["identical_bytes"])

    def test_lost_urls(self):
        self.assertEqual(self.res["lost_urls"], ["https://example.org/decision"])

    def test_numbers_dates_percent_drift(self):
        self.assertIn("150", self.res["lost_numbers"])
        self.assertIn("15", self.res["added_numbers"])
        self.assertIn("2024-03-01", self.res["lost_numbers"])
        self.assertIn("3.5%", self.res["lost_numbers"])
        self.assertIn("35%", self.res["added_numbers"])

    def test_attribution_shift(self):
        self.assertIn("en:confirmed", self.res["attribution_shifts"])
        self.assertIn("en:denied", self.res["attribution_shifts"])

    def test_negation_flips_three_languages(self):
        langs = {f["language"] for f in self.res["negation_flips"]}
        self.assertEqual(langs, {"en", "fr", "ru"})

    def test_has_drift_and_render(self):
        self.assertTrue(cmp.has_drift(self.res))
        text = cmp.render(self.res)
        self.assertIn("NEGATION FLIP", text)
        self.assertIn("+ ", text)

    def test_whitespace_only_change_is_not_drift(self):
        spaced = self.write("spaced.txt", V1.replace(" ", "  "))
        self.assertFalse(cmp.has_drift(cmp.compare(self.a, spaced)))

    def test_docx_to_docx_footnote_link_loss(self):
        d1 = self.write("a.docx", syn.build_docx(["Body"], footnotes={1: ("Source", "https://example.org/src")}))
        d2 = self.write("b.docx", syn.build_docx(["Body"], footnotes={1: "Source"}))
        self.assertEqual(cmp.compare(d1, d2)["lost_urls"], ["https://example.org/src"])

    def test_restricted_record_redacted(self):
        self.add("sealed.txt", V1, "sealed", fulltext=False)
        res = cmp.compare("sealed", self.b, root=self.root)
        self.assertEqual(res["changed_passages"], [])
        self.assertIn("redacted", res)
        self.assertTrue(all("before" not in f for f in res["negation_flips"]))


class CoverageTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.a = self.write("a.md", "Alpha passage.\n\nBeta passage.\n")

    def test_self_comparison_refused(self):
        with self.assertRaises(VaultError):
            cmp.coverage(self.a, [self.a])

    def test_same_file_other_spelling_refused(self):
        with self.assertRaises(VaultError):
            cmp.coverage(self.a, [os.path.join(self.root, ".", "a.md")])

    def test_byte_identical(self):
        b = self.write("b.md", "Alpha passage.\n\nBeta passage.\n")
        self.assertEqual(cmp.coverage(self.a, [b])["status"], "byte_identical_verified")

    def test_content_matches_review_required(self):
        b = self.write("b.md", "Alpha passage.\n")
        c = self.write("c.md", "Beta   passage.\n")
        self.assertEqual(cmp.coverage(self.a, [b, c])["status"], "extracted_content_matches_review_required")

    def test_preservation_not_established(self):
        b = self.write("b.md", "Alpha passage.\n")
        res = cmp.coverage(self.a, [b])
        self.assertEqual(res["status"], "preservation_not_established")
        self.assertIn("never permission to delete", res["note"])
