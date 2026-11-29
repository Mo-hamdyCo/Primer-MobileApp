#!/usr/bin/env python3
"""
Preflight check for primer_mobile.
Run from the app root:  python scripts/preflight.py
Exits 1 on any error; exits 0 when everything is clean.
Pure stdlib — no frappe/bench import required.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # …/apps/primer_mobile
APP_ROOT = ROOT / "primer_mobile"
PATCHES_TXT = APP_ROOT / "patches.txt"

# Fields always present on every DocType table (Frappe standard)
STANDARD_FIELDS = {
    "name", "owner", "creation", "modified", "modified_by",
    "docstatus", "idx", "parent", "parentfield", "parenttype",
}

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"  ERROR  {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"  WARN   {msg}")


# ---------------------------------------------------------------------------
# 1. patches.txt
# ---------------------------------------------------------------------------
def check_patches() -> None:
    print("\n[1] patches.txt")
    if not PATCHES_TXT.exists():
        err("patches.txt not found")
        return

    valid_sections = {"[pre_model_sync]", "[post_model_sync]"}
    current_section: str | None = None
    has_section = False

    for lineno, raw in enumerate(PATCHES_TXT.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            if line not in valid_sections:
                err(f"patches.txt:{lineno}: unknown section '{line}'")
            current_section = line
            has_section = True
            continue

        if current_section is None:
            err(f"patches.txt:{lineno}: entry '{line}' before any section header")

        if line.endswith(".execute"):
            err(f"patches.txt:{lineno}: entry must NOT end with '.execute': {line}")
            line = line[: -len(".execute")]

        # Resolve module to file
        parts = line.split(".")
        # e.g. primer_mobile.patches.v1_1
        mod_path_pkg = ROOT / Path(*parts) / "__init__.py"
        mod_path_py = ROOT / Path(*parts[:-1]) / (parts[-1] + ".py")

        resolved: Path | None = None
        if mod_path_py.exists():
            resolved = mod_path_py
        elif mod_path_pkg.exists():
            resolved = mod_path_pkg
        else:
            err(f"patches.txt:{lineno}: module '{line}' → file not found ({mod_path_py})")
            continue

        # AST check: def execute() must exist
        try:
            tree = ast.parse(resolved.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            err(f"{resolved.relative_to(ROOT)}: SyntaxError: {exc}")
            continue

        has_execute = any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "execute"
            for node in ast.walk(tree)
        )
        if not has_execute:
            err(f"{resolved.relative_to(ROOT)}: no top-level def execute() found")
        else:
            print(f"    ok  {line}")

    if not has_section:
        err("patches.txt: no [pre_model_sync] or [post_model_sync] section found")


# ---------------------------------------------------------------------------
# 2. Import resolution
# ---------------------------------------------------------------------------
def _get_top_level_names(py_path: Path) -> set[str]:
    """Return all top-level names exported by a Python file (non-private too)."""
    names: set[str] = set()
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
    except SyntaxError:
        return names
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
    return names


def _resolve_module(dotted: str) -> Path | None:
    """Given a dotted module name, return the .py file or package __init__.py."""
    parts = dotted.split(".")
    pkg_init = ROOT / Path(*parts) / "__init__.py"
    py_file = ROOT / Path(*parts[:-1]) / (parts[-1] + ".py")
    if py_file.exists():
        return py_file
    if pkg_init.exists():
        return pkg_init
    return None


def check_imports() -> None:
    print("\n[2] Import resolution (primer_mobile.*)")
    checked = 0
    for py_file in APP_ROOT.rglob("*.py"):
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            mod = node.module or ""
            if not mod.startswith("primer_mobile."):
                continue
            target_path = _resolve_module(mod)
            if target_path is None:
                err(
                    f"{py_file.relative_to(ROOT)}:{node.lineno}: "
                    f"module '{mod}' not found"
                )
                continue
            exported = _get_top_level_names(target_path)
            for alias in node.names:
                name = alias.name
                if name == "*":
                    continue
                if name not in exported:
                    err(
                        f"{py_file.relative_to(ROOT)}:{node.lineno}: "
                        f"'from {mod} import {name}' — '{name}' not defined in {target_path.relative_to(ROOT)}"
                    )
                    continue
            checked += 1
    print(f"    checked {checked} primer_mobile import statements")


# ---------------------------------------------------------------------------
# 3. Field references in ORM calls
# ---------------------------------------------------------------------------
def _load_app_doctypes() -> dict[str, set[str]]:
    """Return {DocType label: set of valid fieldnames} for all app-owned DocTypes."""
    dt_fields: dict[str, set[str]] = {}
    for json_file in APP_ROOT.rglob("*.json"):
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if data.get("doctype") != "DocType":
            continue
        dt_name: str = data.get("name", "")
        if not dt_name:
            continue
        fields: set[str] = set(STANDARD_FIELDS)
        for f in data.get("fields", []):
            fn = f.get("fieldname", "")
            if fn:
                fields.add(fn)
        dt_fields[dt_name] = fields
    return dt_fields


def _extract_string_arg(node: ast.expr | None) -> str | None:
    """Extract a literal string from an AST expr node."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _field_from_literal(raw: str) -> str:
    """Strip backtick aliases like '`field` as alias' → 'field'."""
    raw = raw.strip().lstrip("`").rstrip("`")
    raw = re.split(r"\s+as\s+", raw, maxsplit=1, flags=re.I)[0].strip().strip("`")
    return raw


