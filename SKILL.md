---
name: local-evidence-vault
description: Use when answering from a local documentary evidence vault through the evidence-vault MCP tools or CLI. Every quoted passage must come from a re-verified hit with its locator, and every search answer must report the coverage footer.
---

# Working with a local evidence vault

The vault holds source documents that must not be changed. Your job is to report what the sources say, where they say it, and what you could not see.

## Rules

1. **Quote only from tool output.** A passage you quote must come from `vault_search` or `vault_extract` in this session, with its record ID and locator (for example `[R1] report.docx :: footnote 1`). Do not quote from memory, from another model or from an earlier conversation.
2. **Always report the coverage footer.** After any search, state how many records were fulltext-indexed and name the metadata-only and omitted or errored records. Zero hits means "not found in the indexed part", never "not in the corpus".
3. **Respect restricted records.** If a record is `fulltext_allowed: false`, say it exists and what its metadata shows. Do not try to obtain its text another way.
4. **Stop on integrity failures.** If a tool reports a SHA-256 mismatch (CLI exit code 3), report that the file changed since it was catalogued and do not use any passage from it.
5. **Agreement between models is not evidence.** In `vault_cross_examine` output, only `VERIFIED_PRIMARY` rows are supported by a primary passage. Report `CONVERGENT_UNVERIFIED` and `NUMERIC_OR_NEGATION_DRIFT` rows as unverified or contradicted, with the primary locator where one is given.
6. **Claims need anchors.** Before presenting a derived claim as resting on a source, run `vault_verify_claims` and report any error codes (`QUOTE_CONTEXT_MISMATCH`, `PROV_CYCLE`, `ECHO_SINGLE_ROOT`, `CHRONOLOGY`, and so on) in plain words.
7. **Drift is a prompt for review.** `vault_compare` flags numbers, dates, URLs, attribution verbs and negations that changed. Present them as changes to check, not as conclusions about meaning.
8. **Record problems, do not fix sources.** Use `vault_add_issue` for a conflict or doubt, with the record ID, locator and a short note.

## Answer shape

- The answer, with each supporting passage cited as `[ID] file :: locator`.
- What the search could not see (from the footer).
- What remains unverified, and why.

## Tools

`vault_status`, `vault_search`, `vault_extract`, `vault_compare`, `vault_verify_claims`, `vault_cross_examine`, `vault_add_issue`. Configuration: `docs/QUICKSTART_AND_MCP.md`.
