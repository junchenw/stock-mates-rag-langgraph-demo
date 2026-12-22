from __future__ import annotations

import ast
from pathlib import Path
import tomllib

import pytest


ROOT = Path(__file__).resolve().parents[1]
RETIRED_MODULES = {
    "stock_mates.research.question_routing",
    "stock_mates.research.question_routing_diagnostic_evidence",
    "stock_mates.research.question_routing_evaluation_adapter",
    "stock_mates.research.question_routing_evaluation_adapter_v2",
    "stock_mates.research.question_routing_evaluation_metrics",
    "stock_mates.research.question_routing_evaluation_provenance",
    "stock_mates.research.question_routing_evaluation_targets",
    "stock_mates.whole_filing_summary_evaluation_command",
    # #1289 (the report library), #1290 (topics and picks), #1292 (the section plan), #1349 (the Workbench shim).
    "stock_mates.research.report_library_answer",
    "stock_mates.research.report_library_contracts",
    "stock_mates.research.report_library_evidence",
    "stock_mates.storage.report_library",
    "stock_mates.workbench.modules.report_library",
    "stock_mates.research.documentary_values",
    "stock_mates.research.intent_financial",
    "stock_mates.research.intent_plan",
    "stock_mates.research.intent_planner",
    "stock_mates.research.intent_request_fidelity",
    "stock_mates.research.product_outcomes",
    "stock_mates.research.report_planner_picks",
    "stock_mates.research.research_bindings",
    "stock_mates.research.scoped_documentary_values",
    "stock_mates.research.understanding_semantics",
    "stock_mates.research.report_section_plan",
    "stock_mates.research.report_section_receipt",
    "stock_mates.workbench.modules.qa.planner_led_report",
}
RETIRED_PREFIXES = (
    "stock_mates.research.question_routing_development_",
    "stock_mates.research.question_routing_public_",
    "stock_mates.research.question_routing_qualification_",
    "stock_mates.research.question_routing_synthetic_",
    "stock_mates.research.question_routing_v",
    "stock_mates.research.unified_narrative_adapter",
    "stock_mates.research.unified_question",
    "stock_mates.storage.unified_question_planning",
    "stock_mates.research.intent_constraint_admission",
    "stock_mates.research.intent_filing_period_v",
    "stock_mates.research.intent_source_cutoff",
)
UNRESOLVED_DYNAMIC_IMPORT = "<unresolved dynamic import target>"
ALLOWED_UNRESOLVED_DYNAMIC_IMPORTS: dict[str, str] = {}


def _is_retired(value: str) -> bool:
    module = value.partition(":")[0]
    return (
        module in RETIRED_MODULES
        or module.startswith(RETIRED_PREFIXES)
        or any(module.startswith(f"{retired}.") for retired in RETIRED_MODULES)
    )


def _literal_strings(node: ast.AST) -> tuple[str, ...]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return (node.value,)
    if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
        return tuple(
            value for item in node.elts for value in _literal_strings(item)
        )
    return ()


def _source_package(path: Path, source_root: Path) -> str:
    relative = path.relative_to(source_root).with_suffix("")
    return ".".join(relative.parts[:-1])


def _retired_entrypoints(path: Path) -> set[str]:
    project = tomllib.loads(path.read_text(encoding="utf-8")).get("project", {})
    scripts = project.get("scripts", {})
    return {value for value in scripts.values() if _is_retired(value)}


def _retired_imports(
    path: Path, *, source_root: Path = ROOT / "src"
) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            values = (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                source_package = _source_package(path, source_root)
                package_parts = source_package.split(".")
                package = ".".join(package_parts[: len(package_parts) - node.level + 1])
                module = ".".join(part for part in (package, node.module) if part)
            else:
                module = node.module
            if not module:
                continue
            values = (
                (module,)
                if _is_retired(module)
                else tuple(f"{module}.{alias.name}" for alias in node.names)
            )
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name)
            and (
                "CALLABLE_IDENTITIES" in target.id
                or target.id.endswith(("_MODULE", "_MODULES", "_MODULE_NAME", "_MODULE_NAMES"))
            )
            for target in node.targets
        ):
            values = _literal_strings(node.value)
        elif isinstance(node, ast.Call):
            configured = tuple(
                value
                for keyword in node.keywords
                if keyword.arg in {"module_name", "runtime_callable_identities"}
                for value in _literal_strings(keyword.value)
            )
            name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else node.func.attr
                if isinstance(node.func, ast.Attribute)
                else ""
            )
            dynamic = (
                (node.args[0].value,)
                if name in {"import_module", "__import__", "find_spec"}
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                else (
                    f"{UNRESOLVED_DYNAMIC_IMPORT}: "
                    f"{name}({ast.unparse(node.args[0]) if node.args else '<missing>'})",
                )
                if name in {"import_module", "__import__", "find_spec"}
                else ()
            )
            values = configured + dynamic
        else:
            continue
        found.update(
            value
            for value in values
            if value.startswith(UNRESOLVED_DYNAMIC_IMPORT) or _is_retired(value)
        )
    return found


