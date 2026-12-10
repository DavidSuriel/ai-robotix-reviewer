# Informe de Auditoría de Juez — AI Robotix Hackathon (`results/v1/`)

**Alcance auditado (solo lectura):** los 5 dossiers en `results/v1/`, `results/v1/collection_summary.md`, `results/v1/collection_compact.json`, `results/v1/run_metrics.json`, las fuentes originales en `data/AI_Robotix_Hackathon_Papers/` (PDFs, suplementos/correcciones, CSVs, XLSX y `sources.csv`) y el código del pipeline (`review.py`, `src/verifier.py`, `src/ingest.py`, `src/core/citation_gate.py`, `src/core/quality.py`, `src/collection.py`).

> **Nota de transparencia sobre `/tmp/rubrica.md`:** el archivo `/tmp/rubrica.md` contenía únicamente el marcador de posición `(pega aquí el texto de la sección de evaluación/métricas de Kaggle)`. Para emitir una evaluación objetiva sobre 100 puntos, la rúbrica de abajo se construyó directamente a partir de los requisitos y reglas obligatorias de `CLAUDE.md` y `PLAN.md`. Cuando se pegue la rúbrica oficial de Kaggle, solo será necesario reponderar los mismos hallazgos.

---

## Veredicto Ejecutivo

| Métrica de la corrida `v1` | Valor observado | Diagnóstico de juez |
|---|---:|---|
| Artículos procesados | 5 / 5 (0 errores fatales) | Sólido |
| Tiempo total (`wall_seconds`) | 102.6 s (~20.5 s/paper) | Excelente |
| Costo total (`total_cost_usd`) | $0.5784 (`gemini-3.5-flash`) | Excelente |
| `cached_tokens` | 0 / 180,072 prompt tokens | 0% caché (solo 1 llamada/paper) |
| Reclamaciones (`Verificada` / `Contradicha` / `No se puede evaluar`) | **23 / 0 / 1** (95.8% verificadas) | **Señal roja de complacencia** |
| Policía de citas (1.er intento / reintentos / degradadas) | **33/33 / 0 / 0** | **Demasiado permisiva en archivos** |
| **Puntaje estimado global (`v1`)** | **69 / 100** | **Entregable sólido en arquitectura, pero débil en rigor científico real** |

**Conclusión principal:** el sistema cumple limpiamente todas las reglas duras del concurso (offline, sin claves en código, sin `pymupdf`/LangChain, 6 secciones completas, idioma español, costos reales medidos, velocidad sobresaliente). Sin embargo, **la tasa de 23/24 `Verificada`, 0 `Contradicha` y 33/33 citas al primer intento NO refleja un rigor perfecto, sino complacencia estructural**:

