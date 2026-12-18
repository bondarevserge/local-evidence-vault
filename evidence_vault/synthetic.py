"""Builders for small synthetic fixtures (xlsx, docx, pdf, zip) using only the
standard library. Used by the test-suite and the benchmark; no real documents
are shipped with the repository."""

import io
import zipfile
import zlib
from xml.sax.saxutils import escape

CT_XLSX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
</Types>"""


def build_xlsx(sheets, use_shared_strings=True):
    """``sheets`` is a list of (name, rows); rows are lists of cell values."""
    shared, index = [], {}

    def sst(value):
        if value not in index:
            index[value] = len(shared)
            shared.append(value)
        return index[value]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT_XLSX)
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        sheet_entries, rels = [], []
        for n, (name, rows) in enumerate(sheets, start=1):
            sheet_entries.append(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{n}" r:id="rId{n}"/>')
            rels.append(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{n}.xml"/>')
            row_xml = []
            for r, row in enumerate(rows, start=1):
                cells = []
                for c, value in enumerate(row):
                    ref = f"{chr(65 + c)}{r}"
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                    elif use_shared_strings:
                        cells.append(f'<c r="{ref}" t="s"><v>{sst(str(value))}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
                row_xml.append(f'<row r="{r}">{"".join(cells)}</row>')
            z.writestr(f"xl/worksheets/sheet{n}.xml",
                       '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                       f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   f'<sheets>{"".join(sheet_entries)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(rels) + "</Relationships>")
        if use_shared_strings:
            z.writestr("xl/sharedStrings.xml",
                       '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                       + "".join(f"<si><t>{escape(s)}</t></si>" for s in shared) + "</sst>")
    return buf.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _run(text):
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def build_docx(paragraphs, table=None, footnotes=None, endnotes=None, links=None):
    """paragraphs: list of str or (text, url) for a hyperlinked paragraph.
    table: list of rows (list of str). footnotes/endnotes: dict id -> text or (text, url)."""
    rels, rid = [], [0]

    def link_rel(url):
        rid[0] += 1
        rels.append(f'<Relationship Id="rIdL{rid[0]}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{escape(url)}" TargetMode="External"/>')
        return f"rIdL{rid[0]}"

    def para(item):
        if isinstance(item, tuple):
            text, url = item
            return f'<w:p><w:hyperlink r:id="{link_rel(url)}">{_run(text)}</w:hyperlink></w:p>'
        return f"<w:p>{_run(item)}</w:p>"

    body = [para(p) for p in paragraphs]
    if table:
        rows = "".join("<w:tr>" + "".join(f"<w:tc><w:p>{_run(c)}</w:p></w:tc>" for c in row) + "</w:tr>" for row in table)
        body.append(f"<w:tbl>{rows}</w:tbl>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{"".join(body)}</w:body></w:document>')
        for part, kind, notes in (("word/footnotes.xml", "footnote", footnotes), ("word/endnotes.xml", "endnote", endnotes)):
            if not notes:
                continue
            items = [f'<w:{kind} w:type="separator" w:id="-1"><w:p>{_run("---")}</w:p></w:{kind}>']
            for nid, value in notes.items():
                items.append(f'<w:{kind} w:id="{nid}">{para(value)}</w:{kind}>')
            z.writestr(part, f'<?xml version="1.0"?><w:{kind}s {W}>{"".join(items)}</w:{kind}s>')
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(rels) + "</Relationships>")
    return buf.getvalue()


def _pdf_escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages, compress=True):
    """pages: list of pages; each page is a list of text blocks (each block one BT..ET)."""
    objects = []

    def add(body):
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids, pages_id = [], len(objects) + 1 + 2 * len(pages)
    for blocks in pages:
        ops, y = [], 760
        for block in blocks:
            ops.append(f"BT /F1 11 Tf 50 {y} Td ({_pdf_escape(block)}) Tj ET")
            y -= 40
        stream = "\n".join(ops).encode("latin-1", errors="replace")
        if compress:
            data = zlib.compress(stream)
            content = add(b"<< /Length " + str(len(data)).encode() + b" /Filter /FlateDecode >>\nstream\n" + data + b"\nendstream")
        else:
            content = add(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        page_ids.append(add(f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
                            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()))
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def build_zip(members):
    """members: list of (name, bytes_or_str). Duplicate and unsafe names are written as given."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            with __import__("warnings").catch_warnings():
                __import__("warnings").simplefilter("ignore")
                z.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buf.getvalue()


# --------------------------------------------------------------------------- synthetic AI chat exports

def chatgpt_export(turns, model_slug="gpt-synthetic", conv_id="conv-1"):
    """turns: list of (role, text). Returns a ChatGPT-style conversations.json object (list)."""
    mapping, parent = {"root": {"id": "root", "parent": None, "message": None, "children": []}}, "root"
    for n, (role, text) in enumerate(turns, start=1):
        node = f"n{n}"
        meta = {"model_slug": model_slug} if role == "assistant" else {}
        mapping[node] = {"id": node, "parent": parent, "children": [],
                         "message": {"author": {"role": role}, "content": {"content_type": "text", "parts": [text]},
                                     "create_time": 1700000000 + n, "metadata": meta}}
        mapping[parent]["children"].append(node)
        parent = node
    return [{"id": conv_id, "title": "synthetic", "current_node": parent, "mapping": mapping}]


def claude_ai_export(turns, conv_id="claude-conv-1"):
    msgs = [{"sender": "human" if role == "user" else "assistant", "text": text,
             "created_at": f"2024-01-01T00:00:{n:02d}Z"} for n, (role, text) in enumerate(turns)]
    return [{"uuid": conv_id, "name": "synthetic", "created_at": "2024-01-01T00:00:00Z", "chat_messages": msgs}]


def claude_markdown(turns):
    return "\n\n".join(f"**{'Human' if role == 'user' else 'Assistant'}:** {text}" for role, text in turns) + "\n"


def claude_code_jsonl(turns, session="cc-session-1", model="claude-synthetic"):
    lines = []
    for role, text in turns:
        msg = {"role": role, "content": [{"type": "text", "text": text}] if role == "assistant" else text}
        if role == "assistant":
            msg["model"] = model
        lines.append({"type": role, "sessionId": session, "message": msg})
    return "\n".join(_json(l) for l in lines) + "\n"


def codex_jsonl(turns, session="codex-session-1", model="codex-synthetic"):
    lines = [{"type": "session_meta", "payload": {"id": session}},
             {"type": "turn_context", "payload": {"type": "turn_context", "model": model}}]
    for role, text in turns:
        kind = "output_text" if role == "assistant" else "input_text"
        lines.append({"type": "response_item", "payload": {"type": "message", "role": role,
                                                             "content": [{"type": kind, "text": text}]}})
    return "\n".join(_json(l) for l in lines) + "\n"


def _json(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)