@pytest.mark.parametrize(
    ("content", "expected"),
    (
        (
            "import stock_mates.research.question_routing_public_schedule_v2\n",
            ("stock_mates.research.question_routing_public_schedule_v2",),
        ),
        (
            "from stock_mates.research import question_routing_v11_semantic_stability\n",
            ("stock_mates.research.question_routing_v11_semantic_stability",),
        ),
        (
            "from .question_routing_public_schedule_v2 import build_schedule\n",
            ("stock_mates.research.question_routing_public_schedule_v2",),
        ),
        (
            'importlib.import_module("stock_mates.research.unified_question_planner_v11")\n',
            ("stock_mates.research.unified_question_planner_v11",),
        ),
        (
            '__import__("stock_mates.research.question_routing_v10_semantic_stability")\n',
            ("stock_mates.research.question_routing_v10_semantic_stability",),
        ),
        (
            'component(module_name="stock_mates.research.question_routing_evaluation_targets")\n'
            "EXECUTABLE_MODULES = "
            '("stock_mates.research.question_routing_v9_semantic_stability",)\n'
            'RUNTIME_CALLABLE_IDENTITIES_V1 = ("stock_mates.research.question_routing:main",)\n',
            (
                "stock_mates.research.question_routing_evaluation_targets",
                "stock_mates.research.question_routing_v9_semantic_stability",
                "stock_mates.research.question_routing:main",
            ),
        ),
        (
            "importlib.import_module(target)\n",
            (f"{UNRESOLVED_DYNAMIC_IMPORT}: import_module(target)",),
        ),
    ),
)
def test_guard_detects_supported_retired_dependency_forms(
    tmp_path: Path, content: str, expected: tuple[str, ...]
) -> None:
    source_root = tmp_path / "src"
    source = source_root / "stock_mates/research/consumer.py"
    source.parent.mkdir(parents=True)
    source.write_text(content, encoding="utf-8")

    assert _retired_imports(source, source_root=source_root) == set(expected)


def test_guard_detects_configured_project_entrypoints(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[project.scripts]
retired-command = "stock_mates.research.unified_question_planner_v11:main"
""",
        encoding="utf-8",
    )

    assert _retired_entrypoints(pyproject) == {
        "stock_mates.research.unified_question_planner_v11:main"
    }


def test_guard_resolves_relative_imports_from_package_initializers(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "src"
    source = source_root / "stock_mates/research/__init__.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "from .question_routing_public_schedule_v2 import build_schedule\n",
        encoding="utf-8",
    )

    assert _retired_imports(source, source_root=source_root) == {
        "stock_mates.research.question_routing_public_schedule_v2"
    }


def test_product_and_evaluation_code_cannot_depend_on_retired_routing_execution() -> None:
    offenders = {}
    for path in (ROOT / "src/stock_mates").rglob("*.py"):
        relative = path.relative_to(ROOT).as_posix()
        allowed = ALLOWED_UNRESOLVED_DYNAMIC_IMPORTS.get(relative)
        imports = _retired_imports(path) - (
            {f"{UNRESOLVED_DYNAMIC_IMPORT}: {allowed}"} if allowed else set()
        )
        if imports:
            offenders[relative] = sorted(imports)
    assert offenders == {}


def test_retired_routing_entrypoints_and_runtime_modules_stay_absent() -> None:
    assert _retired_entrypoints(ROOT / "pyproject.toml") == set()
    present_retired = {
        ".".join(path.relative_to(ROOT / "src").with_suffix("").parts)
        for path in (ROOT / "src/stock_mates").rglob("*.py")
        if (
            (module := ".".join(path.relative_to(ROOT / "src").with_suffix("").parts))
            in RETIRED_MODULES
            or module.startswith(RETIRED_PREFIXES)
        )
    }
    assert present_retired == set()
