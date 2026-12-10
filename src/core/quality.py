"""Chequeos estructurales de la respuesta del LLM (código puro, sin red ni IA)."""

from __future__ import annotations

import re

from src.core.schemas import LLMReview

MIN_CLAIMS = 4
MAX_CLAIMS = 7

_EN = {"the", "of", "and", "was", "were", "with", "that", "is", "we", "to", "for", "by", "from", "this",
       "are", "our", "in", "which", "than", "between", "found", "showed"}
_ES = {"el", "la", "los", "las", "de", "del", "que", "y", "en", "con", "se", "por", "para", "una", "un",
       "fue", "es", "son", "al", "entre", "mostró", "como", "más"}
_WORD = re.compile(r"[a-záéíóúñü]+", re.IGNORECASE)


def looks_english(text: str) -> bool:
    words = [w.lower() for w in _WORD.findall(text)]
    en = sum(w in _EN for w in words)
    es = sum(w in _ES for w in words)
    return en >= 2 and en > es


def structural_problems(raw: LLMReview) -> list[str]:
    problems: list[str] = []
    n = len(raw.claims)
    if n < MIN_CLAIMS:
        problems.append(f"solo hay {n} reclamaciones; se exigen entre {MIN_CLAIMS} y {MAX_CLAIMS}")
    english = [i for i, c in enumerate(raw.claims, start=1) if looks_english(c)]
    if english:
        problems.append(
            "reclamaciones redactadas en inglés (#" + ", #".join(map(str, english)) + "); deben estar en español"
        )
    if looks_english(raw.summary):
        problems.append("el resumen está en inglés; debe estar en español")
    return problems


def is_better(new: LLMReview, old: LLMReview) -> bool:
    """La regeneración solo reemplaza a la original si no empeora la estructura."""
    pn, po = structural_problems(new), structural_problems(old)
    return len(pn) < len(po) or (len(pn) == len(po) and len(new.claims) > len(old.claims))


MAIN_PDF = "paper.pdf"


def enforce_independent_evidence(raw: LLMReview, main_pdf: str = MAIN_PDF) -> list[str]:
    """Regla determinista contra la autoverificación circular.

    Una reclamación "Verificada" cuyas citas son todas de la prosa del artículo principal (sin archivo de
    datos, suplemento ni corrección) pasa a "No se puede evaluar". Se aplica tras la policía de citas."""
    notes: list[str] = []
    for ev in raw.evidence:
        if ev.verdict != "Verificada":
            continue
        independent = [c for c in ev.citations if c.kind == "file" or (c.document or main_pdf) != main_pdf]
        if not independent:
            ev.verdict = "No se puede evaluar"
            ev.rationale = ("[Sin evidencia independiente: solo se cita la prosa del artículo] " + ev.rationale)
            notes.append(f"Reclamación #{ev.claim_id}: Verificada → No se puede evaluar (solo autocita de "
                         f"{main_pdf})")
    return notes
