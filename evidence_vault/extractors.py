"""Pure standard-library extractors with exact structural locators.

Every extractor returns ``Extraction(passages, warnings, links)``. A passage
carries a human-readable ``locator`` (``sheet 2 ("Allocations") row 3``,
``p. 4 block 2``, ``footnote 1``, ``line 10-14`` ...) and a ``ref_type``.
"""

import csv
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from .errors import ExtractionError

NS = {
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
R_ID = "{%s}id" % NS["r"]

ZIP_MAX_MEMBERS = 10_000
ZIP_MAX_MEMBER_BYTES = 8 * 1024 * 1024
ZIP_MAX_TOTAL_BYTES = 32 * 1024 * 1024
OOXML_MAX_PART_BYTES = 32 * 1024 * 1024
PDFTOTEXT_TIMEOUT = 60
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".html", ".htm", ".xml", ".log"}
ARCHIVE_EXTS = {".zip", ".jar", ".docx", ".xlsx", ".pptx", ".odt", ".7z", ".rar", ".gz", ".tar", ".tgz"}
SUPPORTED = {
    ".xlsx", ".docx", ".pdf", ".zip", ".html", ".htm", ".csv", ".tsv",
    ".json", ".jsonl", ".md", ".markdown", ".txt",
}


@dataclass
class Passage:
    locator: str
    ref_type: str
    text: str
    links: list = field(default_factory=list)

    def to_dict(self):
        return {"locator": self.locator, "ref_type": self.ref_type, "text": self.text, "links": self.links}


@dataclass
class Extraction:
    passages: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self):
        return {"passages": [p.to_dict() for p in self.passages], "warnings": list(self.warnings)}

    @classmethod
    def from_dict(cls, data):
        return cls([Passage(**p) for p in data["passages"]], list(data["warnings"]))

    def full_text(self):
        return "\n".join(p.text for p in self.passages)

    def all_links(self):
        out = []
        for p in self.passages:
            for link in p.links:
                if link not in out:
                    out.append(link)
        return out


def _decode(data, warnings, label="file"):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        warnings.append(f"utf8_replacement: {label} contained invalid UTF-8; replacement characters inserted")
        return data.decode("utf-8", errors="replace")


def _clean(text):
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


# --------------------------------------------------------------------------- text / markdown

def extract_text_bytes(data, label="file"):
    warnings = []
    text = _decode(data, warnings, label)
    passages = []
    lines = text.splitlines()
    start = None
    buf = []
    for number, line in enumerate(lines, start=1):
        if line.strip():
            if start is None:
                start = number
            buf.append(line)
        elif buf:
            passages.append(_line_passage(start, number - 1, buf))
            start, buf = None, []
    if buf:
        passages.append(_line_passage(start, len(lines), buf))
    return Extraction(passages, warnings)


def _line_passage(first, last, buf):
    text = "\n".join(buf)
    return Passage(f"line {first}-{last}", "line", text, find_urls(text))


URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\}»”]+", re.IGNORECASE)


def find_urls(text):
    out = []
    for match in URL_RE.findall(text or ""):
        url = match.rstrip(".,;:!?")
        if url not in out:
            out.append(url)
    return out


# --------------------------------------------------------------------------- csv / tsv

def extract_delimited_bytes(data, delimiter=",", label="file"):
    warnings = []
    text = _decode(data, warnings, label)
    passages = []
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for number, row in enumerate(reader, start=1):
        if not any(cell.strip() for cell in row):
            continue
        joined = " | ".join(cell.strip() for cell in row)
        passages.append(Passage(f"row {number}", "row", joined, find_urls(joined)))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- json / jsonl

def _walk_json(value, path, out):
    if isinstance(value, dict):
        for key, child in value.items():
            _walk_json(child, f"{path}.{key}", out)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_json(child, f"{path}[{index}]", out)
    elif value is not None:
        out.append((path, value if isinstance(value, str) else json.dumps(value)))


def extract_json_bytes(data, label="file"):
    warnings = []
    text = _decode(data, warnings, label)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"invalid JSON: {exc}") from exc
    leaves = []
    _walk_json(value, "$", leaves)
    passages = [Passage(path, "json_path", str(v), find_urls(str(v))) for path, v in leaves if str(v).strip()]
    return Extraction(passages, warnings)


