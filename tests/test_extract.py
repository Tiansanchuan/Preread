import docx
import pymupdf

from app.extract import extract, find_references_start, paragraphs_from_markdown

LONG = ("Deep learning models mitigate overfitting when regularization is applied "
        "to the training data in many different settings. ") * 4


def test_markdown():
    md = "# Title\n\nFirst *para* with [a link](http://x).\nsecond line.\n\n| a | b |\n|---|---|\n\nFigure 1: A plot.\n\n## References\n\n[1] Smith."
    ps = paragraphs_from_markdown(md)
    assert [p["kind"] for p in ps] == ["heading", "text", "table", "caption", "heading", "text"]
    assert ps[1]["text"] == "First para with a link. second line."
    assert [p["id"] for p in ps] == list(range(6))
    assert find_references_start(ps) == 4


def test_txt_without_blank_lines(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("Line one here.\nLine two here.\n", encoding="utf-8")
    ps, ocr = extract(f, tmp_path / "out")
    assert not ocr and [p["text"] for p in ps] == ["Line one here.", "Line two here."]


def test_docx(tmp_path):
    d = docx.Document()
    d.add_heading("My Title", 1)
    d.add_paragraph("Hello world paragraph.")
    d.add_table(rows=1, cols=2)
    d.add_paragraph("After table.")
    f = tmp_path / "a.docx"
    d.save(f)
    ps, ocr = extract(f, tmp_path / "out")
    assert [p["kind"] for p in ps] == ["heading", "text", "table", "text"]


def _make_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 40, 545, 70), "A Study of Things", fontsize=18)
    page.insert_textbox(pymupdf.Rect(50, 80, 545, 200), LONG, fontsize=10)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    pix.clear_with(180)
    page.insert_image(pymupdf.Rect(100, 210, 400, 400), pixmap=pix)
    page.insert_textbox(pymupdf.Rect(50, 410, 545, 430), "Figure 2: A gray box.", fontsize=9)
    page.insert_textbox(pymupdf.Rect(50, 440, 545, 560), LONG, fontsize=10)
    page.insert_textbox(pymupdf.Rect(50, 600, 545, 700), "References\n[1] Smith J. et al. Journal 2020.", fontsize=10)
    doc.save(path)


def test_pdf(tmp_path):
    f = tmp_path / "p.pdf"
    _make_pdf(f)
    out = tmp_path / "out"
    ps, ocr = extract(f, out)
    assert not ocr
    assert (out / "pages" / "page-1.png").exists()
    kinds = [p["kind"] for p in ps]
    assert "figure" in kinds and "caption" in kinds
    fig = next(p for p in ps if p["kind"] == "figure")
    assert (out / fig["image"]).exists() and fig["page"] == 1
    assert any("mitigate" in p["text"] for p in ps)
    r = find_references_start(ps)
    assert r is not None and all("mitigate" not in p["text"] for p in ps[r:])


def test_scanned_pdf_and_image(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    f = tmp_path / "s.pdf"
    doc.save(f)
    ps, ocr = extract(f, tmp_path / "o1")
    assert ps == [] and ocr and (tmp_path / "o1" / "pages" / "page-1.png").exists()
    img = tmp_path / "x.png"
    pix.save(img)
    ps, ocr = extract(img, tmp_path / "o2")
    assert ocr and (tmp_path / "o2" / "pages" / "page-1.png").exists()


def test_clean_applies_nfkc():
    from app.extract import _clean
    assert _clean("𝑥")[0] == "x"
    assert _clean("ﬁnd")[0] == "find"
    ps = paragraphs_from_markdown("ﬁnd the 𝑥")
    assert ps[0]["text"] == "find the x"


def test_pdf_releases_file_handle(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Hello world. " * 10)
    f = tmp_path / "h.pdf"
    doc.save(f)
    doc.close()
    extract(f, tmp_path / "o")
    f.unlink()  # fails on Windows if the handle is still open
    assert not f.exists()
