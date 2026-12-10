# AI Robotix Hackathon — Sistema de Reproducción Científica

CLI en Python para auditar y reproducir evidencia científica a partir de carpetas locales de artículos (PDFs, READMEs, suplementos, tablas de datos y código), generando un dossier verificable por artículo y un resumen consolidado de toda la colección.

---

## Cómo funciona el sistema

El pipeline procesa cada subcarpeta de artículo de forma local y controlada (sin búsquedas en internet ni Google Search Grounding):

1. **Ingesta de artefactos (`src/ingest.py`)**
   - Extrae texto de los PDFs página por página (`[PAGE X]`) usando `pypdf` (sin `pymupdf`) y renderiza únicamente las páginas con figuras o gráficos relevantes usando `pypdfium2`.
   - Indexa archivos de soporte presentes en la carpeta del artículo: `README`, suplementos, tablas (`.csv`, `.tsv`, `.xlsx`) y código (`.py`, `.R`).
2. **Reproducción segura de datos y código (`src/data_repro.py`)**
   - Perfila tablas y ejecuta scripts cortos de verificación con `pandas`, `scipy` y `openpyxl` dentro de un `tempfile.TemporaryDirectory()` con `timeout=30`, sin acceso a red, sin instalación de paquetes y con protección de solo lectura sobre los archivos originales.
   - Si un archivo no es soportado (p. ej. `.xls`, `.rda`, `.R`) o un script falla/expira, lo registra explícitamente como `No ejecutado` o `Falló` sin detener el pipeline.
   - **Verificación dirigida (`src/targeted.py`):** antes de la revisión, el modelo escribe un script corto por artículo que recalcula desde los archivos de datos las cifras que el artículo reporta; se ejecuta en el mismo sandbox (`timeout=30`, sin red) y queda guardado como `<paper_id>/verificacion_dirigida.py`. Un cálculo que falla se registra como `Falló` (nunca como discrepancia) y las diferencias menores al 2 % (filas de notas al pie, redondeo) se marcan como no concluyentes.
3. **Verificación y Policía de Citas (`src/verifier.py`, `src/core/citation_gate.py`)**
   - Evalúa las reclamaciones principales exclusivamente con base en los archivos locales del artículo y los resultados recalculados, manteniendo un prefijo idéntico por artículo para aprovechar *Implicit Context Caching*.
   - Valida cada cita textual contra el texto real de la página o archivo mediante `rapidfuzz` (`partial_ratio >= 85`). En archivos de datos valida la fila/línea declarada en `location` (±1), rechaza citas truncadas (`…`) y números sueltos sin ubicación. Si una cita falla, ejecuta 1 micro-reintento; si vuelve a fallar, degrada el veredicto a `No se puede evaluar` para garantizar cero citas inventadas.
   - **Sin autoverificación circular (`src/core/quality.py`):** `Verificada` exige una fuente independiente de la prosa (archivo de datos, suplemento o recálculo); una reclamación `Verificada` que solo cita `paper.pdf` pasa automáticamente a `No se puede evaluar`.
4. **Control de concurrencia y recursos**
   - Limita el paralelismo con `asyncio.Semaphore(3)` para operar de forma estable en servidores de 4 GiB de RAM.
5. **Generación de salidas (`src/core/renderer.py`, `src/collection.py`, `src/core/pricing.py`)**
   - Genera por cada artículo `<output_dir>/<paper_id>/dossier.md` y `<output_dir>/<paper_id>/dossier.json` con las 6 secciones obligatorias:
     1. Resumen (máximo 150 palabras)
     2. Reclamaciones principales (numeradas)
     3. Verificación de pruebas (`Verificada` | `Contradicha` | `No se puede evaluar`, con cita exacta)
     4. Comprobación de datos y código (qué se recalculó/ejecutó, qué coincidió, qué falló y qué no se pudo ejecutar)
     5. Brechas en la presentación de informes (problemas documentados separados de información faltante)
     6. Preguntas para los autores
   - Genera `<output_dir>/collection_summary.md` (y `collection_summary.json` / `collection_compact.json`) con contradicciones entre artículos, datos compartidos y evidencia adicional requerida, además de `<output_dir>/run_metrics.json` con tokens reales, tiempos y costos en USD.

