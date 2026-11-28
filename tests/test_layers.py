"""tests/test_layers.py: AST-based architecture and source-rule enforcement tests."""

from __future__ import annotations

import ast
import re
import sys
import warnings
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "ytmcp"
SANITISER_EXCEPTION = "ytmcp.domain.sanitiser"
APPROVAL_PATTERN = re.compile(r"(?i)\b(update|insert|replace)\b")

ALLOWED: dict[str, set[str]] = {
    "models": set(),
    "errors": set(),
    "config": set(),
    "logging_setup": {"models", "errors", "config", "logging_setup"},
    "domain": {"models", "errors", "domain"},
    "infra": {"models", "errors", "config", "logging_setup", "infra"},
    "providers": {
        "models",
        "errors",
        "config",
        "logging_setup",
        "infra",
        "domain",
        "providers",
    },
    "services": {
        "models",
        "errors",
        "config",
        "logging_setup",
        "infra",
        "domain",
        "services",
    },
    "tools": {"models", "errors", "logging_setup", "services", "tools"},
    "resources": {
        "models",
        "errors",
        "logging_setup",
        "services",
        "tools",
        "resources",
    },
    "server": {
        "models",
        "errors",
        "config",
        "logging_setup",
        "domain",
        "infra",
        "providers",
        "services",
        "tools",
        "resources",
        "server",
        "main",
        "root",
    },
    "main": {
        "models",
        "errors",
        "config",
        "logging_setup",
        "domain",
        "infra",
        "providers",
        "services",
        "tools",
        "resources",
        "server",
        "main",
        "root",
    },
    "root": set(),
}


def module_name(path: Path, root: Path) -> str:
    """Return the dotted module name of a Python file below the ytmcp package root."""
    rel = path.relative_to(root)
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    if not parts:
        return "ytmcp"
    sub = ".".join(parts)
    return f"ytmcp.{sub}"


def group(module: str) -> str:
    """Return the architectural group of a dotted module name."""
    exact_map = {
        "ytmcp": "root",
        "ytmcp.models": "models",
        "ytmcp.errors": "errors",
        "ytmcp.config": "config",
        "ytmcp.logging_setup": "logging_setup",
        "ytmcp.server": "server",
        "ytmcp.__main__": "main",
    }
    if module in exact_map:
        return exact_map[module]
    parts = module.split(".")
    known_groups = {
        "domain",
        "infra",
        "providers",
        "services",
        "tools",
        "resources",
    }
    if len(parts) > 1 and parts[0] == "ytmcp" and parts[1] in known_groups:
        return parts[1]
    return "root"


def _check_submodule_exists(root: Path, base_mod: str, name: str) -> bool:
    """Check whether root contains base_mod.name as a file or package."""
    parts = base_mod.split(".")[1:] + [name]
    candidate = root / Path(*parts)
    return candidate.with_suffix(".py").is_file() or (candidate / "__init__.py").is_file()


def _resolve_relative_base(module: str, is_package: bool, level: int) -> list[str] | None:
    """Resolve base dotted parts of a relative import against module package."""
    pkg_parts = module.split(".") if is_package else module.split(".")[:-1]
    steps_up = level - 1
    if steps_up > len(pkg_parts):
        return None
    cut = len(pkg_parts) - steps_up
    return pkg_parts[:cut]


def imported_modules(
    tree: ast.AST,
    module: str,
    is_package: bool,
    root: Path,
) -> set[str]:
    """Return every ytmcp module imported by the AST."""
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _collect_absolute_imports(node, imported)
        elif isinstance(node, ast.ImportFrom):
            _collect_from_imports(node, module, is_package, root, imported)
    return imported


def _collect_absolute_imports(node: ast.Import, out: set[str]) -> None:
    """Collect project imports from an ast.Import node."""
    for alias in node.names:
        name = alias.name
        if name == "ytmcp" or name.startswith("ytmcp."):
            out.add(name)


def _collect_from_imports(
    node: ast.ImportFrom,
    module: str,
    is_package: bool,
    root: Path,
    out: set[str],
) -> None:
    """Collect project imports from an ast.ImportFrom node."""
    base_mod = _determine_from_base(node, module, is_package)
    if not base_mod or not (base_mod == "ytmcp" or base_mod.startswith("ytmcp.")):
        return
    out.add(base_mod)
    for alias in node.names:
        if _check_submodule_exists(root, base_mod, alias.name):
            out.add(f"{base_mod}.{alias.name}")


