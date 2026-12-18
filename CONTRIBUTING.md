# Contributing

Thank you for your interest. Contributions are accepted under the MIT License (see [LICENSE](LICENSE)).

## Ground rules

- **Standard library only.** No third-party imports in `evidence_vault/`, `tests/`, `benchmarks/` or `tools/`. A test enforces this. Python 3.10 is the oldest supported version; do not use syntax or modules added later.
- **Sources stay read-only.** No code path may open a catalogued source for writing, move it or delete it.
- **Every guarantee has a test.** A change to hashing, locators, the coverage footer, refusals, claim checks or classification needs a test that fails without it.
- **Synthetic fixtures only.** Tests and benchmarks build their inputs with `evidence_vault/synthetic.py` or inline strings. Do not commit real documents, real conversation exports or personal data.
- **No local paths or secrets in the tree.** Build such strings by concatenation in tests (see `tests/helpers.py`). `tools/hygiene_scan.py` must pass.
- **argparse help text:** write every literal percent sign as `%%`.
- **Benchmark honesty.** Report the benchmark output exactly as produced and describe it as results on constructed synthetic traps.

## Before opening a pull request

```sh
python3 -m unittest discover -v
python3 benchmarks/eval_vault.py --format both
python3 tools/hygiene_scan.py
```

All three must exit 0. Describe in the pull request what a user sees before and after the change.

## Documentation

English and French documents are kept in step. If you change one, change the other or say in the pull request that the translation is pending.