---

## Regla 5b: materiales excluidos

El sistema **no usa correcciones, comentarios, retractaciones, reanálisis ni evaluaciones de otras personas** (`src/core/exclusion.py`):

- Se excluye de la ingesta, de la evidencia, de la Policía de Citas y de `data_repro` todo archivo cuya ruta indique `correction`, `corrigendum`, `erratum`, `retraction`, `comment` o `reanalysis` (p. ej. `supplements/correction.pdf` y `supplements/author_correction.pdf`).
- Del `README.md` de cada artículo se omiten las líneas que remiten a esos materiales, de modo que los prompts nunca los citan.
- Cada exclusión queda registrada en `run_metrics.json` → `warnings` como `"excluido por regla 5b"` y en los avisos del dossier.

En `results/final` se excluyeron `01_Meigs_2008_Type_2_Diabetes/supplements/correction.pdf`, `05_Mathys_2019_Alzheimers_Single_Cell/supplements/author_correction.pdf` y 3 líneas de README (1 de Meigs, 2 de Mathys).

---

## Modelo, proveedor y tarifas

- **Proveedor:** Google Gemini API (SDK oficial `google-genai`, sin LangChain ni CrewAI).
- **Modelo por defecto:** `gemini-3.5-flash` (único modelo, configurable por CLI con `--model`).
- **Restricción offline de evidencia:** **sin Google Search Grounding**; toda la verificación se realiza exclusivamente sobre los archivos locales de cada artículo.
- **Tarifas usadas (USD por 1M de tokens, en [`config/pricing.json`](config/pricing.json)):**
  - Entrada (`input_per_1m`): **US$1.50**
  - Entrada cacheada (`cached_input_per_1m`): **US$0.15**
  - Salida (`output_per_1m`): **US$9.00** *(los tokens de razonamiento / `thoughts_tokens` se cobran como salida)*

---

## Variables de entorno

Las credenciales nunca se guardan en el repositorio. Configura `GEMINI_API_KEY` en tu entorno o en un archivo `.env` local (ver [`.env.example`](.env.example)):

| Variable | Obligatoria | Descripción |
| --- | --- | --- |
| `GEMINI_API_KEY` | Sí | Clave de API de Google Gemini para ejecutar la verificación. |

```bash
cp .env.example .env
# Editar .env y colocar: GEMINI_API_KEY=tu_clave_aqui
```

O exportarla directamente en la shell:

```bash
export GEMINI_API_KEY="tu_clave_aqui"
```

---

## Instalación y comando único