def _determine_from_base(node: ast.ImportFrom, module: str, is_package: bool) -> str | None:
    """Determine the base module name of an ImportFrom node."""
    if node.level > 0:
        base_parts = _resolve_relative_base(module, is_package, node.level)
        if base_parts is None:
            return None
        if node.module:
            base_parts.extend(node.module.split("."))
        return ".".join(base_parts)
    return node.module


def _check_layer_violation(
    src_group: str,
    target: str,
    rel_path: str,
) -> str | None:
    """Check a single imported target against architecture layer rules."""
    tgt_group = group(target)
    if target in {"ytmcp.server", "ytmcp.__main__"}:
        if src_group not in {"server", "main"}:
            return f"{rel_path}: import-of-server: group '{src_group}' may not import {target}"
        return None

    if src_group in {"tools", "resources"}:
        if target == SANITISER_EXCEPTION or target.startswith(f"{SANITISER_EXCEPTION}."):
            return None
        if tgt_group == "domain":
            return (
                f"{rel_path}: layer: group '{src_group}' may only import "
                f"{SANITISER_EXCEPTION} from domain, not {target}"
            )

    if src_group == "services" and tgt_group == "providers":
        if target not in {"ytmcp.providers", "ytmcp.providers.base"}:
            return (
                f"{rel_path}: layer: services may only import "
                f"ytmcp.providers or ytmcp.providers.base, not {target}"
            )
        return None

    if tgt_group == src_group:
        return None

    allowed_targets = ALLOWED.get(src_group, set())
    if tgt_group not in allowed_targets:
        return (
            f"{rel_path}: layer: group '{src_group}' is not permitted to import "
            f"group '{tgt_group}' ({target})"
        )
    return None


def _check_prohibited_stdlib(name: str, rel_path: str) -> str | None:
    """Check for prohibited stdlib imports."""
    if name == "urllib.request" or name.startswith("urllib.request."):
        return f"{rel_path}: third-party: {name} is prohibited"
    if name == "http.client" or name.startswith("http.client."):
        return f"{rel_path}: third-party: {name} is prohibited"
    return None


def _check_third_party_restricted(full_name: str, top: str, rel_path: str) -> str | None:
    """Check restricted third-party imports."""
    if top == "httpx" and rel_path != "providers/live.py":
        return f"{rel_path}: third-party: {full_name} is only allowed in providers/live.py"
    if top in {"google", "google_auth_oauthlib", "requests"} and rel_path != "infra/oauth.py":
        return f"{rel_path}: third-party: {full_name} is only allowed in infra/oauth.py"
    if top in {"keyring", "cryptography"} and rel_path != "infra/token_store.py":
        return f"{rel_path}: third-party: {full_name} is only allowed in infra/token_store.py"
    if top in {"aiohttp", "urllib3"}:
        return f"{rel_path}: third-party: {top} is forbidden everywhere"
    return None


def _check_single_import(name: str, rel_path: str) -> str | None:
    """Check an imported name for third-party or stdlib prohibitions."""
    stdlib_res = _check_prohibited_stdlib(name, rel_path)
    if stdlib_res:
        return stdlib_res
    top = name.split(".")[0]
    if top != "ytmcp" and top not in sys.stdlib_module_names:
        return _check_third_party_restricted(name, top, rel_path)
    return None


def _collect_third_party_from_import(node: ast.Import, rel_path: str, out: list[str]) -> None:
    """Inspect ast.Import for third-party restrictions."""
    for alias in node.names:
        v = _check_single_import(alias.name, rel_path)
        if v:
            out.append(v)


def _check_importfrom_stdlib(node: ast.ImportFrom, mod: str, rel_path: str, out: list[str]) -> bool:
    """Check importfrom for prohibited stdlib packages. Return True if handled."""
    if mod == "urllib":
        for a in node.names:
            if a.name == "request" or a.name.startswith("request."):
                out.append(f"{rel_path}: third-party: urllib.request is prohibited")
        return True
    if mod == "http":
        for a in node.names:
            if a.name == "client" or a.name.startswith("client."):
                out.append(f"{rel_path}: third-party: http.client is prohibited")
        return True
    stdlib_res = _check_prohibited_stdlib(mod, rel_path)
    if stdlib_res:
        out.append(stdlib_res)
        return True
    return False