- **0 de 23** reclamaciones marcadas `Verificada` fueron realmente recalculadas o comprobadas contra datos primarios/suplementarios del autor.
- **14 de 23 (60.9%)** se marcaron `Verificada` citando **únicamente `paper.pdf`** (auto-verificación circular: el artículo se valida a sí mismo).
- **8 de 23 (34.8%)** citan CSVs etiquetados en `sources.csv` como `"Extract from publication"` (transcripciones de las propias tablas impresas en el PDF, no datos independientes).
- La **única** cita a un libro de datos real del autor (`02_Cohen_2018_CancerSEEK` #4 → `supplementary_tables_S1_to_S11.xlsx`) es **defectuosa**: cita un título de hoja truncado con puntos suspensivos (`"Table S7. Concordance between mutations identified in the p…"`) que no existe literal en el Excel y no contiene ningún número del 90% (138/153) reclamado, y aun así pasó la policía de citas con `score=100.0`.

---

## A. Puntaje Estimado por Criterio de Rúbrica (Total: 69 / 100)

| # | Criterio (derivado de `CLAUDE.md` y `PLAN.md`) | Peso | Puntaje | Justificación basada en evidencia |
|---|---|---:|---:|---|
| 1 | **Cumplimiento de reglas no negociables** (offline, sin Google Search Grounding, `GEMINI_API_KEY` por entorno, licencias `pypdf`+`pypdfium2`, concurrencia ≤ 3) | 15 | **15 / 15** | Cumplimiento total. Sin tools/búsqueda web en `src/verifier.py:116-120`, clave leída de `os.environ` (`src/verifier.py:84`), `MAX_CONCURRENCY = 3` (`review.py:27`), fallback limpio de `pypdf` → `pypdfium2` cuando `05_Mathys/paper.pdf` p. 2 lanzó `LimitReachedError`. |
| 2 | **Estructura, formato y completitud de los 5 dossiers** (MD+JSON, 6 secciones obligatorias, resumen ≤ 150 palabras, español, separación problemas documentados vs. información faltante) | 15 | **13 / 15** | Los 5 dossiers cumplen las 6 secciones, resúmenes entre 98 y 116 palabras (todos ≤ 150), buena separación en Sección 5 y buenas preguntas técnicas. Descuento (-2): entradas duplicadas en Sección 4 en dos idiomas (inglés del script + español del LLM) para `ParsonsGBM08.rda` y `supplementary_table_08.xls`; erratas menores en español (`immobilizados`, `densitómica`, `membrane` en Strittmatter; `audibilidad` en Mathys) y racionalizaciones que afirman evidencia no citada (p. ej. Mathys #2 afirma *"corroborada en las tablas suplementarias"* sin citar ninguna tabla). |
| 3 | **Rigor de verificación de reclamaciones y calibración de veredictos** (criterio científico, ausencia de auto-verificación circular, detección de discrepancias internas y correcciones) | 25 | **12 / 25** | **Mayor penalización.** 14/23 reclamaciones `Verificada` solo citan `paper.pdf`; otras 8/23 solo citan transcripciones de tablas del propio PDF. Cero discrepancias internas detectadas pese a existir varias reales en los PDFs/tablas (ver Sección B). El caso extremo es Strittmatter #3, marcada `Verificada` citando solo `"Binding of ApoE to various immobilized peptides is shown in Fig. 2."` (`paper.pdf`, p. 3). Punto a favor: Mathys #5 fue marcada honestamente `No se puede evaluar` por el `.xls` ilegible. |
| 4 | **Integridad de citas y Policía de Citas** (cero citas inventadas, exactitud de página y ubicación, validez de `citation_gate.py`) | 15 | **9 / 15** | **Ninguna cita de PDF fue inventada** (todas las citas de `paper.pdf` corresponden a la página declarada; excelente). Sin embargo, (-6): (1) Cohen #4 aprobó con `score=100.0` una cita truncada con `…` inventada por `ingest.py` (`"Table S7. Concordance between mutations identified in the p…"`); (2) `citation_gate.py:73-77` valida números sueltos (`"0.50"`, `"0.52"`, `"0.16"` en Strittmatter) en cualquier lugar del archivo ignorando `location`; (3) Parsons #3 declara `líneas 2-3` pero solo cita línea 2 (`"Mutant,11,3.8"`), omitiendo la supervivencia del grupo silvestre; (4) varias citas PDF se cortan antes de las cifras clave (Strittmatter #1, Parsons #4). |
| 5 | **Reproducción real de datos y código** (cálculos verificables sobre CSV/XLSX en sandbox `timeout=30`, utilidad analítica de Sección 4) | 15 | **7 / 15** | El sandbox funciona y recalculó bien el $\chi^2$ de Meigs Fig. 1B (`p=3.358e-05`), las sumas de frecuencias de Strittmatter (`0.99`) y las fracciones de Parsons Tabla 2. Pero (-8): **cero comprobaciones reales sobre los dos libros Excel ricos de los autores** (`02_Cohen/data/supplementary_tables_S1_to_S11.xlsx` → *"no se detectaron columnas con reglas de verificación"*; `05_Mathys/data/supplementary_table_02.xlsx` → 21 filas repetitivas de `pvalue_range_check` en las primeras 5,000 filas sin verificar `1,031 DEGs`, `75%/95%` reprimidos ni si las columnas Y/Z de `author_correction.pdf` siguen invertidas). |
| 6 | **Resumen de colección (`collection_summary.md`)** (panorama, contradicciones, datos/fuentes compartidas, evidencia adicional) | 5 | **3 / 5** | Tabla resumen clara y sección de evidencia adicional muy bien aterrizada con IDs de reclamaciones. Descuento (-2): afirma *"las afirmaciones tabuladas principales han podido ser verificadas numéricamente"* (exagera lo realmente verificado) y responde *"_Ningún estudio comparte datos._"* sin señalar conexiones reales relevantes entre estudios de la colección (Cohen 2018 y Parsons 2008 comparten el mismo grupo/institución —Ludwig Center, Johns Hopkins: Vogelstein, Kinzler, Papadopoulos, Diaz— y plataforma de secuenciación; Strittmatter 1993 y Mathys 2019 investigan Alzheimer y convergen en el gen `APOE`, fuertemente regulado en microglía/astrocitos en Mathys p. 2 y Fig. 1g). |
| 7 | **Eficiencia, costos reales, arquitectura e ingeniería** (`run_metrics.json`, costos transparentes, código puro desacoplado) | 10 | **10 / 10** | Arquitectura limpia (`src/core/` puro sin red), métricas detalladas por llamada (`prompt`, `cached`, `output`, `thoughts`, USD y segundos), 5 papers + colección en 102.6 s por $0.58. (Nota: `cached_tokens = 0` no es un error de implementación sino consecuencia de hacer 1 sola llamada/paper; sí será crítico aprovechar el caché cuando se añadan pasos de verificación dirigida o reintentos). |
| | **TOTAL ESTIMADO** | **100** | **69 / 100** | *Con los 3 arreglos propuestos en la Sección C, el puntaje realista sube a **86–92 / 100**.* |

---

## B. Auditoría de Complacencia: ¿Por qué 0 `Contradicha` y 33/33 citas al primer intento?

El prompt pidió vigilar expresamente si el sistema es demasiado complaciente. La respuesta basada en evidencia es **sí, en tres capas simultáneas**:

### 1. El veredicto `Verificada` está inflado por auto-verificación circular
- **Desglose exacto de las 23 reclamaciones `Verificada`:**
  - **14 / 23 (60.9%) solo citan `paper.pdf`:** Meigs (#1, #5), Cohen (#1, #2, #3, #5), Strittmatter (#3), Parsons (#1, #2, #4) y Mathys (#1, #2, #3, #4). El sistema lee lo que dicen los autores en la p. 1–6 y lo declara `Verificada` sin ningún dato independiente ni cálculo.
  - **8 / 23 (34.8%) citan `paper.pdf` + CSV de resumen extraído del propio artículo:** Meigs (#2, #3, #4 → `table_3_model_discrimination.csv`), Strittmatter (#1, #2, #4 → `reported_e4_frequency_one_patient_per_family.csv` y `table_1_allele_frequencies.csv`), Parsons (#3, #5 → `figure_2_idh1_survival_summary.csv` y `table_2_frequently_altered_genes.csv`). Según `data/AI_Robotix_Hackathon_Papers/sources.csv`, todos estos CSV son `"Extract from publication"`. Que el texto coincida con una transcripción de su propia tabla prueba **consistencia interna**, no **reproducción independiente**.
  - **1 / 23 (4.3%) cita un Excel real del autor:** Cohen #4 (`supplementary_tables_S1_to_S11.xlsx`), pero cita un encabezado truncado sin datos.

### 2. Discrepancias reales presentes en las fuentes que el sistema dejó pasar
Aunque ninguno de los 5 papers clásicos es fraudulento (por lo que esperar 10 `Contradicha` sería artificial), **sí existen discrepancias numéricas, erratas no corregidas y anomalías estadísticas reales dentro de los propios paquetes** que un revisor riguroso debía detectar, auditar o reflejar al menos como hallazgo crítico / `No se puede evaluar` / `Contradicha` en afirmaciones puntuales:

1. **`03_Strittmatter_1993_APOE_Alzheimers` (`paper.pdf`, pp. 1 y 3) — Anomalía estadística en Claim #1:**
   - El artículo afirma $0.50 \pm 0.06$ ($n=30$ pacientes / 60 cromosomas) frente a $0.16 \pm 0.03$ ($n=91$ controles / 182 cromosomas) con **`Z = 2.44, P = 0.014`**.
   - Una prueba $Z$ estándar de dos proporciones con esas mismas cifras da $Z \approx 4.85$ (no agrupada, base cromosomas) o $Z \approx 5.32$ (agrupada), e incluso por persona da $Z \approx 3.43$ — **muy lejos de `Z = 2.44`**.
   - El dossier incluso pregunta a los autores qué fórmula dio `Z = 2.44` (Sección 6, pregunta 1) y marca el cálculo como `No ejecutado` en Sección 4, **pero aun así marcó la Reclamación #1 como `Verificada`** (incluyendo `Z = 2,44, P = 0,014` dentro del enunciado verificado) citando solo el número `"0.50"` del CSV.
2. **`01_Meigs_2008_Type_2_Diabetes` (`paper.pdf`, p. 4, Tabla 2 continuación, y p. 6 vs. p. 1) — Errata tipográfica sin corregir + cambio de denominador sin conciliar:**
   - En `paper.pdf` p. 4, fila `rs7578597 (THADA)`, columna `No Risk Allele / No Diabetes`, el PDF imprime **`17 (80.0)`** cuando $17 / 2119 = 0.8\%$ (las otras dos categorías de la fila son `372 (17.6)` y `1730 (81.6)`, que suman 100.0% con `0.8%`, no con `80.0%`). Esta errata **no fue cubierta por `supplements/correction.pdf`** y pasó completamente inadvertida.
   - Además, el dossier reporta `2377` participantes en Sección 1 y `2434` (`605+1562+267`) en Sección 4 (`figure_1b_diabetes_incidence_counts.csv`) sin conciliar el cambio de denominador (explicado en la leyenda de Fig. 1, p. 6: 2,434 con genotipo completo vs. 2,377 con fenotipo completo).
3. **`02_Cohen_2018_CancerSEEK` (`paper.pdf`, p. 6 vs. pp. 1–4) — Contradicción interna en el resumen editorial incluido en el PDF + matiz de Fig. 3:**
   - La página 6 de `paper.pdf` (resumen editorial *SEEK and you may find cancer earlier*) afirma `"1000 patients ... and 850 healthy control individuals"` y `"sensitivity of 69 to 98%"`, contradiciendo los números reales del artículo principal (`1005` pacientes, `812` controles, sensibilidad `33%–98%` en los 8 cánceres y `69–98%` solo en 5 tipos).
   - En `paper.pdf` p. 4 se afirma que la precisión de localización fue `"lowest for lung cancers"`, pero la Figura 3 muestra que para Top-2 la más baja es **hígado (`63%`)** frente a pulmón (`72%`); pulmón solo es la más baja en Top-1 (`39%` vs. `44%`).
4. **`04_Parsons_2008_Glioblastoma` (`paper.pdf`, pp. 4, 9 y 11) — Denominadores no conciliados:**
   - Claim #1 cita `18 de 149 (12%)`, pero la Tabla 2 (`table_2_frequently_altered_genes.csv`) reporta `12/105 (11%)`, la Tabla 4 lista `n=12` pacientes mutantes y la Figura 2 (`figure_2_idh1_survival_summary.csv`) analiza `n=11` mutantes y `n=79` silvestres (`90` en total, al excluir `Br29P` sin supervivencia y 14 silvestres). El dossier no explica el salto de 105 → 149 ni de 12 → 11.
5. **`05_Mathys_2019_Alzheimers_Single_Cell` (`data/supplementary_table_02.xlsx` + `supplements/author_correction.pdf`) — Corrección no comprobada sobre el archivo real:**
   - El dossier reporta la fe de erratas de las columnas Y y Z (`early.pathology.mean` / `late.pathology.mean`) en Sección 5, pero **nunca inspeccionó los encabezados reales de `data/supplementary_table_02.xlsx`** para confirmar si el archivo distribuido en el paquete ya tiene las columnas corregidas o sigue conteniendo el error invertido.

### 3. Por qué 33/33 citas pasaron al primer intento
No porque todas las citas probaran la afirmación, sino porque la Policía de Citas (`src/core/citation_gate.py`) solo comprueba existencia textual relajada:
- Aceptó una cita de archivo truncada con `…` vía `fuzz.partial_ratio >= 85` (`citation_gate.py:78`).
- Aceptó números aislados de 4 caracteres (`"0.50"`, `"0.52"`, `"0.16"`) buscando en **todo** el CSV sin validar la fila/columna declarada en `location` (`src/ingest.py:95`, `citation_gate.py:73-77`).
- Aceptó citas PDF que no contienen los datos centrales de la reclamación (ej. Strittmatter #3 cita `"Binding of ApoE to various immobilized peptides is shown in Fig. 2."`, que existe en p. 3 pero no demuestra *"alta avidez"* ni *"secuencia 12-28"*).

---

## C. Top 3 Bugs de Mayor Impacto a Arreglar Ahora

### Bug #1 (Crítico — Impacto estimado: +10 a +12 pts): Auto-verificación circular en el prompt y criterios de veredicto (`src/verifier.py`)
- **Dónde:** `src/verifier.py:56-60` (`TASK`, punto 4).
- **Qué pasa:** El prompt dice:
  > `"Verificada" si los datos, tablas o resultados del paquete la respaldan; "Contradicha" solo si OTRA fuente del paquete ... muestra un valor o conclusión distinto al que afirman los autores; "No se puede evaluar" si falta información.`
  Como `"resultados del paquete"` incluye la propia prosa de `paper.pdf`, el modelo marca `Verificada` con solo citar la misma frase del autor, incluso cuando el dato real está bajo acceso controlado (dbGaP/Synapse) o cuando `data_repro.py` no recalculó nada (14/23 casos). Además, nunca audita si los suplementos/tablas o el propio texto tienen inconsistencias internas.
- **Cómo arreglarlo:**
  1. Endurecer la regla de veredicto en `src/verifier.py:56-60`:
     - **`Verificada`:** únicamente cuando un **archivo de datos/código del paquete o un recálculo en `RESULTADOS DE REPRODUCCIÓN`** confirma independientemente las cifras de la reclamación (y en caso de CSVs que son solo transcripción de tablas del PDF, exigirlo explícitamente en la justificación o distinguir si la cifra clave —como `Z = 2.44` o un modelo GEE— **no** pudo recalcularse).
     - **`No se puede evaluar`:** obligatorio cuando la única evidencia disponible es la propia afirmación en prosa de `paper.pdf` (sin tabla/datos que la respalden o con microdatos restringidos en dbGaP/Synapse y sin datos procesados en `data/`), o cuando el archivo que la respalda no pudo leerse/procesarse.
     - **`Contradicha`:** cuando un recálculo en `data_repro.py`, una corrección (`correction.pdf` / `author_correction.pdf`), un archivo de datos o una tabla/sección interna del propio paquete muestra un valor o conclusión incompatible con lo afirmado.
  2. Añadir una regla determinista en `src/core/citation_gate.py` o `src/verifier.py`: si una reclamación se marca `Verificada` citando **solo `paper.pdf`** mientras el paquete tiene datos tabulares no verificados o datos restringidos (o si la cita PDF es solo una referencia genérica a una figura como *"is shown in Fig. 2"*), exigir reintento o degradar/revisar el veredicto.
  3. Añadir instrucción explícita en `TASK` de auditar: (a) consistencia entre texto, tablas y correcciones (`supplements/*correction*`), (b) reconciliación de denominadores (`N`), y (c) verificación de que los encabezados/valores del archivo de datos reflejen realmente cualquier corrección publicada.

### Bug #2 (Crítico — Impacto estimado: +5 a +6 pts): Policía de citas demasiado permisiva en archivos + truncamiento con `…` en `ingest.py` (`src/core/citation_gate.py` y `src/ingest.py`)
- **Dónde:**
  - `src/ingest.py:253-255` (`_cell` trunca celdas Excel a `MAX_CELL_CHARS = 60` añadiendo `"…"`).
  - `src/ingest.py:95` (`full_file_text` descarta `location` para archivos no-Excel).
  - `src/core/citation_gate.py:67-78` y `110-116` (`value_in_file` y `check_file`).
- **Qué pasa:**
  1. `ingest.py` entrega al LLM celdas Excel truncadas con `"…"`; el LLM las copia literalmente (ej. Cohen #4: `"Table S7. Concordance between mutations identified in the p…"`); y `citation_gate.py:78` las aprueba con `score=100.0` gracias a `fuzz.partial_ratio >= 85` sobre la hoja entera.
  2. Para CSV/TSV, `location` (ej. `"línea 4, columna 4"` o `"líneas 2-3"`) **nunca se valida**: `"0.50"` o `"0.16"` pasan si existen en cualquier línea del archivo. En Parsons #3, `location: "líneas 2-3"` solo citó la línea 2 (`"Mutant,11,3.8"`).
  3. `check_file` siempre reporta `score=100.0` aunque el match haya sido difuso (ocultando citas parciales/sucias en las métricas).
- **Cómo arreglarlo:**
  1. En `src/core/citation_gate.py:value_in_file`: **rechazar explícitamente citas que terminen en `"…"` o `"..."`** (indicio seguro de texto truncado en la vista previa) y no aprobar citas de archivo que sean solo un título de tabla sin valores numéricos cuando la reclamación es cuantitativa.
  2. En `src/ingest.py:full_file_text`: cuando `location` especifique líneas (`línea N`, `líneas N-M`) o fila/hoja en Excel (`hoja 'X', fila N`), extraer **solo ese rango de líneas/fila** (con tolerancia ±1 línea por encabezado) para validar la cita contra la ubicación declarada, en vez de contra todo el archivo.
  3. Prohibir en `check_file` citas de un solo número aislado sin contexto de fila/columna (`"0.50"`, `"0.16"`): exigir al menos `clave,valor` o la fila/celdas completas (como ya hace correctamente Meigs #2–#4 y Parsons #5), y devolver el `score` real del match en lugar de hardcodear `100.0`.
  4. En `src/ingest.py:253-255`: aumentar `MAX_CELL_CHARS` (ej. a 120) o marcar visualmente los truncamientos fuera del valor (`[truncado]`) para que el LLM nunca copie `"…"` como si fuera texto literal.

### Bug #3 (Alto — Impacto estimado: +6 a +8 pts): Reproducción de datos superficial sin scripts dirigidos por reclamación + ruido y duplicación en Sección 4 (`review.py`, `src/data_repro.py`, `src/verifier.py`)
- **Dónde:**
  - `review.py:34-83` (solo invoca `reproduce_paper_data(paper_dir)` con heurísticas genéricas; nunca usa `run_verification_script()` para verificar reclamaciones sobre los datos reales).
  - `src/data_repro.py` (21 `pvalue_range_check` triviales en `05_Mathys/supplementary_table_02.xlsx` sobre solo 5,000 filas; 0 reglas aplicadas en las 11 hojas de `02_Cohen/supplementary_tables_S1_to_S11.xlsx`).
  - `src/verifier.py:61-64, 71-72` (duplicación de filas `No ejecutado` en `04_Parsons` y `05_Mathys` entre el reporte de `data_repro.py` en inglés y el LLM en español).
- **Qué pasa:**
  - El paquete tiene **dos minas de oro de datos reales de autores**:
    - `02_Cohen/data/supplementary_tables_S1_to_S11.xlsx` (11 hojas con puntajes por paciente, 812 controles, etapas, mutaciones, concordancia Tabla S7 y localización Tabla S8) → Sección 4 solo dice *"no se detectaron columnas con reglas de verificación"*.
    - `05_Mathys/data/supplementary_table_02.xlsx` (24.1 MB con las hojas `Ex`, `In`, `Ast`, `Oli`, `Opc`, `Mic`) → Sección 4 imprime **21 filas casi idénticas** diciendo *"All 5000 p-values lie in [0, 1]"* (ni siquiera sobre todas las filas) y no verifica ninguno de los números reclamados (`1,031` DEGs únicos, `75%` Ex / `95%` In reprimidos, `95%` específicos de un tipo celular, ni los encabezados Y/Z de `author_correction.pdf`).
  - Además, `04_Parsons` y `05_Mathys` repiten el mismo archivo no ejecutable dos veces seguidas en la tabla de Sección 4 (fila del script en inglés + fila del LLM en español).
- **Cómo arreglarlo:**
  1. **Verificación dirigida con `run_verification_script()`** (reutilizando el sandbox existente con `timeout=30` y sin red): después de identificar las reclamaciones (o en una segunda pasada aprovechando el **Implicit Context Caching**, que hoy está en 0%), pedir al LLM 1 script corto en Python por paper cuando existan `.xlsx`/`.csv` con datos (Cohen, Mathys, Strittmatter, Meigs, Parsons) para recalcular directamente las cifras reclamadas:
     - En **Cohen**: contar `7/812` positivos en controles (especificidad >99%), recalcular sensibilidades por tipo de tumor/etapa y contar exactamente `138/153 (90%)` en `Table S7`.
     - En **Mathys**: contar los DEGs únicos en `supplementary_table_02.xlsx` (verificar `1,031`, `75%` Ex / `95%` In reprimidos y `%` específicos de un tipo celular) e inspeccionar las columnas Y y Z para comprobar si `author_correction.pdf` está aplicada en el archivo.
     - En **Strittmatter**: ejecutar prueba $Z$ de dos proporciones sobre `0.50` ($n=60$) vs. `0.16` ($n=182$) y reportar la discrepancia con `Z = 2.44`.
  2. **Limpiar y resumir Sección 4 (`review.py:34-71`):** agrupar checks homogéneos repetitivos (ej. colapsar los 21 `pvalue_range_check` de `supplementary_table_02.xlsx` en 1 sola fila resumen indicando todas las hojas/columnas verificadas y total de filas) y **deduplicar** `data_checks` por `(status="No ejecutado", archivo)` para eliminar las filas duplicadas inglés/español (`ParsonsGBM08.rda`, `supplementary_table_08.xls`).

### Mejoras secundarias rápidas (alto retorno / poco esfuerzo)
- **Enriquecer `collection_compact.json` (`src/core/schemas.py`):** añadir autores principales/institución y genes/enfermedades clave para que `collection_summary.md` detecte relaciones reales entre artículos (Cohen 2018 ↔ Parsons 2008 en Johns Hopkins; Strittmatter 1993 ↔ Mathys 2019 en Alzheimer/`APOE`) sin inventar compartición de cohortes.
- **Unificar idioma en Sección 4 (`src/data_repro.py`):** traducir los mensajes de detalle de `data_repro.py` al español para eliminar la mezcla inglés/español en las tablas de los dossiers.

---

## D. 1 Fallo Real y Honesto del Sistema (listo para `README.md`)

> *Nota del juez:* Aunque es tentador documentar como fallo que `supplementary_table_08.xls` (Mathys) no se pudo leer sin `xlrd`, ese caso en realidad **lo manejó bien el sistema** (lo marcó `No ejecutado` y degradó la Reclamación #5 a `No se puede evaluar`). Un fallo mucho más honesto, técnico y valioso ante un jurado es un caso donde **el propio pipeline falló en detectar un defecto real de verificación**: la Reclamación #4 de Cohen 2018.

### Texto listo para la sección *"Fallo documentado"* de `README.md`

- **Artículo y archivos implicados:** `02_Cohen_2018_CancerSEEK` — `paper.pdf` (p. 3, *Resultados*) y `data/supplementary_tables_S1_to_S11.xlsx` (hoja `'Table S7'`, fila 1, columna A). Dossier afectado: `results/v1/02_Cohen_2018_CancerSEEK/dossier.md` (Sección 3, Reclamación #4, y Sección 4).
- **Qué falló:** El sistema marcó como **`Verificada`** la Reclamación #4 (*"En el 90% de los 153 casos de cáncer evaluados con ctDNA detectable, la mutación identificada en el plasma concordó exactamente con la mutación presente en el tumor primario"*) respaldándola con una supuesta cita de datos que en realidad era solo el **título truncado de la hoja de Excel**:
  > `"Table S7. Concordance between mutations identified in the p…"` (`data/supplementary_tables_S1_to_S11.xlsx`, hoja `'Table S7'`, fila 1, columna A)

  Esa cadena con `…` no existe literalmente en el archivo Excel ni demuestra la concordancia `138/153 (90%)`. A la vez, la Sección 4 informó `"11/11 hoja(s) perfiladas en 3.0s; no se detectaron columnas con reglas de verificación"`, dejando sin recalcular los datos reales del libro suplementario del autor.
- **Por qué ocurrió (causa raíz en el código):**
  1. `src/ingest.py` (`_cell`, líneas 253–255; `MAX_CELL_CHARS = 60`, `MAX_SHEET_ROWS = 12`) truncó la celda `A1` añadiendo `"…"` y solo mostró las primeras 12 filas de cada hoja al modelo.
  2. El LLM copió literalmente esa vista previa truncada como cita de evidencia del archivo de datos, en lugar de marcar la verificación numérica como no ejecutada.
  3. La Policía de Citas (`src/core/citation_gate.py`, `value_in_file`, línea 78) normalizó `"…"` y aceptó la cita en primer intento (`score=100.0`) mediante similitud difusa (`rapidfuzz.fuzz.partial_ratio >= 85`) contra el texto completo de la hoja, sin rechazar truncamientos (`…`) ni verificar que la cita contuviera evidencia numérica de la reclamación.
  4. `src/data_repro.py` solo ejecutaba heurísticas genéricas de columnas (intervalos de confianza, p-valores, sumas de frecuencias) y no generaba scripts dirigidos para recalcular `138/153` sobre las filas de la Tabla S7.
- **Qué evidencia deja y cómo se mitiga:** Este fallo demuestra que la similitud difusa sobre archivos tabulares y las heurísticas genéricas no garantizan verificación científica real. Su mitigación directa requiere: (1) prohibir citas truncadas (`…`) y validar `location` fila/columna exacta en `citation_gate.py`, (2) impedir el veredicto `Verificada` cuando la evidencia de datos no contiene ni recalcula los valores reclamados, y (3) ejecutar scripts cortos de verificación dirigidos por reclamación en `data_repro.py` sobre libros `.xlsx` reales.
