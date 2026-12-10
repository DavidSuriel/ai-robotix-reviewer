import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import review
from src.core.pricing import ModelPrice
from src.core.schemas import DataCheck, LLMReview
from src.ingest import PaperBundle, PdfDoc
from src.verifier import paper_prefix, review_paper

RAW = {
    "title": "T",
    "summary": "S",
    "claims": ["El puntaje mejoró la discriminación en el modelo por sexo.",
               "La incidencia fue mayor en el tercil alto del puntaje.",
               "El estadístico C no cambió con los factores clínicos.",
               "La reclasificación neta fue de como máximo un 4 por ciento."],
    "evidence": [{"claim_id": 1, "verdict": "Verificada", "rationale": "r", "citations": [
        {"kind": "pdf", "document": "paper.pdf", "page": 1, "section_or_visual": "Abstract",
         "verbatim_quote": "uno dos tres cuatro cinco seis"}]}],
    "data_checks": [{"description": "recalc", "status": "Coincide", "details": "", "files": ["paper.pdf", "dbgap/x"]}],
    "documented_issues": [],
    "missing_information": [],
    "questions": ["q"],
}


class FakeModels:
    def __init__(self):
        self.calls = []

    async def generate_content(self, model, contents, config):
        self.calls.append((model, contents, config))
        meta = SimpleNamespace(prompt_token_count=1000, cached_content_token_count=0,
                               candidates_token_count=100, thoughts_token_count=50)
        return SimpleNamespace(parsed=LLMReview.model_validate(RAW), text=json.dumps(RAW), usage_metadata=meta)


def _bundle():
    return PaperBundle("01_x", Path("."), "readme", [PdfDoc("paper.pdf", ["uno dos tres"])], [])


def test_review_paper_forces_llm_data_checks_to_not_executed():
    fake = FakeModels()
    client = SimpleNamespace(aio=SimpleNamespace(models=fake))
    price = ModelPrice(input_per_1m=1, cached_input_per_1m=0.1, output_per_1m=10)
    res = asyncio.run(review_paper(client, _bundle(), "m", price,
                                   repro_checks=[DataCheck(description="x", status="Coincide")]))
    statuses = [c.status for c in res.dossier.data_checks]
    assert statuses == ["Coincide", "No ejecutado"]  # pipeline primero; LLM anulado
    assert res.dossier.data_checks[1].files == ["paper.pdf"]  # ruta inexistente filtrada
    assert "dbgap/x" in res.dossier.data_checks[1].details
    assert res.calls[0].cost_usd == (1000 * 1 + 150 * 10) / 1e6
    # Sin herramientas (sin grounding) y prefijo del paper primero.
    cfg = fake.calls[0][2]
    assert not cfg.tools
    assert fake.calls[0][1][0].parts[0].text.startswith("# PAPER_ID: 01_x")


def test_prefix_is_deterministic():
    assert paper_prefix(_bundle()) == paper_prefix(_bundle())


def test_run_data_repro_never_raises(tmp_path):
    (tmp_path / "t.csv").write_text("a,b\n1,2\n")
    checks = review.run_data_repro(tmp_path)
    assert checks and all(isinstance(c, DataCheck) for c in checks)


def test_fallback_dossier_written(tmp_path):
    d = review.fallback_dossier("p", "m", "boom", [])
    md = review.write_dossier(tmp_path, d)
    assert md.exists() and (tmp_path / "p" / "dossier.json").exists()
    assert "boom" in md.read_text()


def test_parse_args_defaults():
    a = review.parse_args(["data", "--out", "o"])
    assert a.model == review.DEFAULT_MODEL and a.limit == 0


def test_report_to_checks_maps_statuses():
    from src.data_repro import (
        DataCitation,
        DataReproductionReport,
        SkippedArtifact,
        TableProfileResult,
        VerificationCheck,
    )

    cit = DataCitation(file="data/t.csv", location="col a", verbatim_quote="a=1")
    rep = DataReproductionReport(
        paper_dir="x",
        tables=[TableProfileResult(file="data/t.csv", format="csv", status="ok"),
                TableProfileResult(file="data/big.xlsx", format="xlsx", status="ok")],
        matched_checks=[VerificationCheck(name="m", status="matched", detail="ok", citation=cit)],
        failed_checks=[VerificationCheck(name="f", status="mismatch", detail="no", citation=cit)],
        info_checks=[VerificationCheck(name="i", status="info", detail="chi2", citation=cit)],
        not_executed=[SkippedArtifact(file="data/x.rda", reason="binario")],
        errors=["boom"],
    )
    checks = review.report_to_checks(rep)
    by = {c.description.split(" ")[0]: c.status for c in checks}
    assert by["f"] == "No coincide" and by["m"] == "Coincide" and by["i"] == "Recalculado"
    assert any(c.status == "Falló" and c.details == "boom" for c in checks)
    assert any(c.status == "No ejecutado" and c.files == ["data/x.rda"] for c in checks)
    assert any(c.files == ["data/big.xlsx"] and c.status == "Recalculado" for c in checks)


