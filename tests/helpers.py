"""Shared helpers for the test-suite: temporary vaults built from synthetic fixtures."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from evidence_vault import catalogue as cat  # noqa: E402
from evidence_vault import store  # noqa: E402
from evidence_vault import synthetic as syn  # noqa: E402


class VaultCase(unittest.TestCase):
    """A fresh vault root per test, removed afterwards."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="evtest-")
        cat.init_vault(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, data):
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(data, bytes) else "w"
        kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
        with open(full, mode, **kwargs) as handle:
            handle.write(data)
        return full

    def add(self, rel, data, record_id, fulltext=True, lane="primary"):
        self.write(rel, data)
        return cat.add_record(self.root, rel, record_id, lane=lane, fulltext_allowed=fulltext)

    def index(self):
        return store.build_index(self.root)

    def write_catalogue(self, rows):
        with open(cat.catalogue_path(self.root), "w", encoding="utf-8") as handle:
            json.dump(rows, handle)


def run_cli(args, cwd=None, env_extra=None, input_text=None, timeout=60):
    env = dict(os.environ)
    env["PYTHONPATH"] = REPO + os.pathsep + env.get("PYTHONPATH", "")
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-m", "evidence_vault"] + list(args), cwd=cwd, env=env,
                          input=input_text, capture_output=True, text=True, timeout=timeout)


def fake_secret(prefix, length=32):
    """Build token-shaped test strings at run time so that no literal token sits in the source tree."""
    return prefix + "".join("abcdefghijklmnopqrstuvwxyz0123456789"[i % 36] for i in range(length))


def local_user_path(name="alice"):
    return "/" + "Users" + "/" + name + "/private/notes.txt"
