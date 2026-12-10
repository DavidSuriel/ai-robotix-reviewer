"""Policía de citas: valida cada cita contra el texto real (código puro, sin red ni IA).

- PDF: la página debe existir y `verbatim_quote` debe tener `partial_ratio >= 85` en ESA página.
  Las páginas vecinas (±1) solo se usan para detectar un desfase de número de página: si la cita
  aparece allí, se corrige el número de página y se deja constancia.
- Archivos de datos/código: el archivo debe existir en el paquete y la cita/valor debe aparecer en las
  líneas/filas declaradas en `location` (±1). Se rechazan citas truncadas ('…') y números aislados
  sin ubicación verificable. El score devuelto es el real (100 exacto, partial_ratio si es difuso).

El orquestador (src/verifier.py) hace 1 micro-reintento con el LLM para las citas que fallen y,
si vuelven a fallar, `finalize` fuerza el veredicto "No se puede evaluar".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from rapidfuzz import fuzz

from src.core.schemas import QUOTE_MAX_WORDS, QUOTE_MIN_WORDS, LLMCitation, LLMReview, word_count

THRESHOLD = 85
FUZZY_MIN_CHARS = 20  # por debajo, la similitud difusa es poco fiable: se exige coincidencia exacta

# document -> lista de textos de página (o None si el PDF no existe)
PageLookup = Callable[[str], list[str] | None]
# (file, location) -> contenido del archivo (o None si no existe)
FileLookup = Callable[[str, str], str | None]

_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"', "′": "'",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
    " ": " ", "­": "",
})
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)  # palabras cortadas por guion al final de línea
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def quote_score(quote: str, source: str) -> float:
    q, s = normalize(quote), normalize(source)
    if not q or not s:
        return 0.0
    if q in s:
        return 100.0
    # Tolerar diferencias de espaciado típicas de la extracción PDF ("17.7±2.7" vs "17.7 ± 2.7").
    q2, s2 = q.replace(" ", ""), s.replace(" ", "")
    if q2 in s2:
        return 100.0
    return float(fuzz.partial_ratio(q, s))


def _numbers_equal(a: str, b: str) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
    except ValueError:
        return False


TRUNCATION_MARKERS = ("…", "...", "[truncado]")
_LOC_RE = re.compile(
    r"(?:l[ií]neas?|filas?|rows?|lines?)\s*(\d+)(?:\s*(?:-|–|a|to|al)\s*(\d+))?", re.IGNORECASE
)
LOCATION_TOLERANCE = 1  # ±1 línea/fila (encabezado, conteo desde 0 o 1)


def select_region(content: str, location: str) -> tuple[str, bool]:
    """Devuelve (texto de las líneas/filas declaradas en `location` ±1, True) o (todo, False).

    El contenido de una hoja Excel empieza con una línea '## <hoja>': la fila N es la línea N+1.
    Si el contenido mezcla varias hojas, no se puede ubicar una fila y se devuelve todo."""
    m = _LOC_RE.search(location or "")
    lines = content.splitlines()
    if lines and lines[0].startswith("## "):
        if sum(1 for ln in lines if ln.startswith("## ")) > 1:
            return content, False
        lines = lines[1:]
    if not m:
        return content, False
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else a
    if b < a:
        a, b = b, a
    lo, hi = max(1, a - LOCATION_TOLERANCE), b + LOCATION_TOLERANCE
    if lo > len(lines):
        return "", True
    return "\n".join(lines[lo - 1 : hi]), True


def file_match(quote: str, content: str, location: str = "") -> tuple[bool, float, str]:
    """(ok, score, motivo). Valida la cita de archivo contra la ubicación declarada."""
    raw_q = quote.strip()
    if not raw_q:
        return False, 0.0, "cita vacía"
    if any(m in raw_q for m in TRUNCATION_MARKERS):
        return False, 0.0, "la cita contiene un truncamiento ('…'): no es texto literal del archivo"
    region, located = select_region(content, location)
    q, s = normalize(raw_q), normalize(region)
    nums = _NUM_RE.findall(q)
    only_numbers = bool(nums) and _NUM_RE.sub("", q).strip(" ,;:=[]()") == ""
    if only_numbers and not located:
        return False, 0.0, "número aislado sin fila/línea verificable en location"
    if q in s or q.replace(" ", "") in s.replace(" ", ""):
        return True, 100.0, ""
    if only_numbers:
        file_nums = set(_NUM_RE.findall(s))
        if all(any(_numbers_equal(n, f) for f in file_nums) for n in nums):
            return True, 100.0, ""
        return False, 0.0, f"el valor no aparece en la ubicación declarada ({location})"
    if len(q) < FUZZY_MIN_CHARS:
        return False, 0.0, "cita corta que no aparece literalmente" + (" en la ubicación declarada" if located else "")
    score = float(fuzz.partial_ratio(q, s))
    if score >= THRESHOLD:
        return True, score, ""
    where = f"en la ubicación declarada ({location})" if located else "en el archivo"
    return False, score, f"la cita no aparece {where} (similitud {score:.0f} < {THRESHOLD})"


def value_in_file(quote: str, content: str, location: str = "") -> bool:
    return file_match(quote, content, location)[0]


@dataclass
class GateResult:
    ok: bool
    reason: str = ""
    score: float = 0.0
    corrected_page: int | None = None


def check_pdf(c: LLMCitation, pages_of: PageLookup) -> GateResult:
    n = word_count(c.verbatim_quote)
    if not QUOTE_MIN_WORDS <= n <= QUOTE_MAX_WORDS:
        return GateResult(False, f"la cita tiene {n} palabras (se exigen {QUOTE_MIN_WORDS}-{QUOTE_MAX_WORDS})")
    pages = pages_of(c.document or "paper.pdf")
    if pages is None:
        return GateResult(False, f"el PDF '{c.document}' no existe en el paquete")
    if c.page is None or not 1 <= c.page <= len(pages):
        return GateResult(False, f"la página {c.page} no existe ('{c.document}' tiene {len(pages)} páginas)")
    score = quote_score(c.verbatim_quote, pages[c.page - 1])
    if score >= THRESHOLD:
        return GateResult(True, score=score)
    for neighbor in (c.page - 1, c.page + 1):
        if 1 <= neighbor <= len(pages):
            s = quote_score(c.verbatim_quote, pages[neighbor - 1])
            if s >= THRESHOLD:
                return GateResult(True, f"desfase de página: la cita está en la p. {neighbor}, no en la p. {c.page}",
                                  score=s, corrected_page=neighbor)
    return GateResult(False, f"la cita no aparece en la p. {c.page} (similitud {score:.0f} < {THRESHOLD})", score)


def check_file(c: LLMCitation, file_of: FileLookup) -> GateResult:
    content = file_of(c.document, c.location or "")
    if content is None:
        return GateResult(False, f"el archivo '{c.document}' no existe en el paquete")
    ok, score, reason = file_match(c.verbatim_quote, content, c.location or "")
    if ok:
        return GateResult(True, score=score)
    return GateResult(False, f"'{c.document}': {reason}", score)


def check_citation(c: LLMCitation, pages_of: PageLookup, file_of: FileLookup) -> GateResult:
    return check_pdf(c, pages_of) if c.kind == "pdf" else check_file(c, file_of)


@dataclass
class Failure:
    claim_id: int
    citation: LLMCitation
    reason: str


def gate_review(raw: LLMReview, pages_of: PageLookup, file_of: FileLookup) -> tuple[list[Failure], list[str]]:
    """Valida todas las citas. Aplica en sitio las correcciones de desfase de página.

    Devuelve (fallos, avisos)."""
    failures: list[Failure] = []
    notes: list[str] = []
    for ev in raw.evidence:
        for c in ev.citations:
            res = check_citation(c, pages_of, file_of)
            if not res.ok:
                failures.append(Failure(ev.claim_id, c, res.reason))
            elif res.corrected_page is not None:
                notes.append(f"Reclamación #{ev.claim_id}: {res.reason}; página corregida")
                c.page = res.corrected_page
    return failures, notes


def finalize(raw: LLMReview, failures: list[Failure]) -> list[str]:
    """Tras el reintento: quita las citas que siguen fallando y degrada su veredicto."""
    notes: list[str] = []
    bad_by_claim: dict[int, list[Failure]] = {}
    for f in failures:
        bad_by_claim.setdefault(f.claim_id, []).append(f)
    for ev in raw.evidence:
        bad = bad_by_claim.get(ev.claim_id)
        if not bad:
            continue
        bad_ids = {id(f.citation) for f in bad}
        ev.citations = [c for c in ev.citations if id(c) not in bad_ids]
        reasons = "; ".join(f.reason for f in bad)
        if ev.verdict != "No se puede evaluar":
            ev.rationale = f"[Policía de citas: cita no verificable ({reasons})] {ev.rationale}"
            ev.verdict = "No se puede evaluar"
        notes.append(f"Reclamación #{ev.claim_id}: {len(bad)} cita(s) eliminadas tras reintento: {reasons}")
    return notes
