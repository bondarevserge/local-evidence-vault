import json
import os

from tests.helpers import VaultCase, cat
from evidence_vault.errors import CatalogueError, IntegrityError
from evidence_vault.hashing import is_sha256_hex, stream_sha256, verify_file


class CatalogueTests(VaultCase):
    def test_init_creates_state_and_catalogue(self):
        self.assertTrue(os.path.isdir(os.path.join(self.root, ".vault-state", "cache")))
        with open(cat.catalogue_path(self.root), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), [])

    def test_add_records_hash_and_bytes(self):
        rec = self.add("a.txt", "hello\n", "A1")
        sha, size = stream_sha256(os.path.join(self.root, "a.txt"))
        self.assertEqual((rec["sha256"], rec["bytes"]), (sha, size))

    def test_default_fulltext_is_false(self):
        self.write("b.txt", "x")
        rec = cat.add_record(self.root, "b.txt", "B1")
        self.assertIs(rec["fulltext_allowed"], False)

    def test_add_does_not_modify_source(self):
        full = self.write("c.txt", "keep me")
        before = (os.path.getsize(full), stream_sha256(full)[0])
        cat.add_record(self.root, "c.txt", "C1")
        self.assertEqual(before, (os.path.getsize(full), stream_sha256(full)[0]))

    def test_duplicate_id_refused(self):
        self.add("a.txt", "1", "X")
        self.write("b.txt", "2")
        with self.assertRaises(CatalogueError):
            cat.add_record(self.root, "b.txt", "X")

    def test_duplicate_path_refused(self):
        self.add("a.txt", "1", "X")
        with self.assertRaises(CatalogueError):
            cat.add_record(self.root, "a.txt", "Y")

    def test_dotdot_refused(self):
        with self.assertRaises(CatalogueError):
            cat.resolve_inside(self.root, "../outside.txt")

    def test_absolute_and_drive_paths_refused(self):
        for bad in ("/etc/passwd", "C:/x.txt", "c:\\x.txt"):
            with self.assertRaises(CatalogueError):
                cat.resolve_inside(self.root, bad)

    def test_state_and_catalogue_refused(self):
        for bad in (".vault-state/vault.sqlite", "catalogue.json", "./catalogue.json"):
            with self.assertRaises(CatalogueError):
                cat.resolve_inside(self.root, bad)

    def test_symlink_escape_refused(self):
        outside = os.path.join(os.path.dirname(self.root), os.path.basename(self.root) + "-outside.txt")
        with open(outside, "w") as handle:
            handle.write("secret")
        try:
            os.symlink(outside, os.path.join(self.root, "link.txt"))
            with self.assertRaises(CatalogueError):
                cat.resolve_inside(self.root, "link.txt")
        finally:
            os.remove(outside)

    def _row(self, **over):
        row = {"id": "R", "lane": "", "path": "a.txt", "sha256": "0" * 64, "bytes": 1,
               "classification": "", "source_status": "", "fulltext_allowed": False}
        row.update(over)
        return row

    def test_malformed_sha_refused(self):
        for sha in ("abc", "G" * 64, "A" * 64):
            with self.assertRaises(CatalogueError):
                cat.parse_catalogue([self._row(sha256=sha)], self.root)

    def test_malformed_bytes_refused(self):
        for nbytes in (-1, "10", True, 1.5):
            with self.assertRaises(CatalogueError):
                cat.parse_catalogue([self._row(bytes=nbytes)], self.root)

    def test_non_boolean_fulltext_refused(self):
        for value in ("true", 1, None):
            with self.assertRaises(CatalogueError):
                cat.parse_catalogue([self._row(fulltext_allowed=value)], self.root)

    def test_duplicate_ids_in_file_refused(self):
        with self.assertRaises(CatalogueError):
            cat.parse_catalogue([self._row(), self._row(path="b.txt")], self.root)

    def test_object_with_rows_accepted(self):
        records = cat.parse_catalogue({"rows": [self._row()]}, self.root)
        self.assertEqual(records[0].id, "R")

    def test_stream_hash_detects_tamper(self):
        full = self.write("t.txt", "original")
        sha, size = stream_sha256(full)
        with open(full, "w") as handle:
            handle.write("0riginal")
        with self.assertRaises(IntegrityError):
            verify_file(full, sha, size, "t")
        self.assertTrue(is_sha256_hex(sha))
