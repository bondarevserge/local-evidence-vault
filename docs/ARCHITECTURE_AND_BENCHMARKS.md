**English** · [Français](ARCHITECTURE_AND_BENCHMARKS.fr.md)

# Architecture, guarantees and benchmark

## Design principles

1. **Sources are evidence, never working files.** The vault opens source files read-only. Everything it writes goes to `<root>/catalogue.json` (the record list) and `<root>/.vault-state/` (index, issues log, ingested conversations). Deleting `.vault-state/` loses nothing that cannot be rebuilt except the issues log and ingested conversations.
2. **No answer without a fresh hash.** A passage is only shown after its file has been re-hashed in that same call and matched against the catalogued SHA-256. The index is treated as a cache that can lie.
3. **Absence must be computed, not assumed.** Every search result carries a footer counting what was searchable and naming what was not: metadata-only records, files that yielded no text, files that failed extraction.
4. **Access is opt-in.** `fulltext_allowed` is `false` unless set; such records are catalogued and verified but never indexed, extracted or quoted.
5. **No vectors, no model calls.** Search is lexical (SQLite FTS5 with `unicode61` and diacritic folding, or a literal substring fallback). Drift and cross-examination checks are deterministic string and number comparisons. Nothing leaves the machine.
6. **Agreement is not evidence.** Repetition across outlets or across AI models is reported as convergence, never as corroboration.

## Modules

| Module | Role |
|---|---|
| `hashing.py` | streaming SHA-256 in 64 KiB chunks; inputs above 64 MiB refused |
| `catalogue.py` | `catalogue.json` load/validate/write; path containment; record refusals |
| `extractors.py` | format readers and structural locators; optional `pdftotext` subprocess (60 s timeout) with a standard-library PDF fallback; ZIP and OOXML size caps (8 MiB per member, 32 MiB aggregate, 32 MiB per OOXML part, 10,000 members) |
| `ftsquery.py` | parses user queries into a safe FTS5 expression |
| `store.py` | index build, search with per-hit re-verification, coverage footer, issues log, audit |
| `quote.py` | W3C `TextQuoteSelector` anchoring with normalised whitespace and markup |
| `prov.py` | `verify-claims`: PROV-DM edges, cycles, echo roots, chronology, speakers, URL and CSV hygiene |
| `compare.py` | byte and passage comparison, drift report, preservation status |
| `textnorm.py` | normalisation, numbers and dates, attribution verbs, EN/FR/RU negation profiles |
| `chats.py` | export parsers and redaction |
| `crossexam.py` | assertion extraction and classification |
| `mcp_server.py` | JSON-RPC 2.0 stdio server, both framings |
| `synthetic.py` | builders for synthetic XLSX, DOCX, PDF, ZIP and chat exports, used by tests and the benchmark |

## Search path

```
query -> ftsquery (safe expression) -> FTS5 or literal fallback -> candidate passages
      -> for each hit: stream SHA-256 of the source file == catalogue sha256 ?
           no  -> IntegrityError, exit 3, nothing returned
           yes -> hit with locator and sha256 prefix
      -> coverage footer computed from catalogue + index state
```

The re-hash runs for every hit, including several hits from the same file, so a file swapped between two hits is still caught. The cost grows with the number and size of hit files; the 64 MiB input cap bounds a single hash.

## What the tool does not do

- It does not establish that a document is authentic, only that it has not changed since it was catalogued.
- It does not read images (no OCR) and does not judge meaning. Drift and negation flags are prompts for human review.
- It does not grant or infer rights. `fulltext_allowed` records the user's decision; the tool enforces it.
- The cross-examination keyword matching can miss paraphrases and can group unrelated statements that share vocabulary. Every class other than `VERIFIED_PRIMARY` needs a human decision.

## Benchmark: seven synthetic traps

`benchmarks/eval_vault.py` builds every fixture in a temporary directory and runs each trap against the vault and against a naive baseline implemented in the same script: 400-character chunks, case-insensitive substring search, a citation passes if its words occur anywhere in the file, documents are "consistent" at difflib similarity 0.85 or above, outlets and models are counted as corroboration, zero hits means absent, access flags are ignored. The baseline does not represent any particular product.

Table as produced by `python3 benchmarks/eval_vault.py --format markdown` for this release:

| Trap | local-evidence-vault | Naive baseline | Vault caught | Naive caught |
|---|---|---|---|---|
| 1. Post-index tampering (same-size edit) | search refused: SHA-256 mismatch on the hit's source (exit code 3) | returned stale chunk ('150000000'), no hash check (1 hit) | yes | no |
| 2. Moved citation between identical verbs (+ markup/whitespace control) | moved quote FAIL ['QUOTE_CONTEXT_MISMATCH']; control PASS | moved quote accepted; control rejected (false alarm) | yes | no |
| 3. Three-outlet echo of one press release + circular citation loop | echo: ECHO_SINGLE_ROOT (root PressRelease); loop: ['PROV_CYCLE'] | echo: 3 outlets counted as 3 corroborations; loop: each outlet cites another, accepted | yes | no |
| 4. EN/FR/RU negation flips + numeric drift v1 -> v2 | negation flips ['en', 'fr', 'ru']; numbers ['3.5%', '35%']; 4/4 changes found | similarity 0.95 >= 0.85: 'consistent'; 0/4 changes flagged | yes | no |
| 5. False absence: fulltext_allowed false + unextracted scan | 0 hits; footer: indexed 1/3, metadata_only ['contract'], omitted ['minutes']; restricted body withheld | 1 hit(s) quoting the restricted clause (access flag ignored); scan silently skipped (0 chunks), no coverage statement | yes | no |
| 6. xlsx sheet 2 ("Allocations") + docx footnote/hyperlink locators | sheet 2 ("Allocations") row 2; footnote 1 -> https://example.org/order-12 | budget.xlsx chunk 0; report.docx chunk 0; hyperlink target not kept | yes | no |
| 7. Claude + ChatGPT convergent invented figure | NUMERIC_OR_NEGATION_DRIFT (models ['chatgpt', 'claude']; primary sheet 2 ("Allocations") row 2) | 2 of 2 models agree on 175000000: accepted | yes | no |

Caught: vault 7/7, naive baseline 0/7 (Python 3.13.18; seven constructed synthetic traps; not a general accuracy or performance claim).

These figures describe seven constructed cases on which the vault was designed to succeed. They show that the guarantees above hold on those cases. They do not measure accuracy, recall or speed on real collections.
