# AI Robotix Hackathon — Sistema de Reproducción Científica

## Qué debe hacer el programa
CLI en Python (`uv run review.py <input_dir> --out <output_dir>`) que toma cualquier carpeta de artículos científicos (subcarpetas con artículo PDF, README y, cuando existan, datos/suplementos/código), reproduce los cálculos cuando haya datos y genera:
1. Un dossier Markdown + JSON por artículo con estas 6 secciones obligatorias:
   - Resumen (máximo 150 palabras)
   - Reclamaciones principales (numeradas)
   - Verificación de pruebas: `Verificada` | `Contradicha` | `No se puede evaluar` con cita exacta.
   - Comprobación de datos y código: qué se recalculó/ejecutó, qué coincidió, qué falló y qué no se pudo ejecutar.
   - Brechas en la presentación de informes: problemas documentados separados de información faltante.
   - Preguntas para los autores.
2. Un resumen de toda la colección (`collection_summary.md`): contradicciones entre artículos, estudios que comparten datos y qué evidencia adicional se necesita.

## Reglas del concurso que NO se rompen
1. **Sin internet ni búsqueda de reseñas:** prohibido Google Search Grounding; solo leer archivos de la carpeta del paper.
2. **Sin claves en el código:** leer `GEMINI_API_KEY` del entorno; nunca guardar llaves en el repo.
3. **Cero citas inventadas:** una cita inventada vale 0 puntos; si no se genera revisión, vale 0 puntos.
4. **Licencias permisivas:** usar `pypdf` + `pypdfium2` (NO `pymupdf`), sin LangChain ni CrewAI.

## Reglas técnicas (simples y rápidas)
1. **Un solo modelo:** `<TU_MODELO>` configurable por `--model`.
2. **Código puro en `src/core/`:** esquemas Pydantic, cálculo de costos, validador de citas y generador Markdown sin llamadas de red ni IA, cada uno con tests en `tests/`.
3. **Citas sin errores:**
   - PDFs: `paper_id`, `page` (desde 1), `section_or_visual` y `verbatim_quote` (6 a 18 palabras exactas). NO usar números de línea de PDF.
   - Tablas/código (`.csv`, `.tsv`, `.xlsx`, `.py`, `.R`, `.txt`): `file`, `location` (hoja/columna o rango de líneas) y `verbatim_quote`/valor exacto.
4. **Policía de citas (`src/core/citation_gate.py`):** validar con `rapidfuzz` (`partial_ratio >= 85`) contra el texto real de esa página o archivo. Si falla, hacer 1 micro-reintento; si falla de nuevo, forzar `No se puede evaluar`.
5. **Reproducción de datos (`src/data_repro.py`):** cuando existan tablas (`.csv`, `.tsv`, `.xlsx`) o código, ejecutar un script corto de Python (`pandas`/`scipy`/`openpyxl`) en `tempfile.TemporaryDirectory()` con `timeout=30`, sin red y sin instalar paquetes. Si falla, registrar el error sin detener el pipeline.
6. **Costos reales:** leer `usage_metadata` (prompt, cached, output) y calcular USD con `config/pricing.json`, guardando todo en `run_metrics.json`. Mantener prefijo idéntico en llamadas al mismo paper para activar Implicit Context Caching.
7. **RAM del servidor (4 GiB):** usar `asyncio.Semaphore(3)` máximo.
8. **Gate de cierre:** un paso solo termina si pasan `uv run ruff check .` y `uv run pytest`.
