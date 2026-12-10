"""Unit and integration tests for src/data_repro.py."""

from __future__ import annotations

import json
import time
from pathlib import Path

import openpyxl
import pytest

import data_repro

# ---------------------------------------------------------------------------
# 1. Static AST safety validation
# ---------------------------------------------------------------------------


def test_validate_script_safety_allows_scientific_stack() -> None:
    script = """
import json
import math
from pathlib import Path
import numpy as np
import openpyxl
import pandas as pd
from scipy import stats

df = pd.DataFrame({"x": [1, 2, 3]})
print(json.dumps({"mean": float(df["x"].mean())}))
"""
    assert data_repro.validate_script_safety(script) == []


@pytest.mark.parametrize(
    "bad_script",
    [
        "import socket\nsocket.socket()",
        "import urllib.request\nurllib.request.urlopen('https://example.com')",
        "import requests\nrequests.get('https://example.com')",
        "import subprocess\nsubprocess.run(['ls'])",
        "import pip",
        "import ensurepip",
        "import google.genai",
        "import os\nos.system('echo pwned')",
        "import os as o\no.popen('id')",
        "from os import unlink\nunlink('file.csv')",
        "import shutil\nshutil.rmtree('/tmp/x')",
        "eval('1+1')",
        "__import__('socket')",
        "def broken(:",
        "   ",
    ],
)
def test_validate_script_safety_blocks_disallowed_code(bad_script: str) -> None:
    violations = data_repro.validate_script_safety(bad_script)
    assert violations, f"Expected violations for script: {bad_script!r}"


# ---------------------------------------------------------------------------
# 2. Sandboxed script execution: pandas/scipy, isolation, no-net, timeout
# ---------------------------------------------------------------------------


def test_run_verification_script_pandas_scipy_and_temp_cleanup(tmp_path: Path) -> None:
    csv_path = tmp_path / "counts.csv"
    csv_path.write_text(
        "group,at_risk,cases\nA,100,10\nB,100,30\n",
        encoding="utf-8",
    )

    script = """
import json
from pathlib import Path
import pandas as pd
from scipy import stats

df = pd.read_csv(DATA_DIR / "counts.csv")
# Also test relative read via read-only mount and scratch write inside WORK_DIR
df_rel = pd.read_csv("counts.csv")
assert len(df) == len(df_rel) == 2

scratch = WORK_DIR / "intermediate.txt"
scratch.write_text("ok", encoding="utf-8")

table = [[int(r.cases), int(r.at_risk - r.cases)] for r in df.itertuples()]
chi2, pval, _, _ = stats.chi2_contingency(table)
print(json.dumps({
    "work_dir": str(WORK_DIR),
    "chi2": round(float(chi2), 4),
    "pval": round(float(pval), 6),
}))
"""
    res = data_repro.run_verification_script(
        script=script,
        data_dir=tmp_path,
        timeout=30,
        name="chi2_check",
    )
    assert res.status == "ok", res.stderr or res.error
    assert res.returncode == 0
    assert isinstance(res.parsed_json, dict)
    assert res.parsed_json["pval"] < 0.01
    # Verify temporary workspace was cleaned up automatically.
    reported_work_dir = Path(res.parsed_json["work_dir"])
    assert not reported_work_dir.exists()


def test_run_verification_script_protects_data_dir_from_writes(tmp_path: Path) -> None:
    original = tmp_path / "data.csv"
    original.write_text("a,b\n1,2\n", encoding="utf-8")

    # Attempt writing through DATA_DIR absolute path.
    res_abs = data_repro.run_verification_script(
        script='(DATA_DIR / "data.csv").write_text("corrupted", encoding="utf-8")',
        data_dir=tmp_path,
        timeout=15,
    )
    assert res_abs.status == "error"
    assert "PermissionError" in res_abs.stderr
    assert original.read_text(encoding="utf-8") == "a,b\n1,2\n"

    # Attempt writing through the mounted relative symlink.
    res_rel = data_repro.run_verification_script(
        script='open("data.csv", "w").write("corrupted")',
        data_dir=tmp_path,
        timeout=15,
    )
    assert res_rel.status == "error"
    assert "PermissionError" in res_rel.stderr
    assert original.read_text(encoding="utf-8") == "a,b\n1,2\n"


