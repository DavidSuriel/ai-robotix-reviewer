import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from src.data_repro import ScriptExecutionResult
from src.ingest import DataFile, PaperBundle, PdfDoc
from src.targeted import SCRIPT_NAME, has_tabular_data, result_to_checks, script_task, targeted_verification


def test_result_to_checks_maps_statuses():
    res = ScriptExecutionResult(status="ok", parsed_json={"checks": [
        {"description": "Z", "file": "data/t.csv", "location": "líneas 2-3", "reported": 2.44,
         "reported_source": "paper.pdf p. 1", "computed": 5.32, "status": "mismatch", "detail": "agrupada"},
        {"description": "suma", "file": "data/t.csv", "status": "matched", "computed": 1.0},
        {"description": "chi2", "status": "info", "computed": "chi2=20.6"},
    ]})
    checks = result_to_checks(res)
    assert [c.status for c in checks] == ["No coincide", "Coincide", "Recalculado"]
    assert "reportado=2.44" in checks[0].details and "calculado=5.32" in checks[0].details
    assert checks[0].files == ["data/t.csv"] and checks[2].files == []


def test_result_to_checks_failure_never_raises():
    [c] = result_to_checks(ScriptExecutionResult(status="timeout", error="Timed out after 30s"))
    assert c.status == "Falló" and "timeout" in c.details and SCRIPT_NAME in c.description
    [c] = result_to_checks(ScriptExecutionResult(status="ok", parsed_json={"checks": []}))
    assert c.status == "Falló"


def test_targeted_verification_runs_script_in_sandbox(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("a,b\n1,2\n3,4\n")
    bundle = PaperBundle("p", tmp_path, "", [PdfDoc("paper.pdf", ["x"])],
                         [DataFile("data/t.csv", "table", "", True)])
    assert has_tabular_data(bundle) and "data/t.csv=" in script_task(bundle)
    script = (
        "import json, pandas as pd\n"
        "df = pd.read_csv('data/t.csv')\n"
        "checks = [{'description': 'suma a', 'file': 'data/t.csv', 'location': 'columna a',\n"
        "           'reported': 4, 'reported_source': 'paper.pdf p. 1', 'computed': int(df.a.sum()),\n"
        "           'status': 'matched' if df.a.sum() == 4 else 'mismatch', 'detail': ''}]\n"
        "print('__DATA_REPRO_JSON_START__'); print(json.dumps({'checks': checks}));"
        " print('__DATA_REPRO_JSON_END__')\n"
    )

    async def gen(contents, schema):
        return SimpleNamespace(parsed=None, text=json.dumps({"script": script}))

    def parse(resp, schema):
        return schema.model_validate_json(resp.text)

    checks, got_script, _, _ = asyncio.run(targeted_verification(gen, parse, [], bundle))
    assert got_script == script
    assert [(c.status, c.files) for c in checks] == [("Coincide", ["data/t.csv"])]


def test_no_tabular_data_means_no_script():
    assert not has_tabular_data(PaperBundle("p", Path("."), "", [], [DataFile("x.rda", "binary", "", False)]))


def test_script_errors_are_failures_not_mismatches():
    res = ScriptExecutionResult(status="ok", parsed_json={"checks": [
        {"description": "pct", "status": "mismatch", "computed": "'DEGs.Ind.Mix.models'",
         "detail": "Error en cálculo: 'DEGs.Ind.Mix.models'"},
        {"description": "n", "status": "mismatch", "computed": None, "detail": ""},
        {"description": "x", "status": "error", "computed": 3, "detail": "KeyError"},
        {"description": "ok", "status": "mismatch", "computed": 816, "detail": "816 filas"},
        {"description": "Error estándar de e4", "status": "matched", "computed": 0.06,
         "detail": "Error estándar sqrt(p(1-p)/n)"},
    ]})
    assert [c.status for c in result_to_checks(res)] == ["Falló", "Falló", "Falló", "No coincide", "Coincide"]


def test_minor_differences_are_not_mismatches():
    from src.targeted import minor_difference

    assert minor_difference("138 (90%) of 153 cases", "138 (89.6%) de 154 casos")
    assert minor_difference(812, 816)
    assert not minor_difference(2.44, 5.32)
    assert not minor_difference("1031", "0")
    assert not minor_difference("a", "b")
    res = ScriptExecutionResult(status="ok", parsed_json={"checks": [
        {"description": "S7", "status": "mismatch", "reported": "138 (90%) de 153", "computed": "138 (89.6%) de 154"},
        {"description": "Z", "status": "mismatch", "reported": 2.44, "computed": 5.32},
    ]})
    a, b = result_to_checks(res)
    assert a.status == "Recalculado" and "no concluyente" in a.details
    assert b.status == "No coincide"
