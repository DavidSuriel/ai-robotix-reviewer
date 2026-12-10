"""Safe, offline scientific data profiling and reproduction sandbox.

Executes tabular profiling and short verification scripts using pandas, scipy,
and openpyxl inside an isolated ``tempfile.TemporaryDirectory()`` with:
- hard wall-clock timeout (default 30s) and process-group cleanup,
- network access blocked (socket, urllib, http.client, proxy/API env stripped),
- package installation and subprocess execution blocked,
- read-only protection for original paper files and write confinement to the
  temporary workspace.
"""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.core.exclusion import is_excluded

DEFAULT_TIMEOUT_SECONDS: int = 30
DEFAULT_MAX_PROFILE_ROWS: int = 5_000
DEFAULT_MAX_SHEETS: int = 20
MAX_OUTPUT_CHARS: int = 16_000

TABULAR_EXTENSIONS: frozenset[str] = frozenset({".csv", ".tsv", ".xlsx"})
LEGACY_EXCEL_EXTENSIONS: frozenset[str] = frozenset({".xls"})
PYTHON_CODE_EXTENSIONS: frozenset[str] = frozenset({".py"})
OTHER_CODE_EXTENSIONS: frozenset[str] = frozenset({".r", ".rmd", ".sh", ".m", ".jl"})
UNSUPPORTED_DATA_EXTENSIONS: frozenset[str] = frozenset(
    {".rda", ".rds", ".rdata", ".mat", ".h5", ".hdf5", ".sav", ".dta", ".parquet"}
)
IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)

JSON_START_MARKER = "__DATA_REPRO_JSON_START__"
JSON_END_MARKER = "__DATA_REPRO_JSON_END__"

FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "aiohttp",
        "ctypes",
        "ensurepip",
        "ftplib",
        "google",
        "http",
        "httpx",
        "imaplib",
        "multiprocessing",
        "paramiko",
        "pip",
        "poplib",
        "pty",
        "requests",
        "smtplib",
        "socket",
        "subprocess",
        "telnetlib",
        "urllib",
        "urllib3",
        "uv",
        "websockets",
        "xmlrpc",
    }
)

FORBIDDEN_BUILTIN_CALLS: frozenset[str] = frozenset(
    {"__import__", "compile", "eval", "exec"}
)

FORBIDDEN_ATTR_CALLS: dict[str, frozenset[str]] = {
    "os": frozenset(
        {
            "execl",
            "execle",
            "execlp",
            "execlpe",
            "execv",
            "execve",
            "execvp",
            "execvpe",
            "fork",
            "forkpty",
            "kill",
            "killpg",
            "popen",
            "remove",
            "rmdir",
            "spawnl",
            "spawnle",
            "spawnlp",
            "spawnlpe",
            "spawnv",
            "spawnve",
            "spawnvp",
            "spawnvpe",
            "system",
            "unlink",
        }
    ),
    "shutil": frozenset({"rmtree"}),
}

SENSITIVE_ENV_PREFIXES: tuple[str, ...] = (
    "GEMINI_",
    "GOOGLE_",
    "OPENAI_",
    "ANTHROPIC_",
    "AWS_",
    "AZURE_",
    "GCP_",
    "HF_",
    "KAGGLE_",
    "GITHUB_",
    "GITLAB_",
)


class DataCitation(BaseModel):
    """Grounded citation pointing to a tabular or code artifact."""

    file: str
    location: str
    verbatim_quote: str


class NumericColumnStats(BaseModel):
    """Descriptive statistics for a numeric column."""

    column: str
    count: int
    missing: int
    mean: float | None = None
    std: float | None = None
    median: float | None = None
    min: float | None = None
    max: float | None = None
    sum: float | None = None


class VerificationCheck(BaseModel):
    """Outcome of a single automated verification or recalculation check."""

    name: str
    status: Literal["matched", "mismatch", "info", "failed"]
    detail: str
    citation: DataCitation
    metrics: dict[str, Any] = Field(default_factory=dict)


class SheetProfile(BaseModel):
    """Profile and statistical checks for a single table or spreadsheet sheet."""

    sheet_name: str | None = None
    header_row_index: int = 1
    total_rows: int = 0
    profiled_rows: int = 0
    truncated: bool = False
    columns: list[str] = Field(default_factory=list)
    dtypes: dict[str, str] = Field(default_factory=dict)
    missing_counts: dict[str, int] = Field(default_factory=dict)
    numeric_stats: list[NumericColumnStats] = Field(default_factory=list)
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)
    checks: list[VerificationCheck] = Field(default_factory=list)


class TableProfileResult(BaseModel):
    """Profiling result for one tabular file (.csv, .tsv, .xlsx)."""

    file: str
    format: str
    status: Literal["ok", "error", "timeout", "skipped"]
    sheets: list[SheetProfile] = Field(default_factory=list)
    total_sheets: int = 0
    truncated_sheets: bool = False
    duration_seconds: float = 0.0
    error: str | None = None


class ScriptExecutionResult(BaseModel):
    """Result of executing a short verification script inside the sandbox."""

    name: str = "verification_script"
    status: Literal["ok", "error", "timeout", "blocked"]
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    parsed_json: dict[str, Any] | list[Any] | None = None
    duration_seconds: float = 0.0
    timed_out: bool = False
    error: str | None = None
    blocked_reasons: list[str] = Field(default_factory=list)


class SkippedArtifact(BaseModel):
    """Data or code artifact that could not be executed or parsed."""

    file: str
    reason: str


class DataReproductionReport(BaseModel):
    """Aggregated data and code reproduction report for one paper directory."""

    paper_dir: str
    discovered_tabular_files: list[str] = Field(default_factory=list)
    discovered_code_files: list[str] = Field(default_factory=list)
    tables: list[TableProfileResult] = Field(default_factory=list)
    script_runs: list[ScriptExecutionResult] = Field(default_factory=list)
    matched_checks: list[VerificationCheck] = Field(default_factory=list)
    failed_checks: list[VerificationCheck] = Field(default_factory=list)
    info_checks: list[VerificationCheck] = Field(default_factory=list)
    not_executed: list[SkippedArtifact] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    total_duration_seconds: float = 0.0


