import ast
from pathlib import Path

FRONTEND_ROOT = Path(__file__).resolve().parents[1]
BANNED_IMPORT_ROOTS = frozenset(
    {
        "asyncpg",
        "backend",
        "pumpfun_intelligence",
        "sqlalchemy",
    }
)
# Third-party and cache trees are not frontend source.
EXCLUDED_DIRS = frozenset({"tests", ".venv", "venv", "__pycache__"})


def _is_excluded(path: Path) -> bool:
    return bool(EXCLUDED_DIRS.intersection(path.relative_to(FRONTEND_ROOT).parts))


def test_frontend_does_not_import_backend_implementation_modules() -> None:
    violations: list[str] = []
    production_files = [path for path in FRONTEND_ROOT.rglob("*.py") if not _is_excluded(path)]

    for path in production_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                if module.split(".", maxsplit=1)[0] in BANNED_IMPORT_ROOTS:
                    relative = path.relative_to(FRONTEND_ROOT)
                    violations.append(f"{relative}:{node.lineno} imports {module}")

    assert production_files
    assert violations == []


def test_only_live_or_active_resource_pages_poll() -> None:
    fragments: set[tuple[str, str, int]] = set()
    for path in FRONTEND_ROOT.rglob("*.py"):
        if _is_excluded(path):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "fragment"
                ):
                    continue
                interval = next(
                    (
                        keyword.value.value
                        for keyword in decorator.keywords
                        if keyword.arg == "run_every"
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, int)
                    ),
                    0,
                )
                fragments.add((str(path.relative_to(FRONTEND_ROOT)), node.name, interval))

    assert fragments == {
        ("pages/live_data.py", "_render_live_fragment", 5),
        ("pages/paper_runs.py", "_live_detail", 5),
        ("pages/system_health.py", "_render_health_fragment", 5),
        ("pages/training_runs.py", "_active_run_fragment", 5),
    }