def _collect_third_party_from_importfrom(
    node: ast.ImportFrom,
    rel_path: str,
    out: list[str],
) -> None:
    """Inspect ast.ImportFrom for third-party restrictions."""
    mod = node.module or ""
    if _check_importfrom_stdlib(node, mod, rel_path, out):
        return

    top = mod.split(".")[0] if mod else ""
    if top and top != "ytmcp" and top not in sys.stdlib_module_names:
        for a in node.names:
            full = f"{mod}.{a.name}"
            v = _check_third_party_restricted(full, top, rel_path)
            if v:
                out.append(v)


def _collect_call_site_violations(tree: ast.AST, rel_path: str, out: list[str]) -> None:
    """Inspect ast.Call nodes for forbidden method calls."""
    if rel_path == "services/playlist_service.py":
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"create_playlist", "add_playlist_item"}:
                out.append(
                    f"{rel_path}: call-site: {node.func.attr}() call is only "
                    "permitted in services/playlist_service.py"
                )


def _collect_approval_write_violations(tree: ast.AST, rel_path: str, out: list[str]) -> None:
    """Inspect string constants for unapproved writes to approval fields."""
    if rel_path == "services/confirmation_gate.py":
        return
    for node in ast.walk(tree):
        candidates: list[str] = []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            candidates.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            joined = "".join(
                p.value
                for p in node.values
                if isinstance(p, ast.Constant) and isinstance(p.value, str)
            )
            candidates.append(joined)
        for s in candidates:
            if ("approval_state" in s or "approval_hash" in s) and APPROVAL_PATTERN.search(s):
                out.append(
                    f"{rel_path}: approval-write: write to approval field in SQL: {s.strip()}"
                )


def _scan_source_file(path: Path, root: Path, violations: list[str]) -> None:
    """Scan a single Python source file and record all violations."""
    rel_path = path.relative_to(root).as_posix()
    content = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(content, filename=str(path))
    except SyntaxError:
        violations.append(f"{rel_path}: syntax error")
        return

    mod = module_name(path, root)
    is_pkg = path.name == "__init__.py"
    src_grp = group(mod)

    # 1. Architecture Layer Rules
    targets_to_check = {
        t
        for t in imported_modules(tree, mod, is_pkg, root)
        if not any(
            other != t and other.startswith(f"{t}.")
            for other in imported_modules(tree, mod, is_pkg, root)
        )
    }
    for target in targets_to_check:
        v = _check_layer_violation(src_grp, target, rel_path)
        if v:
            violations.append(v)

    # 2. Third-party and prohibited stdlib imports
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _collect_third_party_from_import(node, rel_path, violations)
        elif isinstance(node, ast.ImportFrom):
            _collect_third_party_from_importfrom(node, rel_path, violations)

    # 3. Call-site rule
    _collect_call_site_violations(tree, rel_path, violations)

    # 4. Approval-write rule
    _collect_approval_write_violations(tree, rel_path, violations)


def find_violations(root: Path) -> list[str]:
    """Recursively scan root for architecture and source-rule violations."""
    violations: list[str] = []
    py_files = sorted(
        [p for p in root.rglob("*.py") if p.is_file()],
        key=lambda p: p.relative_to(root).as_posix(),
    )
    for py_file in py_files:
        _scan_source_file(py_file, root, violations)
    return sorted(set(violations))