def validate_script_safety(script: str) -> list[str]:
    """Statically inspect a Python script AST for disallowed operations.

    Returns a list of human-readable violation strings (empty means allowed).
    """
    violations: list[str] = []
    if not isinstance(script, str) or not script.strip():
        return ["Script is empty."]

    try:
        tree = ast.parse(script)
    except SyntaxError as exc:
        return [f"SyntaxError at line {exc.lineno}: {exc.msg}"]

    module_aliases: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                bound_name = alias.asname or root
                module_aliases[bound_name] = root
                if root in FORBIDDEN_IMPORT_ROOTS:
                    violations.append(
                        f"Disallowed import '{alias.name}' at line {node.lineno}"
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in FORBIDDEN_IMPORT_ROOTS:
                violations.append(
                    f"Disallowed import from '{node.module}' at line {node.lineno}"
                )
            for alias in node.names:
                bound = alias.asname or alias.name
                if root in FORBIDDEN_ATTR_CALLS and (
                    alias.name in FORBIDDEN_ATTR_CALLS[root]
                ):
                    violations.append(
                        f"Disallowed import '{root}.{alias.name}' "
                        f"at line {node.lineno}"
                    )
                module_aliases[bound] = f"{root}.{alias.name}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                if func.id in FORBIDDEN_BUILTIN_CALLS:
                    violations.append(
                        f"Disallowed builtin call '{func.id}()' at line {node.lineno}"
                    )
                aliased = module_aliases.get(func.id, "")
                if "." in aliased:
                    mod_root, attr_name = aliased.split(".", 1)
                    if attr_name in FORBIDDEN_ATTR_CALLS.get(mod_root, frozenset()):
                        violations.append(
                            f"Disallowed call '{aliased}()' at line {node.lineno}"
                        )
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                target_root = module_aliases.get(func.value.id, func.value.id)
                if func.attr in FORBIDDEN_ATTR_CALLS.get(target_root, frozenset()):
                    violations.append(
                        f"Disallowed call '{target_root}.{func.attr}()' "
                        f"at line {node.lineno}"
                    )

    return violations


def _build_sanitized_env(
    work_dir: Path,
    data_dir: Path | None,
) -> dict[str, str]:
    """Construct a minimal, secret-free, offline subprocess environment."""
    safe_env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "HOME": str(work_dir),
        "TMPDIR": str(work_dir),
        "TEMP": str(work_dir),
        "TMP": str(work_dir),
        "WORK_DIR": str(work_dir),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        # Explicitly clear proxy variables so nothing tries to route out.
        "HTTP_PROXY": "",
        "HTTPS_PROXY": "",
        "ALL_PROXY": "",
        "http_proxy": "",
        "https_proxy": "",
        "all_proxy": "",
        "NO_PROXY": "*",
    }
    if data_dir is not None:
        safe_env["DATA_DIR"] = str(data_dir)

    # Defensive double-check: never leak API keys or tokens.
    for key in list(safe_env):
        if key.startswith(SENSITIVE_ENV_PREFIXES):
            safe_env.pop(key, None)
    return safe_env


