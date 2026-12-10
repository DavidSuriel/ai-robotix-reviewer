"""Ingesta de una carpeta de artículo: PDFs por página, figuras renderizadas y datos indexados.

- Texto de PDF con `pypdf`, página a página, con *fallback* a `pypdfium2` si `pypdf` falla.
- Solo se renderizan (pypdfium2) las páginas con figuras o casi sin texto.
- Tablas/código/README se indexan como texto con números de línea para poder citar.
"""

from __future__ import annotations

import csv
import logging
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import pypdf
import pypdfium2 as pdfium

from src.core.exclusion import is_excluded, redact_readme

logging.getLogger("pypdf").setLevel(logging.ERROR)

LOW_TEXT_CHARS = 200
MAX_RENDERS_PER_PAPER = 6
RENDER_SCALE = 1.4  # ~100 dpi
MAX_TEXT_FILE_CHARS = 12_000
MAX_TABLE_ROWS = 40
MAX_SHEET_ROWS = 12
MAX_SHEETS = 12
MAX_CELL_CHARS = 120
MAX_DATA_CHARS_TOTAL = 90_000

TABLE_EXT = {".csv", ".tsv"}
EXCEL_EXT = {".xlsx", ".xlsm"}
TEXT_EXT = {".py", ".r", ".txt", ".rd", ".md", ".json", ".yaml", ".yml", ".sh", ".do", ".m", ""}
CAPTION_RE = re.compile(r"^\s*(Fig(ure)?\.?|FIG\.?)\s*\d+[A-Za-z]?\s*[\.:|]", re.MULTILINE)
SKIP_DIRS = {"supplements", "data", "code", "__pycache__", ".git"}


@dataclass
class PdfDoc:
    rel_path: str
    pages: list[str]
    render_pages: list[int] = field(default_factory=list)  # 1-based
    renders: dict[int, bytes] = field(default_factory=dict)  # página -> PNG
    errors: list[str] = field(default_factory=list)


@dataclass
class DataFile:
    rel_path: str
    kind: str  # table | excel | text | binary
    text: str
    readable: bool
    note: str = ""


@dataclass
class PaperBundle:
    paper_id: str
    root: Path
    readme: str
    pdfs: list[PdfDoc]
    files: list[DataFile]
    excluded: list[str] = field(default_factory=list)  # regla 5b
    readme_removed_lines: list[str] = field(default_factory=list)
    _full_cache: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)

    @property
    def main_pdf(self) -> PdfDoc | None:
        for d in self.pdfs:
            if d.rel_path == "paper.pdf":
                return d
        return self.pdfs[0] if self.pdfs else None

    def page_text(self, document: str, page: int) -> str | None:
        for d in self.pdfs:
            if d.rel_path == document and 1 <= page <= len(d.pages):
                return d.pages[page - 1]
        return None

    def file_text(self, rel_path: str) -> str | None:
        for f in self.files:
            if f.rel_path == rel_path:
                return f.text
        return None

    def full_file_text(self, rel_path: str, location: str = "") -> str | None:
        """Contenido completo de un archivo del paquete para validar citas (None si no existe).

        En .xlsx lee la hoja nombrada en `location` (o todas) con un tope de filas."""
        rel_path = rel_path.strip().removeprefix("./")
        root = self.root.resolve()
        path = (root / rel_path).resolve()
        if not path.is_relative_to(root) or not path.is_file() or is_excluded(rel_path):
            return None
        key = (rel_path, location if path.suffix.lower() in EXCEL_EXT else "")
        if key not in self._full_cache:
            self._full_cache[key] = _read_full(path, location)
        return self._full_cache[key]


# ---------------------------------------------------------------------------
# Descubrimiento
# ---------------------------------------------------------------------------


