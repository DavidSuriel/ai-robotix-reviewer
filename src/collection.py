"""Resumen de la colección: una llamada al LLM con los JSON compactos de todos los dossiers."""

from __future__ import annotations

import json
import time

from google import genai
from google.genai import types

from src.core.pricing import ModelPrice, cost_usd, usage_from_metadata
from src.core.schemas import CallMetrics, CrossPaperItem, LLMCollection

COLLECTION_SYSTEM = """Eres un editor científico que compara los dossiers de revisión de una colección de
artículos. Solo usas los JSON compactos proporcionados (generados a partir de los archivos de cada
carpeta); no usas conocimiento externo ni buscas reseñas. Escribe en español."""

COLLECTION_TASK = """A partir de estos dossiers compactos (JSON), produce:
- overview: 3-5 frases sobre el estado de reproducibilidad de la colección.
- contradictions: contradicciones o tensiones ENTRE artículos (resultados incompatibles, mismas
  variables con conclusiones opuestas, inconsistencias de cifras). Si no hay, lista vacía. No
  presentes como contradicción algo que solo es un tema distinto.
- shared_data: estudios que comparten datos, cohortes, repositorios o fuentes (según readme_excerpt,
  data_files y claims). Si ninguno comparte, lista vacía.
- additional_evidence: qué evidencia adicional se necesita (por artículo o para varios).
En papers usa SOLO paper_id existentes; en claim_refs usa SOLO valores 'ref' existentes.

DOSSIERS:
{payload}"""


def sanitize(llm: LLMCollection, compacts: list[dict]) -> tuple[LLMCollection, list[str]]:
    """Elimina paper_id y referencias que no existen (cero referencias inventadas)."""
    ids = {c["paper_id"] for c in compacts}
    refs = {cl["ref"] for c in compacts for cl in c["claims"]}
    notes: list[str] = []

    def clean(items: list[CrossPaperItem], min_papers: int) -> list[CrossPaperItem]:
        kept = []
        for it in items:
            bad = [p for p in it.papers if p not in ids] + [r for r in it.claim_refs if r not in refs]
            if bad:
                notes.append(f"Referencias inexistentes eliminadas: {', '.join(bad)}")
            it.papers = [p for p in it.papers if p in ids]
            it.claim_refs = [r for r in it.claim_refs if r in refs]
            if len(set(it.papers)) >= min_papers:
                kept.append(it)
            else:
                notes.append(f"Elemento descartado (artículos insuficientes): {it.description[:80]}")
        return kept

    llm.contradictions = clean(llm.contradictions, 2)
    llm.shared_data = clean(llm.shared_data, 2)
    llm.additional_evidence = clean(llm.additional_evidence, 1)
    return llm, notes


async def summarize_collection(
    client: genai.Client, model: str, price: ModelPrice, compacts: list[dict]
) -> tuple[LLMCollection, CallMetrics, list[str]]:
    payload = json.dumps(compacts, ensure_ascii=False, indent=1)
    t0 = time.perf_counter()
    resp = await client.aio.models.generate_content(
        model=model,
        contents=[types.Content(role="user", parts=[types.Part.from_text(text=COLLECTION_TASK.format(
            payload=payload))])],
        config=types.GenerateContentConfig(
            system_instruction=COLLECTION_SYSTEM,
            response_mime_type="application/json",
            response_schema=LLMCollection,
        ),
    )
    usage = usage_from_metadata(resp.usage_metadata)
    call = CallMetrics(paper_id="_collection", step="collection_summary", model=model, usage=usage,
                       cost_usd=cost_usd(usage, price), seconds=round(time.perf_counter() - t0, 2))
    parsed = resp.parsed if isinstance(resp.parsed, LLMCollection) else LLMCollection.model_validate_json(
        resp.text or "")
    llm, notes = sanitize(parsed, compacts)
    return llm, call, notes