Requisitos: Python `>=3.12` y [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --frozen
```

### Comando único para correrlo

```bash
uv run review.py <input_dir> --out <output_dir>
```

Ejemplo sobre la colección completa del hackathon:

```bash
uv run review.py data/ --out results/final --model gemini-3.5-flash
```

Opciones principales:
- `--out <output_dir>`: carpeta donde se escriben `<paper_id>/dossier.md`, `<paper_id>/dossier.json`, `collection_summary.md` y `run_metrics.json`.
- `--model <modelo>`: sobrescribe el modelo por defecto (`gemini-3.5-flash`).
- `--limit <N>`: procesa únicamente los primeros `N` artículos (útil para pruebas rápidas).

---

## Resultados, tiempos y costos reales (`results/final`)

Métricas tomadas directamente de `results/final/run_metrics.json` (corrida completa de los 5 artículos + resumen de colección, comando `uv run review.py data/ --out results/final --model gemini-3.5-flash`):

### Resumen global

| Métrica | Valor real |
| --- | --- |
| Modelo y proveedor | `gemini-3.5-flash` (Google Gemini API, sin Google Search Grounding) |
| Artículos procesados | 5 (+ 1 llamada de `collection_summary`) |
| Llamadas al modelo | 12: 5 `targeted_script` + 5 `review` + 1 `citation_retry` + 1 `collection_summary` |
| Tiempo total de reloj (`wall_seconds`) | **184.5 s** (con `asyncio.Semaphore(3)`) |
| Costo total real (`total_cost_usd`) | **US$1.234** (`US$1.234316`) |
| Tokens de entrada (`prompt_tokens`) | **371 911** |
| Tokens cacheados (`cached_tokens`) | **0** *(la caché implícita de Gemini no está garantizada: en la corrida anterior, con el mismo prefijo por artículo, cubrió el 86 % de la entrada y el costo fue US$0.94)* |
| Tokens de salida (`output_tokens`) | **24 915** |
| Tokens de razonamiento (`thoughts_tokens`) | **50 246** *(cobrados como salida)* |
| Reclamaciones evaluadas | **24** (**17 `Verificada`**, **0 `Contradicha`**, **7 `No se puede evaluar`**) |
| Policía de Citas | **40 / 41** citas válidas al primer intento, **1 reintento** (recuperado), **0 degradadas**; las 41 citas finales se revalidaron contra los PDFs/archivos |
| Materiales excluidos por regla 5b | 2 PDFs de corrección + 3 líneas de README (ver `run_metrics.json` → `warnings`) |
| Errores de pipeline | **0** |

### Desglose por artículo y resumen de colección

| Artículo / Paso | Tiempo total | Tokens (entrada / caché / salida / razonamiento) | Costo (USD) | Reclamaciones | Citas OK (1er intento) |
| --- | --- | --- | --- | --- | --- |
| `01_Meigs_2008_Type_2_Diabetes` | 65.4 s | 39 701 / 0 / 4 951 / 8 806 | US$0.1834 | 5 (2 No se puede evaluar, 3 Verificada) | 8 / 8 (0 reintentos) |
| `02_Cohen_2018_CancerSEEK` | 71.0 s | 50 946 / 0 / 4 541 / 9 796 | US$0.2055 | 5 (4 Verificada, 1 No se puede evaluar) | 9 / 9 (0 reintentos) |
| `03_Strittmatter_1993_APOE_Alzheimers` | 83.1 s | 52 331 / 0 / 4 588 / 11 342 | US$0.2219 | 4 (2 No se puede evaluar, 2 Verificada) | 5 / 6 (1 reintento) |
| `04_Parsons_2008_Glioblastoma` | 65.5 s | 49 438 / 0 / 5 040 / 8 871 | US$0.1994 | 5 (3 Verificada, 2 No se puede evaluar) | 8 / 8 (0 reintentos) |
| `05_Mathys_2019_Alzheimers_Single_Cell` | 95.9 s | 172 432 / 0 / 5 138 / 8 769 | US$0.3838 | 5 (5 Verificada) | 10 / 10 (0 reintentos) |
| `_collection` (`collection_summary`) | 17.6 s | 7 063 / 0 / 657 / 2 662 | US$0.0405 | — | — |
| **Total corrida (`results/final`)** | **184.5 s reloj** | **371 911 / 0 / 24 915 / 50 246** | **US$1.234316** | **24 (17 Verificada, 7 No se puede evaluar)** | **40 / 41 (1 reintento)** |

---

## Fallo documentado

Detectado por la auditoría de juez (`JUDGE_REPORT.md`, sección D) sobre la corrida anterior `results/v1`.

- **Artículo y archivos implicados:** `02_Cohen_2018_CancerSEEK` — `paper.pdf` (p. 3, *Resultados*) y `data/supplementary_tables_S1_to_S11.xlsx` (hoja `'Table S7'`, fila 1, columna A). Dossier afectado: `results/v1/02_Cohen_2018_CancerSEEK/dossier.md` (Sección 3, Reclamación #4, y Sección 4).
- **Qué falló:** el sistema marcó como **`Verificada`** la Reclamación #4 (*"En el 90% de los 153 casos de cáncer evaluados con ctDNA detectable, la mutación identificada en el plasma concordó exactamente con la mutación presente en el tumor primario"*) respaldándola con una supuesta cita de datos que en realidad era solo el **título truncado de la hoja de Excel**:
  > `"Table S7. Concordance between mutations identified in the p…"` (`data/supplementary_tables_S1_to_S11.xlsx`, hoja `'Table S7'`, fila 1, columna A)

  Esa cadena con `…` no existe literalmente en el archivo Excel ni demuestra la concordancia `138/153 (90%)`. A la vez, la Sección 4 informó `"11/11 hoja(s) perfiladas en 3.0s; no se detectaron columnas con reglas de verificación"`, dejando sin recalcular los datos reales del libro suplementario del autor.
- **Por qué ocurrió (causa raíz en el código):**
  1. `src/ingest.py` (`_cell`; `MAX_CELL_CHARS = 60`, `MAX_SHEET_ROWS = 12`) truncó la celda `A1` añadiendo `"…"` y solo mostró las primeras 12 filas de cada hoja al modelo.
  2. El LLM copió literalmente esa vista previa truncada como cita de evidencia del archivo de datos, en lugar de marcar la verificación numérica como no ejecutada.
  3. La Policía de Citas (`src/core/citation_gate.py`, `value_in_file`) normalizó `"…"` y aceptó la cita en primer intento (`score=100.0`) mediante similitud difusa (`rapidfuzz.fuzz.partial_ratio >= 85`) contra el texto completo de la hoja, sin rechazar truncamientos (`…`) ni verificar que la cita contuviera evidencia numérica de la reclamación.
  4. `src/data_repro.py` solo ejecutaba heurísticas genéricas de columnas (intervalos de confianza, p-valores, sumas de frecuencias) y no generaba scripts dirigidos para recalcular `138/153` sobre las filas de la Tabla S7.
- **Mitigación aplicada en `results/final`:** la Policía de Citas rechaza citas truncadas y valida la fila declarada; las celdas largas llevan el marcador explícito ` [truncado]`; y la verificación dirigida recalcula sobre la hoja real. En `results/final` la reclamación equivalente (Cohen #3) cita la hoja real y el script recalcula 138 concordancias (cuenta 154 casos frente a 153 publicados por incluir la nota al pie de la hoja, por lo que la diferencia se marca como no concluyente).
- **Fallo nuevo encontrado al corregirlo (y mitigado):** el primer intento de `results/final` produjo 4 `Contradicha` falsas en Cohen y Mathys porque los scripts generados por el modelo contaban filas de notas al pie como datos (816 frente a 812 controles; 154 frente a 153 casos, cuando `Table S7` tiene exactamente 153 casos y 138 `Present`) o registraban excepciones como valores. Ahora un cálculo con error se marca `Falló` y las diferencias menores al 2 % se marcan como no concluyentes.

### Limitaciones conocidas en `results/final`
- **Scripts dirigidos no deterministas:** los genera el modelo y pueden fallar o calcular mal. En Mathys, 2 de sus comprobaciones fallaron por columnas inexistentes (`'size (n)'`, `'Table tabs'`) y se registran como `Falló` en la sección 4.
- **Discrepancias marcadas solo como informativas:** en Strittmatter el script recalcula Z = 5.33 frente al Z = 2.44 publicado, pero lo reporta como `Recalculado` (informativo) y no da lugar a `Contradicha`.
- **El umbral del 2 % es un compromiso:** evita contradicciones falsas por filas de notas al pie (p. ej. 1008 frente a 1005 pacientes en Cohen), pero también puede ocultar discrepancias reales muy pequeñas.
- **Formatos no legibles:** `05_Mathys/data/supplementary_table_08.xls` (requiere `xlrd`) y `04_Parsons/data/ParsonsGBM08.rda` (requiere R) quedan como `No ejecutado` y las reclamaciones que dependen de ellos como `No se puede evaluar`.
- **Regla 5b:** al excluir `correction.pdf` y `author_correction.pdf`, los dossiers ya no reflejan las correcciones publicadas de esos artículos (p. ej. la Tabla 2 y la Figura 1A de Meigs); se evalúa solo el artículo y los datos de sus autores.

---

## Verificación de calidad y pruebas

```bash
uv run ruff check .
uv run pytest
```