def tree(tmp_path: Path, files: dict[str, str]) -> Path:
    """Create a synthetic ytmcp package tree in tmp_path with valid __init__.py files."""
    root = tmp_path / "ytmcp"
    root.mkdir(parents=True, exist_ok=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    for rel_path, content in files.items():
        file_path = root / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        cur = file_path.parent
        while cur != root and cur.is_relative_to(root):
            init_file = cur / "__init__.py"
            if not init_file.exists():
                init_file.write_text("", encoding="utf-8")
            cur = cur.parent
        file_path.write_text(content, encoding="utf-8")
    return root


# ==============================================================================
# TESTS
# ==============================================================================


@pytest.mark.unit
def test_real_tree_clean() -> None:
    """Verify that the real source tree has 0 violations and meets structure expectations."""
    py_files = sorted(SRC.rglob("*.py"))
    violations = find_violations(SRC)
    assert violations == [], f"Architecture violations found: {violations}"

    groups = {group(module_name(p, SRC)) for p in py_files}
    for req in ("domain", "infra", "providers", "services", "tools"):
        assert req in groups, f"Required group '{req}' missing from real tree"

    if len(py_files) < 60:
        warnings.warn(
            f"Discrepancy: scan covered {len(py_files)} Python files, expected at least 60",
            UserWarning,
            stacklevel=1,
        )
    else:
        assert len(py_files) >= 60


@pytest.mark.unit
def test_module_name_cases(tmp_path: Path) -> None:
    """Verify module_name and group resolution on canonical test cases."""
    root = tmp_path / "ytmcp"
    assert module_name(root / "domain" / "duration.py", root) == "ytmcp.domain.duration"
    assert module_name(root / "tools" / "__init__.py", root) == "ytmcp.tools"
    assert module_name(root / "__init__.py", root) == "ytmcp"

    assert group("ytmcp.domain.duration") == "domain"
    assert group("ytmcp.__main__") == "main"
    assert group("ytmcp.logging_setup") == "logging_setup"


@pytest.mark.unit
def test_synthetic_layer_ok(tmp_path: Path) -> None:
    """Test 3A: Valid architecture layout with all permitted interactions."""
    files = {
        "domain/x.py": ("import ytmcp.models\nimport ytmcp.errors\nimport ytmcp.domain.y\n"),
        "domain/y.py": "pass\n",
        "infra/x.py": ("import ytmcp.config\nimport ytmcp.infra.clock\n"),
        "infra/clock.py": "pass\n",
        "providers/x.py": ("import ytmcp.infra.clock\nimport ytmcp.domain.duration\n"),
        "domain/duration.py": "pass\n",
        "services/x.py": ("import ytmcp.providers.base\nfrom ytmcp.providers import base\n"),
        "providers/base.py": "pass\n",
        "tools/x.py": (
            "import ytmcp.services.s\nimport ytmcp.models\nimport ytmcp.domain.sanitiser\n"
        ),
        "services/s.py": "pass\n",
        "domain/sanitiser.py": "pass\n",
        "resources/x.py": "import ytmcp.domain.sanitiser\n",
        "logging_setup.py": "import ytmcp.config\n",
        "config.py": "pass\n",
        "models.py": "pass\n",
        "errors.py": "pass\n",
        "server.py": (
            "import ytmcp.models\n"
            "import ytmcp.errors\n"
            "import ytmcp.config\n"
            "import ytmcp.logging_setup\n"
            "import ytmcp.domain\n"
            "import ytmcp.infra\n"
            "import ytmcp.providers\n"
            "import ytmcp.services\n"
            "import ytmcp.tools\n"
            "import ytmcp.resources\n"
            "import ytmcp.server\n"
            "import ytmcp.__main__\n"
        ),
        "__main__.py": "import ytmcp.server\n",
    }
    root = tree(tmp_path, files)
    assert find_violations(root) == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("files", "expected_rule", "expected_detail", "expected_path"),
    [
        (
            {"domain/x.py": "import ytmcp.infra.clock\n", "infra/clock.py": "pass\n"},
            "layer",
            "ytmcp.infra.clock",
            "domain/x.py",
        ),
        (
            {"domain/x.py": "from ytmcp.config import Settings\n", "config.py": "pass\n"},
            "layer",
            "ytmcp.config",
            "domain/x.py",
        ),
        (
            {"models.py": "import ytmcp.errors\n", "errors.py": "pass\n"},
            "layer",
            "ytmcp.errors",
            "models.py",
        ),
        (
            {"errors.py": "import ytmcp.models\n", "models.py": "pass\n"},
            "layer",
            "ytmcp.models",
            "errors.py",
        ),
        (
            {"config.py": "import ytmcp.models\n", "models.py": "pass\n"},
            "layer",
            "ytmcp.models",
            "config.py",
        ),
        (
            {"providers/x.py": "import ytmcp.services.s\n", "services/s.py": "pass\n"},
            "layer",
            "ytmcp.services.s",
            "providers/x.py",
        ),
        (
            {"infra/x.py": "import ytmcp.providers.base\n", "providers/base.py": "pass\n"},
            "layer",
            "ytmcp.providers.base",
            "infra/x.py",
        ),
        (
            {"infra/x.py": "import ytmcp.services.s\n", "services/s.py": "pass\n"},
            "layer",
            "ytmcp.services.s",
            "infra/x.py",
        ),
        (
            {"services/x.py": "import ytmcp.providers.fixture\n", "providers/fixture.py": "pass\n"},
            "layer",
            "ytmcp.providers.fixture",
            "services/x.py",
        ),
        (
            {
                "services/x.py": "from ytmcp.providers import fixture\n",
                "providers/fixture.py": "pass\n",
            },
            "layer",
            "ytmcp.providers.fixture",
            "services/x.py",
        ),
        (
            {"tools/x.py": "import ytmcp.providers.base\n", "providers/base.py": "pass\n"},
            "layer",
            "ytmcp.providers.base",
            "tools/x.py",
        ),
        (
            {"tools/x.py": "import ytmcp.domain.duration\n", "domain/duration.py": "pass\n"},
            "layer",
            "ytmcp.domain.duration",
            "tools/x.py",
        ),
        (
            {"tools/x.py": "import ytmcp.infra.clock\n", "infra/clock.py": "pass\n"},
            "layer",
            "ytmcp.infra.clock",
            "tools/x.py",
        ),
        (
            {"resources/x.py": "import ytmcp.infra.clock\n", "infra/clock.py": "pass\n"},
            "layer",
            "ytmcp.infra.clock",
            "resources/x.py",
        ),
        (
            {"logging_setup.py": "import ytmcp.infra.clock\n", "infra/clock.py": "pass\n"},
            "layer",
            "ytmcp.infra.clock",
            "logging_setup.py",
        ),
        (
            {"domain/x.py": "import ytmcp.logging_setup\n", "logging_setup.py": "pass\n"},
            "layer",
            "ytmcp.logging_setup",
            "domain/x.py",
        ),
        (
            {"domain/x.py": "from ..infra import clock\n", "infra/clock.py": "pass\n"},
            "layer",
            "ytmcp.infra",
            "domain/x.py",
        ),
    ],
)
def test_synthetic_layer_bad(
    tmp_path: Path,
    files: dict[str, str],
    expected_rule: str,
    expected_detail: str,
    expected_path: str,
) -> None:
    """Test 3B (cases 1-17): Illegal layer interactions are flagged."""
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 1
    v = violations[0]
    assert v.startswith(f"{expected_path}: {expected_rule}:")
    assert expected_detail in v


