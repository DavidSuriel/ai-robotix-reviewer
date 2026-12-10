from src.core.renderer import render_markdown
from src.core.schemas import (
    Claim,
    DataCheck,
    Dossier,
    EvidenceCheck,
    FileCitation,
    PdfCitation,
    ReportingGaps,
)


def _dossier(**kw):
    base = {
        "paper_id": "01_x",
        "title": "Título",
        "model": "m",
        "summary": "Un resumen.",
        "claims": [Claim(id=1, text="A"), Claim(id=2, text="B")],
        "evidence": [
            EvidenceCheck(
                claim_id=1,
                verdict="Verificada",
                rationale="Porque sí.",
                citations=[
                    PdfCitation(paper_id="01_x", page=3, section_or_visual="Table 3",
                                verbatim_quote="one two three four five six"),
                    FileCitation(file="data/t.csv", location="línea 2, col c", verbatim_quote="0.534"),
                ],
            )
        ],
        "data_checks": [
            DataCheck(description="No corrido", status="No ejecutado"),
            DataCheck(description="Suma | total", status="Coincide", files=["data/t.csv"]),
        ],
        "reporting_gaps": ReportingGaps(documented_issues=["Corrección de Tabla 2"]),
        "questions": ["¿Pregunta?"],
    }
    base.update(kw)
    return Dossier(**base)


def test_has_six_sections_in_order():
    md = render_markdown(_dossier())
    heads = [line for line in md.splitlines() if line.startswith("## ")]
    assert [h.split(". ", 1)[1] for h in heads] == [
        "Resumen",
        "Reclamaciones principales",
        "Verificación de pruebas",
        "Comprobación de datos y código",
        "Brechas en la presentación de informes",
        "Preguntas para los autores",
    ]


def test_citations_and_missing_claims():
    md = render_markdown(_dossier())
    assert "`paper.pdf`, p. 3, Table 3" in md
    assert "`data/t.csv`, línea 2, col c" in md
    assert "Reclamaciones sin verificación: 2" in md
    assert "_Ninguna identificada._" in md


def test_data_table_sorted_and_escaped():
    md = render_markdown(_dossier())
    i_ok, i_no = md.index("| Coincide |"), md.index("| No ejecutado |")
    assert i_ok < i_no
    assert "Suma \\| total" in md


def test_warnings_only_when_present():
    assert "Avisos del pipeline" not in render_markdown(_dossier())
    assert "Avisos del pipeline" in render_markdown(_dossier(warnings=["w"]))
