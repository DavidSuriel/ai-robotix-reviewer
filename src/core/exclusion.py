"""Regla 5b del concurso (código puro): no usar correcciones, comentarios, retractaciones,
reanálisis ni evaluaciones de otras personas.

- Archivos: se excluyen si algún componente de su ruta (relativa a la carpeta del artículo)
  indica correction, corrigendum, erratum, retraction, comment o reanalysis.
- README: se eliminan las líneas que remiten a esos materiales, para que el prompt no los cite.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

RULE = "excluido por regla 5b"

_EXCLUDED_NAME = re.compile(
    r"correction|corrigend|errat(um|a)|retract|comment|re[-_ ]?analys", re.IGNORECASE
)
_EXCLUDED_LINE = re.compile(
    r"correct(ion|ed)|corrigend|errat(um|a)|retract|comment|re[-_ ]?analys", re.IGNORECASE
)


def is_excluded(rel_path: str) -> bool:
    return any(_EXCLUDED_NAME.search(part) for part in PurePosixPath(rel_path).parts)


def redact_readme(text: str) -> tuple[str, list[str]]:
    """Devuelve (README sin líneas sobre correcciones/comentarios/…, líneas eliminadas)."""
    kept, removed = [], []
    for line in text.splitlines():
        (removed if _EXCLUDED_LINE.search(line) else kept).append(line)
    return "\n".join(kept), removed