def test_run_data_repro_records_failure(monkeypatch):
    import src.data_repro as dr

    def boom(_):
        raise RuntimeError("sandbox roto")

    monkeypatch.setattr(dr, "reproduce_paper_data", boom)
    [c] = review.run_data_repro(Path("."))
    assert c.status == "Falló" and "sandbox roto" in c.details


class RetryFake:
    """Primera llamada: cita inventada. Reintento: cita real de la página."""

    def __init__(self, fix_quote):
        self.fix_quote = fix_quote
        self.calls = []

    async def generate_content(self, model, contents, config):
        self.calls.append(contents)
        meta = SimpleNamespace(prompt_token_count=100, cached_content_token_count=80,
                               candidates_token_count=10, thoughts_token_count=0)
        if config.response_schema is LLMReview:
            raw = json.loads(json.dumps(RAW))
            raw["data_checks"] = []
            raw["evidence"][0]["citations"][0]["verbatim_quote"] = "esta frase inventada no aparece en ninguna página"
            return SimpleNamespace(parsed=LLMReview.model_validate(raw), text=json.dumps(raw), usage_metadata=meta)
        fix = {"fixes": [{"claim_id": 1, "citations": [
            {"kind": "pdf", "document": "paper.pdf", "page": 1, "section_or_visual": "Abstract",
             "verbatim_quote": self.fix_quote}]}]}
        return SimpleNamespace(parsed=None, text=json.dumps(fix), usage_metadata=meta)


PAGE = "The C statistic was 0.900 without the genotype score and 0.901 with it."


def _run_retry(fix_quote):
    fake = RetryFake(fix_quote)
    client = SimpleNamespace(aio=SimpleNamespace(models=fake))
    bundle = PaperBundle("01_x", Path("."), "", [PdfDoc("paper.pdf", [PAGE])], [])
    price = ModelPrice(input_per_1m=1, cached_input_per_1m=0.1, output_per_1m=10)
    return fake, asyncio.run(review_paper(client, bundle, "m", price))


def test_citation_retry_recovers_with_real_quote_and_same_prefix():
    fake, res = _run_retry("The C statistic was 0.900 without the genotype score")
    ev = res.dossier.evidence[0]
    # La cita se recupera (no se elimina); como solo cita paper.pdf, la regla anti-autoverificación
    # la deja en "No se puede evaluar".
    assert len(ev.citations) == 1
    assert ev.verdict == "No se puede evaluar" and ev.rationale.startswith("[Sin evidencia independiente")
    assert [c.step for c in res.calls] == ["review", "citation_retry"]
    st = res.dossier.citation_stats
    assert (st["first_pass_total"], st["first_pass_ok"], st["retries"], st["degraded_claims"]) == (1, 0, 1, 0)
    assert fake.calls[1][0] == fake.calls[0][0]  # mismo prefijo → caché implícita


def test_citation_retry_failure_degrades_verdict():
    _, res = _run_retry("otra frase inventada que tampoco existe en el paper")
    ev = res.dossier.evidence[0]
    assert ev.verdict == "No se puede evaluar" and ev.citations == []
    assert res.dossier.citation_stats["degraded_claims"] == 1
    assert res.dossier.citation_stats["removed_after_retry"] == 1
    assert any("micro-reintento" in w for w in res.dossier.warnings)