def extract_jsonl_bytes(data, label="file"):
    warnings = []
    text = _decode(data, warnings, label)
    passages = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            warnings.append(f"invalid_json_line: line {number}")
            continue
        leaves = []
        _walk_json(value, "$", leaves)
        for path, v in leaves:
            if str(v).strip():
                passages.append(Passage(f"line {number} {path}", "json_path", str(v), find_urls(str(v))))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- html

class _HTMLCollector(HTMLParser):
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th",
             "blockquote", "section", "article", "pre", "br", "dd", "dt", "caption", "title"}
    SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.buf = []
        self.links = []
        self.skip_depth = 0

    def _flush(self):
        text = _clean("".join(self.buf))
        if text:
            self.blocks.append((text, self.links))
        self.buf, self.links = [], []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
            return
        if tag in self.BLOCK:
            self._flush()
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.lower().startswith(("http://", "https://")) and href not in self.links:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if tag in self.BLOCK:
            self._flush()

    def handle_data(self, data):
        if not self.skip_depth:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def html_blocks(text):
    parser = _HTMLCollector()
    parser.feed(text)
    parser.close()
    return parser.blocks


def extract_html_bytes(data, label="file"):
    warnings = []
    text = _decode(data, warnings, label)
    passages = []
    for number, (block, links) in enumerate(html_blocks(text), start=1):
        all_links = list(links)
        for url in find_urls(block):
            if url not in all_links:
                all_links.append(url)
        passages.append(Passage(f"block {number}", "block", block, all_links))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- OOXML helpers

def _read_part(archive, name, required=True):
    try:
        info = archive.getinfo(name)
    except KeyError:
        if required:
            raise ExtractionError(f"missing OOXML part: {name}")
        return None
    if info.file_size > OOXML_MAX_PART_BYTES:
        raise ExtractionError(f"OOXML part too large: {name}")
    with archive.open(info) as handle:
        data = handle.read(OOXML_MAX_PART_BYTES + 1)
    if len(data) > OOXML_MAX_PART_BYTES:
        raise ExtractionError(f"OOXML part too large: {name}")
    return data


def _xml(data, name):
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ExtractionError(f"malformed XML in {name}: {exc}") from exc


def _rels(archive, name):
    data = _read_part(archive, name, required=False)
    out = {}
    if data is None:
        return out
    for rel in _xml(data, name).findall("rel:Relationship", NS):
        out[rel.get("Id")] = (rel.get("Target", ""), rel.get("TargetMode", ""), rel.get("Type", ""))
    return out


def _open_zip_bytes(data):
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtractionError(f"not a valid ZIP/OOXML container: {exc}") from exc


# --------------------------------------------------------------------------- xlsx

def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref or "")
    if not letters:
        return 0
    value = 0
    for ch in letters.group(0):
        value = value * 26 + (ord(ch) - 64)
    return value


