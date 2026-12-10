# PLAN.md — AI Robotix Hackathon (Entrega objetivo: Hoy 10:00 PM RD)

Regla: termina cada fase con `uv run ruff check .` y `uv run pytest` en verde.

## Fase 1 (1:45 PM – 4:30 PM): MVP de 1 artículo completo
- [x] Revisar `DATA_TREE.txt` y escribir `DATA_AUDIT.md` (qué archivos reales trae cada carpeta).
- [x] `src/core/schemas.py` y `src/core/pricing.py` (leyendo `config/pricing.json`) + tests.
- [x] `src/ingest.py`: extraer PDF por páginas `[PAGE X]` con `pypdf`, renderizar solo páginas con gráficos usando `pypdfium2`, e indexar tablas/código/README.
- [ ] `src/data_repro.py`: perfilar tablas y correr script corto de verificación (`pandas`/`scipy`, `timeout=30`) en carpeta temporal.
- [x] `src/verifier.py` + `src/core/renderer.py` + `review.py`: correr `uv run review.py data/ --out results/mvp --limit 1`.

## Fase 2 (4:30 PM – 7:00 PM): 5 artículos + Policía de citas + README base (VERSIÓN ENTREGABLE)
- [ ] `src/core/citation_gate.py` + `tests/test_citation_gate.py` (`rapidfuzz >= 85`, 1 reintento, degradación a `No se puede evaluar`).
- [ ] Paralelismo con `asyncio.Semaphore(3)` + `collection_summary.md` desde los JSON compactos.
- [ ] Correr toda la colección en `results/v1/`.
- [ ] Escribir `README.md` mínimo pero completo (comando único, env vars, modelos, tiempos y costos reales).

## Fase 3 (7:00 PM – 8:30 PM): Auditoría de juez + Top 3 bugs + Fallo documentado
- [ ] Auditar `results/v1/` contra la rúbrica de 100 pts con `agy` → `JUDGE_REPORT.md`.
- [ ] Arreglar los 3 bugs más grandes y correr `results/final/`.
- [ ] Documentar 1 fallo real y honesto en `README.md`.

## Fase 4 (8:30 PM – 10:00 PM): Prueba limpia, video y envío
- [ ] Prueba de reproducibilidad con `git clone` en `/tmp/judge-test` + `uv sync --frozen`.
- [ ] **Tú:** Grabar video de 3–4 min en español, publicar el repo y enviar en Kaggle antes de las 10:00 PM.
