"""CLI: uv run review.py <input_dir> --out <output_dir> [--model M] [--limit N]

Genera por artículo `<out>/<paper_id>/dossier.md` + `dossier.json`, y `<out>/run_metrics.json`
con tokens reales (prompt, cached, output, thoughts), costo USD y tiempos.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import traceback
from pathlib import Path

from dotenv import load_dotenv

from src.collection import summarize_collection
from src.core.exclusion import RULE
from src.core.pricing import load_pricing, price_for
from src.core.renderer import render_collection, render_markdown
from src.core.schemas import DataCheck, Dossier, ReportingGaps, RunMetrics, compact_dossier
from src.ingest import discover_papers, ingest_paper
from src.verifier import make_client, review_paper

DEFAULT_MODEL = "gemini-3.5-flash"
MAX_CONCURRENCY = 3  # RAM del servidor: 4 GiB


REPRO_STATUS = {"matched": "Coincide", "mismatch": "No coincide", "info": "Recalculado", "failed": "Falló"}
MAX_REPRO_CHECKS = 25
COLLAPSE_AT = 3


def report_to_checks(report) -> list[DataCheck]:
    """Convierte un DataReproductionReport de src/data_repro en DataCheck del dossier."""
    checks: list[DataCheck] = []
    executed = report.failed_checks + report.matched_checks + report.info_checks
    # Colapsar comprobaciones homogéneas repetidas (p. ej. 21 pvalue_range_check en un mismo libro).
    groups: dict[tuple[str, str, str], list] = {}
    for chk in executed:
        groups.setdefault((chk.name, chk.citation.file, chk.status), []).append(chk)
    rows = []
    for (name, file, status), items in groups.items():
        if len(items) > COLLAPSE_AT:
            locs = "; ".join(i.citation.location for i in items[:3])
            rows.append(DataCheck(
                description=f"{name} ×{len(items)} ({file})",
                status=REPRO_STATUS.get(status, "Recalculado"),
                details=f"{len(items)} comprobaciones del mismo tipo; ejemplo: {items[0].detail} "
                f"Ubicaciones (primeras 3): {locs}",
                files=[file],
            ))
        else:
            rows += [DataCheck(
                description=f"{c.name} ({c.citation.location})",
                status=REPRO_STATUS.get(c.status, "Recalculado"),
                details=f"{c.detail} Valores leídos: {c.citation.verbatim_quote}",
                files=[c.citation.file],
            ) for c in items]
    checks += rows[:MAX_REPRO_CHECKS]
    if len(rows) > MAX_REPRO_CHECKS:
        checks.append(DataCheck(
            description="Comprobaciones adicionales omitidas del dossier",
            status="Recalculado",
            details=f"{len(rows) - MAX_REPRO_CHECKS} comprobaciones más no listadas.",
        ))
    checked_files = {c.citation.file for c in executed}
    for tbl in report.tables:
        if tbl.status == "ok" and tbl.file not in checked_files:
            checks.append(DataCheck(
                description="Perfilado de tabla sin comprobaciones automáticas aplicables",
                status="Recalculado",
                details=f"{len(tbl.sheets)}/{tbl.total_sheets or len(tbl.sheets)} hoja(s) perfiladas en "
                f"{tbl.duration_seconds:.1f}s; no se detectaron columnas con reglas de verificación.",
                files=[tbl.file],
            ))
    for run in report.script_runs:
        status = "Recalculado" if run.status == "ok" else "Falló"
        out = (run.stdout or run.error or run.stderr or "").strip()[:300]
        checks.append(DataCheck(description=f"Ejecución de script {run.name}", status=status,
                                details=f"estado={run.status}; {out}", files=[run.name]))
    for err in report.errors:
        checks.append(DataCheck(description="Error de ejecución", status="Falló", details=err))
    for item in report.not_executed:
        checks.append(DataCheck(description="Archivo no ejecutable", status="No ejecutado",
                                details=item.reason, files=[item.file]))
    return checks


def run_data_repro(paper_dir: Path) -> list[DataCheck]:
    """Llama a src.data_repro.reproduce_paper_data; cualquier fallo es una comprobación más."""
    try:
        from src.data_repro import reproduce_paper_data

        return report_to_checks(reproduce_paper_data(paper_dir))
    except Exception as exc:  # noqa: BLE001 - nunca detener el pipeline
        return [DataCheck(description="Reproducción automática de tablas/código", status="Falló",
                          details=f"{type(exc).__name__}: {exc}")]


def exclusion_warnings(bundle) -> list[str]:
    """Regla 5b: deja constancia de lo que no se usó (archivos y líneas del README)."""
    out = [f"{bundle.paper_id}/{f}: {RULE}" for f in bundle.excluded]
    if bundle.readme_removed_lines:
        out.append(f"{bundle.paper_id}/README.md: {len(bundle.readme_removed_lines)} línea(s) que remiten a "
                   f"correcciones/comentarios omitidas del prompt ({RULE})")
    return out


def fallback_dossier(paper_id: str, model: str, error: str, checks: list[DataCheck]) -> Dossier:
    return Dossier(
        paper_id=paper_id,
        title=paper_id,
        model=model,
        summary="No se pudo generar la revisión automática de este artículo; ver avisos.",
        claims=[],
        evidence=[],
        data_checks=checks,
        reporting_gaps=ReportingGaps(),
        questions=[],
        warnings=[f"Error en la revisión: {error}"],
    )


def write_dossier(out_dir: Path, d: Dossier) -> Path:
    paper_out = out_dir / d.paper_id
    paper_out.mkdir(parents=True, exist_ok=True)
    (paper_out / "dossier.json").write_text(d.model_dump_json(indent=2), encoding="utf-8")
    if d.verification_script:
        (paper_out / "verificacion_dirigida.py").write_text(d.verification_script, encoding="utf-8")
    md = paper_out / "dossier.md"
    md.write_text(render_markdown(d), encoding="utf-8")
    return md


async def process_paper(paper_dir: Path, args, client, price, sem: asyncio.Semaphore, metrics: RunMetrics):
    async with sem:
        t0 = time.perf_counter()
        paper_id = paper_dir.name
        print(f"[{paper_id}] ingesta…", flush=True)
        bundle = await asyncio.to_thread(ingest_paper, paper_dir)
        excl = exclusion_warnings(bundle)
        metrics.warnings += excl
        checks = await asyncio.to_thread(run_data_repro, paper_dir)
        print(f"[{paper_id}] revisión con {args.model}…", flush=True)
        try:
            result = await review_paper(client, bundle, args.model, price, repro_checks=checks)
            dossier = result.dossier
            metrics.calls.extend(result.calls)
        except Exception as exc:  # noqa: BLE001 - nunca dejar un paper sin dossier
            traceback.print_exc()
            metrics.errors.append(f"{paper_id}: {exc}")
            dossier = fallback_dossier(paper_id, args.model, str(exc), checks)
        dossier.warnings += excl
        md = write_dossier(args.out, dossier)
        metrics.papers.append(paper_id)
        metrics.paper_seconds[paper_id] = round(time.perf_counter() - t0, 2)
        if dossier.citation_stats:
            metrics.citation_stats[paper_id] = dossier.citation_stats
        print(f"[{paper_id}] listo en {metrics.paper_seconds[paper_id]:.1f}s → {md}", flush=True)
        return dossier, bundle.readme


async def write_collection_summary(results, args, client, price, metrics: RunMetrics) -> Path:
    dossiers = [d for d, _ in results]
    compacts = [compact_dossier(d, readme) for d, readme in results]
    (args.out / "collection_compact.json").write_text(
        json.dumps(compacts, ensure_ascii=False, indent=2), encoding="utf-8")
    llm, error = None, ""
    print("[colección] resumen entre artículos…", flush=True)
    try:
        llm, call, notes = await summarize_collection(client, args.model, price, compacts)
        metrics.calls.append(call)
        metrics.warnings += [f"collection: {n}" for n in notes]
        (args.out / "collection_summary.json").write_text(llm.model_dump_json(indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - el resumen determinista se escribe igual
        traceback.print_exc()
        error = f"{type(exc).__name__}: {exc}"
        metrics.errors.append(f"collection_summary: {error}")
    path = args.out / "collection_summary.md"
    path.write_text(render_collection(dossiers, llm, error), encoding="utf-8")
    return path


async def main_async(args) -> int:
    price = price_for(args.model, load_pricing())  # falla antes de gastar si el modelo no tiene tarifa
    papers = discover_papers(args.input_dir)
    if args.limit:
        papers = papers[: args.limit]
    if not papers:
        print(f"No se encontraron carpetas con PDF en {args.input_dir}", file=sys.stderr)
        return 1
    client = make_client()
    args.out.mkdir(parents=True, exist_ok=True)

    metrics = RunMetrics(model=args.model)
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    t0 = time.perf_counter()
    results = await asyncio.gather(*(process_paper(p, args, client, price, sem, metrics) for p in papers))
    await write_collection_summary(results, args, client, price, metrics)
    metrics.wall_seconds = round(time.perf_counter() - t0, 2)
    metrics.total_cost_usd = round(sum(c.cost_usd for c in metrics.calls), 6)
    metrics.papers.sort()
    (args.out / "run_metrics.json").write_text(metrics.model_dump_json(indent=2), encoding="utf-8")

    tok = {k: sum(getattr(c.usage, k) for c in metrics.calls)
           for k in ("prompt_tokens", "cached_tokens", "output_tokens", "thoughts_tokens")}
    print(json.dumps({"papers": len(metrics.papers), "wall_seconds": metrics.wall_seconds,
                      "total_cost_usd": metrics.total_cost_usd, **tok, "errors": metrics.errors,
                      "warnings": metrics.warnings},
                     ensure_ascii=False, indent=2))
    return 0 if not metrics.errors else 2


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Revisor de reproducibilidad de artículos científicos")
    ap.add_argument("input_dir", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Modelo Gemini (por defecto {DEFAULT_MODEL})")
    ap.add_argument("--limit", type=int, default=0, help="Procesar solo los primeros N artículos")
    return ap.parse_args(argv)


def main() -> int:
    load_dotenv()
    return asyncio.run(main_async(parse_args()))


if __name__ == "__main__":
    sys.exit(main())
