from src.core.citation_gate import (
    check_file,
    check_pdf,
    finalize,
    gate_review,
    normalize,
    value_in_file,
)
from src.core.schemas import LLMCitation, LLMEvidence, LLMReview

PAGES = [
    "Abstract. The mean (±SD) genotype score was 17.7±2.7 among subjects in whom diabetes devel-\noped.",
    "Results. The C statistic was 0.900 without the genotype score and 0.901 with the score (P = 0.49).",
    "Discussion. Genetic testing added little to clinical risk factors in this cohort of adults.",
]
CSV = "model,c_with\nSex,0.581\nClinical risk factors,0.901\n"


def pages_of(doc):
    return PAGES if doc == "paper.pdf" else None


def file_of(path, _loc):
    return CSV if path == "data/t.csv" else None


def pdf(quote, page, doc="paper.pdf"):
    return LLMCitation(kind="pdf", document=doc, page=page, section_or_visual="x", verbatim_quote=quote)


def f(quote, path="data/t.csv"):
    return LLMCitation(kind="file", document=path, location="línea 3", verbatim_quote=quote)


def test_normalize_handles_hyphenation_quotes_and_dashes():
    assert normalize("devel-\noped “x” 4.6×10−5") == 'developed "x" 4.6×10-5'


def test_pdf_exact_quote_on_page_passes():
    r = check_pdf(pdf("The C statistic was 0.900 without the genotype score", 2), pages_of)
    assert r.ok and r.corrected_page is None


def test_pdf_quote_across_hyphenated_line_break_passes():
    r = check_pdf(pdf("genotype score was 17.7 ± 2.7 among subjects in whom diabetes developed", 1), pages_of)
    assert r.ok


def test_pdf_page_offset_detected_and_corrected():
    r = check_pdf(pdf("The C statistic was 0.900 without the genotype score", 3), pages_of)
    assert r.ok and r.corrected_page == 2 and "desfase" in r.reason


def test_pdf_far_page_is_not_accepted():
    r = check_pdf(pdf("Genetic testing added little to clinical risk factors", 1), pages_of)
    assert not r.ok  # está en la p. 3: a 2 páginas no se considera desfase


def test_pdf_invented_quote_fails():
    r = check_pdf(pdf("the genotype score dramatically improved prediction in every single model", 2), pages_of)
    assert not r.ok and "no aparece" in r.reason


def test_pdf_missing_page_or_document_fails():
    assert "no existe" in check_pdf(pdf("The C statistic was 0.900 without the genotype", 9), pages_of).reason
    assert "no existe" in check_pdf(pdf("The C statistic was 0.900 without the genotype", 1, "x.pdf"),
                                    pages_of).reason


def test_pdf_word_count_enforced():
    assert not check_pdf(pdf("too short", 2), pages_of).ok


def test_file_value_and_row_match():
    assert check_file(f("Clinical risk factors,0.901"), file_of).ok
    assert check_file(f("0.581"), file_of).ok
    assert check_file(f("0.5810"), file_of).ok  # mismo valor numérico


def test_file_wrong_value_or_missing_file_fails():
    assert not check_file(f("0.582"), file_of).ok
    assert "no existe" in check_file(f("0.581", "data/otro.csv"), file_of).reason


def test_value_in_file_short_text_requires_exact():
    assert not value_in_file("Sexx", "model\nSex\n", "línea 2")


def test_file_rejects_truncated_quotes():
    content = "## Table S7\nTable S7. Concordance between mutations identified in the plasma and tumor\n"
    r = check_file(LLMCitation(kind="file", document="data/t.csv", location="hoja 'Table S7', fila 1",
                               verbatim_quote="Table S7. Concordance between mutations identified in the p…"),
                   lambda p, loc: content)
    assert not r.ok and "truncamiento" in r.reason


def test_file_number_requires_location_and_matches_declared_row():
    csv = "g,f\nE2,0.04\nE3,0.44\nE4,0.52\n" + "x,0\n" * 10 + "Z,0.16\n"
    assert not value_in_file("0.16", csv, "columna f")  # sin fila → rechazado
    assert value_in_file("0.52", csv, "línea 4, columna f")
    assert value_in_file("0.52", csv, "línea 5")  # tolerancia ±1
    assert not value_in_file("0.16", csv, "línea 3")  # existe, pero en otra fila
    assert value_in_file("E3,0.44", csv, "líneas 2-3")


def test_file_fuzzy_score_is_real():
    from src.core.citation_gate import file_match

    ok, score, _ = file_match("Clinical risk factor,0.901", CSV, "línea 3")
    assert ok and 85 <= score < 100


def _raw(cites):
    return LLMReview(
        title="t", summary="s", claims=["a", "b"],
        evidence=[LLMEvidence(claim_id=i + 1, verdict="Verificada", rationale="r", citations=[c])
                  for i, c in enumerate(cites)],
        data_checks=[], documented_issues=[], missing_information=[], questions=[],
    )


def test_gate_and_finalize_degrade_only_failing_claims():
    good = pdf("The C statistic was 0.900 without the genotype score", 3)  # desfase → corregida
    bad = pdf("the genotype score dramatically improved prediction in every single model", 2)
    raw = _raw([good, bad])
    failures, notes = gate_review(raw, pages_of, file_of)
    assert len(failures) == 1 and failures[0].claim_id == 2
    assert raw.evidence[0].citations[0].page == 2 and notes
    finalize(raw, failures)
    assert raw.evidence[0].verdict == "Verificada"
    assert raw.evidence[1].verdict == "No se puede evaluar"
    assert raw.evidence[1].citations == []
    assert raw.evidence[1].rationale.startswith("[Policía de citas")
