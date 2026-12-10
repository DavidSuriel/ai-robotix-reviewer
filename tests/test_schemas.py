import pytest
from pydantic import ValidationError

from src.core.schemas import (
    FileCitation,
    LLMCitation,
    LLMDataCheck,
    LLMEvidence,
    LLMReview,
    PdfCitation,
    dossier_from_llm,
    truncate_words,
)

QUOTE_OK = "the genotype score only slightly improved the prediction of type 2 diabetes"


def _raw(**kw):
    base = {
        "title": "T",
        "summary": "Resumen corto.",
        "claims": ["Reclamación uno", "Reclamación dos"],
        "evidence": [],
        "data_checks": [],
        "documented_issues": ["d"],
        "missing_information": ["m"],
        "questions": ["¿Por qué?"],
    }
    base.update(kw)
    return LLMReview(**base)


def test_pdf_citation_word_limits():
    PdfCitation(paper_id="p", page=1, section_or_visual="Abstract", verbatim_quote=QUOTE_OK)
    with pytest.raises(ValidationError):
        PdfCitation(paper_id="p", page=1, section_or_visual="x", verbatim_quote="too short quote")
    with pytest.raises(ValidationError):
        PdfCitation(paper_id="p", page=1, section_or_visual="x", verbatim_quote=" ".join(["w"] * 19))


def test_pdf_citation_page_starts_at_one():
    with pytest.raises(ValidationError):
        PdfCitation(paper_id="p", page=0, section_or_visual="x", verbatim_quote=QUOTE_OK)


def test_file_citation_requires_quote():
    FileCitation(file="data/a.csv", location="fila 2, columna c", verbatim_quote="0.534")
    with pytest.raises(ValidationError):
        FileCitation(file="data/a.csv", location="x", verbatim_quote="  ")


def test_dossier_degrades_verdict_without_valid_citation():
    bad = LLMCitation(kind="pdf", document="paper.pdf", page=2, verbatim_quote="short")
    good = LLMCitation(kind="pdf", document="paper.pdf", page=2, section_or_visual="Results",
                       verbatim_quote=QUOTE_OK)
    raw = _raw(evidence=[
        LLMEvidence(claim_id=1, verdict="Verificada", rationale="r", citations=[bad]),
        LLMEvidence(claim_id=2, verdict="Contradicha", rationale="r", citations=[good]),
        LLMEvidence(claim_id=9, verdict="Verificada", rationale="r", citations=[good]),
    ])
    d = dossier_from_llm(raw, "p01", "m")
    assert [e.verdict for e in d.evidence] == ["No se puede evaluar", "Contradicha"]
    assert d.evidence[0].rationale.startswith("[Degradada")
    assert len(d.warnings) == 2  # cita descartada + reclamación inexistente
    assert [c.id for c in d.claims] == [1, 2]


def test_dossier_truncates_long_summary_and_merges_data_checks():
    from src.core.schemas import DataCheck

    raw = _raw(summary=" ".join(["palabra"] * 200),
               data_checks=[LLMDataCheck(description="x", status="Coincide", details="", files=[])])
    extra = [DataCheck(description="script", status="No ejecutado")]
    d = dossier_from_llm(raw, "p01", "m", extra_data_checks=extra)
    assert len(d.summary.split()) <= 150
    assert [c.description for c in d.data_checks] == ["script", "x"]


def test_truncate_words_noop():
    assert truncate_words("a b c", 5) == "a b c"
