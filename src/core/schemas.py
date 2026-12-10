"""Esquemas Pydantic del dossier, métricas y respuesta del LLM (código puro, sin red)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

Verdict = Literal["Verificada", "Contradicha", "No se puede evaluar"]
# "Recalculado": se ejecutó un cálculo sin valor publicado con el que compararlo (informativo).
DataStatus = Literal["Coincide", "No coincide", "Recalculado", "Falló", "No ejecutado"]

SUMMARY_MAX_WORDS = 150
QUOTE_MIN_WORDS = 6
QUOTE_MAX_WORDS = 18


def word_count(text: str) -> int:
    return len(text.split())


def truncate_words(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text.strip()
    return " ".join(words[:max_words]) + "…"


# ---------------------------------------------------------------------------
# Citas
# ---------------------------------------------------------------------------


class PdfCitation(BaseModel):
    kind: Literal["pdf"] = "pdf"
    paper_id: str
    document: str = "paper.pdf"
    page: int = Field(ge=1)
    section_or_visual: str
    verbatim_quote: str

    @field_validator("verbatim_quote")
    @classmethod
    def _quote_length(cls, v: str) -> str:
        n = word_count(v)
        if not QUOTE_MIN_WORDS <= n <= QUOTE_MAX_WORDS:
            raise ValueError(
                f"verbatim_quote debe tener {QUOTE_MIN_WORDS}-{QUOTE_MAX_WORDS} palabras (tiene {n})"
            )
        return v.strip()


class FileCitation(BaseModel):
    kind: Literal["file"] = "file"
    file: str
    location: str
    verbatim_quote: str

    @field_validator("verbatim_quote")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("verbatim_quote vacío")
        return v.strip()


Citation = PdfCitation | FileCitation


# ---------------------------------------------------------------------------
# Dossier final (validado)
# ---------------------------------------------------------------------------


class Claim(BaseModel):
    id: int = Field(ge=1)
    text: str


class EvidenceCheck(BaseModel):
    claim_id: int = Field(ge=1)
    verdict: Verdict
    rationale: str
    citations: list[Citation] = Field(default_factory=list)


class DataCheck(BaseModel):
    description: str
    status: DataStatus
    details: str = ""
    files: list[str] = Field(default_factory=list)


class ReportingGaps(BaseModel):
    documented_issues: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class Dossier(BaseModel):
    paper_id: str
    title: str
    model: str
    summary: str
    claims: list[Claim]
    evidence: list[EvidenceCheck]
    data_checks: list[DataCheck]
    reporting_gaps: ReportingGaps
    questions: list[str]
    warnings: list[str] = Field(default_factory=list)
    citation_stats: dict[str, int] = Field(default_factory=dict)
    verification_script: str = ""

    @field_validator("summary")
    @classmethod
    def _summary_len(cls, v: str) -> str:
        if word_count(v) > SUMMARY_MAX_WORDS:
            raise ValueError(f"summary supera {SUMMARY_MAX_WORDS} palabras")
        return v


# ---------------------------------------------------------------------------
# Respuesta cruda del LLM: esquema plano (sin uniones ni restricciones) para
# que Gemini lo acepte como response_schema. Se valida al convertirlo a Dossier.
# ---------------------------------------------------------------------------


class LLMCitation(BaseModel):
    kind: Literal["pdf", "file"]
    document: str = Field(description="Ruta relativa del PDF o archivo, p. ej. paper.pdf o data/x.csv")
    page: int | None = Field(default=None, description="Página del PDF (desde 1); null para archivos")
    section_or_visual: str | None = None
    location: str | None = Field(default=None, description="Hoja/columna o rango de líneas, solo archivos")
    verbatim_quote: str


class LLMEvidence(BaseModel):
    claim_id: int
    verdict: Verdict
    rationale: str
    citations: list[LLMCitation]


class LLMDataCheck(BaseModel):
    description: str
    status: DataStatus
    details: str
    files: list[str]


class LLMReview(BaseModel):
    title: str
    summary: str
    claims: list[str]
    evidence: list[LLMEvidence]
    data_checks: list[LLMDataCheck]
    documented_issues: list[str]
    missing_information: list[str]
    questions: list[str]


class LLMClaimCitations(BaseModel):
    claim_id: int
    citations: list[LLMCitation]


class LLMCitationFixes(BaseModel):
    fixes: list[LLMClaimCitations]


def _to_citation(paper_id: str, c: LLMCitation) -> Citation:
    if c.kind == "pdf":
        return PdfCitation(
            paper_id=paper_id,
            document=c.document or "paper.pdf",
            page=c.page if c.page is not None else 0,
            section_or_visual=c.section_or_visual or "texto",
            verbatim_quote=c.verbatim_quote,
        )
    return FileCitation(file=c.document, location=c.location or "", verbatim_quote=c.verbatim_quote)


def dossier_from_llm(
    raw: LLMReview, paper_id: str, model: str, extra_data_checks: list[DataCheck] | None = None
) -> Dossier:
    """Convierte la salida del LLM en un Dossier válido.

    Citas mal formadas se descartan; un veredicto Verificada/Contradicha sin
    citas válidas se degrada a "No se puede evaluar" (regla de cero citas inventadas).
    """
    warnings: list[str] = []
    claims = [Claim(id=i, text=t) for i, t in enumerate(raw.claims, start=1)]
    valid_ids = {c.id for c in claims}

    evidence: list[EvidenceCheck] = []
    for ev in raw.evidence:
        if ev.claim_id not in valid_ids:
            warnings.append(f"Evidencia para reclamación inexistente #{ev.claim_id} descartada")
            continue
        cites: list[Citation] = []
        for c in ev.citations:
            try:
                cites.append(_to_citation(paper_id, c))
            except ValidationError as exc:
                msg = exc.errors()[0]["msg"]
                warnings.append(f"Cita descartada en reclamación #{ev.claim_id}: {msg}")
        verdict = ev.verdict
        rationale = ev.rationale
        if verdict != "No se puede evaluar" and not cites:
            verdict = "No se puede evaluar"
            rationale = f"[Degradada: sin cita válida] {rationale}"
        evidence.append(
            EvidenceCheck(claim_id=ev.claim_id, verdict=verdict, rationale=rationale, citations=cites)
        )

    summary = raw.summary
    if word_count(summary) > SUMMARY_MAX_WORDS:
        warnings.append("Resumen truncado a 150 palabras")
        summary = truncate_words(summary, SUMMARY_MAX_WORDS - 1)

    data_checks = list(extra_data_checks or []) + [
        DataCheck(description=d.description, status=d.status, details=d.details, files=d.files)
        for d in raw.data_checks
    ]

    return Dossier(
        paper_id=paper_id,
        title=raw.title,
        model=model,
        summary=summary,
        claims=claims,
        evidence=evidence,
        data_checks=data_checks,
        reporting_gaps=ReportingGaps(
            documented_issues=raw.documented_issues, missing_information=raw.missing_information
        ),
        questions=raw.questions,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Métricas
# ---------------------------------------------------------------------------


class Usage(BaseModel):
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0


class CallMetrics(BaseModel):
    paper_id: str
    step: str
    model: str
    usage: Usage
    cost_usd: float
    seconds: float


class RunMetrics(BaseModel):
    model: str
    papers: list[str] = Field(default_factory=list)
    calls: list[CallMetrics] = Field(default_factory=list)
    paper_seconds: dict[str, float] = Field(default_factory=dict)
    citation_stats: dict[str, dict[str, int]] = Field(default_factory=dict)
    total_cost_usd: float = 0.0
    wall_seconds: float = 0.0
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)  # no cambian el código de salida


# ---------------------------------------------------------------------------
# Resumen de la colección
# ---------------------------------------------------------------------------


class CrossPaperItem(BaseModel):
    papers: list[str] = Field(description="paper_id de los artículos implicados")
    description: str
    claim_refs: list[str] = Field(default_factory=list, description="Referencias 'paper_id#n' a reclamaciones")


class LLMCollection(BaseModel):
    overview: str
    contradictions: list[CrossPaperItem]
    shared_data: list[CrossPaperItem]
    additional_evidence: list[CrossPaperItem]


def compact_dossier(d: Dossier, readme: str = "", readme_chars: int = 1500) -> dict:
    """Versión compacta y determinista de un dossier para el resumen de colección."""
    verdicts = {e.claim_id: e.verdict for e in d.evidence}
    status_counts: dict[str, int] = {}
    for c in d.data_checks:
        status_counts[c.status] = status_counts.get(c.status, 0) + 1
    return {
        "paper_id": d.paper_id,
        "title": d.title,
        "summary": d.summary,
        "claims": [
            {"ref": f"{d.paper_id}#{c.id}", "text": c.text, "verdict": verdicts.get(c.id, "No se puede evaluar")}
            for c in d.claims
        ],
        "data_checks": status_counts,
        "data_findings": [
            f"[{c.status}] {c.description}: {c.details[:200]}"
            for c in d.data_checks
            if c.status in ("No coincide", "Falló")
        ][:8],
        "data_files": sorted({f for c in d.data_checks for f in c.files}),
        "documented_issues": d.reporting_gaps.documented_issues,
        "missing_information": d.reporting_gaps.missing_information,
        "readme_excerpt": readme[:readme_chars],
    }