def _mount_readonly_links(data_dir: Path, work_dir: Path) -> None:
    """Create non-secret symlinks in work_dir so relative reads work safely.

    Writes through symlinks are blocked at runtime by the runner's resolved-path
    write guard, keeping original paper files strictly read-only.
    """
    try:
        entries = sorted(data_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return

    for entry in entries:
        if entry.name.startswith(".env") or entry.name in IGNORED_DIR_NAMES:
            continue
        link_path = work_dir / entry.name
        if link_path.exists() or link_path.is_symlink():
            continue
        try:
            os.symlink(entry.resolve(), link_path)
        except OSError:
            continue


def _build_sandbox_runner_source() -> str:
    """Return Python source for the isolated runner executing inside temp dir."""
    return textwrap.dedent(
        """
        import builtins
        import http.client
        import io
        import json
        import os
        import shutil
        import socket
        import subprocess
        import sys
        import urllib.request
        from pathlib import Path

        CONFIG_PATH = Path(sys.argv[1])
        SCRIPT_PATH = Path(sys.argv[2])

        with builtins.open(CONFIG_PATH, "r", encoding="utf-8") as _cfg_f:
            _CFG = json.load(_cfg_f)

        _WORK_DIR = Path(_CFG["work_dir"]).resolve()
        _DATA_DIR = Path(_CFG["data_dir"]).resolve() if _CFG.get("data_dir") else None
        _EXTRA_VARS = _CFG.get("extra_vars") or {}

        # 1. Block package managers and network client libraries from being imported.
        _BLOCKED_IMPORTS = {
            "pip",
            "ensurepip",
            "uv",
            "requests",
            "httpx",
            "aiohttp",
            "urllib3",
            "google",
        }

        class _SandboxImportBlocker:
            def find_spec(self, fullname, path, target=None):
                root = fullname.split(".")[0]
                if root in _BLOCKED_IMPORTS:
                    raise ImportError(
                        f"Import of '{fullname}' is disabled in data_repro sandbox"
                    )
                return None

        sys.meta_path.insert(0, _SandboxImportBlocker())

        # 2. Block all socket / HTTP / URL network operations.
        def _deny_network(*args, **kwargs):
            raise PermissionError(
                "Network access is disabled in data_repro sandbox"
            )

        socket.socket = _deny_network
        socket.create_connection = _deny_network
        socket.getaddrinfo = _deny_network
        socket.socketpair = _deny_network
        http.client.HTTPConnection.connect = _deny_network
        http.client.HTTPSConnection.connect = _deny_network
        urllib.request.urlopen = _deny_network

        # 3. Block subprocess and shell execution.
        def _deny_process(*args, **kwargs):
            raise PermissionError(
                "Process execution is disabled in data_repro sandbox"
            )

        subprocess.Popen = _deny_process
        subprocess.run = _deny_process
        subprocess.call = _deny_process
        subprocess.check_call = _deny_process
        subprocess.check_output = _deny_process
        os.system = _deny_process
        os.popen = _deny_process
        for _fn in (
            "execl",
            "execle",
            "execlp",
            "execlpe",
            "execv",
            "execve",
            "execvp",
            "execvpe",
            "spawnl",
            "spawnle",
            "spawnlp",
            "spawnlpe",
            "spawnv",
            "spawnve",
            "spawnvp",
            "spawnvpe",
            "fork",
            "forkpty",
        ):
            if hasattr(os, _fn):
                setattr(os, _fn, _deny_process)

        # 4. Enforce read-only protection outside WORK_DIR and hide .env files.
        def _is_within_work_dir(target_path: Path) -> bool:
            resolved = target_path.resolve(strict=False)
            return resolved == _WORK_DIR or _WORK_DIR in resolved.parents

        def _is_secret_env_file(target_path: Path) -> bool:
            name = target_path.name.lower()
            return name == ".env" or name.startswith(".env.")

        _ORIG_OPEN = builtins.open
        _ORIG_IO_OPEN = io.open
        _ORIG_OS_OPEN = os.open
        _ORIG_OS_REMOVE = os.remove
        _ORIG_OS_UNLINK = os.unlink
        _ORIG_OS_RMDIR = os.rmdir
        _ORIG_OS_RENAME = os.rename
        _ORIG_OS_REPLACE = os.replace
        _ORIG_SHUTIL_RMTREE = shutil.rmtree

        def _guarded_open(file, mode="r", *args, **kwargs):
            if not isinstance(file, int):
                target = Path(os.fspath(file))
                if not target.is_absolute():
                    target = Path.cwd() / target
                if _is_secret_env_file(target):
                    raise PermissionError("Reading .env files is disabled in sandbox")
                is_write = any(ch in str(mode) for ch in ("w", "a", "x", "+"))
                if is_write and not _is_within_work_dir(target):
                    raise PermissionError(
                        f"Write access outside temporary workspace is disabled: {file}"
                    )
            return _ORIG_OPEN(file, mode, *args, **kwargs)

        def _guarded_os_open(path, flags, *args, **kwargs):
            target = Path(os.fspath(path))
            if not target.is_absolute():
                target = Path.cwd() / target
            if _is_secret_env_file(target):
                raise PermissionError("Reading .env files is disabled in sandbox")
            write_flags = (
                os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            )
            if (flags & write_flags) and not _is_within_work_dir(target):
                raise PermissionError(
                    f"Write access outside temporary workspace is disabled: {path}"
                )
            return _ORIG_OS_OPEN(path, flags, *args, **kwargs)

        def _check_mutate_path(path):
            target = Path(os.fspath(path))
            if not target.is_absolute():
                target = Path.cwd() / target
            if not _is_within_work_dir(target):
                raise PermissionError(
                    f"Modification outside temporary workspace is disabled: {path}"
                )

        def _guarded_remove(path, *args, **kwargs):
            _check_mutate_path(path)
            return _ORIG_OS_REMOVE(path, *args, **kwargs)

        def _guarded_unlink(path, *args, **kwargs):
            _check_mutate_path(path)
            return _ORIG_OS_UNLINK(path, *args, **kwargs)

        def _guarded_rmdir(path, *args, **kwargs):
            _check_mutate_path(path)
            return _ORIG_OS_RMDIR(path, *args, **kwargs)

        def _guarded_rename(src, dst, *args, **kwargs):
            _check_mutate_path(src)
            _check_mutate_path(dst)
            return _ORIG_OS_RENAME(src, dst, *args, **kwargs)

        def _guarded_replace(src, dst, *args, **kwargs):
            _check_mutate_path(src)
            _check_mutate_path(dst)
            return _ORIG_OS_REPLACE(src, dst, *args, **kwargs)

        def _guarded_rmtree(path, *args, **kwargs):
            _check_mutate_path(path)
            return _ORIG_SHUTIL_RMTREE(path, *args, **kwargs)

        builtins.open = _guarded_open
        io.open = _guarded_open
        os.open = _guarded_os_open
        os.remove = _guarded_remove
        os.unlink = _guarded_unlink
        os.rmdir = _guarded_rmdir
        os.rename = _guarded_rename
        os.replace = _guarded_replace
        shutil.rmtree = _guarded_rmtree

        # 5. Execute the target verification script in a clean namespace.
        with _ORIG_OPEN(SCRIPT_PATH, "r", encoding="utf-8") as _src_f:
            _SOURCE = _src_f.read()

        _NAMESPACE = {
            "__name__": "__main__",
            "__file__": str(SCRIPT_PATH),
            "WORK_DIR": _WORK_DIR,
            "DATA_DIR": _DATA_DIR,
            "EXTRA_VARS": _EXTRA_VARS,
        }
        exec(compile(_SOURCE, str(SCRIPT_PATH), "exec"), _NAMESPACE)
        """
    ).lstrip()


def _truncate_output(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Truncate long stdout/stderr output cleanly."""
    if len(text) <= limit:
        return text
    suffix = f"\n... [truncated {len(text) - limit} chars]"
    return text[: limit - len(suffix)] + suffix


def _extract_json_from_stdout(stdout: str) -> dict[str, Any] | list[Any] | None:
    """Extract structured JSON from stdout if present."""
    if JSON_START_MARKER in stdout and JSON_END_MARKER in stdout:
        start = stdout.rfind(JSON_START_MARKER) + len(JSON_START_MARKER)
        end = stdout.rfind(JSON_END_MARKER)
        if end > start:
            payload = stdout[start:end].strip()
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, (dict, list)):
                    return parsed
            except json.JSONDecodeError:
                return None

    stripped = stdout.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, (dict, list)):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    """Terminate an entire subprocess group safely."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def run_verification_script(
    script: str,
    data_dir: Path | str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    name: str = "verification_script",
    extra_vars: dict[str, Any] | None = None,
    *,
    skip_ast_check: bool = False,
) -> ScriptExecutionResult:
    """Run a short Python verification script in an offline temporary sandbox.

    Never raises on script failure or timeout; returns a structured
    ``ScriptExecutionResult`` so callers can log errors without halting the
    pipeline.
    """
    started = time.monotonic()

    if timeout <= 0:
        return ScriptExecutionResult(
            name=name,
            status="error",
            error="timeout must be a positive integer",
        )

    if not skip_ast_check:
        violations = validate_script_safety(script)
        if violations:
            return ScriptExecutionResult(
                name=name,
                status="blocked",
                error="; ".join(violations),
                blocked_reasons=violations,
                duration_seconds=round(time.monotonic() - started, 4),
            )

    resolved_data_dir: Path | None = None
    if data_dir is not None:
        candidate = Path(data_dir).expanduser().resolve()
        if not candidate.exists():
            return ScriptExecutionResult(
                name=name,
                status="error",
                error=f"data_dir does not exist: {candidate}",
                duration_seconds=round(time.monotonic() - started, 4),
            )
        resolved_data_dir = candidate

    try:
        with tempfile.TemporaryDirectory(prefix="data_repro_") as tmp_root_str:
            tmp_root = Path(tmp_root_str)
            work_dir = tmp_root / "work"
            work_dir.mkdir(parents=True, exist_ok=True)

            if resolved_data_dir is not None and resolved_data_dir.is_dir():
                _mount_readonly_links(resolved_data_dir, work_dir)

            runner_path = tmp_root / "_runner.py"
            script_path = tmp_root / "_user_script.py"
            config_path = tmp_root / "_sandbox_config.json"

            runner_path.write_text(_build_sandbox_runner_source(), encoding="utf-8")
            script_path.write_text(script, encoding="utf-8")
            config_payload = {
                "work_dir": str(work_dir.resolve()),
                "data_dir": str(resolved_data_dir) if resolved_data_dir else None,
                "extra_vars": extra_vars or {},
            }
            config_path.write_text(json.dumps(config_payload), encoding="utf-8")

            env = _build_sanitized_env(work_dir=work_dir, data_dir=resolved_data_dir)
            proc = subprocess.Popen(
                [sys.executable, str(runner_path), str(config_path), str(script_path)],
                cwd=str(work_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )

            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_process_group(proc)
                try:
                    stdout, stderr = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    stdout, stderr = "", ""
                elapsed = round(time.monotonic() - started, 4)
                return ScriptExecutionResult(
                    name=name,
                    status="timeout",
                    returncode=proc.returncode,
                    stdout=_truncate_output(stdout or ""),
                    stderr=_truncate_output(stderr or ""),
                    duration_seconds=elapsed,
                    timed_out=True,
                    error=f"Verification script exceeded timeout of {timeout}s",
                )

            elapsed = round(time.monotonic() - started, 4)
            stdout_clean = _truncate_output(stdout or "")
            stderr_clean = _truncate_output(stderr or "")
            parsed_json = _extract_json_from_stdout(stdout or "")

            if proc.returncode == 0:
                return ScriptExecutionResult(
                    name=name,
                    status="ok",
                    returncode=0,
                    stdout=stdout_clean,
                    stderr=stderr_clean,
                    parsed_json=parsed_json,
                    duration_seconds=elapsed,
                )

            err_msg = (
                stderr_clean.strip().splitlines()[-1]
                if stderr_clean.strip()
                else f"Script exited with return code {proc.returncode}"
            )
            return ScriptExecutionResult(
                name=name,
                status="error",
                returncode=proc.returncode,
                stdout=stdout_clean,
                stderr=stderr_clean,
                parsed_json=parsed_json,
                duration_seconds=elapsed,
                error=err_msg,
            )
    except Exception as exc:  # noqa: BLE001
        return ScriptExecutionResult(
            name=name,
            status="error",
            duration_seconds=round(time.monotonic() - started, 4),
            error=f"Sandbox execution failed: {exc}",
        )


def _build_profiler_script() -> str:
    """Return the self-contained pandas/scipy/openpyxl table profiling script."""
    return textwrap.dedent(
        f"""
        import json
        import math
        import re
        from pathlib import Path

        import numpy as np
        import openpyxl
        import pandas as pd
        from scipy import stats

        TARGET_FILE = Path(EXTRA_VARS["target_file"])
        REL_FILE = str(EXTRA_VARS["rel_file"])
        MAX_ROWS = int(EXTRA_VARS.get("max_rows", {DEFAULT_MAX_PROFILE_ROWS}))
        MAX_SHEETS = int(EXTRA_VARS.get("max_sheets", {DEFAULT_MAX_SHEETS}))

        FRACTION_RE = re.compile(r"^\\s*(\\d+)\\s*/\\s*(\\d+)\\s*$")
        PVAL_INEQ_RE = re.compile(r"^\\s*[<>]=?\\s*([+-]?\\d*\\.?\\d+(?:[eE][+-]?\\d+)?)\\s*$")


        def clean_float(val):
            if val is None:
                return None
            try:
                f = float(val)
            except (TypeError, ValueError):
                return None
            if math.isnan(f) or math.isinf(f):
                return None
            return round(f, 6)


        def clean_cell(val):
            if val is None:
                return None
            if isinstance(val, (bool, int)):
                return val
            if isinstance(val, float):
                return clean_float(val)
            if isinstance(val, (np.integer,)):
                return int(val)
            if isinstance(val, (np.floating,)):
                return clean_float(float(val))
            text = str(val).strip()
            if len(text) > 120:
                return text[:117] + "..."
            return text


        def detect_header_row(preview_rows):
            if not preview_rows:
                return 0
            non_empty_counts = [
                sum(1 for cell in row if cell is not None and str(cell).strip() != "")
                for row in preview_rows
            ]
            max_non_empty = max(non_empty_counts) if non_empty_counts else 0
            if max_non_empty == 0:
                return 0
            threshold = max(2, int(math.ceil(0.5 * max_non_empty)))
            for idx, row in enumerate(preview_rows):
                non_empty = [
                    cell for cell in row if cell is not None and str(cell).strip() != ""
                ]
                if len(non_empty) >= threshold:
                    str_count = sum(1 for c in non_empty if isinstance(c, str))
                    if str_count >= max(1, len(non_empty) // 2):
                        return idx
            for idx, count in enumerate(non_empty_counts):
                if count > 0:
                    return idx
            return 0


        def make_column_names(raw_header, width):
            names = []
            seen = {{}}
            for idx in range(width):
                raw = raw_header[idx] if idx < len(raw_header) else None
                base = str(raw).strip() if raw is not None and str(raw).strip() else f"col_{{idx}}"
                if base in seen:
                    seen[base] += 1
                    names.append(f"{{base}}_{{seen[base]}}")
                else:
                    seen[base] = 1
                    names.append(base)
            return names


        def make_location(sheet_name, detail):
            if sheet_name:
                return f"sheet '{{sheet_name}}', {{detail}}"
            return detail


        def run_sheet_checks(df, rel_file, sheet_name):
            checks = []
            n_rows = len(df)
            if n_rows == 0:
                return checks

            cols = list(df.columns)
            col_lower = {{c: c.lower() for c in cols}}

            # 1. Fraction-to-percentage consistency checks (e.g., "37/105" vs 35).
            fraction_cols = []
            for c in cols:
                series = df[c].dropna().astype(str)
                if len(series) == 0:
                    continue
                matches = series.apply(lambda s: bool(FRACTION_RE.match(s)))
                if matches.sum() >= max(1, int(0.5 * len(series))):
                    fraction_cols.append(c)

            pct_cols = [
                c
                for c in cols
                if any(tok in col_lower[c] for tok in ("pct", "percent", "%"))
            ]

            for fcol in fraction_cols:
                f_prefix = re.sub(
                    r"(tumor_count|count|fraction|ratio|n)$", "", col_lower[fcol]
                ).strip("_ ")
                best_pcol = None
                for pcol in pct_cols:
                    p_prefix = re.sub(
                        r"(pct|percent|percentage|%)$", "", col_lower[pcol]
                    ).strip("_ ")
                    if f_prefix and p_prefix and (
                        f_prefix == p_prefix
                        or f_prefix in p_prefix
                        or p_prefix in f_prefix
                    ):
                        best_pcol = pcol
                        break
                if best_pcol is None:
                    continue

                checked = 0
                mismatches = []
                sample_quote = ""
                for row_idx, (f_val, p_val) in enumerate(
                    zip(df[fcol], df[best_pcol]), start=1
                ):
                    if pd.isna(f_val) or pd.isna(p_val):
                        continue
                    m = FRACTION_RE.match(str(f_val))
                    if not m:
                        continue
                    num, den = int(m.group(1)), int(m.group(2))
                    if den == 0:
                        continue
                    try:
                        reported_pct = float(str(p_val).replace("%", "").strip())
                    except ValueError:
                        continue
                    expected_pct = 100.0 * num / den
                    tol = 1.0 if float(reported_pct).is_integer() else 0.15
                    checked += 1
                    if not sample_quote:
                        sample_quote = f"{{fcol}}={{f_val}}, {{best_pcol}}={{p_val}}"
                    if abs(expected_pct - reported_pct) > tol:
                        mismatches.append(
                            {{
                                "row": row_idx,
                                "fraction": str(f_val).strip(),
                                "reported_pct": reported_pct,
                                "expected_pct": round(expected_pct, 2),
                            }}
                        )

                if checked > 0:
                    if not mismatches:
                        checks.append(
                            {{
                                "name": "fraction_percentage_consistency",
                                "status": "matched",
                                "detail": (
                                    f"All {{checked}} fraction values in '{{fcol}}' match "
                                    f"percentages in '{{best_pcol}}' within rounding tolerance."
                                ),
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name,
                                        f"columns '{{fcol}}' & '{{best_pcol}}', rows 1-{{n_rows}}",
                                    ),
                                    "verbatim_quote": sample_quote,
                                }},
                                "metrics": {{
                                    "checked_rows": checked,
                                    "mismatches": 0,
                                }},
                            }}
                        )
                    else:
                        first_mm = mismatches[0]
                        checks.append(
                            {{
                                "name": "fraction_percentage_consistency",
                                "status": "mismatch",
                                "detail": (
                                    f"{{len(mismatches)}}/{{checked}} rows diverge between "
                                    f"'{{fcol}}' and '{{best_pcol}}' (e.g. row {{first_mm['row']}}: "
                                    f"{{first_mm['fraction']}}={{first_mm['expected_pct']}}% "
                                    f"vs reported {{first_mm['reported_pct']}}%)."
                                ),
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name,
                                        f"columns '{{fcol}}' & '{{best_pcol}}', row {{first_mm['row']}}",
                                    ),
                                    "verbatim_quote": (
                                        f"{{fcol}}={{first_mm['fraction']}}, "
                                        f"{{best_pcol}}={{first_mm['reported_pct']}}"
                                    ),
                                }},
                                "metrics": {{
                                    "checked_rows": checked,
                                    "mismatches": len(mismatches),
                                    "examples": mismatches[:5],
                                }},
                            }}
                        )

            # 2. Confidence interval bounds check (lower <= estimate <= upper).
            lower_cols = [
                c
                for c in cols
                if "lower" in col_lower[c] and ("ci" in col_lower[c] or "bound" in col_lower[c])
            ]
            for lcol in lower_cols:
                suffix = col_lower[lcol].split("lower", 1)[1]
                ucol = next(
                    (
                        c
                        for c in cols
                        if "upper" in col_lower[c] and col_lower[c].endswith(suffix)
                    ),
                    None,
                )
                if ucol is None:
                    continue
                est_col = next(
                    (
                        c
                        for c in cols
                        if c not in (lcol, ucol)
                        and suffix
                        and col_lower[c].endswith(suffix)
                        and "lower" not in col_lower[c]
                        and "upper" not in col_lower[c]
                    ),
                    None,
                )
                l_num = pd.to_numeric(df[lcol], errors="coerce")
                u_num = pd.to_numeric(df[ucol], errors="coerce")
                e_num = pd.to_numeric(df[est_col], errors="coerce") if est_col else None

                checked = 0
                bad_rows = []
                first_quote = ""
                for idx in range(n_rows):
                    lv, uv = l_num.iloc[idx], u_num.iloc[idx]
                    if pd.isna(lv) or pd.isna(uv):
                        continue
                    checked += 1
                    ev = e_num.iloc[idx] if e_num is not None else None
                    if not first_quote:
                        if est_col is not None and not pd.isna(ev):
                            first_quote = f"{{est_col}}={{ev}} [{{lv}}, {{uv}}]"
                        else:
                            first_quote = f"{{lcol}}={{lv}}, {{ucol}}={{uv}}"
                    if lv > uv or (ev is not None and not pd.isna(ev) and not (lv <= ev <= uv)):
                        bad_rows.append(idx + 1)

                if checked > 0:
                    target_cols = f"'{{est_col}}', '{{lcol}}', '{{ucol}}'" if est_col else f"'{{lcol}}', '{{ucol}}'"
                    if not bad_rows:
                        checks.append(
                            {{
                                "name": "ci_bounds_consistency",
                                "status": "matched",
                                "detail": f"All {{checked}} rows satisfy CI ordering for {{target_cols}}.",
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name, f"columns {{target_cols}}, rows 1-{{n_rows}}"
                                    ),
                                    "verbatim_quote": first_quote,
                                }},
                                "metrics": {{"checked_rows": checked, "violations": 0}},
                            }}
                        )
                    else:
                        checks.append(
                            {{
                                "name": "ci_bounds_consistency",
                                "status": "mismatch",
                                "detail": (
                                    f"{{len(bad_rows)}}/{{checked}} rows violate CI bounds "
                                    f"for {{target_cols}} (rows {{bad_rows[:5]}})."
                                ),
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name, f"columns {{target_cols}}, row {{bad_rows[0]}}"
                                    ),
                                    "verbatim_quote": first_quote,
                                }},
                                "metrics": {{
                                    "checked_rows": checked,
                                    "violations": len(bad_rows),
                                    "bad_rows": bad_rows[:10],
                                }},
                            }}
                        )

            # 3. P-value range check ([0, 1]).
            pval_cols = [
                c
                for c in cols
                if any(
                    tok in col_lower[c]
                    for tok in ("p_value", "pval", "p.val", "p-val", "fdr", "q_value", "qval", "adj.p")
                )
            ]
            for pcol in pval_cols[:4]:
                valid = 0
                invalid = []
                first_raw = ""
                for idx, raw in enumerate(df[pcol], start=1):
                    if pd.isna(raw):
                        continue
                    s = str(raw).strip()
                    if not s:
                        continue
                    val = None
                    try:
                        val = float(s)
                    except ValueError:
                        m = PVAL_INEQ_RE.match(s)
                        if m:
                            val = float(m.group(1))
                    if val is None or math.isnan(val):
                        continue
                    valid += 1
                    if not first_raw:
                        first_raw = f"{{pcol}}={{s}}"
                    if val < 0.0 or val > 1.0:
                        invalid.append({{"row": idx, "value": s}})
                if valid > 0:
                    if not invalid:
                        checks.append(
                            {{
                                "name": "pvalue_range_check",
                                "status": "matched",
                                "detail": f"All {{valid}} p-values in '{{pcol}}' lie in [0, 1].",
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name, f"column '{{pcol}}', rows 1-{{n_rows}}"
                                    ),
                                    "verbatim_quote": first_raw,
                                }},
                                "metrics": {{"checked_values": valid, "out_of_range": 0}},
                            }}
                        )
                    else:
                        checks.append(
                            {{
                                "name": "pvalue_range_check",
                                "status": "mismatch",
                                "detail": (
                                    f"{{len(invalid)}}/{{valid}} values in '{{pcol}}' are outside [0, 1] "
                                    f"(e.g. row {{invalid[0]['row']}}: {{invalid[0]['value']}})."
                                ),
                                "citation": {{
                                    "file": rel_file,
                                    "location": make_location(
                                        sheet_name, f"column '{{pcol}}', row {{invalid[0]['row']}}"
                                    ),
                                    "verbatim_quote": f"{{pcol}}={{invalid[0]['value']}}",
                                }},
                                "metrics": {{
                                    "checked_values": valid,
                                    "out_of_range": len(invalid),
                                    "examples": invalid[:5],
                                }},
                            }}
                        )

            # 4. Frequency/proportion sum check for compact summary tables.
            if 2 <= n_rows <= 20:
                freq_cols = [
                    c
                    for c in cols
                    if any(tok in col_lower[c] for tok in ("frequency", "freq", "proportion"))
                ]
                for fcol in freq_cols:
                    vals = pd.to_numeric(df[fcol], errors="coerce").dropna()
                    if len(vals) < 2:
                        continue
                    if (vals >= 0).all() and (vals <= 1.0).all():
                        total = float(vals.sum())
                        quote = f"{{fcol}} values={{[round(float(v), 4) for v in vals.tolist()[:6]]}}"
                        if abs(total - 1.0) <= 0.005:
                            checks.append(
                                {{
                                    "name": "frequency_sum_check",
                                    "status": "matched",
                                    "detail": f"Sum of '{{fcol}}' across {{len(vals)}} rows is {{total:.4f}} (consistent with 1.0).",
                                    "citation": {{
                                        "file": rel_file,
                                        "location": make_location(
                                            sheet_name, f"column '{{fcol}}', rows 1-{{n_rows}}"
                                        ),
                                        "verbatim_quote": quote,
                                    }},
                                    "metrics": {{"sum": round(total, 6), "n_rows": int(len(vals))}},
                                }}
                            )
                        elif abs(total - 1.0) <= 0.025:
                            checks.append(
                                {{
                                    "name": "frequency_sum_check",
                                    "status": "info",
                                    "detail": (
                                        f"Sum of '{{fcol}}' across {{len(vals)}} rows is {{total:.4f}} "
                                        f"(slight rounding difference of {{total - 1.0:+.4f}} from 1.0)."
                                    ),
                                    "citation": {{
                                        "file": rel_file,
                                        "location": make_location(
                                            sheet_name, f"column '{{fcol}}', rows 1-{{n_rows}}"
                                        ),
                                        "verbatim_quote": quote,
                                    }},
                                    "metrics": {{
                                        "sum": round(total, 6),
                                        "diff_from_one": round(total - 1.0, 6),
                                        "n_rows": int(len(vals)),
                                    }},
                                }}
                            )

            # 5. Contingency / incidence chi-square check via scipy.stats on compact count tables.
            if 2 <= n_rows <= 15:
                rate_tokens = (
                    "freq",
                    "frequency",
                    "pct",
                    "percent",
                    "rate",
                    "ratio",
                    "prop",
                    "proportion",
                    "%",
                )
                denom_col = next(
                    (
                        c
                        for c in cols
                        if not any(rt in col_lower[c] for rt in rate_tokens)
                        and any(
                            tok in col_lower[c]
                            for tok in ("at_risk", "participants", "total", "n_total", "sample_size")
                        )
                    ),
                    None,
                )
                num_col = next(
                    (
                        c
                        for c in cols
                        if c != denom_col
                        and not any(rt in col_lower[c] for rt in rate_tokens)
                        and any(
                            tok in col_lower[c]
                            for tok in ("cases", "events", "incident", "positive", "deaths")
                        )
                    ),
                    None,
                )
                if denom_col and num_col:
                    denoms = pd.to_numeric(df[denom_col], errors="coerce")
                    nums = pd.to_numeric(df[num_col], errors="coerce")
                    valid_mask = (
                        denoms.notna()
                        & nums.notna()
                        & (denoms > 0)
                        & (nums >= 0)
                        & (nums <= denoms)
                        & ((denoms % 1) == 0)
                        & ((nums % 1) == 0)
                    )
                    if valid_mask.sum() >= 2:
                        d_vals = denoms[valid_mask].astype(int).tolist()
                        n_vals = nums[valid_mask].astype(int).tolist()
                        non_events = [d - n for d, n in zip(d_vals, n_vals)]
                        if sum(n_vals) > 0 and sum(non_events) > 0:
                            table = np.array([[n, ne] for n, ne in zip(n_vals, non_events)])
                            chi2, pval, dof, _ = stats.chi2_contingency(table)
                            rates = [round(n / d, 6) for n, d in zip(n_vals, d_vals)]
                            overall_rate = round(sum(n_vals) / sum(d_vals), 6)
                            metrics = {{
                                "total_denominator": int(sum(d_vals)),
                                "total_events": int(sum(n_vals)),
                                "overall_rate": overall_rate,
                                "group_rates": rates,
                                "chi2_statistic": round(float(chi2), 6),
                                "dof": int(dof),
                                "p_value": float(pval),
                            }}
                            if table.shape == (2, 2):
                                odds_ratio, fisher_p = stats.fisher_exact(table)
                                metrics["fisher_odds_ratio"] = clean_float(odds_ratio)
                                metrics["fisher_p_value"] = float(fisher_p)
                            checks.append(
                                {{
                                    "name": "contingency_chi2_recalculation",
                                    "status": "info",
                                    "detail": (
                                        f"Recalculated {{sum(n_vals)}}/{{sum(d_vals)}} overall rate "
                                        f"({{overall_rate * 100:.2f}}%); chi2={{chi2:.4f}}, dof={{dof}}, "
                                        f"p={{pval:.4g}}."
                                    ),
                                    "citation": {{
                                        "file": rel_file,
                                        "location": make_location(
                                            sheet_name,
                                            f"columns '{{denom_col}}' & '{{num_col}}', rows 1-{{n_rows}}",
                                        ),
                                        "verbatim_quote": (
                                            f"{{denom_col}}={{d_vals}}, {{num_col}}={{n_vals}}"
                                        ),
                                    }},
                                    "metrics": metrics,
                                }}
                            )

            return checks


        def profile_dataframe(df, rel_file, sheet_name, header_row_index, total_rows, truncated):
            numeric_stats = []
            dtypes = {{}}
            missing_counts = {{}}

            for col in df.columns:
                dtypes[col] = str(df[col].dtype)
                missing_counts[col] = int(df[col].isna().sum())
                if pd.api.types.is_numeric_dtype(df[col]):
                    ser = df[col].dropna()
                else:
                    coerced = pd.to_numeric(df[col], errors="coerce")
                    non_na_orig = int(df[col].notna().sum())
                    ser = coerced.dropna()
                    if non_na_orig == 0 or len(ser) < max(1, int(0.8 * non_na_orig)):
                        ser = pd.Series(dtype=float)

                if len(ser) > 0:
                    numeric_stats.append(
                        {{
                            "column": col,
                            "count": int(len(ser)),
                            "missing": int(len(df) - len(ser)),
                            "mean": clean_float(ser.mean()),
                            "std": clean_float(ser.std(ddof=1)) if len(ser) > 1 else 0.0,
                            "median": clean_float(ser.median()),
                            "min": clean_float(ser.min()),
                            "max": clean_float(ser.max()),
                            "sum": clean_float(ser.sum()),
                        }}
                    )

            sample_rows = []
            for _, row in df.head(3).iterrows():
                sample_rows.append({{str(k): clean_cell(v) for k, v in row.items()}})

            checks = run_sheet_checks(df, rel_file, sheet_name)

            return {{
                "sheet_name": sheet_name,
                "header_row_index": header_row_index,
                "total_rows": int(total_rows),
                "profiled_rows": int(len(df)),
                "truncated": bool(truncated),
                "columns": [str(c) for c in df.columns],
                "dtypes": dtypes,
                "missing_counts": missing_counts,
                "numeric_stats": numeric_stats,
                "sample_rows": sample_rows,
                "checks": checks,
            }}


        def profile_delimited(path, sep):
            total_lines = 0
            encoding_used = "utf-8-sig"
            try:
                with open(path, "r", encoding="utf-8-sig", errors="strict") as f:
                    for _ in f:
                        total_lines += 1
            except UnicodeDecodeError:
                encoding_used = "latin-1"
                total_lines = 0
                with open(path, "r", encoding="latin-1") as f:
                    for _ in f:
                        total_lines += 1

            df = pd.read_csv(path, sep=sep, nrows=MAX_ROWS, encoding=encoding_used)
            df.columns = make_column_names(list(df.columns), len(df.columns))
            estimated_data_rows = max(len(df), max(0, total_lines - 1))
            truncated = estimated_data_rows > len(df)
            sheet = profile_dataframe(
                df=df,
                rel_file=REL_FILE,
                sheet_name=None,
                header_row_index=1,
                total_rows=estimated_data_rows,
                truncated=truncated,
            )
            return {{
                "file": REL_FILE,
                "format": path.suffix.lower().lstrip("."),
                "status": "ok",
                "sheets": [sheet],
                "total_sheets": 1,
                "truncated_sheets": False,
            }}


        def profile_xlsx(path):
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                all_sheet_names = list(wb.sheetnames)
                selected_names = all_sheet_names[:MAX_SHEETS]
                sheets = []
                for name in selected_names:
                    ws = wb[name]
                    row_iter = ws.iter_rows(values_only=True)
                    preview = []
                    for _ in range(10):
                        try:
                            preview.append(next(row_iter))
                        except StopIteration:
                            break
                    if not preview:
                        sheets.append(
                            {{
                                "sheet_name": name,
                                "header_row_index": 1,
                                "total_rows": 0,
                                "profiled_rows": 0,
                                "truncated": False,
                                "columns": [],
                                "dtypes": {{}},
                                "missing_counts": {{}},
                                "numeric_stats": [],
                                "sample_rows": [],
                                "checks": [],
                            }}
                        )
                        continue

                    hdr_idx = detect_header_row(preview)
                    raw_header = list(preview[hdr_idx])
                    data_rows = [list(r) for r in preview[hdr_idx + 1 :]]
                    truncated = False
                    while len(data_rows) < MAX_ROWS:
                        try:
                            data_rows.append(list(next(row_iter)))
                        except StopIteration:
                            break
                    if len(data_rows) >= MAX_ROWS:
                        try:
                            next(row_iter)
                            truncated = True
                        except StopIteration:
                            truncated = False

                    # Drop trailing all-empty rows from sampled data.
                    data_rows = [
                        r
                        for r in data_rows
                        if any(c is not None and str(c).strip() != "" for c in r)
                    ]
                    width = max(
                        [len(raw_header)] + [len(r) for r in data_rows]
                    )
                    col_names = make_column_names(raw_header, width)
                    padded_rows = [
                        r[:width] + [None] * max(0, width - len(r)) for r in data_rows
                    ]
                    df = pd.DataFrame(padded_rows, columns=col_names)
                    # Drop columns that are completely unnamed & completely empty.
                    keep_cols = [
                        c
                        for c in df.columns
                        if not (c.startswith("col_") and df[c].isna().all())
                    ]
                    if keep_cols:
                        df = df[keep_cols]

                    ws_max_row = ws.max_row or 0
                    estimated_total = (
                        max(len(df), ws_max_row - (hdr_idx + 1))
                        if ws_max_row > (hdr_idx + 1)
                        else len(df)
                    )
                    sheets.append(
                        profile_dataframe(
                            df=df,
                            rel_file=REL_FILE,
                            sheet_name=name,
                            header_row_index=hdr_idx + 1,
                            total_rows=estimated_total,
                            truncated=truncated,
                        )
                    )

                return {{
                    "file": REL_FILE,
                    "format": "xlsx",
                    "status": "ok",
                    "sheets": sheets,
                    "total_sheets": len(all_sheet_names),
                    "truncated_sheets": len(all_sheet_names) > MAX_SHEETS,
                }}
            finally:
                wb.close()


        suffix = TARGET_FILE.suffix.lower()
        if suffix == ".csv":
            result = profile_delimited(TARGET_FILE, sep=",")
        elif suffix == ".tsv":
            result = profile_delimited(TARGET_FILE, sep="\\t")
        elif suffix == ".xlsx":
            result = profile_xlsx(TARGET_FILE)
        else:
            raise ValueError(f"Unsupported tabular format: {{suffix}}")

        print("{JSON_START_MARKER}")
        print(json.dumps(result, ensure_ascii=False))
        print("{JSON_END_MARKER}")
        """
    ).lstrip()


def profile_tabular_file(
    file_path: Path | str,
    paper_dir: Path | str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    max_rows: int = DEFAULT_MAX_PROFILE_ROWS,
    max_sheets: int = DEFAULT_MAX_SHEETS,
) -> TableProfileResult:
    """Profile and verify a single ``.csv``, ``.tsv``, or ``.xlsx`` file in sandbox."""
    started = time.monotonic()
    target = Path(file_path).expanduser().resolve()
    base_dir = (
        Path(paper_dir).expanduser().resolve()
        if paper_dir is not None
        else target.parent
    )
    try:
        rel_file = str(target.relative_to(base_dir))
    except ValueError:
        rel_file = target.name

    suffix = target.suffix.lower()
    fmt = suffix.lstrip(".") or "unknown"

    if not target.exists():
        return TableProfileResult(
            file=rel_file,
            format=fmt,
            status="error",
            duration_seconds=round(time.monotonic() - started, 4),
            error=f"File not found: {target}",
        )

    if suffix not in TABULAR_EXTENSIONS:
        return TableProfileResult(
            file=rel_file,
            format=fmt,
            status="skipped",
            duration_seconds=round(time.monotonic() - started, 4),
            error=f"Unsupported tabular extension '{suffix}'",
        )

    exec_res = run_verification_script(
        script=_build_profiler_script(),
        data_dir=base_dir,
        timeout=timeout,
        name=f"profile:{rel_file}",
        extra_vars={
            "target_file": str(target),
            "rel_file": rel_file,
            "max_rows": max_rows,
            "max_sheets": max_sheets,
        },
        skip_ast_check=True,
    )

    elapsed = round(time.monotonic() - started, 4)
    if exec_res.status == "timeout":
        return TableProfileResult(
            file=rel_file,
            format=fmt,
            status="timeout",
            duration_seconds=elapsed,
            error=exec_res.error or f"Profiling exceeded timeout of {timeout}s",
        )

    if exec_res.status != "ok" or not isinstance(exec_res.parsed_json, dict):
        return TableProfileResult(
            file=rel_file,
            format=fmt,
            status="error",
            duration_seconds=elapsed,
            error=exec_res.error or "Failed to parse table profile output",
        )

    try:
        payload = dict(exec_res.parsed_json)
        payload["duration_seconds"] = elapsed
        return TableProfileResult.model_validate(payload)
    except Exception as exc:  # noqa: BLE001
        return TableProfileResult(
            file=rel_file,
            format=fmt,
            status="error",
            duration_seconds=elapsed,
            error=f"Invalid profile payload: {exc}",
        )


def _discover_paper_artifacts(
    paper_dir: Path,
) -> tuple[list[Path], list[Path], list[SkippedArtifact]]:
    """Walk paper_dir and classify tabular files, Python scripts, and skipped files."""
    tabular_files: list[Path] = []
    python_files: list[Path] = []
    skipped: list[SkippedArtifact] = []

    for root, dirs, files in os.walk(paper_dir):
        dirs[:] = sorted(
            d for d in dirs if d not in IGNORED_DIR_NAMES and not d.startswith(".")
        )
        for filename in sorted(files):
            if filename.startswith("."):
                continue
            full_path = Path(root) / filename
            rel = str(full_path.relative_to(paper_dir))
            ext = full_path.suffix.lower()
            if is_excluded(rel):  # regla 5b: correcciones, comentarios, retractaciones, reanálisis
                continue

            if ext in TABULAR_EXTENSIONS:
                tabular_files.append(full_path)
            elif ext in LEGACY_EXCEL_EXTENSIONS:
                skipped.append(
                    SkippedArtifact(
                        file=rel,
                        reason=(
                            "Legacy binary .xls format is not supported by openpyxl "
                            "(no external package installation allowed)."
                        ),
                    )
                )
            elif ext in PYTHON_CODE_EXTENSIONS:
                python_files.append(full_path)
            elif ext in OTHER_CODE_EXTENSIONS:
                skipped.append(
                    SkippedArtifact(
                        file=rel,
                        reason=(
                            f"Non-Python script ({ext}) not executed in "
                            "Python-only sandbox."
                        ),
                    )
                )
            elif ext in UNSUPPORTED_DATA_EXTENSIONS:
                skipped.append(
                    SkippedArtifact(
                        file=rel,
                        reason=(
                            f"Binary/specialized data format ({ext}) cannot be "
                            "loaded with pandas/openpyxl alone."
                        ),
                    )
                )

    return tabular_files, python_files, skipped


def reproduce_paper_data(
    paper_dir: Path | str,
    custom_scripts: list[tuple[str, str]] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    max_rows: int = DEFAULT_MAX_PROFILE_ROWS,
    max_sheets: int = DEFAULT_MAX_SHEETS,
    execute_discovered_python: bool = True,
) -> DataReproductionReport:
    """Run safe profiling and verification across all data/code in a paper folder.

    Never raises on individual file or script failures; all errors and skipped
    artifacts are recorded in the returned ``DataReproductionReport``.
    """
    started = time.monotonic()
    root = Path(paper_dir).expanduser().resolve()

    if not root.exists() or not root.is_dir():
        return DataReproductionReport(
            paper_dir=str(root),
            errors=[f"Paper directory does not exist or is not a directory: {root}"],
            total_duration_seconds=round(time.monotonic() - started, 4),
        )

    tabular_files, python_files, skipped = _discover_paper_artifacts(root)

    report = DataReproductionReport(
        paper_dir=str(root),
        discovered_tabular_files=[str(p.relative_to(root)) for p in tabular_files],
        discovered_code_files=[str(p.relative_to(root)) for p in python_files],
        not_executed=list(skipped),
    )

    for tbl_path in tabular_files:
        profile = profile_tabular_file(
            file_path=tbl_path,
            paper_dir=root,
            timeout=timeout,
            max_rows=max_rows,
            max_sheets=max_sheets,
        )
        report.tables.append(profile)
        if profile.status == "ok":
            for sheet in profile.sheets:
                for chk in sheet.checks:
                    if chk.status == "matched":
                        report.matched_checks.append(chk)
                    elif chk.status in ("mismatch", "failed"):
                        report.failed_checks.append(chk)
                    else:
                        report.info_checks.append(chk)
        elif profile.status == "timeout":
            report.not_executed.append(
                SkippedArtifact(
                    file=profile.file,
                    reason=profile.error or f"Timed out after {timeout}s",
                )
            )
            report.errors.append(f"{profile.file}: {profile.error}")
        elif profile.status == "error":
            report.errors.append(f"{profile.file}: {profile.error}")

    if execute_discovered_python:
        for py_path in python_files:
            rel_py = str(py_path.relative_to(root))
            try:
                source = py_path.read_text(encoding="utf-8")
            except OSError as exc:
                msg = f"Could not read Python script '{rel_py}': {exc}"
                report.errors.append(msg)
                report.not_executed.append(
                    SkippedArtifact(file=rel_py, reason=msg)
                )
                continue

            run_res = run_verification_script(
                script=source,
                data_dir=root,
                timeout=timeout,
                name=rel_py,
            )
            report.script_runs.append(run_res)
            if run_res.status == "blocked":
                report.not_executed.append(
                    SkippedArtifact(
                        file=rel_py,
                        reason=f"Blocked by sandbox safety policy: {run_res.error}",
                    )
                )
            elif run_res.status == "timeout":
                report.not_executed.append(
                    SkippedArtifact(
                        file=rel_py,
                        reason=run_res.error or f"Timed out after {timeout}s",
                    )
                )
                report.errors.append(f"{rel_py}: {run_res.error}")
            elif run_res.status == "error":
                report.errors.append(f"{rel_py}: {run_res.error}")
    else:
        for py_path in python_files:
            rel_py = str(py_path.relative_to(root))
            report.not_executed.append(
                SkippedArtifact(
                    file=rel_py,
                    reason="Automatic execution of discovered Python scripts disabled.",
                )
            )

    if custom_scripts:
        for script_name, script_source in custom_scripts:
            run_res = run_verification_script(
                script=script_source,
                data_dir=root,
                timeout=timeout,
                name=script_name,
            )
            report.script_runs.append(run_res)
            if run_res.status in ("error", "timeout", "blocked"):
                report.errors.append(f"{script_name}: {run_res.error}")

    report.total_duration_seconds = round(time.monotonic() - started, 4)
    return report


def format_repro_summary(report: DataReproductionReport) -> str:
    """Format a concise Markdown summary for the 'Comprobación de datos y código' section."""
    lines: list[str] = []

    lines.append("### Qué se recalculó / ejecutó")
    if not report.tables and not report.script_runs:
        lines.append("- No se encontraron tablas ejecutables ni scripts de verificación.")
    else:
        for tbl in report.tables:
            if tbl.status == "ok":
                sheet_desc = (
                    f"{len(tbl.sheets)}/{tbl.total_sheets} hoja(s)"
                    if tbl.format == "xlsx"
                    else f"{tbl.sheets[0].profiled_rows} fila(s)"
                    if tbl.sheets
                    else "0 filas"
                )
                lines.append(
                    f"- `{tbl.file}` ({tbl.format}): perfilado ({sheet_desc}, "
                    f"{tbl.duration_seconds:.2f}s)."
                )
            else:
                lines.append(
                    f"- `{tbl.file}` ({tbl.format}): estado `{tbl.status}` — {tbl.error}"
                )
        for run in report.script_runs:
            lines.append(
                f"- Script `{run.name}`: estado `{run.status}` ({run.duration_seconds:.2f}s)."
            )

    lines.append("")
    lines.append("### Qué coincidió")
    if report.matched_checks:
        for chk in report.matched_checks:
            lines.append(
                f"- **{chk.name}** (`{chk.citation.file}` — {chk.citation.location}): "
                f"{chk.detail} Cita: `{chk.citation.verbatim_quote}`"
            )
    else:
        lines.append("- Sin verificaciones automáticas coincidentes registradas.")

    if report.info_checks:
        lines.append("")
        lines.append("### Recálculos estadísticos registrados")
        for chk in report.info_checks:
            lines.append(
                f"- **{chk.name}** (`{chk.citation.file}` — {chk.citation.location}): "
                f"{chk.detail} Cita: `{chk.citation.verbatim_quote}`"
            )

    lines.append("")
    lines.append("### Qué falló")
    if report.failed_checks or report.errors:
        for chk in report.failed_checks:
            lines.append(
                f"- **{chk.name}** (`{chk.citation.file}` — {chk.citation.location}): "
                f"{chk.detail} Cita: `{chk.citation.verbatim_quote}`"
            )
        for err in report.errors:
            lines.append(f"- Error de ejecución: {err}")
    else:
        lines.append("- Sin fallos ni discrepancias detectadas.")

    lines.append("")
    lines.append("### Qué no se pudo ejecutar")
    if report.not_executed:
        for item in report.not_executed:
            lines.append(f"- `{item.file}`: {item.reason}")
    else:
        lines.append("- Todos los artefactos de datos/código descubiertos fueron procesados.")

    return "\n".join(lines)
