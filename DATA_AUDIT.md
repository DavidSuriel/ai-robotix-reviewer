# DATA_AUDIT.md — Inventario real de `data/`

Revisado el 2026-12-09 contra los archivos en disco (no solo `DATA_TREE.txt`).
Raíz de la colección: `data/AI_Robotix_Hackathon_Papers/` con `README.md` (tabla de las 5 carpetas)
y `sources.csv` (31 filas: archivo, tipo de material, URL de origen, descripción y SHA-256).
`sources.csv` marca como *Extract from publication* los CSV transcritos de tablas/figuras: **no son datos crudos**,
así que "reproducir" con ellos significa recomprobar aritmética interna, no rehacer el análisis.

## Resumen por carpeta

| # | Carpeta | PDF principal | Suplementos | Datos legibles en Python | No legible / fuera de alcance |
|---|---|---|---|---|---|
| 01 | `01_Meigs_2008_Type_2_Diabetes` | 12 págs, 48 k caracteres | `supplements/correction.pdf` (1 pág., corrige Tabla 2 y Fig. 1A) | 2 CSV pequeños (Tabla 3, Fig. 1B) | Apéndice suplementario y datos dbGaP (acceso controlado, no incluidos) |
| 02 | `02_Cohen_2018_CancerSEEK` | 7 págs, 34 k | — | `supplementary_tables_S1_to_S11.xlsx` (11 hojas, hasta 1 832 filas × 45 cols; S5 ctDNA, S6 proteínas) | PDF de métodos suplementarios y scripts R (solo enlazados en el README) |
| 03 | `03_Strittmatter_1993_APOE_Alzheimers` | 5 págs, 26 k | — | 2 CSV (Tabla 1 de frecuencias alélicas; comparación de 30 vs 91 personas) | No hay depósito de datos |
| 04 | `04_Parsons_2008_Glioblastoma` | 13 págs; **págs. 12–13 sin texto** (solo figuras) | — | 2 CSV (Tabla 2, resumen de supervivencia Fig. 2); `bioconductor_documentation/*.Rd`, `DESCRIPTION`, `LICENSE` (texto) | `ParsonsGBM08.rda` (1.8 MB, formato R; no hay R ni lector `.rda` en el entorno); material suplementario de Science |
| 05 | `05_Mathys_2019_Alzheimers_Single_Cell` | 24 págs, 108 k; **1 página rompe `pypdf`** (`LimitReachedError`) | `author_correction.pdf` (1), `supplementary_information.pdf` (5), `reporting_summary.pdf` (4) | 7 `.xlsx` (`supplementary_table_02.xlsx` pesa 24 MB, 9 hojas de ~10–17 k filas) | `supplementary_table_08.xls` (Excel antiguo: requiere `xlrd`, no instalado); datos Synapse (acceso controlado) |

## Detalle de los datos tabulares

### 01 Meigs 2008
- `table_3_model_discrimination.csv`: 3 modelos × estadístico C con/sin score genético, IC95 y p de la diferencia.
- `figure_1b_diabetes_incidence_counts.csv`: 3 estratos de score (7–15, 16–20, 21–27), en riesgo y casos (605/41, 1562/169, 267/45; total 2 434 personas, coincide con el README).
- Recalculable: incidencia por estrato y tendencia (p. ej. chi² de tendencia), coherencia de IC con la diferencia de C.

### 02 Cohen 2018
- Workbook del autor, hojas `Table S1`…`Table S11`. Permite recalcular sensibilidad/especificidad por tipo de cáncer si las columnas de clasificación están presentes (S4–S6 ~1 800 filas).

### 03 Strittmatter 1993
- `table_1_allele_frequencies.csv`: E2/E3/E4 en familiares con Alzheimer (166 cromosomas), controles del estudio (182) y referencia (2 000). Las frecuencias por columna deben sumar 1.00 (comprobable).
- `reported_e4_frequency_one_patient_per_family.csv`: 0.50 ± 0.06 (n = 30) vs 0.16 ± 0.03 (n = 91). El ± puede comprobarse como error estándar binomial con 2n cromosomas.

### 04 Parsons 2008
- `table_2_frequently_altered_genes.csv`: conteos como texto `k/n` (p. ej. `37/105`) y porcentajes; `passenger_probability` con valores `<0.01`. Recalculable: k/n vs. porcentaje publicado.
- `figure_2_idh1_survival_summary.csv`: medianas de supervivencia 3.8 vs 1.1 años (11 vs 79 pacientes). Sin datos individuales, no se puede rehacer Kaplan–Meier.

### 05 Mathys 2019
- Hojas con nombres útiles (`Summary`, `Ex`, `In`, `Ast`, `Oli`, `Opc`, `Mic`, `Subpopulation_markers`, módulos y GO). Volumen alto: leer con límites de filas y `read_only=True` para respetar los 4 GiB de RAM.

## Implicaciones para el pipeline
1. **Extracción de PDF:** `pypdf` por página con *fallback* a `pypdfium2` cuando `pypdf` lanza excepción (Mathys) y renderizado a imagen de las páginas sin texto o con figuras (Parsons 12–13).
2. **Indexación de datos:** CSV completos si son pequeños; `.xlsx` solo nombres de hoja, dimensiones y primeras filas; `.xls`/`.rda` registrados como "no se pudo leer" con el motivo.
3. **Suplementos y correcciones** (01 y 05) deben entrar al contexto: cambian lo que cuenta como `Contradicha`.
4. Los README de cada carpeta documentan qué datos **faltan** (dbGaP, Synapse, suplementos no descargables): alimentan la sección "Brechas: información faltante".