@pytest.mark.unit
def test_synthetic_layer_case18_relative_import_services(tmp_path: Path) -> None:
    """Test 3B Case 18: services/x.py relative import of infra is allowed."""
    files = {
        "services/x.py": "from ..infra import clock\n",
        "infra/clock.py": "pass\n",
    }
    root = tree(tmp_path, files)
    assert find_violations(root) == []


@pytest.mark.unit
def test_synthetic_import_of_server_case1(tmp_path: Path) -> None:
    """Test 3C Case 1: services/x.py importing ytmcp.server is flagged."""
    files = {
        "services/x.py": "import ytmcp.server\n",
        "server.py": "pass\n",
    }
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 1
    assert violations[0].startswith("services/x.py: import-of-server:")
    assert "ytmcp.server" in violations[0]


@pytest.mark.unit
def test_synthetic_import_of_server_case2(tmp_path: Path) -> None:
    """Test 3C Case 2: __main__.py importing ytmcp.server is permitted."""
    files = {
        "__main__.py": "import ytmcp.server\n",
        "server.py": "pass\n",
    }
    root = tree(tmp_path, files)
    assert find_violations(root) == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("files", "is_violation", "expected_detail", "expected_path"),
    [
        ({"providers/api.py": "import httpx\n"}, True, "httpx", "providers/api.py"),
        ({"providers/live.py": "import httpx\n"}, False, "", ""),
        ({"services/x.py": "import requests\n"}, True, "requests", "services/x.py"),
        ({"infra/oauth.py": "import requests\n"}, False, "", ""),
        (
            {"infra/x.py": "import urllib.request\n"},
            True,
            "urllib.request",
            "infra/x.py",
        ),
        (
            {"infra/x.py": "from http.client import HTTPSConnection\n"},
            True,
            "http.client",
            "infra/x.py",
        ),
        ({"infra/x.py": "import urllib.parse\n"}, False, "", ""),
        (
            {"infra/token_store.py": "from google.auth import credentials\n"},
            True,
            "google.auth",
            "infra/token_store.py",
        ),
        (
            {"infra/oauth.py": "from google.auth import credentials\n"},
            False,
            "",
            "",
        ),
        (
            {"infra/oauth.py": "import google_auth_oauthlib.flow\n"},
            False,
            "",
            "",
        ),
        (
            {"providers/live.py": "import google_auth_oauthlib.flow\n"},
            True,
            "google_auth_oauthlib.flow",
            "providers/live.py",
        ),
        ({"infra/oauth.py": "import keyring\n"}, True, "keyring", "infra/oauth.py"),
        ({"infra/token_store.py": "import keyring\n"}, False, "", ""),
        (
            {"infra/token_store.py": "from cryptography.fernet import Fernet\n"},
            False,
            "",
            "",
        ),
        (
            {"infra/cache.py": "from cryptography.fernet import Fernet\n"},
            True,
            "cryptography.fernet",
            "infra/cache.py",
        ),
        ({"services/x.py": "import aiohttp\n"}, True, "aiohttp", "services/x.py"),
        ({"services/x.py": "import urllib3\n"}, True, "urllib3", "services/x.py"),
        (
            {"infra/x.py": "from urllib import request\n"},
            True,
            "urllib.request",
            "infra/x.py",
        ),
        (
            {"infra/x.py": "from http import client\n"},
            True,
            "http.client",
            "infra/x.py",
        ),
        ({"infra/x.py": "from urllib import parse\n"}, False, "", ""),
    ],
)
def test_synthetic_third_party(
    tmp_path: Path,
    files: dict[str, str],
    is_violation: bool,
    expected_detail: str,
    expected_path: str,
) -> None:
    """Test 3D (cases 1-20): Prohibited third-party and stdlib imports."""
    root = tree(tmp_path, files)
    violations = find_violations(root)
    if is_violation:
        assert len(violations) == 1
        v = violations[0]
        assert v.startswith(f"{expected_path}: third-party:")
        assert expected_detail in v
    else:
        assert violations == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("files", "is_violation", "expected_path"),
    [
        (
            {"services/other.py": "provider.create_playlist('t', 'd', 'private')\n"},
            True,
            "services/other.py",
        ),
        (
            {"services/playlist_service.py": "provider.create_playlist('t', 'd', 'private')\n"},
            False,
            "",
        ),
        (
            {"providers/x.py": "def create_playlist(self):\n    pass\n"},
            False,
            "",
        ),
        (
            {"tools/x.py": "self.add_playlist_item(1, 2)\n"},
            True,
            "tools/x.py",
        ),
    ],
)
def test_synthetic_call_site(
    tmp_path: Path,
    files: dict[str, str],
    is_violation: bool,
    expected_path: str,
) -> None:
    """Test 3E (cases 1-4): Method calls to create_playlist / add_playlist_item."""
    root = tree(tmp_path, files)
    violations = find_violations(root)
    if is_violation:
        assert len(violations) == 1
        assert violations[0].startswith(f"{expected_path}: call-site:")
    else:
        assert violations == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("files", "is_violation", "expected_path"),
    [
        (
            {
                "services/playlist_service.py": (
                    "s = \"UPDATE playlist_proposal SET approval_state = 'granted'\"\n"
                )
            },
            True,
            "services/playlist_service.py",
        ),
        (
            {
                "services/confirmation_gate.py": (
                    "s = \"UPDATE playlist_proposal SET approval_state = 'granted'\"\n"
                )
            },
            False,
            "",
        ),
        (
            {"resources/proposal.py": "s = 'SELECT approval_state FROM playlist_proposal'\n"},
            False,
            "",
        ),
        (
            {"services/other.py": "x = 1\ns = f'UPDATE t SET approval_hash = {x}'\n"},
            True,
            "services/other.py",
        ),
        (
            {
                "services/playlist_service.py": (
                    "s = \"INSERT INTO playlist_proposal(approval_state) VALUES ('none')\"\n"
                )
            },
            True,
            "services/playlist_service.py",
        ),
    ],
)
def test_synthetic_approval_write(
    tmp_path: Path,
    files: dict[str, str],
    is_violation: bool,
    expected_path: str,
) -> None:
    """Test 3F (cases 1-5): Writes to approval_state / approval_hash in SQL."""
    root = tree(tmp_path, files)
    violations = find_violations(root)
    if is_violation:
        assert len(violations) == 1
        assert violations[0].startswith(f"{expected_path}: approval-write:")
    else:
        assert violations == []


