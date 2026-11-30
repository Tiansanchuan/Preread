import re
import shutil
import unicodedata
from pathlib import Path

import pymupdf

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
TEXT_EXTS = {".txt", ".md", ".markdown"}
SUPPORTED = IMAGE_EXTS | TEXT_EXTS | {".pdf", ".docx"}

_CAPTION = re.compile(r"^(figure|fig\.|table)\s*\d+", re.I)
_REFS = re.compile(r"^\W*(?:\d+\.?\s*)?(references|bibliography)\b", re.I)
_REFS_LIST = re.compile(r"^\W*(references|bibliography)\s*(\[1\]|1\.)", re.I)
_LAYOUT_KIND = {"picture": "figure", "table": "table", "formula": "formula",
                "caption": "caption", "section-header": "heading", "title": "heading"}


_FENCE = re.compile(r"^[ \t]*(```|~~~)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
_INLINE_CODE = re.compile(r"(`+)(.+?)\1")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def _clean(s: str):
    """Strip Markdown markup. Returns (text, code_spans): [[start, end], ...] of inline `code` in text."""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^\s*#+\s*", "", s)
    s = re.sub(r"(\*\*|__)", "", s)
    s = re.sub(r"(?<!\w)[*_](\S[^*_]*?)[*_](?!\w)", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    out, spans, pos = [], [], 0
    for m in _INLINE_CODE.finditer(s):
        out.append(s[pos:m.start()])
        start = sum(map(len, out))
        out.append(m.group(2))
        spans.append([start, start + len(m.group(2))])
        pos = m.end()
    out.append(s[pos:])
    return "".join(out).replace("`", ""), spans


def _para(kind, text="", page=None, image=None):
    return {"kind": kind, "text": text, "page": page, "image": image}


def _finalize(paras):
    out = []
    for p in paras:
        if p["kind"] in ("text", "heading", "caption"):
            p["text"], code = _clean(p["text"])
            if not p["text"]:
                continue
            if code:
                p["code"] = code
            if p["kind"] == "text" and _CAPTION.match(p["text"]):
                p["kind"] = "caption"
        elif p["kind"] == "code" and not p["text"].strip():
            continue
        p["id"] = len(out)
        out.append(p)
    return out


def paragraphs_from_markdown(md: str):
    paras, md, pos = [], md.replace("\r\n", "\n"), 0
    for m in _FENCE.finditer(md):
        paras += _md_blocks(md[pos:m.start()])
        paras.append(_para("code", m.group(2).rstrip("\n")))
        pos = m.end()
    paras += _md_blocks(md[pos:])
    return _finalize(paras)


def _md_blocks(md: str):
    paras = []
    for block in re.split(r"\n\s*\n", md):
        lines = [l for l in block.strip().split("\n") if l.strip()]
        if not lines:
            continue
        if all(l.strip().startswith("|") for l in lines):
            paras.append(_para("table"))
            continue
        if re.match(r"^#{1,6}\s+", lines[0]):
            paras.append(_para("heading", lines[0]))
            lines = lines[1:]
        items = []                      # each list item is its own paragraph; other lines join
        for l in lines:
            if _LIST_ITEM.match(l) or not items:
                items.append([])
            items[-1].append(_LIST_ITEM.sub("", l) if _LIST_ITEM.match(l) else re.sub(r"^\s*>\s*", "", l))
        for item in items:
            paras.append(_para("text", " ".join(x.strip() for x in item)))
    return paras


def _text_file(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    if path.suffix.lower() == ".txt" and "\n\n" not in text:
        text = "\n\n".join(text.split("\n"))
    return paragraphs_from_markdown(text)


def _docx(path: Path):
    import docx
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    paras = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            paras.append(_para("table"))
        elif tag == "p":
            p = Paragraph(child, d)
            style = (p.style.name if p.style is not None else "").lower()
            kind = "heading" if style.startswith("heading") or style == "title" else "text"
            paras.append(_para(kind, p.text))
    return _finalize(paras)


def _pdf(path: Path, out_dir: Path):
    with pymupdf.open(str(path)) as doc:
        return _pdf_doc(doc, out_dir)


def _pdf_doc(doc, out_dir: Path):
    import pymupdf4llm

    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    chars = 0
    for i, page in enumerate(doc, 1):
        page.get_pixmap(dpi=110).save(str(pages_dir / f"page-{i}.png"))
        chars += len(page.get_text().strip())
    if chars < 50 * max(len(doc), 1):
        return [], True
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(exist_ok=True)
    paras = []
    for pno, chunk in enumerate(pymupdf4llm.to_markdown(doc, page_chunks=True), 1):
        text, page = chunk["text"], doc[pno - 1]
        for b in chunk["page_boxes"]:
            cls = b["class"]
            seg = text[b["pos"][0]:b["pos"][1]].strip()
            if cls in ("page-header", "page-footer") and len(seg) < 80:
                continue
            kind = _LAYOUT_KIND.get(cls, "text")
            if kind in ("figure", "table", "formula"):
                name = f"figures/p{pno}-{b['index']}.png"
                page.get_pixmap(dpi=150, clip=pymupdf.Rect(b["bbox"])).save(str(out_dir / name))
                paras.append(_para(kind, page=pno, image=name))
            else:
                paras.append(_para(kind, seg, page=pno))
    return _finalize(paras), False


def extract(path, out_dir):
    path, out_dir = Path(path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        (out_dir / "pages").mkdir(exist_ok=True)
        shutil.copy(path, out_dir / "pages" / f"page-1{ext}")
        return [], True
    if ext == ".pdf":
        return _pdf(path, out_dir)
    if ext == ".docx":
        return _docx(path), False
    if ext in TEXT_EXTS:
        return _text_file(path), False
    raise ValueError(f"unsupported file type: {ext}")


def find_references_start(paragraphs):
    for p in paragraphs:
        if p["kind"] not in ("heading", "text"):
            continue
        t = p["text"]
        if _REFS.match(t) and (p["kind"] == "heading" or len(t) < 40 or _REFS_LIST.match(t)):
            return p["id"]
    return None
