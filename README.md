**English** · [Français](README.fr.md)

# local-evidence-vault v0.1.0

A local, vector-free vault for documentary evidence. It catalogues source files without ever modifying them, re-verifies each file's SHA-256 every time a passage from it is returned, gives exact structural locators (`p. 3`, `sheet 2 ("Allocations")`, `footnote 1`), and ends every search with a computed statement of what the search could **not** see. Pure Python standard library, 3.10 and later.

Author: Sergei Bondarev · Kulturell Fredsstrategi Bondarev Nordic Lab (Helsinki, Finland · Business ID `3560780-6`) · ORCID `https://orcid.org/0009-0001-6912-7216`

License: MIT ([LICENSE](LICENSE)).

## Why

Research and policy work increasingly passes through AI assistants and keyword search. Both fail in the same quiet ways: a quote that drifted from its source, a figure that changed between versions, three outlets that are one press release, a document that was never searched but is reported as "not found". This tool does not decide what is true. It makes those failures visible and checkable on the researcher's own machine, without sending documents anywhere.

## The five pillars

| Pillar | Commands | What it guarantees |
|---|---|---|
| 1. Vault | `init`, `add`, `index`, `search`, `extract`, `coverage`, `status`, `audit`, `issue-add`, `issues`, `issue-review` | Sources are read-only; state lives in `<root>/.vault-state/`. Every hit is re-hashed (streaming, 64 KiB chunks) before it is shown. `fulltext_allowed` defaults to `false` (metadata only). Every search carries a `coverage_footer`. |
| 2. Claims | `verify-claims` | W3C `TextQuoteSelector` anchoring with `count == 1`; moved-citation detection; PROV-DM graph checks (cycles, single-root echo, chronology in UTC, speaker isolation, URL tracking parameters, CSV formula injection). Each edge must state what it does not establish and a counterexample. |
| 3. Preservation | `compare A B`, `coverage A --against B C` | Byte-identical, extracted-text-matches (review required) or preservation not established. Self-comparison is refused. Zero-token drift report for numbers, dates, URLs, attribution verbs and EN/FR/RU negation flips. |
| 4. Chat logs | `ingest-chats`, `cross-examine` | Offline ingestion of ChatGPT, Claude.ai (JSON and Markdown), Claude Code and Codex CLI exports, with redaction of local paths, e-mail addresses and token-shaped secrets. Assertions are classed against primary passages; agreement between models is never treated as evidence. |
| 5. MCP | `mcp` | stdio MCP server (newline-delimited and `Content-Length` framing; protocol 2024-11-05 and 2025-03-26) with seven tools. See [docs/QUICKSTART_AND_MCP.md](docs/QUICKSTART_AND_MCP.md). |

## Install

No dependencies. From the repository folder:

```sh
python3 -m evidence_vault --version
```

Optional: `pip install .` adds an `evidence-vault` command. If `pdftotext` (Poppler) is on `PATH` it is used for PDFs; otherwise a standard-library PDF reader handles uncompressed and Flate-compressed text streams. Set `EVIDENCE_VAULT_NO_PDFTOTEXT=1` to force the built-in reader.

## Sixty-second tour

```sh
python3 -m evidence_vault init my-vault
cd my-vault
cp ../some/report.docx ../some/budget.xlsx .
python3 -m evidence_vault add report.docx --id R1 --lane policy --fulltext-allowed
python3 -m evidence_vault add budget.xlsx --id B1 --lane finance          # metadata only
python3 -m evidence_vault index
python3 -m evidence_vault search '"production support" OR allocation*'
python3 -m evidence_vault extract R1 --locator "footnote 1"
python3 -m evidence_vault audit
```

A search prints each hit with its locator and verified SHA-256 prefix, then the computed footer (actual output on a two-file synthetic vault):

```
query: "production support" OR allocation*  engine: fts5  hits: 1
[R1] report.docx :: para 1  (sha256 ok 79a5ba996805)
    The production support programme covers features.
-- coverage footer --
catalogued_total: 2
fulltext_indexed_count: 1
metadata_only_count: 1 ['B1']
omitted_or_errored_count: 0 []
Search covered only the fulltext-indexed records. Zero hits does not establish absence: metadata-only and omitted/errored records were not searched.
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success, nothing to report |
| 1 | findings (claim errors, drift, audit problems, unverified assertions) |
| 2 | refused or invalid input (`VaultError`) |
| 3 | integrity failure: a file no longer matches its catalogued SHA-256 |
| 4 | restricted: full text requested for a `fulltext_allowed: false` record |

## Tests, benchmark, hygiene

```sh
python3 -m unittest discover -v
python3 benchmarks/eval_vault.py --format both
python3 tools/hygiene_scan.py
```

The benchmark runs seven constructed synthetic traps against the vault and a naive chunk-and-substring baseline. Its results describe those seven traps only; they are not a general accuracy or performance claim. The table produced for this release is in [docs/ARCHITECTURE_AND_BENCHMARKS.md](docs/ARCHITECTURE_AND_BENCHMARKS.md).

## Documentation

- [docs/QUICKSTART_AND_MCP.md](docs/QUICKSTART_AND_MCP.md): commands, input formats and MCP client configuration (Claude Desktop, Claude Code, Codex CLI, Cursor).
- [docs/ARCHITECTURE_AND_BENCHMARKS.md](docs/ARCHITECTURE_AND_BENCHMARKS.md): design, guarantees and limits, benchmark.
- [SKILL.md](SKILL.md): operating rules for an AI agent using the vault.
- [CONTRIBUTING.md](CONTRIBUTING.md), [ROADMAP.md](ROADMAP.md).

## Limits

- No OCR. Image-only scans are recorded as `omitted` and named in the footer; they are never silently counted as searched.
- The literal fallback (when SQLite has no FTS5, or `EVIDENCE_VAULT_DISABLE_FTS5=1`) is case-insensitive substring matching, not tokenised search.
- The drift and negation checks are lexical. They flag changes for a person to review; they do not judge meaning.
- The French documentation has not been reviewed by a native speaker.