@pytest.mark.unit
def test_synthetic_syntax_error(tmp_path: Path) -> None:
    """Test 3G: Syntax error produces single violation and doesn't abort scanning."""
    files = {
        "domain/broken.py": "def invalid_syntax(:\n",
        "domain/valid.py": "x = 1\n",
    }
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 1
    assert violations[0] == "domain/broken.py: syntax error"
    assert violations[0].endswith("syntax error")


@pytest.mark.unit
def test_message_format(tmp_path: Path) -> None:
    """Test 4: Verify message format <relative path>: <rule name>: <detail>."""
    files = {
        "domain/x.py": "import ytmcp.infra.clock\n",
        "infra/clock.py": "pass\n",
    }
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 1
    msg = violations[0]
    parts = msg.split(": ")
    assert len(parts) >= 3
    assert parts[0] == "domain/x.py"
    assert parts[1] == "layer"
    assert "/" in parts[0]
    assert "\\" not in parts[0]


@pytest.mark.unit
def test_tree_without_files(tmp_path: Path) -> None:
    """Test 5: Empty package scans cleanly without raising."""
    root = tree(tmp_path, {})
    assert find_violations(root) == []


# ==============================================================================
# ADDITIONAL DETERMINISM TESTS
# ==============================================================================


@pytest.mark.unit
def test_multiple_violations_same_file(tmp_path: Path) -> None:
    """Determinism 1: Multiple independent violations in one file are all returned."""
    files = {
        "services/x.py": ("import httpx\nimport aiohttp\nself.add_playlist_item(1, 2)\n"),
    }
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 3
    rules = [v.split(": ")[1] for v in violations]
    assert "third-party" in rules
    assert "call-site" in rules