def test_run_verification_script_blocks_network_and_pip_at_runtime() -> None:
    # Bypass AST check to verify runtime defense-in-depth inside the sandbox.
    net_script = """
import socket
socket.socket(socket.AF_INET, socket.SOCK_STREAM)
"""
    res_socket = data_repro.run_verification_script(
        script=net_script,
        timeout=15,
        skip_ast_check=True,
    )
    assert res_socket.status == "error"
    assert "Network access is disabled" in res_socket.stderr

    url_script = """
import urllib.request
urllib.request.urlopen("https://example.com")
"""
    res_url = data_repro.run_verification_script(
        script=url_script,
        timeout=15,
        skip_ast_check=True,
    )
    assert res_url.status == "error"
    assert "Network access is disabled" in res_url.stderr

    pip_script = "import pip"
    res_pip = data_repro.run_verification_script(
        script=pip_script,
        timeout=15,
        skip_ast_check=True,
    )
    assert res_pip.status == "error"
    assert "disabled in data_repro sandbox" in res_pip.stderr

    subproc_script = """
import subprocess
subprocess.run(["echo", "nope"])
"""
    res_sub = data_repro.run_verification_script(
        script=subproc_script,
        timeout=15,
        skip_ast_check=True,
    )
    assert res_sub.status == "error"
    assert "Process execution is disabled" in res_sub.stderr


def test_run_verification_script_strips_secrets_and_blocks_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key-should-never-leak")
    (tmp_path / ".env").write_text("GEMINI_API_KEY=from-file\n", encoding="utf-8")

    res_env = data_repro.run_verification_script(
        script='import json, os\nprint(json.dumps({"key": os.environ.get("GEMINI_API_KEY")}))',
        data_dir=tmp_path,
        timeout=15,
    )
    assert res_env.status == "ok"
    assert res_env.parsed_json == {"key": None}

    res_dotenv = data_repro.run_verification_script(
        script='open(DATA_DIR / ".env", "r").read()',
        data_dir=tmp_path,
        timeout=15,
    )
    assert res_dotenv.status == "error"
    assert "PermissionError" in res_dotenv.stderr


def test_run_verification_script_enforces_timeout() -> None:
    started = time.monotonic()
    res = data_repro.run_verification_script(
        script="import time\ntime.sleep(10)",
        timeout=1,
        name="slow_script",
    )
    elapsed = time.monotonic() - started
    assert res.status == "timeout"
    assert res.timed_out is True
    assert "timeout" in (res.error or "").lower()
    assert elapsed < 6.0


def test_run_verification_script_blocks_statically_and_handles_runtime_error() -> None:
    blocked = data_repro.run_verification_script("import requests\nrequests.get('http://x')")
    assert blocked.status == "blocked"
    assert blocked.blocked_reasons

    errored = data_repro.run_verification_script("1 / 0")
    assert errored.status == "error"
    assert errored.returncode != 0
    assert "ZeroDivisionError" in errored.stderr

    bad_timeout = data_repro.run_verification_script("print(1)", timeout=0)
    assert bad_timeout.status == "error"


# ---------------------------------------------------------------------------
# 3. Table profiling and statistical verification checks
# ---------------------------------------------------------------------------


