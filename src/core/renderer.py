"""Generador Markdown del dossier (código puro, sin red ni IA)."""

from __future__ import annotations

from src.core.schemas import CrossPaperItem, Dossier, FileCitation, LLMCollection, PdfCitation

VERDICT_ICON = {"Verificada": "✅", "Contradicha": "❌", "No se puede evaluar": "⚪"}
STATUS_ORDER = ["Coincide", "No coincide", "Recalculado", "Falló", "No ejecutado"]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def format_citation(c: PdfCitation | FileCitation) -> str:
    if isinstance(c, PdfCitation):
        where = f"`{c.document}`, p. {c.page}, {c.section_or_visual}"
    else:
        where = f"`{c.file}`, {c.location}"
    return f"> “{c.verbatim_quote}”  \n> — {where}"


def _bullets(items: list[str], empty: str) -> list[str]:
    return [f"- {i}" for i in items] if items else [f"- _{empty}_"]


def render_markdown(d: Dossier) -> str:
    out: list[str] = [
        f"# Dossier de revisión: {d.title}",
        "",
        f"**Artículo:** `{d.paper_id}` · **Modelo:** `{d.model}`",
        "",
        "## 1. Resumen",
        "",
        d.summary.strip(),
        "",
        "## 2. Reclamaciones principales",
        "",
    ]
    out += [f"{c.id}. {c.text}" for c in d.claims] or ["_Sin reclamaciones extraídas._"]

    out += ["", "## 3. Verificación de pruebas", ""]
    counts = {v: sum(1 for e in d.evidence if e.verdict == v) for v in VERDICT_ICON}
    out.append(" · ".join(f"{VERDICT_ICON[v]} {v}: {n}" for v, n in counts.items()))
    out.append("")
    claims = {c.id: c.text for c in d.claims}
    for e in sorted(d.evidence, key=lambda e: e.claim_id):
        out.append(f"### Reclamación {e.claim_id}: {VERDICT_ICON[e.verdict]} {e.verdict}")
        out.append("")
        if e.claim_id in claims:
            out.append(f"*{claims[e.claim_id]}*")
            out.append("")
        out.append(e.rationale.strip())
        out.append("")
        for c in e.citations:
            out += [format_citation(c), ""]
    missing = sorted(set(claims) - {e.claim_id for e in d.evidence})
    if missing:
        out += [f"_Reclamaciones sin verificación: {', '.join(map(str, missing))} (No se puede evaluar)._", ""]

    out += ["## 4. Comprobación de datos y código", ""]
    if d.verification_script:
        out += [("Script de verificación dirigida generado por el modelo y ejecutado en sandbox "
                "(sin red, `timeout=30`): `verificacion_dirigida.py` (junto a este dossier)."), ""]
    if d.data_checks:
        out += ["| Estado | Comprobación | Detalle | Archivos |", "|---|---|---|---|"]
        for c in sorted(d.data_checks, key=lambda c: STATUS_ORDER.index(c.status)):
            files = ", ".join(f"`{f}`" for f in c.files)
            out.append(f"| {c.status} | {_cell(c.description)} | {_cell(c.details)} | {files} |")
    else:
        out.append("_No hubo datos ni código para comprobar._")

    out += ["", "## 5. Brechas en la presentación de informes", "", "### Problemas documentados", ""]
    out += _bullets(d.reporting_gaps.documented_issues, "Ninguno identificado.")
    out += ["", "### Información faltante", ""]
    out += _bullets(d.reporting_gaps.missing_information, "Ninguna identificada.")

    out += ["", "## 6. Preguntas para los autores", ""]
    out += [f"{i}. {q}" for i, q in enumerate(d.questions, start=1)] or ["_Sin preguntas._"]

    if d.warnings:
        out += ["", "---", "", "<details><summary>Avisos del pipeline</summary>", ""]
        out += [f"- {w}" for w in d.warnings]
        out += ["", "</details>"]
    return "\n".join(out).rstrip() + "\n"


def render_collection(dossiers: list[Dossier], llm: LLMCollection | None, error: str = "") -> str:
    """collection_summary.md: tabla determinista + síntesis del LLM validada contra los paper_id."""
    out = ["# Resumen de la colección", ""]
    out += [("| Artículo | Reclamaciones | ✅ Verificada | ❌ Contradicha | ⚪ No se puede evaluar "
             "| Datos: Coincide | No coincide | Recalculado | Falló | No ejecutado |"),
            "|---|---|---|---|---|---|---|---|---|---|"]
    for d in sorted(dossiers, key=lambda d: d.paper_id):
        v = {k: sum(1 for e in d.evidence if e.verdict == k) for k in VERDICT_ICON}
        s = {k: sum(1 for c in d.data_checks if c.status == k) for k in STATUS_ORDER}
        out.append(f"| `{d.paper_id}` | {len(d.claims)} | {v['Verificada']} | {v['Contradicha']} | "
                   f"{v['No se puede evaluar']} | " + " | ".join(str(s[k]) for k in STATUS_ORDER) + " |")
    out.append("")
    if llm is None:
        out += ["_No se pudo generar la síntesis entre artículos" + (f": {error}" if error else "") + "._"]
        return "\n".join(out) + "\n"

    def section(title: str, items: list[CrossPaperItem], empty: str) -> list[str]:
        lines = [f"## {title}", ""]
        if not items:
            return [*lines, f"_{empty}_", ""]
        for it in items:
            refs = f" (reclamaciones: {', '.join(f'`{r}`' for r in it.claim_refs)})" if it.claim_refs else ""
            lines.append(f"- **{', '.join(f'`{p}`' for p in it.papers)}** — {it.description}{refs}")
        return [*lines, ""]

    out += ["## Panorama", "", llm.overview.strip(), ""]
    out += section("Contradicciones entre artículos", llm.contradictions, "No se detectaron contradicciones.")
    out += section("Estudios que comparten datos o fuentes", llm.shared_data, "Ningún estudio comparte datos.")
    out += section("Evidencia adicional necesaria", llm.additional_evidence, "Sin peticiones adicionales.")
    return "\n".join(out).rstrip() + "\n"