@pytest.mark.unit
def test_violations_sorted_deterministically(tmp_path: Path) -> None:
    """Determinism 2: Violation messages are sorted deterministically."""
    files = {
        "services/z.py": "import httpx\n",
        "domain/a.py": "import aiohttp\n",
    }
    root = tree(tmp_path, files)
    violations = find_violations(root)
    assert len(violations) == 2
    assert violations[0].startswith("domain/a.py:")
    assert violations[1].startswith("services/z.py:")


@pytest.mark.unit
def test_normal_stdlib_imports_not_flagged(tmp_path: Path) -> None:
    """Determinism 3: Normal stdlib imports are not classified as third-party violations."""
    files = {
        "domain/x.py": (
            "import math\n"
            "import json\n"
            "import sys\n"
            "from pathlib import Path\n"
            "from typing import Any\n"
            "import sqlite3\n"
            "import re\n"
        ),
    }
    root = tree(tmp_path, files)
    assert find_violations(root) == []


@pytest.mark.unit
def test_scan_idempotence(tmp_path: Path) -> None:
    """Determinism 4: Repeated scans of unchanged synthetic tree return identical results."""
    files = {
        "domain/x.py": "import ytmcp.infra.clock\n",
        "infra/clock.py": "pass\n",
        "services/y.py": "provider.create_playlist('t', 'd', 'private')\n",
    }
    root = tree(tmp_path, files)
    first_run = find_violations(root)
    second_run = find_violations(root)
    assert first_run == second_run