def test_profile_csv_checks_fractions_ci_pvalues_freq_and_chi2(tmp_path: Path) -> None:
    # 1. Fraction vs percentage (one matched column pair, one deliberate mismatch)
    frac_csv = tmp_path / "genes.csv"
    frac_csv.write_text(
        "gene,mut_count,mut_pct,del_count,del_pct,p_value\n"
        "TP53,37/105,35,1/22,5,<0.01\n"
        "EGFR,15/105,14,5/22,99,0.04\n",
        encoding="utf-8",
    )
    res_frac = data_repro.profile_tabular_file(frac_csv, paper_dir=tmp_path)
    assert res_frac.status == "ok"
    assert len(res_frac.sheets) == 1
    checks = res_frac.sheets[0].checks
    by_name_status = [(c.name, c.status) for c in checks]
    assert ("fraction_percentage_consistency", "matched") in by_name_status
    assert ("fraction_percentage_consistency", "mismatch") in by_name_status
    assert ("pvalue_range_check", "matched") in by_name_status

    # 2. CI bounds (one valid, one inverted) + out-of-range p-value
    ci_csv = tmp_path / "models.csv"
    ci_csv.write_text(
        "model,c_stat_base,ci95_lower_base,ci95_upper_base,p_value\n"
        "M1,0.75,0.70,0.80,0.02\n"
        "M2,0.95,0.80,0.90,1.25\n",
        encoding="utf-8",
    )
    res_ci = data_repro.profile_tabular_file(ci_csv, paper_dir=tmp_path)
    assert res_ci.status == "ok"
    ci_checks = {(c.name, c.status) for c in res_ci.sheets[0].checks}
    assert ("ci_bounds_consistency", "mismatch") in ci_checks
    assert ("pvalue_range_check", "mismatch") in ci_checks

    # 3. Frequency sum check (1.00 matched + 0.99 rounding info) + contingency chi2
    freq_csv = tmp_path / "alleles.csv"
    freq_csv.write_text(
        "allele,cases_frequency,controls_frequency,participants_at_risk,incident_cases\n"
        "E2,0.04,0.10,605,41\n"
        "E3,0.44,0.73,1562,169\n"
        "E4,0.52,0.16,267,45\n",
        encoding="utf-8",
    )
    res_freq = data_repro.profile_tabular_file(freq_csv, paper_dir=tmp_path)
    assert res_freq.status == "ok"
    f_checks = res_freq.sheets[0].checks
    assert any(
        c.name == "frequency_sum_check" and c.status == "matched" for c in f_checks
    )
    assert any(
        c.name == "frequency_sum_check" and c.status == "info" for c in f_checks
    )
    chi2_checks = [c for c in f_checks if c.name == "contingency_chi2_recalculation"]
    assert len(chi2_checks) == 1
    assert chi2_checks[0].metrics["total_denominator"] == 2434
    assert chi2_checks[0].metrics["total_events"] == 255
    assert chi2_checks[0].metrics["p_value"] < 1e-4
    assert chi2_checks[0].citation.file == "alleles.csv"


def test_profile_tsv_and_xlsx_header_detection_and_truncation(tmp_path: Path) -> None:
    tsv_path = tmp_path / "sample.tsv"
    tsv_path.write_text("id\tscore\nS1\t10.5\nS2\t20.5\n", encoding="utf-8")
    res_tsv = data_repro.profile_tabular_file(tsv_path, paper_dir=tmp_path)
    assert res_tsv.status == "ok"
    assert res_tsv.format == "tsv"
    assert res_tsv.sheets[0].columns == ["id", "score"]
    score_stats = res_tsv.sheets[0].numeric_stats[0]
    assert score_stats.mean == pytest.approx(15.5)

    # Multi-sheet workbook with title row + blank row before headers.
    xlsx_path = tmp_path / "supplement.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "Table S1"
    ws1.append(["Table S1. Synthetic clinical cohort summary."])
    ws1.append([None])
    ws1.append(["Patient", "Age", "p_value"])
    for idx in range(25):
        ws1.append([f"P{idx}", 40 + idx, 0.01])

    ws2 = wb.create_sheet("Table S2")
    ws2.append(["Gene", "LogFC"])
    ws2.append(["APOE", 1.25])

    ws3 = wb.create_sheet("Table S3")
    ws3.append(["Extra", "Val"])
    ws3.append(["X", 1])
    wb.save(xlsx_path)

    res_xlsx = data_repro.profile_tabular_file(
        xlsx_path,
        paper_dir=tmp_path,
        max_rows=10,
        max_sheets=2,
    )
    assert res_xlsx.status == "ok"
    assert res_xlsx.total_sheets == 3
    assert res_xlsx.truncated_sheets is True
    assert len(res_xlsx.sheets) == 2

    s1 = res_xlsx.sheets[0]
    assert s1.sheet_name == "Table S1"
    assert s1.header_row_index == 3
    assert s1.columns == ["Patient", "Age", "p_value"]
    assert s1.profiled_rows == 10
    assert s1.truncated is True
    assert s1.total_rows == 25


