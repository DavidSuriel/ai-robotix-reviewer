"""Revisión de un artículo con Gemini: un solo modelo, salida JSON estructurada, sin herramientas.

Sin Google Search Grounding ni otras tools: el modelo solo ve los archivos de la carpeta del paper.
El contexto del paper va SIEMPRE primero y es idéntico en todas las llamadas del mismo paper
(misma system_instruction + mismas partes iniciales) para aprovechar el Implicit Context Caching.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass

from google import genai
from google.genai import types
from pydantic import BaseModel

from src.core.citation_gate import Failure, finalize, gate_review
from src.core.pricing import ModelPrice, cost_usd, usage_from_metadata
from src.core.quality import enforce_independent_evidence, is_better, structural_problems
from src.core.schemas import (
    CallMetrics,
    DataCheck,
    Dossier,
    LLMCitationFixes,
    LLMReview,
    dossier_from_llm,
)
from src.ingest import PaperBundle, bundle_to_text
from src.targeted import has_tabular_data, targeted_verification

SYSTEM_INSTRUCTION = """Eres un revisor científico riguroso que audita la reproducibilidad de un artículo.
Trabajas SOLO con los archivos proporcionados de la carpeta del artículo (PDF por páginas, imágenes de
páginas con figuras, README y archivos de datos/código). No uses conocimiento externo sobre reseñas,
réplicas o retractaciones. Escribe todo en español, salvo las citas textuales, que van en el idioma original.

REGLAS DE CITAS (una cita inventada anula toda la revisión):
- Cita de PDF: kind="pdf", document = ruta del PDF (p. ej. "paper.pdf" o "supplements/supplementary_information.pdf"),
  page = número N del marcador [PAGE N] bajo el que aparece el texto (empieza en 1; NO uses números de
  línea ni la numeración impresa de la revista), section_or_visual = sección, tabla o figura,
  verbatim_quote = 8 a 16 palabras COPIADAS EXACTAMENTE del texto de esa página, sin parafrasear,
  sin corregir erratas y sin unir fragmentos separados.
- Cita de archivo: kind="file", document = ruta relativa (p. ej. "data/tabla.csv"),
  location = "líneas N-M" o "hoja 'X', fila N, columna Y", verbatim_quote = el valor o texto exacto.
- Si una afirmación solo se ve en una imagen sin texto extraíble, no la cites textualmente.
- Si no encuentras una cita exacta que respalde el veredicto, usa "No se puede evaluar".
"""

TASK = """TAREA: produce la revisión en el esquema JSON pedido.
1. title: título del artículo tal como aparece.
2. summary: resumen de máximo 130 palabras.
3. claims: entre 4 y 7 reclamaciones principales (nunca menos de 4) QUE HACEN LOS AUTORES sobre sus
   RESULTADOS (no descripciones de métodos), enunciadas fielmente y con sus cifras, REDACTADAS EN ESPAÑOL:
   tradúcelas, no copies frases en inglés (el texto original va solo en verbatim_quote). Prohibido
   inventar, exagerar o negar reclamaciones para poder contradecirlas: cada una debe poder rastrearse a una frase del artículo.
4. evidence: una entrada por reclamación (claim_id = posición 1..n). Que el artículo AFIRME algo no lo
   verifica: citar solo la prosa de paper.pdf es autoverificación circular. verdict:
   - "Verificada" SOLO si una fuente independiente de la prosa lo confirma: un archivo de datos/código del
     paquete con las cifras de la reclamación (cita su fila/línea exacta) o un recálculo de los RESULTADOS
     DE REPRODUCCIÓN que coincide. Si el archivo es solo una transcripción de una tabla del propio artículo,
     dilo en el rationale ("consistencia con la tabla transcrita, no reproducción independiente").
   - Los recálculos "[Script dirigido]" los escribió un modelo y pueden tener errores: una discrepancia
     solo justifica "Contradicha" si es grande y plausible. Diferencias de pocas filas/unidades en conteos
     (típicas de filas de notas al pie, encabezados o totales) o resultados absurdos (0 elementos, errores)
     NO contradicen al artículo: usa "No se puede evaluar" y explica que el recálculo no es concluyente.
   - "Contradicha" si un recálculo, un archivo de datos u otra
     tabla/página del paquete muestra un valor o conclusión incompatible con lo afirmado (incluye
     estadísticos que no cuadran con sus propias cifras, denominadores distintos o erratas).
   - "No se puede evaluar" cuando la única evidencia es la prosa del artículo, cuando los datos están bajo
     acceso controlado o no incluidos, o cuando el archivo que la respaldaría no pudo leerse.
   Audita activamente: consistencia entre texto, tablas y archivos de datos, y denominadores (N) que
   cambian entre secciones. Usa solo el artículo y los datos de los autores: no hay ni debes suponer
   correcciones, comentarios, retractaciones ni reanálisis de terceros.
   rationale: 1-3 frases. Incluye 1-2 citas exactas por veredicto (también para "No se puede evaluar"
   cuando cites la afirmación del autor). Las citas de archivo deben ser el contenido literal de la
   fila/línea indicada en location (nunca un número suelto sin fila, ni texto con "[truncado]").
