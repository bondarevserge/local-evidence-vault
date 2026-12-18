import json
import os

from tests.helpers import VaultCase, cat, store, syn
from evidence_vault.errors import IntegrityError, RestrictedError, VaultError


class IndexSearchTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.add("docs/budget.xlsx", syn.build_xlsx([("Summary", [["k"]]), ("Allocations", [["Film", "Amount"], ["North Star", 150000000]])]), "budget")
        self.add("docs/notes.md", "The fund approved the sequel.\n\nThe deputy said the budget is 7m.\n", "notes")
        self.add("docs/secret.txt", "Confidential: North Star budget is 9m.\n", "secret", fulltext=False)
        self.report = self.index()

    def test_report_counts(self):
        self.assertEqual(sorted(self.report["indexed"]), ["budget", "notes"])
        self.assertEqual(self.report["metadata_only"], ["secret"])
        self.assertTrue(os.path.isfile(store.report_path(self.root)))

    def test_cache_written_by_sha(self):
        rec = cat.records_by_id(self.root)["notes"]
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".vault-state", "cache", rec.sha256 + ".json")))

    def test_search_hit_has_locator_and_verified_hash(self):
        res = store.search(self.root, "North Star")
        self.assertEqual(len(res["hits"]), 1)
        hit = res["hits"][0]
        self.assertEqual(hit["locator"], 'sheet 2 ("Allocations") row 2')
        self.assertEqual(hit["sha256_verified"], cat.records_by_id(self.root)["budget"].sha256)

    def test_restricted_text_never_indexed(self):
        res = store.search(self.root, "Confidential")
        self.assertEqual(res["hits"], [])
        texts = [t for _, _, _, t, _ in store.indexed_passages(self.root)]
        self.assertFalse(any("Confidential" in t for t in texts))

    def test_footer_present_and_computed(self):
        footer = store.search(self.root, "nothing-matches-this")["coverage_footer"]
        self.assertEqual(footer["catalogued_total"], 3)
        self.assertEqual(footer["fulltext_indexed_count"], 2)
        self.assertEqual(footer["metadata_only_ids"], ["secret"])
        self.assertEqual(footer["omitted_or_errored_count"], 0)
        self.assertIn("does not establish", footer["note"])

    def test_footer_counts_unindexed_new_record_as_omitted(self):
        self.add("docs/late.txt", "added after index", "late")
        footer = store.coverage_footer(self.root)
        self.assertIn("late", footer["omitted_ids"])

    def test_tamper_after_index_raises(self):
        with open(os.path.join(self.root, "docs/notes.md"), "a", encoding="utf-8") as handle:
            handle.write("extra")
        with self.assertRaises(IntegrityError):
            store.search(self.root, "sequel")

    def test_same_size_tamper_raises(self):
        path = os.path.join(self.root, "docs/notes.md")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text.replace("approved", "rejected"))
        with self.assertRaises(IntegrityError):
            store.search(self.root, "sequel")

    def test_phrase_and_or_query(self):
        self.assertEqual(len(store.search(self.root, '"budget is"')["hits"]), 1)
        self.assertEqual(len(store.search(self.root, "sequel OR zzzunmatched")["hits"]), 1)

    def test_prefix_query(self):
        self.assertEqual(len(store.search(self.root, "seq*")["hits"]), 1)

    def test_hostile_query_does_not_crash(self):
        res = store.search(self.root, 'col:x NEAR( "unterminated ^a -- ;drop')
        self.assertIn("coverage_footer", res)

    def test_literal_fallback_engine(self):
        os.environ["EVIDENCE_VAULT_DISABLE_FTS5"] = "1"
        try:
            report = self.index()
            self.assertEqual(report["engine"], "literal-substring")
            res = store.search(self.root, "north star")
            self.assertEqual(res["engine"], "literal-substring")
            self.assertEqual(len(res["hits"]), 1)
        finally:
            os.environ.pop("EVIDENCE_VAULT_DISABLE_FTS5")

    def test_search_without_index_errors(self):
        os.remove(store.db_path(self.root))
        with self.assertRaises(VaultError):
            store.search(self.root, "x")

    def test_extract_with_locator(self):
        res = store.extract_record(self.root, "budget", 'sheet 2 ("Allocations") row 2')
        self.assertEqual(len(res["passages"]), 1)

    def test_extract_restricted_refused(self):
        with self.assertRaises(RestrictedError):
            store.extract_record(self.root, "secret")

    def test_unsupported_format_omitted(self):
        self.add("docs/image.bin", b"\x00\x01", "img")
        report = self.index()
        self.assertEqual(report["omitted"][0]["id"], "img")
        self.assertEqual(store.coverage_footer(self.root)["omitted_ids"], ["img"])

    def test_corrupt_ooxml_is_errored_not_fatal(self):
        self.add("docs/broken.docx", b"PK not really", "broken")
        report = self.index()
        self.assertIn("broken", [o["id"] for o in report["omitted"]])
        self.assertIn("budget", report["indexed"])

    def test_image_only_scan_is_omitted_not_indexed(self):
        self.add("docs/scan.pdf", syn.build_pdf([[]]), "scan")
        self.index()
        footer = store.coverage_footer(self.root)
        self.assertIn("scan", footer["omitted_ids"])
        self.assertEqual(footer["fulltext_indexed_count"], 2)

    def test_index_reports_integrity_error(self):
        with open(os.path.join(self.root, "docs/notes.md"), "a", encoding="utf-8") as handle:
            handle.write("!")
        report = self.index()
        self.assertEqual([o["status"] for o in report["omitted"]], ["integrity_error"])


class IssuesAuditTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.add("a.txt", "alpha", "A")
        self.index()

    def test_issue_add_and_review_append_only(self):
        store.add_issue(self.root, "A", "check this", locator="line 1-1")
        store.review_issue(self.root, "I1", "confirmed", "ok")
        issues = store.list_issues(self.root)
        self.assertEqual(issues[0]["status"], "confirmed")
        with open(store.issues_path(self.root), encoding="utf-8") as handle:
            self.assertEqual(len(handle.readlines()), 2)

    def test_issue_validation(self):
        with self.assertRaises(VaultError):
            store.add_issue(self.root, "missing", "x")
        with self.assertRaises(VaultError):
            store.add_issue(self.root, "A", "  ")
        store.add_issue(self.root, "A", "x")
        with self.assertRaises(VaultError):
            store.review_issue(self.root, "I1", "maybe")

    def test_audit_ok_then_mismatch_then_missing(self):
        self.assertTrue(store.audit(self.root)["ok"])
        path = os.path.join(self.root, "a.txt")
        with open(path, "w") as handle:
            handle.write("alphA")
        self.assertEqual(store.audit(self.root)["records"][0]["status"], "sha256_mismatch")
        os.remove(path)
        self.assertEqual(store.audit(self.root)["records"][0]["status"], "missing")

    def test_audit_index_staleness(self):
        self.add("b.txt", "beta", "B")
        self.assertEqual(store.audit(self.root)["index_state"], "stale")
        self.index()
        self.assertEqual(store.audit(self.root)["index_state"], "current")

    def test_status_includes_footer(self):
        out = store.status(self.root)
        self.assertEqual(out["coverage_footer"]["catalogued_total"], 1)