def extract_xlsx_bytes(data, label="file"):
    archive = _open_zip_bytes(data)
    workbook = _xml(_read_part(archive, "xl/workbook.xml"), "xl/workbook.xml")
    rels = _rels(archive, "xl/_rels/workbook.xml.rels")
    shared = []
    sst = _read_part(archive, "xl/sharedStrings.xml", required=False)
    if sst is not None:
        for si in _xml(sst, "xl/sharedStrings.xml").findall("s:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["s"])))
    passages, warnings = [], []
    sheets = workbook.find("s:sheets", NS)
    for number, sheet in enumerate(sheets if sheets is not None else [], start=1):
        name = sheet.get("name", f"Sheet{number}")
        target = rels.get(sheet.get(R_ID), ("", "", ""))[0]
        if not target:
            warnings.append(f"sheet {number} ({name!r}) has no relationship target")
            continue
        target = target.lstrip("/")
        part = target if target.startswith("xl/") else "xl/" + target
        sheet_xml = _xml(_read_part(archive, part), part)
        for row in sheet_xml.iter("{%s}row" % NS["s"]):
            rnum = row.get("r")
            cells = []
            for cell in row.findall("s:c", NS):
                ctype = cell.get("t", "n")
                value = cell.find("s:v", NS)
                if ctype == "s" and value is not None:
                    try:
                        text = shared[int(value.text)]
                    except (ValueError, IndexError):
                        text = ""
                        warnings.append(f"bad shared string index in {name} {cell.get('r')}")
                elif ctype == "inlineStr":
                    text = "".join(t.text or "" for t in cell.iter("{%s}t" % NS["s"]))
                else:
                    text = value.text if value is not None and value.text else ""
                if text.strip():
                    cells.append((_col_index(cell.get("r")), text.strip()))
            if cells:
                cells.sort()
                joined = " | ".join(c[1] for c in cells)
                passages.append(Passage(f'sheet {number} ("{name}") row {rnum}', "sheet", joined, find_urls(joined)))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- docx

def _paragraph_text_and_links(paragraph, rels):
    parts, links = [], []
    for node in paragraph.iter():
        tag = node.tag
        if tag == "{%s}t" % NS["w"]:
            parts.append(node.text or "")
        elif tag == "{%s}tab" % NS["w"]:
            parts.append("\t")
        elif tag in ("{%s}br" % NS["w"], "{%s}cr" % NS["w"]):
            parts.append("\n")
        elif tag == "{%s}hyperlink" % NS["w"]:
            rid = node.get(R_ID)
            if rid and rid in rels:
                target, mode, _ = rels[rid]
                if mode == "External" and target and target not in links:
                    links.append(target)
        elif tag == "{%s}instrText" % NS["w"]:
            match = re.search(r'HYPERLINK\s+"([^"]+)"', node.text or "")
            if match and match.group(1) not in links:
                links.append(match.group(1))
    text = "".join(parts).strip()
    for url in find_urls(text):
        if url not in links:
            links.append(url)
    return text, links


def extract_docx_bytes(data, label="file"):
    archive = _open_zip_bytes(data)
    doc = _xml(_read_part(archive, "word/document.xml"), "word/document.xml")
    rels = _rels(archive, "word/_rels/document.xml.rels")
    passages, warnings = [], []
    body = doc.find("w:body", NS)
    para_no = table_no = 0
    for child in body if body is not None else []:
        if child.tag == "{%s}p" % NS["w"]:
            para_no += 1
            text, links = _paragraph_text_and_links(child, rels)
            if text:
                passages.append(Passage(f"para {para_no}", "para", text, links))
        elif child.tag == "{%s}tbl" % NS["w"]:
            table_no += 1
            for r_no, row in enumerate(child.findall("w:tr", NS), start=1):
                for c_no, cell in enumerate(row.findall("w:tc", NS), start=1):
                    texts, links = [], []
                    for para in cell.findall("w:p", NS):
                        t, l = _paragraph_text_and_links(para, rels)
                        if t:
                            texts.append(t)
                        links.extend(x for x in l if x not in links)
                    if texts:
                        passages.append(Passage(f"table {table_no} row {r_no} col {c_no}", "table_cell", "\n".join(texts), links))
    for part, kind in (("word/footnotes.xml", "footnote"), ("word/endnotes.xml", "endnote")):
        raw = _read_part(archive, part, required=False)
        if raw is None:
            continue
        part_rels = _rels(archive, part.replace("word/", "word/_rels/") + ".rels")
        merged = dict(rels)
        merged.update(part_rels)
        for note in _xml(raw, part).findall(f"w:{kind}", NS):
            if note.get("{%s}type" % NS["w"]) in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            nid = note.get("{%s}id" % NS["w"])
            texts, links = [], []
            for para in note.findall("w:p", NS):
                t, l = _paragraph_text_and_links(para, merged)
                if t:
                    texts.append(t)
                links.extend(x for x in l if x not in links)
            if texts:
                passages.append(Passage(f"{kind} {nid}", kind, "\n".join(texts), links))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- pdf

def pdftotext_available():
    if os.environ.get("EVIDENCE_VAULT_NO_PDFTOTEXT") == "1":
        return False
    return shutil.which("pdftotext") is not None


def _pages_to_passages(pages):
    passages = []
    for page_no, page_text in enumerate(pages, start=1):
        blocks = [b.strip() for b in re.split(r"\n\s*\n", page_text) if b.strip()]
        for block_no, block in enumerate(blocks, start=1):
            text = re.sub(r"[ \t]+", " ", block)
            passages.append(Passage(f"p. {page_no} block {block_no}", "page", text, find_urls(text)))
    return passages


def extract_pdf_path(path):
    if pdftotext_available():
        try:
            proc = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", "-layout", path, "-"],
                capture_output=True, timeout=PDFTOTEXT_TIMEOUT, check=False,
            )
        except subprocess.TimeoutExpired:
            proc = None
        if proc is not None and proc.returncode == 0:
            warnings = []
            text = _decode(proc.stdout, warnings, "pdftotext output")
            pages = text.split("\f")
            if pages and not pages[-1].strip():
                pages = pages[:-1]
            extraction = Extraction(_pages_to_passages(pages), warnings + ["engine: pdftotext"])
            if extraction.passages:
                return extraction
    with open(path, "rb") as handle:
        data = handle.read()
    extraction = extract_pdf_bytes(data)
    extraction.warnings.append("engine: stdlib content-stream reader")
    return extraction


