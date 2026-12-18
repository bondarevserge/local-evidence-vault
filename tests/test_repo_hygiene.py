"""Repository-level gates: licence wording, no activated LICENSE, no local paths or tokens."""

import os
import re
import subprocess
import sys
import unittest

from tests.helpers import REPO

NOTICE = "MIT"


class RepoHygieneTests(unittest.TestCase):
    def test_license_file_present(self):
        self.assertTrue(os.path.isfile(os.path.join(REPO, "LICENSE")))

    def test_license_notice_in_three_files(self):
        for name in ("README.md", "README.fr.md", "pyproject.toml"):
            with open(os.path.join(REPO, name), encoding="utf-8") as handle:
                self.assertIn(NOTICE, handle.read(), name)

    def test_readmes_cross_linked_on_line_one(self):
        with open(os.path.join(REPO, "README.md"), encoding="utf-8") as handle:
            self.assertIn("README.fr.md", handle.readline())
        with open(os.path.join(REPO, "README.fr.md"), encoding="utf-8") as handle:
            self.assertIn("README.md", handle.readline())

    def test_hygiene_scan_passes(self):
        proc = subprocess.run([sys.executable, os.path.join(REPO, "tools", "hygiene_scan.py"), REPO, "--no-run"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_stdlib_only_imports(self):
        allowed_local = {"evidence_vault", "tests", "benchmarks"}
        stdlib = set(sys.stdlib_module_names)
        for folder in ("evidence_vault", "tests", "benchmarks", "tools"):
            for dirpath, _, files in os.walk(os.path.join(REPO, folder)):
                for name in files:
                    if not name.endswith(".py"):
                        continue
                    with open(os.path.join(dirpath, name), encoding="utf-8") as handle:
                        for line in handle:
                            m = re.match(r"\s*(?:from|import)\s+([A-Za-z_][\w]*)", line)
                            if m and not line.lstrip().startswith("from ."):
                                mod = m.group(1)
                                self.assertTrue(mod in stdlib or mod in allowed_local, f"{name}: {mod}")


if __name__ == "__main__":
    unittest.main()
