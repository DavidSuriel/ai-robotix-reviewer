import asyncio
import json
from types import SimpleNamespace

from src.collection import sanitize, summarize_collection
from src.core.pricing import ModelPrice
from src.core.renderer import render_collection
from src.core.schemas import (
    Claim,
    CrossPaperItem,
    DataCheck,
    Dossier,
    EvidenceCheck,
    LLMCollection,
    ReportingGaps,
    compact_dossier,
)


def _d(pid, verdict="Verificada"):
    return Dossier(
        paper_id=pid, title=pid, model="m", summary="s",
        claims=[Claim(id=1, text="c")],
        evidence=[EvidenceCheck(claim_id=1, verdict=verdict, rationale="r")],
        data_checks=[DataCheck(description="x", status="No coincide", details="d", files=["data/a.csv"])],
        reporting_gaps=ReportingGaps(), questions=[],
    )


def _llm(papers_c, refs=None):
    return LLMCollection(
        overview="o",
        contradictions=[CrossPaperItem(papers=papers_c, description="choque", claim_refs=refs or [])],
        shared_data=[],
        additional_evidence=[CrossPaperItem(papers=["p1"], description="más datos")],
    )


def test_compact_dossier_fields():
    c = compact_dossier(_d("p1"), readme="R" * 5000)
    assert c["claims"] == [{"ref": "p1#1", "text": "c", "verdict": "Verificada"}]
    assert c["data_checks"] == {"No coincide": 1}
    assert c["data_findings"] and c["data_files"] == ["data/a.csv"]
    assert len(c["readme_excerpt"]) == 1500


def test_sanitize_drops_unknown_papers_and_refs():
    compacts = [compact_dossier(_d("p1")), compact_dossier(_d("p2"))]
    llm, notes = sanitize(_llm(["p1", "p2", "p9"], ["p1#1", "p2#7"]), compacts)
    assert llm.contradictions[0].papers == ["p1", "p2"]
    assert llm.contradictions[0].claim_refs == ["p1#1"]
    assert notes
    llm2, _ = sanitize(_llm(["p1", "p9"]), compacts)
    assert llm2.contradictions == []  # una contradicción necesita 2 artículos reales


def test_render_collection_table_and_sections():
    md = render_collection([_d("p2", "Contradicha"), _d("p1")], _llm(["p1", "p2"], ["p1#1"]))
    assert md.index("`p1`") < md.index("`p2`")
    assert "| `p2` | 1 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 |" in md
    for h in ("## Contradicciones entre artículos", "## Estudios que comparten datos o fuentes",
              "## Evidencia adicional necesaria"):
        assert h in md
    assert "_Ningún estudio comparte datos._" in md


def test_render_collection_without_llm():
    md = render_collection([_d("p1")], None, "boom")
    assert "boom" in md and "| `p1` |" in md


def test_summarize_collection_with_fake_client():
    out = _llm(["p1", "p2"])

    async def gen(model, contents, config):
        meta = SimpleNamespace(prompt_token_count=1000, cached_content_token_count=0,
                               candidates_token_count=100, thoughts_token_count=0)
        assert "p1#1" in contents[0].parts[0].text and not config.tools
        return SimpleNamespace(parsed=None, text=out.model_dump_json(), usage_metadata=meta)

    client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=gen)))
    compacts = [compact_dossier(_d("p1")), compact_dossier(_d("p2"))]
    llm, call, _ = asyncio.run(summarize_collection(client, "m", ModelPrice(
        input_per_1m=1, cached_input_per_1m=0.1, output_per_1m=10), compacts))
    assert call.step == "collection_summary" and call.cost_usd == 0.002
    assert json.loads(llm.model_dump_json())["contradictions"][0]["papers"] == ["p1", "p2"]