_OBJ_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj", re.S)
_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.S)


def _pdf_objects(data):
    objects = {}
    order = []
    for match in _OBJ_RE.finditer(data):
        num = int(match.group(1))
        body = match.group(3)
        stream = None
        sm = _STREAM_RE.search(body)
        if sm:
            stream = sm.group(1)
            head = body[: sm.start()]
        else:
            head = body
        objects[num] = (head, stream)
        order.append(num)
    return objects, order


def _decode_stream(head, stream):
    if stream is None:
        return b""
    if b"/FlateDecode" in head:
        try:
            return zlib.decompress(stream)
        except zlib.error:
            try:
                return zlib.decompressobj().decompress(stream)
            except zlib.error:
                return b""
    return stream


def _pdf_string(raw):
    out = bytearray()
    i = 0
    escapes = {b"n": 10, b"r": 13, b"t": 9, b"b": 8, b"f": 12, b"(": 40, b")": 41, b"\\": 92}
    while i < len(raw):
        ch = raw[i:i + 1]
        if ch == b"\\" and i + 1 < len(raw):
            nxt = raw[i + 1:i + 2]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            octal = re.match(rb"[0-7]{1,3}", raw[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8) & 0xFF)
                i += 1 + len(octal.group(0))
                continue
            if nxt in (b"\n", b"\r"):
                i += 2
                continue
            i += 1
            continue
        out.append(raw[i])
        i += 1
    if out.startswith(b"\xfe\xff"):
        return out[2:].decode("utf-16-be", errors="replace")
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1")


_STR_TOKEN = re.compile(rb"\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>", re.S)


def _string_tokens(segment):
    texts = []
    for tok in _STR_TOKEN.finditer(segment):
        raw = tok.group(0)
        if raw.startswith(b"("):
            texts.append(_pdf_string(raw[1:-1]))
        else:
            hexdata = re.sub(rb"\s", b"", raw[1:-1])
            if len(hexdata) % 2:
                hexdata += b"0"
            try:
                b = bytes.fromhex(hexdata.decode())
            except ValueError:
                continue
            texts.append(b[2:].decode("utf-16-be", errors="replace") if b.startswith(b"\xfe\xff") else b.decode("latin-1"))
    return texts


def _content_blocks(content):
    blocks = []
    for bt in re.finditer(rb"\bBT\b(.*?)\bET\b", content, re.S):
        body = bt.group(1)
        pieces = []
        for op in re.finditer(rb"(\[(?:[^\]\\]|\\.)*\]|\((?:\\.|[^\\])*?\)|<[0-9A-Fa-f\s]*>)\s*(Tj|TJ|'|\")|\b(T\*|Td|TD)\b", body, re.S):
            if op.group(3):
                if pieces and not pieces[-1].endswith("\n"):
                    pieces.append("\n")
                continue
            pieces.append("".join(_string_tokens(op.group(1))))
        text = "".join(pieces).strip()
        if text:
            blocks.append(text)
    return blocks


def extract_pdf_bytes(data):
    if not data.startswith(b"%PDF"):
        raise ExtractionError("not a PDF file")
    objects, order = _pdf_objects(data)
    page_ids = [n for n in order if re.search(rb"/Type\s*/Page(?![a-zA-Z])", objects[n][0])]
    kids_order = []
    for n in order:
        head = objects[n][0]
        if re.search(rb"/Type\s*/Pages\b", head):
            kids = re.search(rb"/Kids\s*\[(.*?)\]", head, re.S)
            if kids:
                kids_order.extend(int(k) for k in re.findall(rb"(\d+)\s+\d+\s+R", kids.group(1)))
    if kids_order and set(page_ids) <= set(kids_order) | set():
        page_ids = [k for k in kids_order if k in page_ids]
    passages = []
    for page_no, pid in enumerate(page_ids, start=1):
        head = objects[pid][0]
        refs = []
        contents = re.search(rb"/Contents\s*(\[(.*?)\]|(\d+)\s+\d+\s+R)", head, re.S)
        if contents:
            if contents.group(2) is not None:
                refs = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", contents.group(2))]
            else:
                refs = [int(contents.group(3))]
        content = b"\n".join(_decode_stream(*objects[r]) for r in refs if r in objects)
        for block_no, block in enumerate(_content_blocks(content), start=1):
            passages.append(Passage(f"p. {page_no} block {block_no}", "page", block, find_urls(block)))
    warnings = [] if passages else ["no extractable text found by stdlib PDF reader"]
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- zip (in-memory preview)

