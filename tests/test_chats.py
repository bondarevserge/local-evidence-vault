import json
import os

from tests.helpers import VaultCase, cat, fake_secret, local_user_path, store, syn
from evidence_vault import chats, crossexam
from evidence_vault.errors import VaultError

TURNS = [("user", "How much did North Star get?"), ("assistant", "North Star received 175000000 in the allocation.")]


class RedactionTests(VaultCase):
    def test_paths_emails_secrets_keywords(self):
        text = (f"file {local_user_path()} mail someone@example.org key {fake_secret('sk-')} "
                f"gh {fake_secret('ghp_', 36)} g {fake_secret('AIza', 35)} auth Bearer {fake_secret('', 24)} Project Falcon")
        out, counts = chats.redact(text, keywords=["project falcon"])
        self.assertNotIn("Users", out)
        self.assertNotIn("@example.org", out)
        self.assertNotIn("sk-", out)
        self.assertNotIn("ghp_", out)
        self.assertNotIn("AIza", out)
        self.assertNotIn("Falcon", out)
        self.assertEqual(counts["path"], 1)
        self.assertEqual(counts["email"], 1)
        self.assertEqual(counts["secret"], 4)
        self.assertEqual(counts["keyword"], 1)

    def test_windows_and_home_paths(self):
        out, _ = chats.redact("C:\\Users\\bob\\x.txt and /" + "home/bob/y")
        self.assertEqual(out.count("[REDACTED_PATH]"), 2)

    def test_plain_text_untouched(self):
        self.assertEqual(chats.redact("The fund approved 5m.")[0], "The fund approved 5m.")


class ParserTests(VaultCase):
    def _file(self, name, payload):
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return self.write("exports/" + name, data)

    def test_chatgpt_follows_current_branch(self):
        export = syn.chatgpt_export(TURNS)
        # add an abandoned sibling branch that must not be read
        export[0]["mapping"]["stale"] = {"id": "stale", "parent": "n1", "children": [],
                                          "message": {"author": {"role": "assistant"}, "content": {"parts": ["STALE BRANCH"]}}}
        sessions = chats.parse_export(self._file("conversations.json", export))
        self.assertEqual(sessions[0]["model"], "chatgpt")
        self.assertNotIn("STALE", json.dumps(sessions))
        self.assertEqual([m["role"] for m in sessions[0]["messages"]], ["user", "assistant"])

    def test_claude_ai_json(self):
        sessions = chats.parse_export(self._file("claude.json", syn.claude_ai_export(TURNS)))
        self.assertEqual((sessions[0]["format"], sessions[0]["model"]), ("claude_ai", "claude"))

    def test_claude_markdown(self):
        sessions = chats.parse_export(self._file("chat.md", syn.claude_markdown(TURNS)))
        self.assertEqual(len(sessions[0]["messages"]), 2)

    def test_claude_code_jsonl(self):
        sessions = chats.parse_export(self._file("cc.jsonl", syn.claude_code_jsonl(TURNS)))
        self.assertEqual((sessions[0]["format"], sessions[0]["model_detail"]), ("claude_code", "claude-synthetic"))

    def test_codex_jsonl(self):
        sessions = chats.parse_export(self._file("codex.jsonl", syn.codex_jsonl(TURNS)))
        self.assertEqual((sessions[0]["format"], sessions[0]["model"]), ("codex", "codex"))
        self.assertEqual(len(sessions[0]["messages"]), 2)

    def test_unrecognised_export(self):
        with self.assertRaises(VaultError):
            chats.parse_export(self._file("x.json", {"foo": 1}))

    def test_ingest_stores_only_redacted_text(self):
        secret = fake_secret("sk-")
        path = self._file("conversations.json", syn.chatgpt_export([("user", "my key " + secret), ("assistant", "noted")]))
        summary = chats.ingest(self.root, [path])
        self.assertEqual(summary["redactions"]["secret"], 1)
        with open(chats.chats_path(self.root), encoding="utf-8") as handle:
            self.assertNotIn(secret, handle.read())

    def test_ingest_is_idempotent(self):
        path = self._file("conversations.json", syn.chatgpt_export(TURNS))
        chats.ingest(self.root, [path])
        chats.ingest(self.root, [path])
        self.assertEqual(len(chats.load_sessions(self.root)), 1)


class CrossExamTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.add("budget.xlsx", syn.build_xlsx([("Summary", [["x"]]), ("Allocations", [["Film", "Amount"], ["North Star allocation", 150000000]])]), "budget")
        self.add("order.md", "The ministry has not confirmed the grant for the sequel.\n", "order")
        self.add("sealed.txt", "Restricted figure 999.\n", "sealed", fulltext=False)
        self.index()

    def ingest(self, name, payload):
        data = payload if isinstance(payload, str) else json.dumps(payload)
        chats.ingest(self.root, [self.write("exports/" + name, data)])

    def statuses(self, result):
        return {(r["kind"], r["value"]): r["status"] for r in result["rows"]}

    def test_requires_two_models(self):
        self.ingest("a.json", syn.chatgpt_export(TURNS))
        with self.assertRaises(VaultError):
            crossexam.cross_examine(self.root)

    def test_convergent_invented_figure_is_drift_not_evidence(self):
        self.ingest("a.json", syn.chatgpt_export(TURNS))
        self.ingest("b.json", syn.claude_ai_export([("user", "?"), ("assistant", "The North Star allocation was 175000000.")]))
        res = crossexam.cross_examine(self.root)
        row = [r for r in res["rows"] if r["value"] == "175000000"][0]
        self.assertEqual(row["status"], "NUMERIC_OR_NEGATION_DRIFT")
        self.assertEqual(row["models"], ["chatgpt", "claude"])
        self.assertTrue(row["convergent"])
        self.assertEqual(row["primary"][0]["locator"], 'sheet 2 ("Allocations") row 2')

    def test_verified_primary_figure(self):
        self.ingest("a.json", syn.chatgpt_export([("user", "?"), ("assistant", "North Star allocation: 150000000.")]))
        self.ingest("b.jsonl", syn.codex_jsonl([("user", "?"), ("assistant", "The North Star allocation is 150000000.")]))
        res = crossexam.cross_examine(self.root)
        self.assertEqual(self.statuses(res)[("number", "150000000")], "VERIFIED_PRIMARY")

    def test_conflict_resolved_by_primary(self):
        self.ingest("a.json", syn.chatgpt_export([("user", "?"), ("assistant", "North Star allocation was 150000000.")]))
        self.ingest("b.json", syn.claude_ai_export([("user", "?"), ("assistant", "North Star allocation was 175000000.")]))
        res = crossexam.cross_examine(self.root)
        rows = [r for r in res["rows"] if r["status"] == "CONFLICT_RESOLVED_BY_PRIMARY"]
        self.assertEqual({r["value"]: r["matches_primary"] for r in rows}, {"150000000": True, "175000000": False})

    def test_negation_drift_in_quote(self):
        self.ingest("a.json", syn.chatgpt_export([("user", "?"), ("assistant", 'The order says "The ministry has confirmed the grant for the sequel."')]))
        self.ingest("b.json", syn.claude_ai_export([("user", "?"), ("assistant", 'It reads "The ministry has confirmed the grant for the sequel."')]))
        res = crossexam.cross_examine(self.root)
        self.assertEqual(self.statuses(res)[("quote", "The ministry has confirmed the grant for the sequel.")], "NUMERIC_OR_NEGATION_DRIFT")

    def test_convergent_unverified(self):
        self.ingest("a.json", syn.chatgpt_export([("user", "?"), ("assistant", "The festival jury had 11 members.")]))
        self.ingest("b.json", syn.claude_ai_export([("user", "?"), ("assistant", "The festival jury had 11 members.")]))
        res = crossexam.cross_examine(self.root)
        self.assertEqual(self.statuses(res)[("number", "11")], "CONVERGENT_UNVERIFIED")

    def test_metadata_only_citation_unverifiable(self):
        self.ingest("a.json", syn.chatgpt_export([("user", "?"), ("assistant", "The sealed file gives 999 [sealed].")]))
        self.ingest("b.json", syn.claude_ai_export([("user", "?"), ("assistant", "The sealed file gives 999 [sealed].")]))
        res = crossexam.cross_examine(self.root)
        self.assertEqual(self.statuses(res)[("number", "999")], "UNVERIFIABLE_METADATA_ONLY_OR_OMITTED")
        self.assertEqual(res["coverage_footer"]["metadata_only_ids"], ["sealed"])
