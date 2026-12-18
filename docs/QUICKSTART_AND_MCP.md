**English** · [Français](QUICKSTART_AND_MCP.fr.md)

# Quickstart and MCP configuration

All commands run as `python3 -m evidence_vault COMMAND` (or `evidence-vault COMMAND` after `pip install .`). The vault root is `--root`, else `$EVIDENCE_VAULT_ROOT`, else the current directory. Add `--json` to any command for machine-readable output.

## 1. Build a vault

```sh
python3 -m evidence_vault init my-vault
cd my-vault
# copy or place source files anywhere under the root; they are never modified
python3 -m evidence_vault add sources/decree.pdf --id D1 --lane regulation --classification decree --fulltext-allowed
python3 -m evidence_vault add sources/contract.pdf --id C1 --lane finance --source-status confidential
python3 -m evidence_vault index
```

`add` streams the file through SHA-256 and appends a record to `catalogue.json`:

```json
{"id": "D1", "lane": "regulation", "path": "sources/decree.pdf", "sha256": "…64 hex…",
 "bytes": 48213, "classification": "decree", "source_status": "unreviewed", "fulltext_allowed": true}
```

It refuses duplicate IDs, paths outside the root, files inside `.vault-state/`, `catalogue.json` itself, and (when you edit the catalogue by hand) malformed `sha256`/`bytes` values or a `fulltext_allowed` that is not a JSON boolean. Without `--fulltext-allowed` a record is **metadata only**: it is catalogued and verified, never indexed, and its text is never shown.

`index` rebuilds the disposable SQLite index in `.vault-state/`. It re-verifies every file first. Supported formats and their locators:

| Format | Locator examples |
|---|---|
| PDF | `p. 3 block 2` |
| XLSX | `sheet 2 ("Allocations") row 14` |
| DOCX | `para 12`, `table 1 row 2 col 3`, `footnote 1`, `endnote 2`; hyperlink targets kept with the passage |
| ZIP | `zip member "notes/minutes.txt" line 1-4` (path traversal, duplicate names, nested archives and oversized members refused or skipped with a warning) |
| HTML | `block 7` |
| CSV / TSV | `row 41` |
| JSON | `$.items[3].title` |
| JSONL | `line 9 $.title` |
| Markdown / text | `line 120-134` |

A file that yields no text (for example an image-only scan) is recorded as `omitted` with the reason, and appears in every coverage footer.

## 2. Search, extract, audit

```sh
python3 -m evidence_vault search 'subsidy "production support"'
python3 -m evidence_vault search 'alloc*' --limit 50
python3 -m evidence_vault extract D1 --locator "p. 2"
python3 -m evidence_vault coverage
python3 -m evidence_vault audit
```

Queries accept words (implicit AND), `"exact phrases"`, `OR` and `prefix*`. Input is rewritten into a safe FTS5 expression, so column filters, `NEAR`, `NOT`, `^` or parentheses typed in a query are treated as text, never executed. Each hit's source file is re-hashed before the hit is printed; if the file changed since cataloguing, the search stops with exit code 3. `extract` on a metadata-only record exits with code 4 unless `--allow-restricted` is given for local reading.

## 3. Issues log

```sh
python3 -m evidence_vault issue-add D1 --kind date-conflict --locator "p. 2" --note "Signature date differs from the register"
python3 -m evidence_vault issues --status open
python3 -m evidence_vault issue-review I1 --status resolved --note "Register entry corrected on re-check"
```

Issues are appended to `.vault-state/issues.jsonl`. Sources are never edited.

## 4. Claim graph (`verify-claims`)

```sh
python3 -m evidence_vault verify-claims sources.csv claims_edges.csv --captures captures --csv-out report.csv
```

`sources.csv`: `id`, then either `path` (relative to the captures folder) with its `sha256`, or `record_id` (a vault catalogue ID); optional `date`, `url`.

`claims_edges.csv`: `edge_id`, `subject`, `relation` (`wasDerivedFrom` | `wasAttributedTo` | `wasQuotedFrom`), `object`, `date`, `prefix`, `exact`, `suffix`, `speaker`, `url`, `observed`, `does_not_establish`, `counterexample`.

Checks and their codes: the quote must anchor exactly once after whitespace and markup normalisation (`QUOTE_AMBIGUOUS`, `QUOTE_NOT_FOUND`); a quote whose exact text exists only in another context is reported as moved (`QUOTE_CONTEXT_MISMATCH`); derivation cycles (`PROV_CYCLE`); several items that all trace back to one root (`ECHO_SINGLE_ROOT`); a derived item dated before its source (`CHRONOLOGY`; same day allowed, timestamps compared in UTC, timestamps without a zone flagged `NAIVE_TIMESTAMP`); a quote placed in a speaker's turn other than the one claimed (`SPEAKER_MISMATCH`, `SPEAKER_CONFLICT`); tracking parameters (`utm_*`, `fbclid`, `ysclid`) in URLs (`URL_HYGIENE`); a source whose bytes no longer match its `sha256` (`SOURCE_INTEGRITY`); and input cells that a spreadsheet would execute as formulas (`CSV_FORMULA_CELL`; the `--csv-out` report neutralises them). `--observed-only` restricts the check to edges marked as directly observed. Every edge must fill `does_not_establish` and `counterexample`, or state "none found" (`MISSING_DOES_NOT_ESTABLISH`, `MISSING_COUNTEREXAMPLE`).

