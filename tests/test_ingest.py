import zlib
from pathlib import Path

import pytest

from src.ingest import (
    PaperBundle,
    PdfDoc,
    _png,
    bundle_to_text,
    discover_papers,
    index_file,
    ingest_paper,
)

DATA = Path(__file__).resolve().parents[1] / "data"


def test_discover_skips_supplements(tmp_path):
    a = tmp_path / "col" / "01_a"
    (a / "supplements").mkdir(parents=True)
    (a / "paper.pdf").write_bytes(b"%PDF")
    (a / "supplements" / "s.pdf").write_bytes(b"%PDF")
    (tmp_path / "col" / "notes").mkdir()
    assert discover_papers(tmp_path) == [a]


def test_index_csv_numbered(tmp_path):
    f = tmp_path / "data" / "t.csv"
    f.parent.mkdir()
    f.write_text("a,b\n1,2\n")
    df = index_file(f, tmp_path)
    assert df.rel_path == "data/t.csv" and df.readable
    assert "    2| 1,2" in df.text
    assert "2 columnas" in df.note


def test_index_unreadable_formats(tmp_path):
    for name in ("x.xls", "x.rda"):
        (tmp_path / name).write_bytes(b"\x00\x01")
        df = index_file(tmp_path / name, tmp_path)
        assert not df.readable and df.note


def test_png_encoder_roundtrip():
    png = _png(bytes([255, 0, 0] * 4), 2, 2)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    idat_start = png.index(b"IDAT") + 4
    length = int.from_bytes(png[idat_start - 8 : idat_start - 4], "big")
    raw = zlib.decompress(png[idat_start : idat_start + length])
    assert raw == (b"\x00" + bytes([255, 0, 0] * 2)) * 2


def test_bundle_text_has_page_markers():
    b = PaperBundle("p", Path("."), "readme", [PdfDoc("paper.pdf", ["uno", ""])], [])
    txt = bundle_to_text(b)
    assert "[PAGE 1]\nuno" in txt and "[PAGE 2]" in txt
    assert b.page_text("paper.pdf", 1) == "uno"
    assert b.page_text("paper.pdf", 3) is None


@pytest.mark.skipif(not DATA.exists(), reason="data/ no disponible")
def test_real_paper_ingest():
    papers = discover_papers(DATA)
    assert len(papers) >= 1
    b = ingest_paper(papers[0], render=False)
    assert b.main_pdf is not None and len(b.main_pdf.pages) > 0
    assert any(len(t) > 500 for t in b.main_pdf.pages)


def test_full_file_text_reads_whole_file_and_blocks_escape(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("a\n" + "\n".join(str(i) for i in range(500)))
    b = PaperBundle("p", tmp_path, "", [], [])
    assert "499" in b.full_file_text("data/t.csv")
    assert b.full_file_text("../etc/passwd") is None
    assert b.full_file_text("data/nada.csv") is None


def test_full_file_text_xlsx_sheet(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.title = "S1"
    wb.active.append(["gene", "p"])
    wb.create_sheet("S2").append(["TP53", 0.01])
    wb.save(tmp_path / "x.xlsx")
    b = PaperBundle("p", tmp_path, "", [], [])
    assert "TP53" in b.full_file_text("x.xlsx", "hoja 'S2', fila 1")
    assert "gene" not in b.full_file_text("x.xlsx", "hoja 'S2', fila 1")
    assert "gene" in b.full_file_text("x.xlsx", "")


def test_excel_cells_truncation_marker_is_explicit():
    from src.ingest import MAX_CELL_CHARS, _cell

    long = "x" * (MAX_CELL_CHARS + 50)
    assert _cell(long).endswith(" [truncado]") and "…" not in _cell(long)
    assert _cell("corto") == "corto"
