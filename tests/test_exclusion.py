from src.core.exclusion import is_excluded, redact_readme


def test_excluded_names():
    for p in ("supplements/correction.pdf", "supplements/author_correction.pdf", "Corrigendum.pdf",
              "erratum_2019.pdf", "notes/errata.txt", "retraction-notice.pdf", "comments/reply.pdf",
              "data/reanalysis.csv", "re-analysis.xlsx", "Commentary.pdf"):
        assert is_excluded(p), p


def test_not_excluded_names():
    for p in ("paper.pdf", "supplements/supplementary_information.pdf", "supplements/reporting_summary.pdf",
              "data/table_3_model_discrimination.csv", "data/ParsonsGBM08.rda", "README.md"):
        assert not is_excluded(p), p


def test_redact_readme_drops_correction_lines_only():
    text = ("# Title\n"
            "- `paper.pdf` contains the published paper. Read it alongside `supplements/correction.pdf`.\n"
            "- `data/` contains CSVs.\n"
            "- `supplements/` includes the supplementary information and author correction.\n")
    out, removed = redact_readme(text)
    assert "correction" not in out.lower() and "data/" in out and "# Title" in out
    assert len(removed) == 2


def _paper(tmp_path):
    from pypdf import PdfWriter

    root = tmp_path / "01_x"
    (root / "supplements").mkdir(parents=True)
    (root / "data").mkdir()
    for rel in ("paper.pdf", "supplements/correction.pdf", "supplements/supplementary_information.pdf"):
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with open(root / rel, "wb") as fh:
            w.write(fh)
    (root / "data" / "t.csv").write_text("a,b\n1,2\n")
    (root / "data" / "reanalysis.csv").write_text("a,b\n9,9\n")
    (root / "README.md").write_text("# T\n- Read it alongside `supplements/correction.pdf`.\n- data ok\n")
    return root


def test_ingest_excludes_rule_5b_files_and_readme_lines(tmp_path):
    from src.ingest import bundle_to_text, ingest_paper

    b = ingest_paper(_paper(tmp_path), render=False)
    assert b.excluded == ["data/reanalysis.csv", "supplements/correction.pdf"]
    assert [d.rel_path for d in b.pdfs] == ["paper.pdf", "supplements/supplementary_information.pdf"]
    assert [f.rel_path for f in b.files] == ["data/t.csv"]
    assert b.full_file_text("data/reanalysis.csv") is None
    txt = bundle_to_text(b).lower()
    assert "correction" not in txt and "reanalysis" not in txt
    assert len(b.readme_removed_lines) == 1


def test_data_repro_skips_excluded_files(tmp_path):
    from src.data_repro import reproduce_paper_data

    rep = reproduce_paper_data(_paper(tmp_path))
    assert rep.discovered_tabular_files == ["data/t.csv"]
    assert all("reanalysis" not in s.file and "correction" not in s.file for s in rep.not_executed)


def test_exclusion_warnings_text(tmp_path):
    import review
    from src.ingest import ingest_paper

    w = review.exclusion_warnings(ingest_paper(_paper(tmp_path), render=False))
    assert "01_x/supplements/correction.pdf: excluido por regla 5b" in w
    assert any(x.startswith("01_x/README.md: 1 línea") and "regla 5b" in x for x in w)


def test_prompts_do_not_cite_excluded_files():
    from src import targeted, verifier

    for text in (verifier.SYSTEM_INSTRUCTION, verifier.TASK, verifier.RETRY_PROMPT, verifier.STRUCTURE_PROMPT,
                 targeted.SCRIPT_TASK):
        assert "correction.pdf" not in text and "author_correction" not in text
        assert "correcciones publicadas" not in text
