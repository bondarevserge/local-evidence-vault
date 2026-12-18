import csv
import hashlib
import os
import shutil
import tempfile
import unittest

from tests import helpers  # noqa: F401
from evidence_vault import prov
from evidence_vault.quote import SourceText, anchor, count_occurrences
from evidence_vault.textnorm import (attribution_counts, negation_profile, normalize_ws, numbers,
                                     strip_negations, url_hygiene)

TRANSCRIPT = ("ANNA: The minister said the budget is 5m.\n"
              "BORIS: The deputy said the budget is 7m.\n")
EDGE_FIELDS = ["edge_id", "subject", "relation", "object", "date", "prefix", "exact", "suffix", "speaker",
               "url", "observed", "does_not_establish", "counterexample"]


class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.src = SourceText.from_string(TRANSCRIPT)

    def test_unique_selector(self):
        res = anchor(self.src, "The minister said the ", "budget is 5m", ".")
        self.assertEqual((res["status"], res["count"]), ("unique", 1))

    def test_moved_citation_between_identical_verbs(self):
        # same verb ("said the budget is") in both sentences; the figure was moved to the deputy
        res = anchor(self.src, "The deputy said the ", "budget is 5m", ".")
        self.assertEqual(res["status"], "context_mismatch")

    def test_ambiguous_without_context(self):
        res = anchor(self.src, "", "said the budget is", "")
        self.assertEqual(res["status"], "ambiguous")
        self.assertEqual(res["count"], 2)

    def test_not_found(self):
        self.assertEqual(anchor(self.src, "", "budget is 9m", "")["status"], "not_found")

    def test_whitespace_and_markup_negative_control(self):
        html = SourceText.from_string("<p>The   minister <b>said</b>\u00a0the budget is 5m.</p>")
        self.assertEqual(anchor(html, "The minister said the ", "budget is 5m", ".")["status"], "unique")

    def test_speaker_segments(self):
        res = anchor(self.src, "The deputy said the ", "budget is 7m", ".")
        self.assertEqual(self.src.speaker_at(res["offset"]), "BORIS")

    def test_count_overlapping(self):
        self.assertEqual(count_occurrences("aaaa", "aa"), 3)


class TextNormTests(unittest.TestCase):
    def test_normalize_ws(self):
        self.assertEqual(normalize_ws("a\u00a0 \n b"), "a b")

    def test_negation_profiles_three_languages(self):
        self.assertEqual(negation_profile("The fund did not approve it")["en"], 1)
        self.assertEqual(negation_profile("Le fonds n'a pas approuvé")["fr"] >= 1, True)
        self.assertEqual(negation_profile("Фонд не одобрил проект")["ru"], 1)
        self.assertEqual(negation_profile("The fund approved it")["en"], 0)

    def test_contraction_negation(self):
        self.assertEqual(negation_profile("It wasn't approved")["en"], 1)

    def test_strip_negations_aligns_text(self):
        self.assertEqual(strip_negations("did not approve"), strip_negations("did approve"))

    def test_numbers_decimals_percent_dates(self):
        found = numbers("1,200.50 and 1 200 000; 45% vs 3.5 %; on 2024-03-01 a -3 change")
        for value in ("1200.50", "1200000", "45%", "3.5%", "2024-03-01", "-3"):
            self.assertIn(value, found)

    def test_attribution_verbs(self):
        counts = attribution_counts("The minister confirmed it. Le ministre a démenti. Министр заявил.")
        self.assertTrue(any(k.startswith("en:") for k in counts))
        self.assertTrue(any(k.startswith("fr:") for k in counts))
        self.assertTrue(any(k.startswith("ru:") for k in counts))

    def test_url_hygiene(self):
        self.assertTrue(url_hygiene("https://example.org/a?utm_source=x"))
        self.assertTrue(url_hygiene("https://example.org/a?fbclid=1"))
        self.assertTrue(url_hygiene("https://yandex.ru/x?ysclid=abc"))
        self.assertTrue(url_hygiene("https://www.google.com/url?q=https://example.org"))
        self.assertEqual(url_hygiene("https://example.org/clean?id=3"), [])


class VerifyClaimsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="evclaims-")
        cap = os.path.join(self.dir, "captures")
        os.makedirs(cap)
        with open(os.path.join(cap, "t.txt"), "w", encoding="utf-8") as handle:
            handle.write(TRANSCRIPT)
        self.sha = hashlib.sha256(TRANSCRIPT.encode()).hexdigest()
        self.sources = [{"id": "S1", "path": "t.txt", "sha256": self.sha, "date": "2024-03-01", "url": "https://example.org/t"}]

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_check(self, edges, sources=None, observed_only=False):
        spath, epath = os.path.join(self.dir, "sources.csv"), os.path.join(self.dir, "edges.csv")
        rows = sources if sources is not None else self.sources
        with open(spath, "w", newline="", encoding="utf-8") as handle:
            w = csv.DictWriter(handle, fieldnames=["id", "path", "sha256", "date", "url"])
            w.writeheader()
            w.writerows(rows)
        with open(epath, "w", newline="", encoding="utf-8") as handle:
            w = csv.DictWriter(handle, fieldnames=EDGE_FIELDS)
            w.writeheader()
            for e in edges:
                w.writerow(e)
        return prov.verify_claims(spath, epath, captures_dir=os.path.join(self.dir, "captures"), observed_only=observed_only)

    @staticmethod
    def edge(**over):
        e = {"edge_id": "E1", "subject": "C1", "relation": "wasQuotedFrom", "object": "S1", "date": "2024-03-01",
             "prefix": "The minister said the ", "exact": "budget is 5m", "suffix": ".", "speaker": "ANNA",
             "url": "", "observed": "yes", "does_not_establish": "that 5m was spent", "counterexample": "deputy cites 7m"}
        e.update(over)
        return e

    def codes(self, result):
        return {i["code"] for e in result["edges"] for i in e["issues"]} | {i["code"] for i in result["global_issues"]}

    def test_clean_edge_passes(self):
        res = self.run_check([self.edge()])
        self.assertTrue(res["summary"]["pass"], res)

    def test_moved_citation_fails(self):
        res = self.run_check([self.edge(prefix="The deputy said the ")])
        self.assertIn("QUOTE_CONTEXT_MISMATCH", self.codes(res))

    def test_ambiguous_selector_fails(self):
        res = self.run_check([self.edge(prefix="", exact="said the budget is", suffix="")])
        self.assertIn("QUOTE_AMBIGUOUS", self.codes(res))

    def test_speaker_isolation(self):
        res = self.run_check([self.edge(speaker="BORIS")])
        self.assertIn("SPEAKER_MISMATCH", self.codes(res))

    def test_chronology_same_day_ok_earlier_fails(self):
        self.assertNotIn("CHRONOLOGY", self.codes(self.run_check([self.edge(date="2024-03-01")])))
        self.assertIn("CHRONOLOGY", self.codes(self.run_check([self.edge(date="2024-02-29")])))

    def test_timezone_normalised_to_utc(self):
        # 00:30 at UTC+02:00 is still 2024-02-29 in UTC
        res = self.run_check([self.edge(date="2024-03-01T00:30:00+02:00")])
        self.assertIn("CHRONOLOGY", self.codes(res))

    def test_mandatory_negative_fields(self):
        res = self.run_check([self.edge(does_not_establish="", counterexample=" ")])
        self.assertTrue({"MISSING_DOES_NOT_ESTABLISH", "MISSING_COUNTEREXAMPLE"} <= self.codes(res))

    def test_cycle_detected(self):
        res = self.run_check([self.edge(), self.edge(edge_id="E2", subject="A", relation="wasDerivedFrom", object="B", exact="", prefix="", suffix="", speaker=""),
                              self.edge(edge_id="E3", subject="B", relation="wasDerivedFrom", object="A", exact="", prefix="", suffix="", speaker="")])
        self.assertIn("PROV_CYCLE", self.codes(res))

    def test_echo_chamber_single_root(self):
        plain = dict(exact="", prefix="", suffix="", speaker="", date="")
        edges = [self.edge(edge_id=f"O{n}", subject=f"Outlet{n}", relation="wasDerivedFrom", object="PressRelease", **plain) for n in (1, 2, 3)]
        edges += [self.edge(edge_id=f"C{n}", subject="Claim", relation="wasDerivedFrom", object=f"Outlet{n}", **plain) for n in (1, 2, 3)]
        res = self.run_check(edges)
        self.assertIn("ECHO_SINGLE_ROOT", self.codes(res))
        self.assertEqual(res["graph"]["echo_single_root"][0]["root"], "PressRelease")

    def test_independent_roots_not_echo(self):
        plain = dict(exact="", prefix="", suffix="", speaker="", date="")
        edges = [self.edge(edge_id="C1", subject="Claim", relation="wasDerivedFrom", object="RecordA", **plain),
                 self.edge(edge_id="C2", subject="Claim", relation="wasDerivedFrom", object="RecordB", **plain)]
        self.assertNotIn("ECHO_SINGLE_ROOT", self.codes(self.run_check(edges)))

    def test_formula_injection_flagged(self):
        for lead in ("=", "+", "-", "@"):
            res = self.run_check([self.edge(subject=lead + "HYPERLINK(1)")])
            self.assertIn("CSV_FORMULA_CELL", self.codes(res), lead)

    def test_negative_numbers_not_formula(self):
        self.assertFalse(prov.formula_risk("-3"))
        self.assertTrue(prov.formula_risk("-cmd"))
        self.assertEqual(prov.safe_cell("=1+1"), "'=1+1")

    def test_url_hygiene_warning(self):
        res = self.run_check([self.edge(url="https://example.org/a?utm_campaign=x")])
        self.assertIn("URL_HYGIENE", self.codes(res))

    def test_capture_tamper_is_integrity_error(self):
        bad = [dict(self.sources[0], sha256="0" * 64)]
        res = self.run_check([self.edge()], sources=bad)
        self.assertIn("SOURCE_INTEGRITY", self.codes(res))

    def test_observed_only_skips(self):
        res = self.run_check([self.edge(), self.edge(edge_id="E2", observed="", prefix="The deputy said the ")], observed_only=True)
        self.assertEqual(res["skipped_not_observed"], ["E2"])
        self.assertTrue(res["summary"]["pass"])

    def test_capture_path_escape_refused(self):
        res = self.run_check([self.edge()], sources=[dict(self.sources[0], path="../outside.txt")])
        self.assertIn("SOURCE_INTEGRITY", self.codes(res))

    def test_csv_report_neutralises_formulas(self):
        res = self.run_check([self.edge(edge_id="=E1")])
        out = os.path.join(self.dir, "report.csv")
        prov.write_csv_report(res, out)
        with open(out, encoding="utf-8") as handle:
            self.assertNotIn("\n=E1", handle.read())


if __name__ == "__main__":
    unittest.main()