def test_collection_sanitizer_notes_are_warnings_not_errors(tmp_path, monkeypatch):
    from src.core.schemas import CrossPaperItem, LLMCollection, RunMetrics

    async def fake_summary(client, model, price, compacts):
        llm = LLMCollection(overview="o", contradictions=[], shared_data=[], additional_evidence=[
            CrossPaperItem(papers=["p"], description="x")])
        return llm, None, ["Referencias inexistentes eliminadas: p_falso#1"]

    monkeypatch.setattr(review, "summarize_collection", fake_summary)
    metrics = RunMetrics(model="m")
    args = review.parse_args([str(tmp_path), "--out", str(tmp_path)])
    d = review.fallback_dossier("p", "m", "x", [])
    asyncio.run(review.write_collection_summary([(d, "")], args, None, None, metrics))
    assert metrics.errors == []
    assert metrics.warnings == ["collection: Referencias inexistentes eliminadas: p_falso#1"]
    assert (tmp_path / "collection_summary.md").exists()


class StructureFake:
    """1ª respuesta: 2 reclamaciones en inglés. Regeneración: 4 en español."""

    def __init__(self):
        self.steps = []

    async def generate_content(self, model, contents, config):
        meta = SimpleNamespace(prompt_token_count=100, cached_content_token_count=0,
                               candidates_token_count=10, thoughts_token_count=0)
        raw = json.loads(json.dumps(RAW))
        raw["data_checks"] = []
        raw["evidence"][0]["citations"][0]["verbatim_quote"] = "The C statistic was 0.900 without the genotype"
        if len(contents) == 1:
            raw["claims"] = ["We found that the score was associated with the risk of diabetes.",
                             "The C statistic was 0.900 without the score and 0.901 with it."]
        self.steps.append(len(contents))
        return SimpleNamespace(parsed=LLMReview.model_validate(raw), text=json.dumps(raw), usage_metadata=meta)


def test_structure_retry_replaces_english_or_short_review():
    fake = StructureFake()
    client = SimpleNamespace(aio=SimpleNamespace(models=fake))
    bundle = PaperBundle("01_x", Path("."), "", [PdfDoc("paper.pdf", [PAGE])], [])
    price = ModelPrice(input_per_1m=1, cached_input_per_1m=0.1, output_per_1m=10)
    res = asyncio.run(review_paper(client, bundle, "m", price))
    assert [c.step for c in res.calls] == ["review", "structure_retry"]
    assert len(res.dossier.claims) == 4
    assert any("se regeneró" in w for w in res.dossier.warnings)
    assert not any("tras regenerar" in w for w in res.dossier.warnings)


def test_report_to_checks_collapses_repetitive_checks():
    from src.data_repro import DataCitation, DataReproductionReport, VerificationCheck

    items = [VerificationCheck(name="pvalue_range_check", status="matched", detail="ok",
                               citation=DataCitation(file="data/big.xlsx", location=f"col {i}",
                                                     verbatim_quote="p=0"))
             for i in range(21)]
    checks = review.report_to_checks(DataReproductionReport(paper_dir="x", matched_checks=items))
    assert len(checks) == 1
    assert checks[0].description == "pvalue_range_check ×21 (data/big.xlsx)"


def test_llm_not_executed_duplicates_of_pipeline_are_dropped():
    fake = FakeModels()
    client = SimpleNamespace(aio=SimpleNamespace(models=fake))
    price = ModelPrice(input_per_1m=1, cached_input_per_1m=0.1, output_per_1m=10)
    bundle = PaperBundle("01_x", Path("."), "readme", [PdfDoc("paper.pdf", ["uno dos tres"])], [])
    pipeline = [DataCheck(description="Archivo no ejecutable", status="No ejecutado", files=["paper.pdf"])]
    res = asyncio.run(review_paper(client, bundle, "m", price, repro_checks=pipeline))
    # RAW trae un data_check del LLM sobre paper.pdf (+ ruta falsa): su archivo real ya está cubierto.
    assert [c.description for c in res.dossier.data_checks].count("recalc") == 1
    fake2 = FakeModels()
    client2 = SimpleNamespace(aio=SimpleNamespace(models=fake2))
    only_real = json.loads(json.dumps(RAW))
    only_real["data_checks"][0]["files"] = ["paper.pdf"]

    async def gen(model, contents, config):
        r = await FakeModels.generate_content(fake2, model, contents, config)
        r.parsed = LLMReview.model_validate(only_real)
        return r

    fake2.generate_content = gen
    res2 = asyncio.run(review_paper(client2, bundle, "m", price, repro_checks=pipeline))
    assert [c.description for c in res2.dossier.data_checks] == ["Archivo no ejecutable"]
