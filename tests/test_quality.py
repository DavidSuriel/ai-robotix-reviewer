from src.core.quality import is_better, looks_english, structural_problems
from src.core.schemas import LLMReview

ES = "El puntaje genotípico mejoró la discriminación en el modelo ajustado por sexo."
EN = "We found that APOE was strongly upregulated in microglia but downregulated in astrocytes."


def _raw(claims, summary="Resumen en español de la revisión."):
    return LLMReview(title="t", summary=summary, claims=claims, evidence=[], data_checks=[],
                     documented_issues=[], missing_information=[], questions=[])


def test_looks_english():
    assert looks_english(EN)
    assert not looks_english(ES)
    assert not looks_english("APOE-e4 0.50 ± 0.06")


def test_structural_problems_detects_few_and_english_claims():
    probs = structural_problems(_raw([ES, EN, ES]))
    assert any("solo hay 3" in p for p in probs)
    assert any("#2" in p for p in probs)
    assert structural_problems(_raw([ES] * 4)) == []
    assert any("resumen" in p for p in structural_problems(_raw([ES] * 4, summary=EN)))


def test_is_better():
    assert is_better(_raw([ES] * 4), _raw([EN] * 3))
    assert not is_better(_raw([EN] * 2), _raw([ES] * 3))


def test_enforce_independent_evidence():
    from src.core.quality import enforce_independent_evidence
    from src.core.schemas import LLMCitation, LLMEvidence

    def cite(kind, doc):
        return LLMCitation(kind=kind, document=doc, page=1 if kind == "pdf" else None,
                           location="línea 2" if kind == "file" else None, verbatim_quote="q")

    raw = _raw([ES] * 4)
    raw.evidence = [
        LLMEvidence(claim_id=1, verdict="Verificada", rationale="r", citations=[cite("pdf", "paper.pdf")]),
        LLMEvidence(claim_id=2, verdict="Verificada", rationale="r",
                    citations=[cite("pdf", "paper.pdf"), cite("file", "data/t.csv")]),
        LLMEvidence(claim_id=3, verdict="Verificada", rationale="r",
                    citations=[cite("pdf", "supplements/correction.pdf")]),
        LLMEvidence(claim_id=4, verdict="Contradicha", rationale="r", citations=[cite("pdf", "paper.pdf")]),
    ]
    notes = enforce_independent_evidence(raw)
    assert [e.verdict for e in raw.evidence] == ["No se puede evaluar", "Verificada", "Verificada", "Contradicha"]
    assert len(notes) == 1 and raw.evidence[0].rationale.startswith("[Sin evidencia independiente")