## 5. Preservation and drift

```sh
python3 -m evidence_vault compare D1 sources/decree_v2.pdf
python3 -m evidence_vault coverage D1 --against D2 D3
```

`compare` reports byte identity, passage-level differences, lost and added URLs, changed numbers and dates, shifts in attribution verbs and EN/FR/RU negation flips. `coverage A --against …` returns one of `byte_identical_verified`, `extracted_content_matches_review_required` or `preservation_not_established`. Comparing a record with itself is refused. Neither command ever grants permission to delete anything.

## 6. AI conversation logs

```sh
python3 -m evidence_vault ingest-chats exports/conversations.json exports/claude.md exports/session.jsonl --exclude-keyword "Project Falcon"
python3 -m evidence_vault cross-examine --models claude chatgpt
```

Formats are detected automatically: ChatGPT `conversations.json`, Claude.ai `conversations.json` or Markdown transcripts, Claude Code `*.jsonl`, Codex CLI `*.jsonl`. Local user paths, e-mail addresses, token-shaped secrets and the keywords you name are redacted before anything is written to `.vault-state/chats.jsonl`. `cross-examine` extracts quoted passages, numbers, dates and URLs from assistant messages and classes each one:

| Class | Meaning |
|---|---|
| `VERIFIED_PRIMARY` | supported by a verified vault passage with an exact locator |
| `CONVERGENT_UNVERIFIED` | two or more models agree, no primary passage supports it |
| `CONFLICT_RESOLVED_BY_PRIMARY` | models disagree and a primary passage settles it |
| `NUMERIC_OR_NEGATION_DRIFT` | the source context exists but a number, date or negation was changed |
| `UNVERIFIABLE_METADATA_ONLY_OR_OMITTED` | the relevant record is metadata only or was not extracted |
| `UNVERIFIED_SINGLE_MODEL` | one model only, no primary support |

## 7. MCP server

```sh
python3 -m evidence_vault mcp --root <ABSOLUTE-PATH-TO-VAULT>
```

The server speaks JSON-RPC 2.0 on stdin/stdout, accepts both newline-delimited messages and `Content-Length` framing, and negotiates protocol `2025-03-26` or `2024-11-05`. Tools:

| Tool | Purpose |
|---|---|
| `vault_status` | status and coverage footer |
| `vault_search` | search; every hit re-verified; `coverage_footer` always included |
| `vault_extract` | passages of one record with locators (refused for metadata-only records) |
| `vault_compare` | drift report for two records or files inside the root |
| `vault_verify_claims` | `verify-claims` on files inside the root |
| `vault_cross_examine` | cross-examination of ingested conversations |
| `vault_add_issue` | append to the issues log |

Paths given to tools are resolved inside the vault root; anything that escapes it is refused.

In the snippets below, replace `<ABSOLUTE-PATH-TO-REPO>` with the folder that contains `evidence_vault/`, and `<ABSOLUTE-PATH-TO-VAULT>` with your vault root. After `pip install .` you can use `"command": "evidence-vault", "args": ["mcp", "--root", "…"]` and drop `PYTHONPATH`. On Windows use `python` instead of `python3`.

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "evidence-vault": {
      "command": "python3",
      "args": ["-m", "evidence_vault", "mcp", "--root", "<ABSOLUTE-PATH-TO-VAULT>"],
      "env": {"PYTHONPATH": "<ABSOLUTE-PATH-TO-REPO>"}
    }
  }
}
```

### Claude Code

```sh
claude mcp add evidence-vault --env PYTHONPATH=<ABSOLUTE-PATH-TO-REPO> -- python3 -m evidence_vault mcp --root <ABSOLUTE-PATH-TO-VAULT>
```

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.evidence-vault]
command = "python3"
args = ["-m", "evidence_vault", "mcp", "--root", "<ABSOLUTE-PATH-TO-VAULT>"]
env = { PYTHONPATH = "<ABSOLUTE-PATH-TO-REPO>" }
```

### Cursor (`.cursor/mcp.json` in the project, or the global `mcp.json`)

```json
{
  "mcpServers": {
    "evidence-vault": {
      "command": "python3",
      "args": ["-m", "evidence_vault", "mcp", "--root", "<ABSOLUTE-PATH-TO-VAULT>"],
      "env": {"PYTHONPATH": "<ABSOLUTE-PATH-TO-REPO>"}
    }
  }
}
```

Client configuration formats change between client versions; check the client's own documentation if a snippet is not picked up.

### Manual check

```sh
printf '%s\n' \
 '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' \
 '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
 | python3 -m evidence_vault mcp --root <ABSOLUTE-PATH-TO-VAULT>
```