5. data_checks: SIEMPRE con status "No ejecutado" (tú no ejecutas código); {repro_rule}
   En files usa solo rutas que existan en el paquete (lista vacía si el dato no está incluido).
   Incluye una entrada por cada archivo que no se pudo leer o dato no incluido
   (p. ej. acceso controlado), indicando qué habría que recalcular con él.
6. documented_issues: problemas que los propios autores reconocen en el artículo (limitaciones,
   advertencias metodológicas). missing_information: información que falta para reproducir el trabajo.
   No mezcles ambas listas.
7. questions: 3-6 preguntas concretas para los autores.
"""

REPRO_RULE_WITH = """los RESULTADOS DE REPRODUCCIÓN de abajo ya se añaden al dossier tal cual: NO los repitas.
   Úsalos solo como evidencia (cita el archivo) y lista aquí únicamente lo que quedó sin ejecutar."""
REPRO_RULE_WITHOUT = """el pipeline NO ejecutó ningún cálculo para este artículo. NO afirmes haber
   recalculado nada: describe qué comprobación concreta se haría con cada tabla o script disponible."""


@dataclass
class ReviewResult:
    dossier: Dossier
    calls: list[CallMetrics]


def make_client() -> genai.Client:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Falta GEMINI_API_KEY en el entorno")
    return genai.Client(api_key=key)


def paper_prefix(bundle: PaperBundle) -> list[types.Part]:
    """Partes iniciales idénticas para todas las llamadas del mismo paper (caché implícita)."""
    parts = [types.Part.from_text(text=bundle_to_text(bundle))]
    for doc in bundle.pdfs:
        for page in sorted(doc.renders):
            parts.append(types.Part.from_text(text=f"[IMAGEN de {doc.rel_path}, PAGE {page}]"))
            parts.append(types.Part.from_bytes(data=doc.renders[page], mime_type="image/png"))
    return parts


def _format_repro(checks: list[DataCheck]) -> str:
    if not checks:
        return "RESULTADOS DE REPRODUCCIÓN: ninguno."
    lines = ["RESULTADOS DE REPRODUCCIÓN (ejecutados por el pipeline, no por ti):"]
    for c in checks:
        lines.append(f"- [{c.status}] {c.description} :: {c.details} (archivos: {', '.join(c.files)})")
    return "\n".join(lines)


async def _generate(
    client: genai.Client,
    model: str,
    contents: list[types.Content],
    schema: type[BaseModel] = LLMReview,
    attempts: int = 3,
) -> types.GenerateContentResponse:
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=schema,
    )
    last: Exception | None = None
    for i in range(attempts):
        try:
            return await client.aio.models.generate_content(model=model, contents=contents, config=config)
        except Exception as exc:  # noqa: BLE001 - errores transitorios de red/cuota
            last = exc
            await asyncio.sleep(2 * (i + 1) ** 2)
    raise RuntimeError(f"Gemini falló tras {attempts} intentos: {last}") from last


def _parse[T: BaseModel](resp: types.GenerateContentResponse, schema: type[T]) -> T:
    if isinstance(resp.parsed, schema):
        return resp.parsed
    if not resp.text:
        raise ValueError("Respuesta vacía del modelo")
    return schema.model_validate_json(resp.text)


STRUCTURE_PROMPT = """AVISO: tu revisión incumple las reglas: {problems}.
Rehaz la revisión COMPLETA en el mismo esquema JSON: entre 4 y 7 reclamaciones de resultados redactadas en
español, resumen en español y las mismas reglas de citas exactas."""


RETRY_PROMPT = """POLICÍA DE CITAS: estas citas NO se encontraron en el texto real indicado.
Para cada reclamación listada, devuelve citas de reemplazo copiadas EXACTAMENTE del texto bajo el
marcador [PAGE N] correcto (8-16 palabras) o el valor exacto del archivo. Si no existe una cita exacta
que respalde el veredicto, devuelve una lista de citas vacía para esa reclamación.
{items}"""


def _metrics(bundle: PaperBundle, step: str, model: str, resp, price: ModelPrice, secs: float) -> CallMetrics:
    usage = usage_from_metadata(resp.usage_metadata)
    return CallMetrics(paper_id=bundle.paper_id, step=step, model=model, usage=usage,
                       cost_usd=cost_usd(usage, price), seconds=round(secs, 2))


def _describe_failures(raw: LLMReview, failures: list[Failure]) -> str:
    lines = []
    for f in failures:
        claim = raw.claims[f.claim_id - 1] if 0 < f.claim_id <= len(raw.claims) else "?"
        where = f"{f.citation.document} p.{f.citation.page}" if f.citation.kind == "pdf" else (
            f"{f.citation.document} ({f.citation.location})")
        lines.append(f'- claim_id={f.claim_id} ("{claim}"): cita "{f.citation.verbatim_quote}" en {where} → '
                     f"{f.reason}")
    return "\n".join(lines)


def _apply_fixes(raw: LLMReview, failures: list[Failure], fixes: LLMCitationFixes) -> None:
    failed_ids = {id(f.citation) for f in failures}
    new_by_claim = {fx.claim_id: fx.citations for fx in fixes.fixes}
    for ev in raw.evidence:
        if ev.claim_id not in {f.claim_id for f in failures}:
            continue
        kept = [c for c in ev.citations if id(c) not in failed_ids]
        ev.citations = kept + list(new_by_claim.get(ev.claim_id, []))


async def gate_with_retry(
    client: genai.Client,
    bundle: PaperBundle,
    model: str,
    price: ModelPrice,
    contents: list[types.Content],
    first_text: str,
    raw: LLMReview,
) -> tuple[list[CallMetrics], list[str], dict[str, int]]:
    """Valida citas; 1 micro-reintento con el mismo prefijo; lo que siga fallando se degrada."""

    def pages_of(doc: str) -> list[str] | None:
        return next((d.pages for d in bundle.pdfs if d.rel_path == doc), None)

    first_total = sum(len(ev.citations) for ev in raw.evidence)
    failures, notes = gate_review(raw, pages_of, bundle.full_file_text)
    stats = {
        "first_pass_total": first_total,
        "first_pass_ok": first_total - len(failures),
        "page_corrected": sum(1 for n in notes if "desfase" in n),
        "retries": 0,
        "removed_after_retry": 0,
        "degraded_claims": 0,
    }
    calls: list[CallMetrics] = []
    if not failures:
        return calls, notes, stats
    stats["retries"] = 1
    notes.append(f"Policía de citas: {len(failures)} cita(s) fallaron; se hizo 1 micro-reintento")
    retry_contents = [
        *contents,
        types.Content(role="model", parts=[types.Part.from_text(text=first_text)]),
        types.Content(role="user", parts=[types.Part.from_text(
            text=RETRY_PROMPT.format(items=_describe_failures(raw, failures)))]),
    ]
    try:
        t0 = time.perf_counter()
        resp = await _generate(client, model, retry_contents, schema=LLMCitationFixes, attempts=2)
        calls.append(_metrics(bundle, "citation_retry", model, resp, price, time.perf_counter() - t0))
        _apply_fixes(raw, failures, _parse(resp, LLMCitationFixes))
        failures, more = gate_review(raw, pages_of, bundle.full_file_text)
        notes += more
    except Exception as exc:  # noqa: BLE001 - sin reintento válido, se degradan las citas fallidas
        notes.append(f"Micro-reintento falló: {type(exc).__name__}: {exc}")
    before = {ev.claim_id: ev.verdict for ev in raw.evidence}
    notes += finalize(raw, failures)
    stats["removed_after_retry"] = len(failures)
    stats["degraded_claims"] = sum(1 for ev in raw.evidence if ev.verdict != before[ev.claim_id])
    return calls, notes, stats


async def review_paper(
    client: genai.Client,
    bundle: PaperBundle,
    model: str,
    price: ModelPrice,
    repro_checks: list[DataCheck] | None = None,
    targeted: bool = True,
) -> ReviewResult:
    repro_checks = list(repro_checks or [])
    prefix = paper_prefix(bundle)
    calls: list[CallMetrics] = []
    script = ""
    if targeted and has_tabular_data(bundle):
        try:
            async def gen(contents, schema):
                return await _generate(client, model, contents, schema=schema, attempts=2)

            t_checks, script, t_resp, t_secs = await targeted_verification(gen, _parse, prefix, bundle)
            calls.append(_metrics(bundle, "targeted_script", model, t_resp, price, t_secs))
            repro_checks = t_checks + repro_checks
        except Exception as exc:  # noqa: BLE001 - nunca detener el pipeline
            repro_checks.insert(0, DataCheck(description="[Script dirigido] generación/ejecución", status="Falló",
                                             details=f"{type(exc).__name__}: {exc}"))
    executed = [c for c in repro_checks if c.status != "No ejecutado"]
    task = TASK.format(repro_rule=REPRO_RULE_WITH if executed else REPRO_RULE_WITHOUT)
    contents = [
        types.Content(
            role="user",
            parts=[*prefix, types.Part.from_text(text=task + "\n" + _format_repro(repro_checks))],
        )
    ]

    t0 = time.perf_counter()
    resp = await _generate(client, model, contents)
    calls.append(_metrics(bundle, "review", model, resp, price, time.perf_counter() - t0))

    raw = _parse(resp, LLMReview)
    first_text = resp.text or raw.model_dump_json()
    structure_notes: list[str] = []
    problems = structural_problems(raw)
    if problems:
        # 1 regeneración con el mismo prefijo (caché implícita); solo se usa si no empeora.
        fix_contents = [
            *contents,
            types.Content(role="model", parts=[types.Part.from_text(text=first_text)]),
            types.Content(role="user", parts=[types.Part.from_text(
                text=STRUCTURE_PROMPT.format(problems="; ".join(problems)))]),
        ]
        try:
            t1 = time.perf_counter()
            resp2 = await _generate(client, model, fix_contents, attempts=2)
            calls.append(_metrics(bundle, "structure_retry", model, resp2, price, time.perf_counter() - t1))
            raw2 = _parse(resp2, LLMReview)
            if is_better(raw2, raw):
                raw, first_text = raw2, resp2.text or raw2.model_dump_json()
            structure_notes.append(f"Estructura: {'; '.join(problems)} → se regeneró la revisión")
        except Exception as exc:  # noqa: BLE001
            structure_notes.append(f"Regeneración por estructura falló: {type(exc).__name__}: {exc}")
        remaining = structural_problems(raw)
        if remaining:
            structure_notes.append(f"Estructura tras regenerar: {'; '.join(remaining)}")
    retry_calls, gate_notes, gate_stats = await gate_with_retry(
        client, bundle, model, price, contents, first_text, raw
    )
    calls += retry_calls
    gate_notes += enforce_independent_evidence(raw)
    # El modelo no ejecuta código: solo el pipeline puede reportar Coincide/No coincide/Falló.
    known = {f.rel_path for f in bundle.files} | {d.rel_path for d in bundle.pdfs}
    skipped = {f for c in repro_checks if c.status == "No ejecutado" for f in c.files}
    raw.data_checks = [dc for dc in raw.data_checks if not (dc.files and set(dc.files) <= skipped)]
    for dc in raw.data_checks:
        fake = [f for f in dc.files if f not in known]
        if fake:
            dc.files = [f for f in dc.files if f in known]
            dc.details = f"{dc.details} (referencias externas, no incluidas en el paquete: {', '.join(fake)})"
        if dc.status != "No ejecutado":
            dc.details = f"[Estado '{dc.status}' del modelo anulado: el LLM no ejecuta código] {dc.details}"
            dc.status = "No ejecutado"
    dossier = dossier_from_llm(raw, bundle.paper_id, model, extra_data_checks=repro_checks)
    dossier.warnings = structure_notes + gate_notes + dossier.warnings
    dossier.citation_stats = gate_stats
    dossier.verification_script = script
    for doc in bundle.pdfs:
        dossier.warnings += doc.errors
    return ReviewResult(dossier=dossier, calls=calls)