def unsafe_member_reason(name):
    norm = name.replace("\\", "/")
    if norm.startswith("/"):
        return "absolute path"
    if re.match(r"^[A-Za-z]:", norm):
        return "Windows drive path"
    if any(part == ".." for part in norm.split("/")):
        return "path traversal (..)"
    if "\\" in name:
        return "backslash separator"
    return None


def extract_zip_bytes(data, label="file"):
    archive = _open_zip_bytes(data)
    infos = archive.infolist()
    warnings, passages = [], []
    if len(infos) > ZIP_MAX_MEMBERS:
        raise ExtractionError(f"archive has {len(infos)} members (limit {ZIP_MAX_MEMBERS})")
    seen = set()
    total = 0
    for info in infos:
        name = info.filename
        if info.is_dir():
            continue
        reason = unsafe_member_reason(name)
        if name in seen:
            reason = "duplicate member name"
        seen.add(name)
        if reason:
            warnings.append(f"refused member {name!r}: {reason}")
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext in ARCHIVE_EXTS:
            warnings.append(f"nested archive not opened: {name!r}")
            continue
        if ext not in TEXT_EXTS:
            passages.append(Passage(f'zip member "{name}"', "zip_member", f"[binary member, {info.file_size} bytes]", []))
            continue
        if info.file_size > ZIP_MAX_MEMBER_BYTES:
            warnings.append(f"oversize member skipped: {name!r} ({info.file_size} bytes, limit {ZIP_MAX_MEMBER_BYTES})")
            continue
        if total + info.file_size > ZIP_MAX_TOTAL_BYTES:
            warnings.append(f"aggregate preview limit reached at {name!r}; remaining members skipped")
            break
        with archive.open(info) as handle:
            raw = handle.read(ZIP_MAX_MEMBER_BYTES + 1)
        if len(raw) > ZIP_MAX_MEMBER_BYTES:
            warnings.append(f"oversize member skipped after bounded read: {name!r}")
            continue
        total += len(raw)
        inner = extract_text_bytes(raw, label=name)
        warnings.extend(inner.warnings)
        for p in inner.passages:
            passages.append(Passage(f'zip member "{name}" {p.locator}', "zip_member", p.text, p.links))
    return Extraction(passages, warnings)


# --------------------------------------------------------------------------- dispatch

def is_supported(path):
    return os.path.splitext(path)[1].lower() in SUPPORTED


def extract_path(path):
    """Extract passages from a file on disk (read-only)."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED:
        raise ExtractionError(f"unsupported format: {ext or '(none)'}")
    if ext == ".pdf":
        return extract_pdf_path(path)
    with open(path, "rb") as handle:
        data = handle.read()
    return extract_bytes(data, ext, label=os.path.basename(path))


def extract_bytes(data, ext, label="file"):
    ext = ext.lower()
    if ext == ".xlsx":
        return extract_xlsx_bytes(data, label)
    if ext == ".docx":
        return extract_docx_bytes(data, label)
    if ext == ".pdf":
        return extract_pdf_bytes(data)
    if ext == ".zip":
        return extract_zip_bytes(data, label)
    if ext in (".html", ".htm"):
        return extract_html_bytes(data, label)
    if ext == ".csv":
        return extract_delimited_bytes(data, ",", label)
    if ext == ".tsv":
        return extract_delimited_bytes(data, "\t", label)
    if ext == ".json":
        return extract_json_bytes(data, label)
    if ext == ".jsonl":
        return extract_jsonl_bytes(data, label)
    if ext in (".md", ".markdown", ".txt"):
        return extract_text_bytes(data, label)
    raise ExtractionError(f"unsupported format: {ext}")
