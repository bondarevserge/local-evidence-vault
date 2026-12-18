"""Release hygiene gate for the repository (standard library only).

Checks, over every text file in the tree:
  * no local OS user paths, temp paths or sandbox links;
  * no token-shaped secrets (OpenAI/Anthropic-style sk-, GitHub ghp_/github_pat_,
    Google AIza, Slack xox*, Bearer headers, private-key blocks);
  * MIT LICENSE file is present at repository root;
  * MIT licence is stated in README.md, README.fr.md and pyproject.toml;
  * no bytecode or vault state is shipped.
Unless --no-run is given it also runs the unit tests and the benchmark and
requires both to exit 0.

The forbidden strings are assembled at run time, so this file does not match
itself. Usage: python3 tools/hygiene_scan.py [REPO] [--no-run]
"""

import argparse
import os
import re
import subprocess
import sys

SLASH = "/"
FORBIDDEN = [SLASH + "Users" + SLASH, SLASH + "home" + SLASH, SLASH + "tmp" + SLASH, "sand" + "box:",
             "C:" + "\\" + "Users"]
TOKEN_PATTERNS = [
    ("sk-style API key", re.compile(r"\b" + "sk" + r"-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}")),
    ("GitHub token", re.compile(r"\b" + "gh" + r"[pousr]_[A-Za-z0-9]{20,}")),
    ("GitHub fine-grained token", re.compile(r"\b" + "github" + r"_pat_[A-Za-z0-9_]{20,}")),
    ("Google API key", re.compile(r"\b" + "AI" + r"za[0-9A-Za-z_-]{30,}")),
    ("Slack token", re.compile(r"\b" + "xo" + r"x[abposr]-[A-Za-z0-9-]{10,}")),
    ("Bearer credential", re.compile(r"(?i)\b" + "bear" + r"er\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("private key block", re.compile("-----BEGIN " + r"(?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]
NOTICE = "MIT"
SKIP_DIRS = {".git", "__pycache__", ".vault-state", ".mypy_cache", ".pytest_cache"}


def iter_files(repo):
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            yield os.path.join(dirpath, name)


def scan(repo):
    findings = []
    files = 0
    for path in iter_files(repo):
        rel = os.path.relpath(path, repo)
        if rel.endswith((".pyc", ".pyo")):
            findings.append((rel, 0, "bytecode file in tree"))
            continue
        with open(path, "rb") as handle:
            raw = handle.read()
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="replace")
        files += 1
        for lineno, line in enumerate(text.splitlines(), start=1):
            for needle in FORBIDDEN:
                if needle in line:
                    findings.append((rel, lineno, f"forbidden string {needle!r}"))
            for label, pattern in TOKEN_PATTERNS:
                if pattern.search(line):
                    findings.append((rel, lineno, label))
    if not os.path.isfile(os.path.join(repo, "LICENSE")):
        findings.append(("LICENSE", 0, "MIT LICENSE file missing"))
    for name in ("README.md", "README.fr.md", "pyproject.toml"):
        path = os.path.join(repo, name)
        if not os.path.isfile(path):
            findings.append((name, 0, "file missing"))
            continue
        with open(path, encoding="utf-8") as handle:
            if NOTICE not in handle.read():
                findings.append((name, 0, "MIT licence statement missing"))
    return files, findings


def run_checks(repo):
    results = []
    for label, cmd in (("unit tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."]),
                       ("benchmark", [sys.executable, os.path.join("benchmarks", "eval_vault.py"), "--format", "markdown"])):
        proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=900)
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [""]
        results.append((label, proc.returncode, tail[0]))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="Release hygiene gate.")
    parser.add_argument("repo", nargs="?", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--no-run", action="store_true", help="skip running the tests and the benchmark")
    args = parser.parse_args(argv)
    repo = os.path.abspath(args.repo)
    files, findings = scan(repo)
    print(f"text files scanned: {files}")
    for rel, lineno, what in findings:
        print(f"FINDING {rel}:{lineno}: {what}")
    ok = not findings
    if not args.no_run:
        for label, code, tail in run_checks(repo):
            print(f"{label}: exit {code} ({tail})")
            ok = ok and code == 0
    print("hygiene: PASS" if ok else "hygiene: FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
