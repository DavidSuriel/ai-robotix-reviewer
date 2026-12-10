"""Verificación dirigida: el LLM escribe UN script corto que recalcula cifras del artículo a partir de
los archivos de datos del paquete; el pipeline lo ejecuta en el sandbox de src/data_repro.py
(TemporaryDirectory, timeout=30, sin red ni instalación de paquetes).

El script se pide con el MISMO prefijo del paper que la revisión (caché implícita). Sus resultados
entran como RESULTADOS DE REPRODUCCIÓN en la revisión, y el código queda guardado junto al dossier.
"""

from __future__ import annotations

import asyncio
import re
import time

from google.genai import types
from pydantic import BaseModel

from src.core.schemas import DataCheck
from src.ingest import PaperBundle

SCRIPT_TIMEOUT = 30
SCRIPT_NAME = "verificacion_dirigida.py"
MAX_SCRIPT_CHECKS = 12
START = "__DATA_REPRO_JSON_START__"
END = "__DATA_REPRO_JSON_END__"

SCRIPT_TASK = """TAREA PREVIA (verificación dirigida): escribe UN script de Python corto que RECALCULE desde
los archivos de datos de este paquete las cifras clave que el artículo reporta (conteos, porcentajes,
proporciones, sensibilidades/especificidades, pruebas estadísticas a partir de los conteos, sumas, y si
los encabezados de los datos reflejan las correcciones publicadas). Elige 3-8 comprobaciones con mayor
valor para verificar las reclamaciones principales.

Reglas del script:
- Solo pandas, numpy, scipy, openpyxl, json, math, re. Sin red, sin subprocess, sin instalar nada,
  sin escribir archivos. Rutas relativas tal como aparecen en el paquete (p. ej. "data/x.csv").
- Debe terminar en menos de 25 s: en archivos grandes lee solo las hojas/columnas necesarias
  (pd.read_excel(..., sheet_name="X", usecols=...)); tamaños: {sizes}
- Usa try/except por comprobación: un fallo no debe impedir las demás. Si una comprobación falla,
  repórtala con "status": "error" y el mensaje en "detail" (nunca como "mismatch").
- Las hojas de los autores tienen títulos, filas vacías, notas al pie ("NA: ...", "†...") y totales:
  antes de contar, quédate solo con filas cuyo identificador de muestra/paciente/gen no sea nulo y
  tenga el formato de los datos; imprime en "detail" cuántas filas excluiste y por qué.
- Si un resultado es implausible (0 elementos, columnas inexistentes), revisa tu lógica: probablemente
  es un error del script, no del artículo; márcalo "error".
- "reported" es el valor que afirma el artículo y "reported_source" dónde ("paper.pdf p. N" o tabla);
  "computed" es lo que calcula el script; "status" es "matched", "mismatch", "info" (sin valor publicado
  con el que comparar) o "error". Usa tolerancias de redondeo razonables y explícalas en "detail".
- Al final imprime exactamente:
  print("{start}"); print(json.dumps({{"checks": checks}}, default=str)); print("{end}")
  donde checks es una lista de dicts con: description, file, location, reported, reported_source,
  computed, status, detail.
Escribe description y detail en español."""


class LLMScript(BaseModel):
    script: str


def has_tabular_data(bundle: PaperBundle) -> bool:
    return any(f.kind in ("table", "excel") and f.readable for f in bundle.files)


def _sizes(bundle: PaperBundle) -> str:
    out = []
    for f in bundle.files:
        if f.kind in ("table", "excel"):
            try:
                out.append(f"{f.rel_path}={(bundle.root / f.rel_path).stat().st_size / 1e6:.1f} MB")
            except OSError:
                continue
    return ", ".join(out)


def script_task(bundle: PaperBundle) -> str:
    return SCRIPT_TASK.format(sizes=_sizes(bundle), start=START, end=END)


STATUS = {"matched": "Coincide", "mismatch": "No coincide", "info": "Recalculado"}


_ERROR_RE = re.compile(
    r"(error (en|al|de c[aá]lculo)|exception|traceback|\w+error\b|not found|no se encontr)", re.IGNORECASE
)


def _looks_failed(item: dict) -> bool:
    """Una comprobación cuyo cálculo falló no puede reportarse como discrepancia."""
    computed = item.get("computed")
    if computed is None or (isinstance(computed, str) and not computed.strip()):
        return True
    return bool(_ERROR_RE.search(f"{computed} {item.get('detail', '')}"))


MINOR_REL_DIFF = 0.02  # <2 %: típico de filas de notas/encabezados o redondeo, no concluyente
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def minor_difference(reported: object, computed: object) -> bool:
    """True si todas las cifras de reported y computed difieren menos de MINOR_REL_DIFF."""
    a = [float(x) for x in _NUM.findall(str(reported).replace(",", ""))]
    b = [float(x) for x in _NUM.findall(str(computed).replace(",", ""))]
    if not a or len(a) != len(b):
        return False
    return all(abs(x - y) <= MINOR_REL_DIFF * max(abs(x), abs(y), 1e-12) for x, y in zip(a, b, strict=True))


def result_to_checks(result) -> list[DataCheck]:
    """Convierte un ScriptExecutionResult en DataCheck (sin lanzar nunca)."""
    if result.status != "ok" or not isinstance(result.parsed_json, dict):
        err = (result.error or result.stderr or "sin JSON de resultados").strip()[-400:]
        return [DataCheck(description=f"[Script dirigido] {SCRIPT_NAME}", status="Falló",
                          details=f"estado={result.status}: {err}", files=[])]
    checks: list[DataCheck] = []
    for item in (result.parsed_json.get("checks") or [])[:MAX_SCRIPT_CHECKS]:
        if not isinstance(item, dict):
            continue
        status = STATUS.get(str(item.get("status", "")).lower(), "Recalculado")
        if str(item.get("status", "")).lower() == "error" or _looks_failed(item):
            status = "Falló"
        reported = item.get("reported")
        if status == "No coincide" and minor_difference(reported, item.get("computed")):
            status = "Recalculado"
            item["detail"] = (f"Diferencia menor (<{MINOR_REL_DIFF:.0%}) no concluyente: suele deberse a filas de "
                              f"notas, encabezados o redondeo. {item.get('detail', '')}")
        detail = (f"reportado={reported} ({item.get('reported_source', '¿?')}); calculado={item.get('computed')}; "
                  f"{item.get('detail', '')}").strip()
        loc = f" ({item['location']})" if item.get("location") else ""
        file = str(item.get("file") or "")
        checks.append(DataCheck(description=f"[Script dirigido] {item.get('description', '')}{loc}",
                                status=status, details=detail[:600], files=[file] if file else []))
    if not checks:
        checks.append(DataCheck(description=f"[Script dirigido] {SCRIPT_NAME}", status="Falló",
                                details="el script terminó sin comprobaciones"))
    return checks


async def targeted_verification(generate, parse, prefix_parts, bundle: PaperBundle):
    """Devuelve (checks, script, response, seconds). `generate`/`parse` vienen del verifier."""
    from src.data_repro import run_verification_script

    contents = [types.Content(role="user", parts=[*prefix_parts, types.Part.from_text(text=script_task(bundle))])]
    t0 = time.perf_counter()
    resp = await generate(contents, LLMScript)
    secs = time.perf_counter() - t0
    script = parse(resp, LLMScript).script
    result = await asyncio.to_thread(
        run_verification_script, script, bundle.root, SCRIPT_TIMEOUT, SCRIPT_NAME
    )
    return result_to_checks(result), script, resp, secs
