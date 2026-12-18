# Roadmap

Release v0.1.0. The items below are intentions, not commitments, and carry no dates.

## Completed in v0.1.0 (18 December 2026)

- Released under the MIT License (`LICENSE`).
- Verified all 153 unit tests and the 7-trap provenance benchmark across Linux (Python 3.10–3.14) and macOS (Python 3.14.6) with zero external dependencies.
- Bilingual English (`README.md`, `docs/*.md`) and French (`README.fr.md`, `docs/*.fr.md`) documentation.

## Under consideration

- Test runs on Windows.
- Optional OCR through an external command, kept outside the standard-library core and reported in the coverage footer as a separate extraction method.
- ODT/ODS and EPUB readers.
- PDF locators for footnotes and line numbers where the layout allows.
- A signed, append-only log of catalogue changes.
- Export of `verify-claims` results as PROV-O (Turtle or JSON-LD).
- Cross-examination support for further export formats as their structure becomes stable.

## Out of scope

- Vector embeddings, semantic search or calls to language models.
- Any network upload of sources or of vault state.
- Automatic decisions on truth, authenticity or rights.
