import unittest

from tests import helpers  # noqa: F401
from evidence_vault.ftsquery import matches_literal, parse_query, to_fts5


class FtsQueryTests(unittest.TestCase):
    def test_terms_are_quoted(self):
        self.assertEqual(to_fts5(parse_query("state fund")), '"state" AND "fund"')

    def test_phrase_or_prefix(self):
        self.assertEqual(to_fts5(parse_query('budget OR funding "state fund" kino*')),
                         '("budget" OR "funding") AND "state fund" AND "kino"*')

    def test_operators_and_syntax_neutralised(self):
        expr = to_fts5(parse_query("col:x NEAR( ^a -- ;drop"))
        self.assertNotIn(":", expr.replace('"', ""))
        self.assertNotIn("(", expr)

    def test_lone_or_is_empty(self):
        self.assertEqual(parse_query("OR"), [])

    def test_literal_fallback_case_insensitive(self):
        groups = parse_query('"North Star"')
        self.assertTrue(matches_literal(groups, "film: north star, 150"))
        self.assertTrue(matches_literal(groups, "NORTH STARS"))  # substring semantics
        self.assertFalse(matches_literal(groups, "northern  star only"))

    def test_literal_prefix(self):
        self.assertTrue(matches_literal(parse_query("seq*"), "the sequel"))


if __name__ == "__main__":
    unittest.main()
