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
   - Si un archivo no es soportado (p. ej. `.xls`, `.rda`, `.R`) o un script falla/expira, registra el detalle en el reporte sin detener el pipeline.
3. **Verificación y Policía de Citas (`src/verifier.py`, `src/core/citation_gate.py`)**
   - Evalúa las reclamaciones principales exclusivamente con base en los archivos del artículo y los resultados recalculados, manteniendo un prefijo idéntico por artículo para aprovechar *Implicit Context Caching*.
   - Valida cada cita textual contra el texto real de la página o archivo mediante `rapidfuzz` (`partial_ratio >= 85`). Si falla, ejecuta 1 micro-reintento; si vuelve a fallar, degrada el veredicto a `No se puede evaluar` para garantizar cero citas inventadas.
4. **Control de concurrencia y recursos**
   - Limita el paralelismo con `asyncio.Semaphore(3)` para operar de forma estable en servidores de 4 GiB de RAM.
5. **Generación de salidas (`src/core/renderer.py`, `src/core/pricing.py`)**
   - Genera por cada artículo un dossier en **Markdown** y **JSON** con las 6 secciones obligatorias:
     1. Resumen (máximo 150 palabras)
     2. Reclamaciones principales (numeradas)
     3. Verificación de pruebas (`Verificada` | `Contradicha` | `No se puede evaluar`, con cita exacta)
     4. Comprobación de datos y código (qué se recalculó/ejecutó, qué coincidió, qué falló y qué no se pudo ejecutar)
     5. Brechas en la presentación de informes (problemas documentados separados de información faltante)
     6. Preguntas para los autores
   - Genera `collection_summary.md` (contradicciones entre artículos, datos compartidos y evidencia adicional requerida) y `run_metrics.json` con consumo real de tokens y costos en USD.

---

## Modelo y proveedor

- **Proveedor:** Google Gemini API (SDK oficial `google-genai`, sin LangChain ni CrewAI).
- **Modelo por defecto:** `gemini-3.5-flash` (único modelo configurable por CLI con `--model`).
- **Tarifas y costos:** calculados a partir de `usage_metadata` (tokens de entrada, entrada cacheada y salida) usando [`config/pricing.json`](config/pricing.json).
- **Restricción offline de evidencia:** Google Search Grounding está estrictamente deshabilitado; toda la evidencia proviene únicamente de los archivos locales del artículo.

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

Ejemplo sobre la colección del hackathon:

```bash
uv run review.py data/AI_Robotix_Hackathon_Papers --out results/final
```

Opciones principales:
- `--out <output_dir>`: carpeta donde se escriben los dossiers (`.md` y `.json`), `collection_summary.md` y `run_metrics.json`.
- `--model <modelo>`: sobrescribe el modelo por defecto (`gemini-3.5-flash`).
- `--limit <N>`: procesa únicamente los primeros `N` artículos (útil para pruebas rápidas/MVP).

---

## Tiempos y costos reales

> **PENDIENTE:** Completar tras ejecutar la corrida completa sobre los 5 artículos y leer `run_metrics.json`.

| Métrica | Valor |
| --- | --- |
| Modelo utilizado | `PENDIENTE` |
| Artículos procesados | `PENDIENTE` |
| Tiempo total de ejecución | `PENDIENTE` |
| Tiempo promedio por artículo | `PENDIENTE` |
| Tokens de entrada (prompt) | `PENDIENTE` |
| Tokens cacheados (cached) | `PENDIENTE` |
| Tokens de salida (output / thoughts) | `PENDIENTE` |
| Costo total real (USD) | `PENDIENTE` |
| Costo promedio por artículo (USD) | `PENDIENTE` |

### Desglose por artículo

| Artículo | Tiempo | Tokens (in / cached / out) | Costo (USD) |
| --- | --- | --- | --- |
| `01_Meigs_2008_Type_2_Diabetes` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `02_Cohen_2018_CancerSEEK` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `03_Strittmatter_1993_APOE_Alzheimers` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `04_Parsons_2008_Glioblastoma` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `05_Mathys_2019_Alzheimers_Single_Cell` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |

---

## Limitaciones y fallo real documentado

- **PENDIENTE:** Documentar 1 fallo real y honesto observado durante la corrida completa sobre la colección.

---

## Verificación de calidad y pruebas

```bash
uv run ruff check .
uv run pytest
```