def test_profile_tabular_file_handles_corrupt_missing_and_unsupported(
    tmp_path: Path,
) -> None:
    corrupt = tmp_path / "broken.xlsx"
    corrupt.write_bytes(b"not-a-valid-zip-excel-file")
    res_corrupt = data_repro.profile_tabular_file(corrupt, paper_dir=tmp_path)
    assert res_corrupt.status == "error"
    assert res_corrupt.error

    res_missing = data_repro.profile_tabular_file(
        tmp_path / "does_not_exist.csv", paper_dir=tmp_path
    )
    assert res_missing.status == "error"

    legacy_xls = tmp_path / "old.xls"
    legacy_xls.write_bytes(b"legacy")
    res_xls = data_repro.profile_tabular_file(legacy_xls, paper_dir=tmp_path)
    assert res_xls.status == "skipped"


# ---------------------------------------------------------------------------
# 4. End-to-end paper directory reproduction & Markdown summary
# ---------------------------------------------------------------------------


def test_reproduce_paper_data_end_to_end_and_error_resilience(tmp_path: Path) -> None:
    data_sub = tmp_path / "data"
    code_sub = tmp_path / "code"
    data_sub.mkdir()
    code_sub.mkdir()

    (data_sub / "table1.csv").write_text(
        "group,estimate,ci95_lower,ci95_upper,p_value\n"
        "A,0.60,0.55,0.65,0.01\n"
        "B,0.80,0.75,0.85,0.001\n",
        encoding="utf-8",
    )
    (data_sub / "legacy.xls").write_bytes(b"binary")
    (data_sub / "archive.rda").write_bytes(b"rdata")
    (code_sub / "analysis.R").write_text("summary(cars)\n", encoding="utf-8")
    (code_sub / "safe_check.py").write_text(
        "import json\nimport pandas as pd\n"
        "df = pd.read_csv(DATA_DIR / 'data/table1.csv')\n"
        "print(json.dumps({'rows': len(df)}))\n",
        encoding="utf-8",
    )
    (code_sub / "unsafe_net.py").write_text(
        "import requests\nrequests.get('https://example.com')\n",
        encoding="utf-8",
    )

    custom = [
        (
            "custom_mean_check",
            (
                "import json, pandas as pd\n"
                "df = pd.read_csv(DATA_DIR / 'data/table1.csv')\n"
                "print(json.dumps({'mean_est': round(float(df['estimate'].mean()), 4)}))\n"
            ),
        )
    ]

    report = data_repro.reproduce_paper_data(
        paper_dir=tmp_path,
        custom_scripts=custom,
        timeout=30,
    )

    assert report.discovered_tabular_files == ["data/table1.csv"]
    assert sorted(report.discovered_code_files) == [
        "code/safe_check.py",
        "code/unsafe_net.py",
    ]
    assert len(report.tables) == 1
    assert report.tables[0].status == "ok"
    assert len(report.matched_checks) >= 2

    skipped_files = {item.file for item in report.not_executed}
    assert "data/legacy.xls" in skipped_files
    assert "data/archive.rda" in skipped_files
    assert "code/analysis.R" in skipped_files
    assert "code/unsafe_net.py" in skipped_files

    runs_by_name = {r.name: r for r in report.script_runs}
    assert runs_by_name["code/safe_check.py"].status == "ok"
    assert runs_by_name["code/safe_check.py"].parsed_json == {"rows": 2}
    assert runs_by_name["code/unsafe_net.py"].status == "blocked"
    assert runs_by_name["custom_mean_check"].status == "ok"
    assert runs_by_name["custom_mean_check"].parsed_json == {"mean_est": 0.7}

    # Ensure JSON serialization round-trips cleanly.
    dumped = json.loads(report.model_dump_json())
    assert dumped["tables"][0]["file"] == "data/table1.csv"

    summary = data_repro.format_repro_summary(report)
    assert "### Qué se recalculó / ejecutó" in summary
    assert "### Qué coincidió" in summary
    assert "### Qué falló" in summary
    assert "### Qué no se pudo ejecutar" in summary
    assert "data/table1.csv" in summary
    assert "data/legacy.xls" in summary


def test_reproduce_paper_data_missing_directory(tmp_path: Path) -> None:
    report = data_repro.reproduce_paper_data(tmp_path / "missing_folder")
    assert report.errors
    assert report.tables == []
