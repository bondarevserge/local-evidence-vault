"""Catalogue loading, validation and the immutable-source policy.

``<root>/catalogue.json`` holds either a JSON array of records or an object
``{"rows": [...]}``. Each record::

    {"id": "E1", "lane": "research", "path": "originals/report.docx",
     "sha256": "<64 lowercase hex>", "bytes": 12345,
     "classification": "report", "source_status": "verified",
     "fulltext_allowed": false}

``fulltext_allowed`` defaults to ``false``: body text of a record is indexed
only when it is literally ``true``.
"""

import json
import os
from dataclasses import dataclass, field

from .errors import CatalogueError
from .hashing import is_sha256_hex, stream_sha256, verify_file

STATE_DIR = ".vault-state"
CATALOGUE_NAME = "catalogue.json"
REQUIRED = ("id", "path", "sha256", "bytes")


@dataclass
class Record:
    id: str
    path: str
    sha256: str
    bytes: int
    lane: str = ""
    classification: str = ""
    source_status: str = ""
    fulltext_allowed: bool = False
    extra: dict = field(default_factory=dict)

    def to_dict(self):
        data = {
            "id": self.id,
            "lane": self.lane,
            "path": self.path,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "classification": self.classification,
            "source_status": self.source_status,
            "fulltext_allowed": self.fulltext_allowed,
        }
        data.update(self.extra)
        return data


def state_dir(root):
    return os.path.join(root, STATE_DIR)


def catalogue_path(root):
    return os.path.join(root, CATALOGUE_NAME)


def resolve_inside(root, rel_path):
    """Resolve ``rel_path`` under ``root``; refuse escapes and state files.

    Refuses absolute paths, ``..`` components, symlinks that resolve outside
    the root, anything under ``.vault-state/`` and ``catalogue.json`` itself.
    """
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise CatalogueError("path must be a non-empty string")
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
        raise CatalogueError(f"absolute paths are not allowed: {rel_path!r}")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise CatalogueError(f"path escapes the vault root: {rel_path!r}")
    if not parts:
        raise CatalogueError(f"empty path: {rel_path!r}")
    if parts[0] == STATE_DIR:
        raise CatalogueError(f"cannot catalogue vault state: {rel_path!r}")
    if parts == [CATALOGUE_NAME]:
        raise CatalogueError("cannot catalogue catalogue.json itself")
    real_root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(real_root, *parts))
    if full != real_root and not full.startswith(real_root + os.sep):
        raise CatalogueError(f"path resolves outside the vault root: {rel_path!r}")
    rel_real = os.path.relpath(full, real_root).replace(os.sep, "/")
    if rel_real.split("/")[0] == STATE_DIR or rel_real == CATALOGUE_NAME:
        raise CatalogueError(f"path resolves into vault state: {rel_path!r}")
    return full


def _validate_row(row, index):
    if not isinstance(row, dict):
        raise CatalogueError(f"row {index}: record must be an object")
    for key in REQUIRED:
        if key not in row:
            raise CatalogueError(f"row {index}: missing field {key!r}")
    rid = row["id"]
    if not isinstance(rid, str) or not rid.strip():
        raise CatalogueError(f"row {index}: id must be a non-empty string")
    if not is_sha256_hex(row["sha256"]):
        raise CatalogueError(f"record {rid}: sha256 must be 64 lowercase hex characters")
    nbytes = row["bytes"]
    if isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes < 0:
        raise CatalogueError(f"record {rid}: bytes must be a non-negative integer")
    allowed = row.get("fulltext_allowed", False)
    if not isinstance(allowed, bool):
        raise CatalogueError(f"record {rid}: fulltext_allowed must be a JSON boolean")
    for key in ("lane", "classification", "source_status"):
        if key in row and not isinstance(row[key], str):
            raise CatalogueError(f"record {rid}: {key} must be a string")
    known = {"id", "lane", "path", "sha256", "bytes", "classification", "source_status", "fulltext_allowed"}
    return Record(
        id=rid,
        path=row["path"],
        sha256=row["sha256"],
        bytes=nbytes,
        lane=row.get("lane", ""),
        classification=row.get("classification", ""),
        source_status=row.get("source_status", ""),
        fulltext_allowed=allowed,
        extra={k: v for k, v in row.items() if k not in known},
    )


def parse_catalogue(data, root):
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise CatalogueError('catalogue must be an array or {"rows": [...]}')
    records = []
    seen_ids = set()
    seen_paths = set()
    for index, row in enumerate(rows):
        record = _validate_row(row, index)
        if record.id in seen_ids:
            raise CatalogueError(f"duplicate id: {record.id}")
        seen_ids.add(record.id)
        full = resolve_inside(root, record.path)
        if full in seen_paths:
            raise CatalogueError(f"record {record.id}: path catalogued twice: {record.path}")
        seen_paths.add(full)
        records.append(record)
    return records


def load_catalogue(root):
    path = catalogue_path(root)
    if not os.path.isfile(path):
        raise CatalogueError("catalogue.json not found (run: python3 -m evidence_vault init ROOT)")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise CatalogueError(f"catalogue.json is not valid JSON: {exc}") from exc
    return parse_catalogue(data, root)


def records_by_id(root):
    return {r.id: r for r in load_catalogue(root)}


def source_path(root, record):
    return resolve_inside(root, record.path)


def verify_record(root, record):
    """Re-verify a record's file; raises IntegrityError on mismatch."""
    return verify_file(source_path(root, record), record.sha256, record.bytes, label=record.id)


def init_vault(root):
    os.makedirs(root, exist_ok=True)
    os.makedirs(os.path.join(state_dir(root), "cache"), exist_ok=True)
    path = catalogue_path(root)
    created = False
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("[]\n")
        created = True
    return {"root": os.path.abspath(root), "catalogue_created": created}


def _write_catalogue(root, rows, original):
    payload = {"rows": rows} if isinstance(original, dict) else rows
    tmp = catalogue_path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, catalogue_path(root))


def add_record(root, rel_path, record_id, lane="", classification="", source_status="unreviewed",
               fulltext_allowed=False):
    """Hash a file and append a record. Writes only catalogue.json; never touches the source."""
    full = resolve_inside(root, rel_path)
    if not os.path.isfile(full):
        raise CatalogueError(f"not a file: {rel_path}")
    with open(catalogue_path(root), "r", encoding="utf-8") as handle:
        original = json.load(handle)
    existing = parse_catalogue(original, root)
    if any(r.id == record_id for r in existing):
        raise CatalogueError(f"duplicate id: {record_id}")
    if any(resolve_inside(root, r.path) == full for r in existing):
        raise CatalogueError(f"path already catalogued: {rel_path}")
    sha, size = stream_sha256(full)
    row = {
        "id": record_id,
        "lane": lane,
        "path": rel_path.replace("\\", "/"),
        "sha256": sha,
        "bytes": size,
        "classification": classification,
        "source_status": source_status,
        "fulltext_allowed": bool(fulltext_allowed),
    }
    rows = original.get("rows") if isinstance(original, dict) else original
    rows = list(rows) + [row]
    parse_catalogue(rows, root)
    _write_catalogue(root, rows, original)
    return row