def discover_papers(input_dir: Path) -> list[Path]:
    """Carpetas que contienen directamente al menos un PDF (sin entrar en suplementos)."""
    input_dir = Path(input_dir)
    found: list[Path] = []

    def walk(d: Path) -> None:
        if any(p.suffix.lower() == ".pdf" for p in d.iterdir() if p.is_file()):
            found.append(d)
            return
        for sub in sorted(p for p in d.iterdir() if p.is_dir()):
            if sub.name.lower() not in SKIP_DIRS and not sub.name.startswith("."):
                walk(sub)

    walk(input_dir)
    return sorted(found)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _png(rgb: bytes, width: int, height: int) -> bytes:
    """Codificador PNG mínimo (RGB 8 bits) para no depender de Pillow."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride : (y + 1) * stride] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(
        b"IEND", b""
    )


def _has_images(page: pypdf.PageObject) -> bool:
    try:
        res = page.get("/Resources")
        xobjs = res.get_object().get("/XObject") if res else None
        if not xobjs:
            return False
        return any(x.get_object().get("/Subtype") == "/Image" for x in xobjs.get_object().values())
    except Exception:  # noqa: BLE001 - PDFs reales vienen rotos de muchas formas
        return False


def render_page_png(pdf: pdfium.PdfDocument, page_index: int, scale: float = RENDER_SCALE) -> bytes:
    bitmap = pdf[page_index].render(scale=scale, rev_byteorder=True)
    arr = bitmap.to_numpy()
    if arr.ndim == 3 and arr.shape[2] == 4:
        arr = arr[:, :, :3]
    h, w = arr.shape[:2]
    return _png(arr.astype("uint8").tobytes(), w, h)


def extract_pdf(path: Path, rel_path: str, render: bool = True, max_renders: int = MAX_RENDERS_PER_PAPER) -> PdfDoc:
    doc = PdfDoc(rel_path=rel_path, pages=[])
    pdfium_doc: pdfium.PdfDocument | None = None

    def pdfium_text(i: int) -> str:
        nonlocal pdfium_doc
        if pdfium_doc is None:
            pdfium_doc = pdfium.PdfDocument(str(path))
        return pdfium_doc[i].get_textpage().get_text_range()

    try:
        reader = pypdf.PdfReader(str(path))
    except Exception as exc:  # noqa: BLE001
        doc.errors.append(f"pypdf no pudo abrir {rel_path}: {exc}")
        reader = None

    n_pages = len(reader.pages) if reader else len(pdfium.PdfDocument(str(path)))
    candidates: list[tuple[int, int]] = []  # (prioridad, página 1-based)
    for i in range(n_pages):
        text = ""
        has_img = False
        if reader is not None:
            page = reader.pages[i]
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # noqa: BLE001
                doc.errors.append(f"pypdf falló en p.{i + 1} ({type(exc).__name__}); se usó pypdfium2")
            has_img = _has_images(page)
        if len(text.strip()) < 20:
            try:
                alt = pdfium_text(i)
                if len(alt.strip()) > len(text.strip()):
                    text = alt
            except Exception as exc:  # noqa: BLE001
                doc.errors.append(f"pypdfium2 falló en p.{i + 1}: {exc}")
        doc.pages.append(text.replace("\r\n", "\n").replace("\r", "\n"))
        has_caption = bool(CAPTION_RE.search(text))
        if len(text.strip()) < LOW_TEXT_CHARS:
            candidates.append((0, i + 1))
        elif has_img and has_caption:
            candidates.append((1, i + 1))
        elif has_caption:
            candidates.append((2, i + 1))
        elif has_img:
            candidates.append((3, i + 1))

    doc.render_pages = sorted(p for _, p in sorted(candidates)[:max_renders])
    if render and doc.render_pages:
        try:
            if pdfium_doc is None:
                pdfium_doc = pdfium.PdfDocument(str(path))
            for p in doc.render_pages:
                doc.renders[p] = render_page_png(pdfium_doc, p - 1)
        except Exception as exc:  # noqa: BLE001
            doc.errors.append(f"No se pudieron renderizar figuras de {rel_path}: {exc}")
    if pdfium_doc is not None:
        pdfium_doc.close()
    return doc


# ---------------------------------------------------------------------------
# Datos / código
# ---------------------------------------------------------------------------


def _numbered(lines: list[str], max_chars: int) -> tuple[str, bool]:
    out: list[str] = []
    size = 0
    for i, line in enumerate(lines, start=1):
        row = f"{i:>5}| {line}"
        size += len(row) + 1
        if size > max_chars:
            return "\n".join(out), True
        out.append(row)
    return "\n".join(out), False


def _read_table(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    shown = lines[: MAX_TABLE_ROWS + 1]
    body, cut = _numbered(shown, MAX_TEXT_FILE_CHARS)
    note = f"{len(lines)} líneas"
    if cut or len(lines) > len(shown):
        note += f"; se muestran las primeras {min(len(shown), body.count(chr(10)) + 1)}"
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    header = next(csv.reader([lines[0]], delimiter=delim)) if lines else []
    note += f"; {len(header)} columnas"
    return body, note


def _cell(v: object) -> str:
    s = "" if v is None else str(v)
    # El marcador va fuera del valor: la policía de citas rechaza cualquier cita que lo copie.
    return s if len(s) <= MAX_CELL_CHARS else s[:MAX_CELL_CHARS] + " [truncado]"


def _read_excel(path: Path) -> tuple[str, str]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    parts: list[str] = []
    try:
        sheets = wb.worksheets
        for ws in sheets[:MAX_SHEETS]:
            parts.append(f"## Hoja '{ws.title}' (dimensiones declaradas: {ws.max_row} filas × {ws.max_column} cols)")
            for r_idx, row in enumerate(ws.iter_rows(max_row=MAX_SHEET_ROWS, values_only=True), start=1):
                cells = [_cell(v) for v in row[:30]]
                while cells and cells[-1] == "":
                    cells.pop()
                if cells:
                    parts.append(f"{r_idx:>5}| " + "\t".join(cells))
        note = f"{len(sheets)} hojas" + (f"; solo las primeras {MAX_SHEETS}" if len(sheets) > MAX_SHEETS else "")
        note += f"; primeras {MAX_SHEET_ROWS} filas por hoja"
    finally:
        wb.close()
    return "\n".join(parts)[: MAX_TEXT_FILE_CHARS * 2], note


MAX_FULL_TEXT_BYTES = 8_000_000
MAX_FULL_SHEET_ROWS = 25_000
_SHEET_RE = re.compile(r"(?:hoja|sheet|pestaña)\s*['\"‘“]([^'\"’”]+)['\"’”]", re.IGNORECASE)


def _read_full(path: Path, location: str) -> str:
    if path.suffix.lower() not in EXCEL_EXT:
        with path.open("rb") as fh:
            return fh.read(MAX_FULL_TEXT_BYTES).decode("utf-8", errors="replace")
    import openpyxl

    m = _SHEET_RE.search(location or "")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = [wb[m.group(1)]] if m and m.group(1) in wb.sheetnames else wb.worksheets
        out: list[str] = []
        for ws in sheets:
            out.append(f"## {ws.title}")
            for row in ws.iter_rows(max_row=MAX_FULL_SHEET_ROWS, values_only=True):
                out.append("\t".join("" if v is None else str(v) for v in row))
        return "\n".join(out)
    finally:
        wb.close()


def index_file(path: Path, root: Path) -> DataFile:
    rel = path.relative_to(root).as_posix()
    ext = path.suffix.lower()
    try:
        if ext in TABLE_EXT:
            text, note = _read_table(path)
            return DataFile(rel, "table", text, True, note)
        if ext in EXCEL_EXT:
            text, note = _read_excel(path)
            return DataFile(rel, "excel", text, True, note)
        if ext == ".xls":
            return DataFile(rel, "binary", "", False, "Excel antiguo (.xls): requiere xlrd, no instalado")
        if ext in TEXT_EXT:
            raw = path.read_bytes()
            if b"\x00" in raw[:4096]:
                return DataFile(rel, "binary", "", False, "archivo binario")
            lines = raw.decode("utf-8", errors="replace").splitlines()
            text, cut = _numbered(lines, MAX_TEXT_FILE_CHARS)
            return DataFile(rel, "text", text, True, f"{len(lines)} líneas" + ("; truncado" if cut else ""))
        size = path.stat().st_size
        return DataFile(rel, "binary", "", False, f"formato {ext or 'sin extensión'} no legible ({size} bytes)")
    except Exception as exc:  # noqa: BLE001
        return DataFile(rel, "binary", "", False, f"error al leer: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Paquete completo
# ---------------------------------------------------------------------------


def ingest_paper(paper_dir: Path, render: bool = True) -> PaperBundle:
    paper_dir = Path(paper_dir)
    readme_path = next((p for p in paper_dir.iterdir() if p.name.lower() == "readme.md"), None)
    readme = readme_path.read_text(encoding="utf-8", errors="replace") if readme_path else ""
    readme, readme_removed = redact_readme(readme)
    excluded = sorted(
        p.relative_to(paper_dir).as_posix() for p in paper_dir.rglob("*")
        if p.is_file() and is_excluded(p.relative_to(paper_dir).as_posix())
    )

    pdf_paths = sorted(
        p for p in paper_dir.rglob("*.pdf") if p.is_file() and p.relative_to(paper_dir).as_posix() not in excluded
    )
    # paper.pdf primero; luego el resto
    pdf_paths.sort(key=lambda p: (p.name != "paper.pdf", p.relative_to(paper_dir).as_posix()))
    pdfs: list[PdfDoc] = []
    renders_left = MAX_RENDERS_PER_PAPER
    for p in pdf_paths:
        doc = extract_pdf(p, p.relative_to(paper_dir).as_posix(), render=render, max_renders=renders_left)
        renders_left -= len(doc.renders)
        pdfs.append(doc)

    files: list[DataFile] = []
    for p in sorted(paper_dir.rglob("*")):
        if not p.is_file() or p.suffix.lower() == ".pdf" or p == readme_path:
            continue
        if p.relative_to(paper_dir).as_posix() in excluded:
            continue
        if any(part.startswith(".") for part in p.relative_to(paper_dir).parts):
            continue
        files.append(index_file(p, paper_dir))

    return PaperBundle(paper_id=paper_dir.name, root=paper_dir, readme=readme, pdfs=pdfs, files=files,
                       excluded=excluded, readme_removed_lines=readme_removed)


def bundle_to_text(bundle: PaperBundle) -> str:
    """Contexto textual estable (mismo prefijo en todas las llamadas del mismo paper)."""
    out: list[str] = [f"# PAPER_ID: {bundle.paper_id}", "", "## README.md", bundle.readme.strip() or "(sin README)"]
    for d in bundle.pdfs:
        out += ["", f"## DOCUMENTO PDF: {d.rel_path} ({len(d.pages)} páginas)"]
        for i, t in enumerate(d.pages, start=1):
            out.append(f"[PAGE {i}]")
            out.append(t.strip() or "(página sin texto extraíble; ver imagen si se adjunta)")
    out += ["", "## ARCHIVOS DE DATOS / CÓDIGO (formato: número_de_línea| contenido)"]
    budget = MAX_DATA_CHARS_TOTAL
    for f in bundle.files:
        header = f"### ARCHIVO: {f.rel_path} [{f.kind}; {f.note}]"
        if not f.readable:
            out += [header, "(no se pudo leer como texto)"]
            continue
        body = f.text if len(f.text) <= budget else f.text[:budget] + "\n…(truncado por presupuesto)"
        budget -= len(body)
        out += [header, body]
    return "\n".join(out)