def check_field_refs() -> None:
    print("\n[3] ORM field references")
    dt_fields = _load_app_doctypes()
    if not dt_fields:
        warn("No app DocType JSONs found — skipping field check")
        return

    checked = 0
    for py_file in APP_ROOT.rglob("*.py"):
        # In patches, skip calls guarded by _legacy* helper
        in_patches = "patches" in py_file.parts
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            # Collect the function name
            func = node.func
            if isinstance(func, ast.Attribute):
                call_name = func.attr
            elif isinstance(func, ast.Name):
                call_name = func.id
            else:
                continue

            # get_single_value / set_single_value: (doctype, fieldname)
            if call_name in ("get_single_value", "set_single_value"):
                if in_patches and isinstance(func, ast.Attribute):
                    # skip _legacy_single_value wrappers
                    if isinstance(func.value, ast.Name) and func.value.id.startswith("_"):
                        continue
                if len(node.args) >= 2:
                    dt_str = _extract_string_arg(node.args[0])
                    fn_str = _extract_string_arg(node.args[1])
                    if dt_str and fn_str and dt_str in dt_fields:
                        if fn_str not in dt_fields[dt_str]:
                            err(
                                f"{py_file.relative_to(ROOT)}:{node.lineno}: "
                                f"{call_name}({dt_str!r}, {fn_str!r}) — field not in DocType JSON"
                            )
                        else:
                            checked += 1

            # get_value: (doctype, filters, fieldname_or_list)
            elif call_name == "get_value":
                if len(node.args) >= 3:
                    dt_str = _extract_string_arg(node.args[0])
                    fn_arg = node.args[2]
                    if dt_str and dt_str in dt_fields:
                        if isinstance(fn_arg, ast.Constant) and isinstance(fn_arg.value, str):
                            fn_str = _field_from_literal(fn_arg.value)
                            if fn_str not in dt_fields[dt_str]:
                                err(
                                    f"{py_file.relative_to(ROOT)}:{node.lineno}: "
                                    f"get_value({dt_str!r}, ..., {fn_str!r}) — field not in DocType JSON"
                                )
                            else:
                                checked += 1

            # get_all / get_list: keyword arg fields=[...]
            elif call_name in ("get_all", "get_list"):
                dt_str = _extract_string_arg(node.args[0]) if node.args else None
                if not dt_str or dt_str not in dt_fields:
                    continue
                for kw in node.keywords:
                    if kw.arg != "fields":
                        continue
                    if not isinstance(kw.value, ast.List):
                        continue
                    for elt in kw.value.elts:
                        raw = _extract_string_arg(elt)
                        if not raw:
                            continue
                        fn_str = _field_from_literal(raw)
                        if fn_str in ("*", "count(*)", "COUNT(*)"):
                            continue
                        if fn_str not in dt_fields[dt_str]:
                            err(
                                f"{py_file.relative_to(ROOT)}:{node.lineno}: "
                                f"get_all({dt_str!r}, fields=[..., {fn_str!r}, ...]) — field not in DocType JSON"
                            )
                        else:
                            checked += 1

    print(f"    checked {checked} literal ORM field references")


# ---------------------------------------------------------------------------
# 4. Module consistency
# ---------------------------------------------------------------------------
def check_modules() -> None:
    print("\n[4] Module consistency")
    modules_txt = APP_ROOT / "modules.txt"
    if not modules_txt.exists():
        err("modules.txt not found")
        return

    def scrub(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")

    declared_modules = {
        line.strip()
        for line in modules_txt.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    declared_scrubbed = {scrub(m): m for m in declared_modules}

    # Check folder names match
    for mod_name in declared_modules:
        folder = APP_ROOT / scrub(mod_name)
        if not folder.exists():
            warn(f"modules.txt: '{mod_name}' → folder '{folder.name}' not found (may be intentional)")

    # Check every DocType/Page JSON "module" field
    for json_file in APP_ROOT.rglob("*.json"):
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if data.get("doctype") not in ("DocType", "Page", "Report", "Workspace"):
            continue
        mod_val = data.get("module", "")
        if not mod_val:
            continue
        if mod_val not in declared_modules:
            err(
                f"{json_file.relative_to(ROOT)}: "
                f"\"module\": \"{mod_val}\" not in modules.txt"
            )

    print(f"    declared modules: {sorted(declared_modules)}")


# ---------------------------------------------------------------------------
# 5. compileall
# ---------------------------------------------------------------------------
def check_compile() -> None:
    print("\n[5] python -m compileall")
    result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(APP_ROOT)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        for line in (result.stdout + result.stderr).splitlines():
            if line.strip():
                err(f"compileall: {line}")
    else:
        print("    compileall OK")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    print("=" * 60)
    print(f"Preflight check — {APP_ROOT}")
    print("=" * 60)

    check_patches()
    check_imports()
    check_field_refs()
    check_modules()
    check_compile()

    print("\n" + "=" * 60)
    if errors:
        print(f"FAILED — {len(errors)} error(s), {len(warnings)} warning(s)")
        sys.exit(1)
    elif warnings:
        print(f"PASSED with {len(warnings)} warning(s)")
    else:
        print("PASSED — no errors")


if __name__ == "__main__":
    main()
