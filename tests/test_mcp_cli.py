import json
import os
import re
import subprocess
import sys

from tests.helpers import REPO, VaultCase, run_cli, syn
from evidence_vault import cli
from evidence_vault.mcp_server import TOOLS

SUBCOMMANDS = ["init", "add", "index", "search", "extract", "coverage", "issue-add", "issues", "issue-review",
               "audit", "status", "verify-claims", "compare", "ingest-chats", "cross-examine", "mcp"]


def mcp_session(root, messages, framing="line"):
    env = dict(os.environ, PYTHONPATH=REPO)
    if framing == "line":
        payload = "".join(json.dumps(m) + "\n" for m in messages).encode()
    else:
        payload = b"".join(b"Content-Length: %d\r\n\r\n" % len(json.dumps(m).encode()) + json.dumps(m).encode() for m in messages)
    proc = subprocess.run([sys.executable, "-m", "evidence_vault", "mcp", "--root", root], input=payload,
                          capture_output=True, env=env, timeout=60)
    out = proc.stdout.decode()
    if framing == "line":
        return [json.loads(line) for line in out.splitlines() if line.strip()], proc
    bodies = re.split(r"Content-Length: \d+\r\n\r\n", out)
    return [json.loads(b) for b in bodies if b.strip()], proc


def init_msgs(version="2024-11-05"):
    return [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}]


def call(mid, name, args):
    return {"jsonrpc": "2.0", "id": mid, "method": "tools/call", "params": {"name": name, "arguments": args}}


class McpTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.add("docs/budget.xlsx", syn.build_xlsx([("Summary", [["k"]]), ("Allocations", [["North Star", 150000000]])]), "budget")
        self.add("docs/sealed.txt", "sealed text", "sealed", fulltext=False)
        self.index()

    def test_initialize_and_list_seven_tools_line_framing(self):
        out, proc = mcp_session(self.root, init_msgs() + [{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([r["id"] for r in out], [1, 2])  # the notification gets no reply
        self.assertEqual(out[0]["result"]["protocolVersion"], "2024-11-05")
        names = [t["name"] for t in out[1]["result"]["tools"]]
        self.assertEqual(names, ["vault_status", "vault_search", "vault_extract", "vault_compare",
                                 "vault_verify_claims", "vault_cross_examine", "vault_add_issue"])

    def test_content_length_framing_and_newer_protocol(self):
        out, _ = mcp_session(self.root, init_msgs("2025-03-26") + [{"jsonrpc": "2.0", "id": 2, "method": "ping"}], framing="cl")
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(out[1], {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_search_carries_footer(self):
        out, _ = mcp_session(self.root, init_msgs() + [call(2, "vault_search", {"query": "North Star"})])
        payload = json.loads(out[1]["result"]["content"][0]["text"])
        self.assertEqual(payload["hits"][0]["locator"], 'sheet 2 ("Allocations") row 1')
        self.assertEqual(payload["coverage_footer"]["metadata_only_ids"], ["sealed"])

    def test_extract_restricted_is_tool_error(self):
        out, _ = mcp_session(self.root, init_msgs() + [call(2, "vault_extract", {"record_id": "sealed"})])
        self.assertTrue(out[1]["result"]["isError"])
        self.assertNotIn("sealed text", out[1]["result"]["content"][0]["text"])

    def test_path_escape_refused(self):
        out, _ = mcp_session(self.root, init_msgs() + [call(2, "vault_compare", {"a": "budget", "b": "../../etc/passwd"})])
        self.assertTrue(out[1]["result"]["isError"])

    def test_add_issue_and_status(self):
        out, _ = mcp_session(self.root, init_msgs() + [call(2, "vault_add_issue", {"record_id": "budget", "note": "check"}),
                                                       call(3, "vault_status", {})])
        self.assertEqual(json.loads(out[1]["result"]["content"][0]["text"])["issue_id"], "I1")
        self.assertEqual(json.loads(out[2]["result"]["content"][0]["text"])["open_issues"], 1)

    def test_errors(self):
        msgs = init_msgs() + [{"jsonrpc": "2.0", "id": 2, "method": "nope"}, call(3, "vault_missing", {})]
        out, _ = mcp_session(self.root, msgs)
        self.assertEqual(out[1]["error"]["code"], -32601)
        self.assertEqual(out[2]["error"]["code"], -32602)

    def test_parse_error(self):
        env = dict(os.environ, PYTHONPATH=REPO)
        proc = subprocess.run([sys.executable, "-m", "evidence_vault", "mcp", "--root", self.root], input=b"{not json\n",
                              capture_output=True, env=env, timeout=60)
        self.assertEqual(json.loads(proc.stdout.decode().splitlines()[0])["error"]["code"], -32700)

    def test_tool_schemas_are_objects(self):
        for tool in TOOLS:
            self.assertEqual(tool["inputSchema"]["type"], "object")


class CliTests(VaultCase):
    def test_every_subcommand_help_renders(self):
        parser = cli.build_parser()
        for name in SUBCOMMANDS:
            with self.subTest(name=name):
                proc = run_cli([name, "--help"])
                self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIsNotNone(parser)

    def test_percent_signs_render_single(self):
        proc = run_cli(["--help"])
        self.assertIn("100% standard library", proc.stdout)
        self.assertNotIn("%%", proc.stdout)
        for name in SUBCOMMANDS:
            self.assertNotIn("%%", run_cli([name, "--help"]).stdout)

    def test_version(self):
        self.assertIn("0.1.0", run_cli(["--version"]).stdout)

    def test_end_to_end_exit_codes(self):
        self.write("docs/a.txt", "The fund approved the sequel.\n")
        self.assertEqual(run_cli(["add", "-r", self.root, "docs/a.txt", "--id", "A", "--fulltext-allowed"]).returncode, 0)
        self.assertEqual(run_cli(["index", "-r", self.root]).returncode, 0)
        proc = run_cli(["search", "-r", self.root, "sequel"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("coverage footer", proc.stdout)
        with open(os.path.join(self.root, "docs/a.txt"), "a") as handle:
            handle.write("!")
        self.assertEqual(run_cli(["search", "-r", self.root, "sequel"]).returncode, 3)
        self.assertEqual(run_cli(["audit", "-r", self.root]).returncode, 1)

    def test_json_output(self):
        self.write("a.txt", "x")
        run_cli(["add", "-r", self.root, "a.txt", "--id", "A"])
        run_cli(["index", "-r", self.root])
        data = json.loads(run_cli(["status", "-r", self.root, "--json"]).stdout)
        self.assertEqual(data["coverage_footer"]["metadata_only_ids"], ["A"])

    def test_restricted_extract_exit_4(self):
        self.write("a.txt", "x")
        run_cli(["add", "-r", self.root, "a.txt", "--id", "A"])
        self.assertEqual(run_cli(["extract", "-r", self.root, "A"]).returncode, 4)
