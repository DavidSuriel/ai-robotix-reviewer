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
3. **Verificación y Policía de Citas (`src/verifier.py`, `src/core/citation_gate.py`)**
   - Evalúa las reclamaciones principales exclusivamente con base en los archivos locales del artículo y los resultados recalculados, manteniendo un prefijo idéntico por artículo para aprovechar *Implicit Context Caching*.
   - Valida cada cita textual contra el texto real de la página o archivo mediante `rapidfuzz` (`partial_ratio >= 85`). Si una cita falla, ejecuta 1 micro-reintento; si vuelve a fallar, degrada el veredicto a `No se puede evaluar` para garantizar cero citas inventadas.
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
uv run review.py data/AI_Robotix_Hackathon_Papers --out results/v1
```

Opciones principales:
- `--out <output_dir>`: carpeta donde se escriben `<paper_id>/dossier.md`, `<paper_id>/dossier.json`, `collection_summary.md` y `run_metrics.json`.
- `--model <modelo>`: sobrescribe el modelo por defecto (`gemini-3.5-flash`).
- `--limit <N>`: procesa únicamente los primeros `N` artículos (útil para pruebas rápidas).

---

## Resultados, tiempos y costos reales (`results/v1`)

Métricas verificadas directamente desde `results/v1/run_metrics.json` y los dossiers generados para la corrida completa de los 5 artículos + resumen de colección:

### Resumen global

| Métrica | Valor real |
| --- | --- |
| Modelo y proveedor | `gemini-3.5-flash` (Google Gemini API, sin Google Search Grounding) |
| Artículos procesados | 5 (+ 1 llamada de `collection_summary`) |
| Tiempo total de reloj (`wall_seconds`) | **102.6 s** (con `asyncio.Semaphore(3)`) |
| Costo total real (`total_cost_usd`) | **US$0.578** (`US$0.578412`) |
| Tokens de entrada (`prompt_tokens`) | **180 072** |
| Tokens cacheados (`cached_tokens`) | **0** |
| Tokens de salida (`output_tokens`) | **11 147** |
| Tokens de razonamiento (`thoughts_tokens`) | **23 109** *(cobrados como salida)* |
| Reclamaciones evaluadas | **24** (**23 `Verificada`**, **0 `Contradicha`**, **1 `No se puede evaluar`**) |
| Policía de Citas (`rapidfuzz >= 85`) | **33 / 33** citas válidas al primer intento (**0 reintentos**, **0 degradadas**) |
| Errores de pipeline | **0** |

### Desglose por artículo y resumen de colección

| Artículo / Paso | Tiempo total (LLM) | Tokens (entrada / caché / salida / razonamiento) | Costo (USD) | Reclamaciones | Citas OK (1er intento) |
| --- | --- | --- | --- | --- | --- |
| `01_Meigs_2008_Type_2_Diabetes` | 39.92 s (34.52 s) | 19 783 / 0 / 2 527 / 6 393 | US$0.109954 | 5 (5 Verificadas) | 8 / 8 |
| `02_Cohen_2018_CancerSEEK` | 29.65 s (25.57 s) | 24 943 / 0 / 1 737 / 3 629 | US$0.085709 | 5 (5 Verificadas) | 6 / 6 |
| `03_Strittmatter_1993_APOE_Alzheimers` | 34.99 s (29.46 s) | 16 090 / 0 / 1 971 / 4 135 | US$0.079089 | 4 (4 Verificadas) | 7 / 7 |
| `04_Parsons_2008_Glioblastoma` | 31.15 s (26.76 s) | 24 332 / 0 / 2 082 / 3 244 | US$0.084432 | 5 (5 Verificadas) | 7 / 7 |
| `05_Mathys_2019_Alzheimers_Single_Cell` | 54.07 s (27.25 s) | 88 152 / 0 / 1 975 / 2 997 | US$0.176976 | 5 (4 Verificadas, 1 No se puede evaluar) | 5 / 5 |
| `_collection` (`collection_summary`) | 13.54 s | 6 772 / 0 / 855 / 2 711 | US$0.042252 | — | — |
| **Total corrida (`results/v1`)** | **102.6 s reloj** | **180 072 / 0 / 11 147 / 23 109** | **US$0.578412** | **24 (23 Verificada, 1 No se puede evaluar)** | **33 / 33 (0 reintentos)** |

---

## Fallo y limitaciones reales documentadas

Durante la corrida completa sobre los 5 artículos (`results/v1`) se registraron de forma transparente dos limitaciones reales por formatos binarios no soportados en el sandbox Python sin instalación de paquetes externos:

1. **Mathys et al. (2019) — 1 reclamación marcada como `No se puede evaluar`:** el archivo `data/supplementary_table_08.xls` está en formato Excel binario antiguo (`.xls`), que `openpyxl` no puede leer sin `xlrd` (paquete excluido del entorno offline/sandbox).
2. **Parsons et al. (2008) — archivo de datos de R no ejecutable:** el archivo `data/ParsonsGBM08.rda` es un archivo binario de R que no puede abrirse ni recalcularse sin un entorno de R instalado.

En ambos casos, el pipeline **registra explícitamente esos artefactos como `No ejecutado`** con el motivo exacto dentro de la sección *Comprobación de datos y código*, continúa procesando el resto de archivos sin fallar y **nunca inventa cifras, resultados ni citas** para cubrir la evidencia faltante.

---

## Verificación de calidad y pruebas

```bash
uv run ruff check .
uv run pytest
```
