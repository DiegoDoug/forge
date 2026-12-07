"""Static checks over app/mcp/**, not runtime behavior tests.

AC20 (08_ACCEPTANCE.md): no MCP tool handler may reach data via a raw ORM
call - every tool must go through a services/* function. Also confirms the
Secrets/Crypto/Settings import boundary (01_SPEC.md SS2) holds for the real,
complete set of tool modules, not just the Milestone 1 auth/server files
already covered by IMPLEMENT.md's Milestone 1 execution rules.

Broadened per the Milestone 2 Agentic Review (MINOR finding): the original
check used a narrow regex (only session.get/execute) and a non-recursive
glob (only app/mcp/tools/*.py, would miss a future subdirectory such as
Milestone 4's planned app/mcp/resources.py). Now scans every .py file under
app/mcp/ recursively and checks for the full set of common SQLAlchemy
AsyncSession data-access methods, not just two of them."""

from __future__ import annotations

import ast
import re
from collections import deque
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
MCP_DIR = APP_DIR / "mcp"

# The full set of AsyncSession methods that reach the database directly -
# any of these called on a variable named `session` inside app/mcp/**
# (outside the one legitimate exception below) is an ORM bypass; AC20
# requires every data access to go through a services/* function instead.
_ORM_BYPASS_RE = re.compile(r"\bsession\.(get|execute|scalar|scalars|exec|delete|merge|refresh)\s*\(")

# Files that legitimately touch the ORM/session because their entire job is
# session plumbing, not domain data access - excluded from the ORM-bypass
# scan by design, not by oversight.
_SESSION_PLUMBING_FILES = {"_common.py"}


def _all_mcp_py_files() -> list[Path]:
    return sorted(MCP_DIR.rglob("*.py"))


def test_no_mcp_module_calls_the_orm_directly():
    offenders = []
    for path in _all_mcp_py_files():
        if path.name in _SESSION_PLUMBING_FILES:
            continue
        text = path.read_text(encoding="utf-8")
        for match in _ORM_BYPASS_RE.finditer(text):
            offenders.append(f"{path.relative_to(MCP_DIR)}: {match.group(0)!r}")
    assert not offenders, f"ORM bypass found (AC20) - every tool must call a services/* function instead: {offenders}"


def test_every_tool_module_has_a_register_function():
    for path in (MCP_DIR / "tools").glob("*.py"):
        if path.name.startswith("_"):
            continue
        text = path.read_text(encoding="utf-8")
        assert "def register(server" in text, f"{path.name} is missing the register(server) convention"


def test_session_plumbing_exception_list_matches_reality():
    """Guards the exception list itself from silently growing stale - every
    file named in _SESSION_PLUMBING_FILES must actually exist, and this test
    documents why each one is there."""
    for name in _SESSION_PLUMBING_FILES:
        path = MCP_DIR / "tools" / name
        assert path.is_file(), f"{name} is listed as a session-plumbing exception but doesn't exist at {path}"


# ------------------------------------------------------ vault isolation (D12)
#
# Invariant 7 as amended by eng review D12 (and D10 test 3): no code an MCP
# client can reach may touch the vault key, except through the Agent
# Sessions broker. The check is an import graph built with `ast` over app/,
# lazy (function-level) imports included, walked transitively from every
# module under app/mcp. A text search of app/mcp alone missed the real path
# (app/mcp -> projects.service -> model_playground.runs -> credentials ->
# get_vault_crypto), which is why this replaced it.

# The vault primitives: the key holder, and the module that decrypts the
# model-playground provider keys with it.
_VAULT_NAMES = {"app.core.security": {"get_vault_crypto", "VaultCrypto"}}
_VAULT_MODULES = {"app.services.model_playground.credentials"}
# The vault's owner: never walked into; only the broker may import it, and
# only the broker may name its one export for agents.
_VAULT_OWNER = "app.services.secrets"
_BROKER = "app.services.agent_sessions"
_BROKER_ENTRY = "decrypt_for_broker"
# 01_SPEC.md SS2: app/mcp itself never imports these services directly.
_MCP_DIRECT_FORBIDDEN = ("app.services.secrets", "app.services.crypto", "app.services.settings")


def _module_sources(root: Path = APP_DIR) -> dict[str, tuple[str, bool]]:
    """Every module under app/: dotted name -> (source, is_package)."""
    sources = {}
    for path in root.rglob("*.py"):
        parts = list(path.relative_to(root.parent).with_suffix("").parts)
        is_package = parts[-1] == "__init__"
        if is_package:
            parts = parts[:-1]
        sources[".".join(parts)] = (path.read_text(encoding="utf-8"), is_package)
    return sources


