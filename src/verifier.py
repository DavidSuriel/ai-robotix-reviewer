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

from src.core.pricing import ModelPrice, cost_usd, usage_from_metadata
from src.core.schemas import CallMetrics, DataCheck, Dossier, LLMReview, dossier_from_llm
from src.ingest import PaperBundle, bundle_to_text

SYSTEM_INSTRUCTION = """Eres un revisor científico riguroso que audita la reproducibilidad de un artículo.
Trabajas SOLO con los archivos proporcionados de la carpeta del artículo (PDF por páginas, imágenes de
páginas con figuras, README y archivos de datos/código). No uses conocimiento externo sobre reseñas,
réplicas o retractaciones. Escribe todo en español, salvo las citas textuales, que van en el idioma original.

REGLAS DE CITAS (una cita inventada anula toda la revisión):
- Cita de PDF: kind="pdf", document = ruta del PDF (p. ej. "paper.pdf" o "supplements/correction.pdf"),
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
3. claims: entre 4 y 7 reclamaciones principales QUE HACEN LOS AUTORES, enunciadas fielmente tal como
   el artículo las afirma (con sus cifras). Prohibido inventar, exagerar o negar reclamaciones para
   poder contradecirlas: cada una debe poder rastrearse a una frase del artículo.
4. evidence: una entrada por reclamación (claim_id = posición 1..n). verdict:
   "Verificada" si los datos, tablas o resultados del paquete la respaldan; "Contradicha" solo si OTRA
   fuente del paquete (CSV/hojas de datos, corrección, suplemento, otra tabla o página) muestra un valor o
   conclusión distinto al que afirman los autores; "No se puede evaluar" si falta información.
   rationale: 1-3 frases. Incluye 1-2 citas exactas por veredicto.
5. data_checks: SIEMPRE con status "No ejecutado" (tú no ejecutas código); {repro_rule}
   En files usa solo rutas que existan en el paquete (lista vacía si el dato no está incluido).
   Incluye una entrada por cada archivo que no se pudo leer o dato no incluido
   (p. ej. acceso controlado), indicando qué habría que recalcular con él.
6. documented_issues: problemas ya documentados en el paquete (correcciones, erratas, limitaciones que
   los autores reconocen). missing_information: información que falta para reproducir el trabajo.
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
    client: genai.Client, model: str, contents: list[types.Content], attempts: int = 3
) -> types.GenerateContentResponse:
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=LLMReview,
    )
    last: Exception | None = None
    for i in range(attempts):
        try:
            return await client.aio.models.generate_content(model=model, contents=contents, config=config)
        except Exception as exc:  # noqa: BLE001 - errores transitorios de red/cuota
            last = exc
            await asyncio.sleep(2 * (i + 1) ** 2)
    raise RuntimeError(f"Gemini falló tras {attempts} intentos: {last}") from last


def _parse(resp: types.GenerateContentResponse) -> LLMReview:
    if isinstance(resp.parsed, LLMReview):
        return resp.parsed
    if not resp.text:
        raise ValueError("Respuesta vacía del modelo")
    return LLMReview.model_validate_json(resp.text)


async def review_paper(
    client: genai.Client,
    bundle: PaperBundle,
    model: str,
    price: ModelPrice,
    repro_checks: list[DataCheck] | None = None,
) -> ReviewResult:
    repro_checks = list(repro_checks or [])
    executed = [c for c in repro_checks if c.status != "No ejecutado"]
    task = TASK.format(repro_rule=REPRO_RULE_WITH if executed else REPRO_RULE_WITHOUT)
    contents = [
        types.Content(
            role="user",
            parts=[*paper_prefix(bundle), types.Part.from_text(text=task + "\n" + _format_repro(repro_checks))],
        )
    ]

    t0 = time.perf_counter()
    resp = await _generate(client, model, contents)
    elapsed = time.perf_counter() - t0
    usage = usage_from_metadata(resp.usage_metadata)
    call = CallMetrics(
        paper_id=bundle.paper_id,
        step="review",
        model=model,
        usage=usage,
        cost_usd=cost_usd(usage, price),
        seconds=round(elapsed, 2),
    )

    raw = _parse(resp)
    # El modelo no ejecuta código: solo el pipeline puede reportar Coincide/No coincide/Falló.
    known = {f.rel_path for f in bundle.files} | {d.rel_path for d in bundle.pdfs}
    for dc in raw.data_checks:
        fake = [f for f in dc.files if f not in known]
        if fake:
            dc.files = [f for f in dc.files if f in known]
            dc.details = f"{dc.details} (referencias externas, no incluidas en el paquete: {', '.join(fake)})"
        if dc.status != "No ejecutado":
            dc.details = f"[Estado '{dc.status}' del modelo anulado: el LLM no ejecuta código] {dc.details}"
            dc.status = "No ejecutado"
    dossier = dossier_from_llm(raw, bundle.paper_id, model, extra_data_checks=repro_checks)
    for doc in bundle.pdfs:
        dossier.warnings += doc.errors
    return ReviewResult(dossier=dossier, calls=[call])