def _imports(module: str, source: str, is_package: bool) -> list[tuple[str, str | None, int]]:
    """(base module, imported name or None, line) for every import statement
    anywhere in the module, including those inside functions."""
    package = module if is_package else module.rpartition(".")[0]
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((alias.name, None, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                anchor = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                base = ".".join(anchor + ([base] if base else []))
            found.extend((base, alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in (
            "import_module",
            "__import__",
        ):
            found.append(("<dynamic import>", None, node.lineno))
    return found


def _targets(base: str, name: str | None, sources) -> list[str]:
    """The app modules an import loads: `from a import b` loads a, and a.b
    when b is a submodule."""
    out = [base] if base in sources else []
    if name and f"{base}.{name}" in sources:
        out.append(f"{base}.{name}")
    return out


def _isolation_violations(sources) -> list[str]:
    roots = [m for m in sources if m == "app.mcp" or m.startswith("app.mcp.")]
    parent: dict[str, str | None] = {m: None for m in roots}
    queue = deque(roots)
    violations = []

    def chain(module: str) -> str:
        links = [module]
        while parent[links[-1]] is not None:
            links.append(parent[links[-1]])
        return " <- ".join(links)

    while queue:
        module = queue.popleft()
        source, is_package = sources[module]
        in_broker = module == _BROKER or module.startswith(_BROKER + ".")
        for base, name, line in _imports(module, source, is_package):
            where = f"{module}:{line} ({chain(module)})"
            if base == "<dynamic import>":
                violations.append(f"{where}: dynamic import can't be checked")
                continue
            if base in _VAULT_NAMES and (name in _VAULT_NAMES[base] or name == "*"):
                violations.append(f"{where}: imports vault primitive {base}.{name}")
            if name is None and base in _VAULT_NAMES:
                violations.append(f"{where}: imports {base} whole; import only the names it needs")
            for target in _targets(base, name, sources) or [base]:
                if target in _VAULT_MODULES:
                    violations.append(f"{where}: imports {target}")
                owner = target == _VAULT_OWNER or target.startswith(_VAULT_OWNER + ".")
                if owner and not in_broker:
                    violations.append(f"{where}: imports {target}; only {_BROKER} may reach the vault owner")
                if module in roots and target.startswith(_MCP_DIRECT_FORBIDDEN):
                    violations.append(f"{where}: app/mcp imports {target} directly (01_SPEC.md SS2)")
                if target in sources and not owner and target not in parent:
                    parent[target] = module
                    queue.append(target)
            if name == _BROKER_ENTRY and not in_broker:
                violations.append(f"{where}: only {_BROKER} may import {_BROKER_ENTRY}")
    return violations


def test_vault_is_unreachable_from_mcp_except_through_the_broker():
    violations = _isolation_violations(_module_sources())
    assert not violations, "Vault isolation (Invariant 7, D12) broken:\n" + "\n".join(violations)


def test_the_broker_really_is_the_one_way_in():
    """Guards the guard: the walker must see the broker's own path to the
    vault owner, or an exemption could be hiding a broken traversal."""
    sources = _module_sources()
    reached = _isolation_violations({**sources, "app.mcp.planted": ("from app.services.agent_sessions import service\n", False)})
    assert not reached, "importing the broker from app/mcp is the allowed path"
    broker_imports = [
        (base, name) for base, name, _ in _imports(f"{_BROKER}.service", *sources[f"{_BROKER}.service"])
    ]
    assert any(base.startswith(_VAULT_OWNER) for base, _ in broker_imports), (
        "the broker no longer imports the vault owner; update this test's model of the path"
    )


def _planted(**modules: str) -> dict[str, tuple[str, bool]]:
    return {**_module_sources(), **{name: (source, False) for name, source in modules.items()}}


def test_guard_catches_a_planted_direct_vault_import():
    violations = _isolation_violations(
        _planted(**{"app.mcp.tools.planted": "from app.core.security import get_vault_crypto\n"})
    )
    assert any("app.mcp.tools.planted" in v and "get_vault_crypto" in v for v in violations), violations


def test_guard_catches_a_planted_transitive_lazy_vault_import():
    violations = _isolation_violations(
        _planted(
            **{
                "app.mcp.tools.planted": "from app.services import planted_helper\n",
                "app.services.planted_helper": (
                    "def later():\n    from app.services.model_playground.credentials import resolve\n    return resolve\n"
                ),
            }
        )
    )
    assert any(
        "app.services.planted_helper" in v and "credentials" in v and "app.mcp.tools.planted" in v for v in violations
    ), violations


def test_guard_catches_the_vault_owner_reached_around_the_broker():
    violations = _isolation_violations(
        _planted(
            **{
                "app.mcp.tools.planted": "from app.services import planted_helper\n",
                "app.services.planted_helper": "from app.services.secrets.service import decrypt_for_broker\n",
            }
        )
    )
    assert any("only app.services.agent_sessions may reach the vault owner" in v for v in violations), violations
    assert any("only app.services.agent_sessions may import decrypt_for_broker" in v for v in violations), violations


def test_guard_catches_the_old_projects_to_playground_path():
    """The path D12 found: projects.service importing model_playground.runs."""
    sources = _module_sources()
    source, is_package = sources["app.services.projects.service"]
    violations = _isolation_violations(
        {
            **sources,
            "app.services.projects.service": (source + "\nfrom app.services.model_playground import runs\n", is_package),
        }
    )
    assert any("app.services.model_playground.credentials" in v for v in violations), violations


# ------------------------------------------- app-wide broker boundary -------
#
# The walk above starts at app/mcp. These rules hold for every module under
# app/, reachable from MCP or not, so a new path can't be opened elsewhere
# and wired to MCP later:
# - the broker's private modules are imported only inside the broker;
# - decrypt_for_broker is named (imported or used as an attribute) only by
#   the broker and the module that defines it;
# - the broker takes nothing but decrypt_for_broker from the vault owner's
#   service module.

_BROKER_PRIVATE_PREFIX = _BROKER + "._"
_VAULT_OWNER_SERVICE = _VAULT_OWNER + ".service"


def _app_wide_violations(sources) -> list[str]:
    violations = []
    for module, (source, is_package) in sources.items():
        in_broker = module == _BROKER or module.startswith(_BROKER + ".")
        for base, name, line in _imports(module, source, is_package):
            for target in _targets(base, name, sources) or [base]:
                if target.startswith(_BROKER_PRIVATE_PREFIX) and not in_broker:
                    violations.append(f"{module}:{line}: imports the broker's private {target}")
            if in_broker and base == _VAULT_OWNER_SERVICE and name != _BROKER_ENTRY:
                violations.append(
                    f"{module}:{line}: the broker imports {base}.{name}; only {_BROKER_ENTRY} is its way in"
                )
            if in_broker and base == _VAULT_OWNER and name in (None, "service", "*"):
                violations.append(f"{module}:{line}: the broker imports {base} whole; import {_BROKER_ENTRY} only")
        if in_broker or module == _VAULT_OWNER_SERVICE:
            continue
        for node in ast.walk(ast.parse(source)):
            named = (isinstance(node, ast.Attribute) and node.attr == _BROKER_ENTRY) or (
                isinstance(node, ast.Name) and node.id == _BROKER_ENTRY
            )
            if named:
                violations.append(f"{module}:{node.lineno}: uses {_BROKER_ENTRY} outside {_BROKER}")
    return violations


def test_the_broker_boundary_holds_across_all_of_app():
    violations = _app_wide_violations(_module_sources())
    assert not violations, "Broker boundary broken:\n" + "\n".join(violations)


def test_app_wide_guard_catches_a_private_broker_module_imported_elsewhere():
    violations = _app_wide_violations(
        _planted(**{"app.services.planted": "def f():\n    from app.services.agent_sessions import _http\n"})
    )
    assert any("app.services.planted" in v and "_http" in v for v in violations), violations


def test_app_wide_guard_catches_decrypt_for_broker_used_through_the_module():
    violations = _app_wide_violations(
        _planted(
            **{
                "app.api.planted": (
                    "from app.services.secrets import service as secrets\n"
                    "async def leak(db, sid):\n    return await secrets.decrypt_for_broker(db, sid)\n"
                )
            }
        )
    )
    assert any("app.api.planted" in v and "decrypt_for_broker" in v for v in violations), violations


def test_app_wide_guard_catches_the_broker_taking_more_from_the_vault_owner():
    violations = _app_wide_violations(
        _planted(**{"app.services.agent_sessions.planted": "from app.services.secrets.service import get_secret\n"})
    )
    assert any("only decrypt_for_broker is its way in" in v for v in violations), violations
