"""Milestone 3 acceptance tests: Architecture Intelligence (service and dependency map).

Every test that needs a feature Builder has not shipped yet is ``xfail(strict=True)``.
Builder removes the marker when the feature lands. A strict xfail that starts passing fails CI
on purpose, so the marker cannot be forgotten. Modules that do not exist yet are imported
inside the test functions, so collection never crashes.

Nothing here changes engine code. The answer key is
``tests/fixtures/qa_org/expected_architecture_m3.json`` and the fixture org is
``tests/fixtures/qa_org/build_architecture_m3.py`` (the milestone 1 and 2 org plus a few
overlay commits, fixed dates). The contracts below are proposals; see ``tests/TEST_PLAN.md``
(Milestone 3 section). Rename them once in ``CONTRACT`` and ``KINDS``.

Rules these tests enforce:

* Static parsing only. The map comes from ``pom.xml``, ``build.gradle``, Spring
  ``application-{env}.yml`` and git history. Ingestion may spawn ``git`` and nothing else, and
  the ``mvnw`` and ``gradlew`` tripwires in the fixture must never run.
* ``svc-vault`` is readable by group ``security`` only. ``qa-dev`` must not see it in nodes,
  edges (either direction), edge evidence, counts, descriptions, metadata, API bodies or exports.
  ``qa-security`` must see all of it.
* Config values are never stored. A literal secret in the same file as an edge must not appear
  anywhere, and must not stop the edge from being found.

Three tests at the top of the file (``test_answer_key_*`` and ``test_m3_builder_*``) check the
answer key and the fixture builder themselves. They need only git, they pass today, and they
carry no xfail marker.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pty
import re
import subprocess
import threading
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from tests.fixtures.qa_org.build_architecture_m3 import TRIPWIRE, build_architecture_m3_org
from tests.fixtures.qa_org.build_fixture_org import read_canary
from tests.integration.test_answer_key import (
    _assert_canary_absent,
    _resolve,
    _stored_text,
    ingest_qa_org,
)

from engineering_pulse.demo.run import git_access_grants
from engineering_pulse.ingestion.store import replace_access
from engineering_pulse.models import GraphEdge, GraphNode
from engineering_pulse.security.authz import principal_by_external_id

# ---------------------------------------------------------------------------
# Proposed contract names live here only, so a rename is a one-line change.
# ---------------------------------------------------------------------------
CONTRACT = {
    # Ingestion: reads the git mirrors under data_dir statically and writes the service map.
    # Signature: record_architecture(session, *, organization_id, project_id, data_dir) -> Any
    "ingest_module": "engineering_pulse.ingestion.architecture",
    "ingest_fn": "record_architecture",
    # Query: the access-filtered map for one principal. Same JSON as GET .../graph.
    # Signature: build_service_map(session, *, principal_id) -> dict
    "query_module": "engineering_pulse.analyzers.architecture",
    "query_fn": "build_service_map",
    "api_services": "/api/v1/architecture/services",
    "api_graph": "/api/v1/architecture/graph",
    "api_export": "/api/v1/architecture/export",
    # Detail for one service; ``{service_id}`` is a node id such as ``service:svc-orders``.
    "api_service_detail": "/api/v1/architecture/services/{service_id}",
    # Query parameter on graph and services that narrows the answer to one service id.
    "service_param": "service",
}
# Values for ``?format=`` on the export endpoint. Builder appends "backstage" or "structurizr"
# when those exports exist and every leak test below covers them automatically.
EXPORT_FORMATS = ("json",)
KINDS = {
    "service": "service",
    "library": "library",
    "depends_on_library": "DEPENDS_ON_LIBRARY",
    "calls_service": "CALLS_SERVICE",
    "co_changed": "CO_CHANGED_WITH",
}
# Graph body: {"nodes": [{"id", "kind", "name", "attributes"}],
#              "edges": [{"id", "kind", "source", "target", "environments", "attributes", "evidence"}],
#              "counts": {"services", "libraries", "edges"}}
# Services body: {"services": [{"id", "name", "repository", "library_count",
#                               "outbound_count", "inbound_count", "co_change_count"}]}
# Evidence item: {"type": "file", "repo", "path", "line"[, "environment"]}
#             or {"type": "commit", "repo", "sha"[, "subject"]}
# Service detail body: the /services item fields plus "edges": [edge, ...], every edge that touches the service
#   and that the caller may see (same edge shape and evidence as the graph).
# ``graph?service=<id>``: only edges that touch that service, and the nodes at their ends.
# ``services?service=<id>``: a list holding only that service.
# A service the caller cannot see answers exactly like one that does not exist: 404 with the same body.
# Node id is "service:<repo>" or "library:<group>:<artifact>". Edge ids are opaque.
# Edge attributes: DEPENDS_ON_LIBRARY has "version"; CO_CHANGED_WITH has "shared_jira_keys" and "weight".

# Paths come from this file, not from the engine's settings, so the self-checks need nothing from the engine.
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "qa_org"
KEY_PATH = FIXTURES / "expected_architecture_m3.json"
KEY: dict[str, Any] = json.loads(KEY_PATH.read_text(encoding="utf-8"))
M2_SOURCES = FIXTURES / "sources_m2.yaml"
VAULT = "svc-vault"
BUILD_TOOLS = {"mvn", "mvnw", "mvnw.cmd", "gradle", "gradlew", "gradlew.bat", "ant", "sbt", "bazel", "make"}

XFAIL_INGEST = pytest.mark.xfail(
    strict=True, reason="Milestone 3: architecture ingestion (service map from static parsing) not built yet"
)
XFAIL_ACL = pytest.mark.xfail(
    strict=True, reason="Milestone 3: access-filtered service map (no svc-vault for qa-dev) not built yet"
)
XFAIL_API = pytest.mark.xfail(strict=True, reason="Milestone 3: /api/v1/architecture/* endpoints not built yet")
XFAIL_SAFETY = pytest.mark.xfail(
    strict=True, reason="Milestone 3: architecture ingestion with the no-build guard not built yet"
)


# --------------------------------------------------------------------------- key helpers
def _edge_key(edge: dict[str, Any]) -> tuple[str, str, str]:
    return (str(edge["kind"]), str(edge["source"]), str(edge["target"]))


KEY_EDGES: dict[tuple[str, str, str], dict[str, Any]] = {_edge_key(e): e for e in KEY["edges"]}
KEY_EDGE_BY_ID: dict[str, dict[str, Any]] = {e["id"]: e for e in KEY["edges"]}


def _view_edges(principal: str) -> list[dict[str, Any]]:
    return [KEY_EDGE_BY_ID[edge_id] for edge_id in KEY["views"][principal]["edges"]]


def _of_kind(edges: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in edges if e["kind"] == KINDS[kind]]


# --------------------------------------------------------------------------- ingest helpers
def _ingest_org(session: Session, data_dir: Path) -> dict[str, Any]:
    """Ingest the milestone 3 org the way the milestone 2 tests do, narrowing svc-vault to ``security``."""
    ingested = ingest_qa_org(session, data_dir, sources_path=M2_SOURCES)
    sources = yaml.safe_load(M2_SOURCES.read_text(encoding="utf-8"))
    manifest = yaml.safe_load(_resolve(str(sources["git_access_manifest"])).read_text(encoding="utf-8"))
    grants: list[dict[str, Any]] = []
    for repo in sources["repositories"]:
        name = str(repo["name"])
        if name == VAULT:
            grants.append(
                {
                    "resource_type": "repository",
                    "resource_id": VAULT,
                    "group_name": f"git:{VAULT}:security",
                    "members": ["qa-security"],
                    "principal_external_id": None,
                }
            )
        else:
            grants.extend(git_access_grants(manifest, name))
    replace_access(session, source_type="git", grants=grants)
    return ingested


@pytest.fixture
def token_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the token store at tmp_path so tests never write the repo's data/ folder."""
    target = tmp_path / "pulse-data"
    monkeypatch.setenv("PULSE_DATA_DIR", str(target))
    return target


@pytest.fixture
def m3(session: Session, tmp_path: Path) -> dict[str, Any]:
    """The org is built and ingested here. Architecture ingestion is called inside each test, so a
    missing module makes the test xfail instead of erroring in setup."""
    checkout = tmp_path / "fixture-src"
    build_architecture_m3_org(checkout)
    ingested = _ingest_org(session, tmp_path)
    session.commit()
    ingested["session"] = session
    ingested["checkout"] = checkout
    return ingested


def _record_architecture(m3: dict[str, Any]) -> None:
    import importlib

    module = importlib.import_module(CONTRACT["ingest_module"])
    getattr(module, CONTRACT["ingest_fn"])(
        m3["session"],
        organization_id=m3["organization_id"],
        project_id=m3["project_id"],
        data_dir=m3["data_dir"],
    )
    m3["session"].commit()


def _service_map(session: Session, external_id: str) -> dict[str, Any]:
    import importlib

    principal = principal_by_external_id(session, external_id)
    assert principal is not None
    module = importlib.import_module(CONTRACT["query_module"])
    result = getattr(module, CONTRACT["query_fn"])(session, principal_id=principal.id)
    assert isinstance(result, dict)
    return result


def _ready(m3: dict[str, Any]) -> Session:
    _record_architecture(m3)
    return m3["session"]


# --------------------------------------------------------------------------- comparison helpers
def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


@cache
def _commit_shas(checkout: Path, repo: str) -> dict[str, str]:
    out = subprocess.run(
        ["git", "-C", str(checkout / repo), "log", "--format=%H%x09%s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {line.split("\t", 1)[1]: line.split("\t", 1)[0] for line in out.splitlines() if "\t" in line}


def _evidence_matches(item: dict[str, Any], wanted: dict[str, Any], checkout: Path) -> bool:
    if item.get("type") != wanted["type"] or item.get("repo") != wanted["repo"]:
        return False
    if wanted["type"] == "file":
        if item.get("path") != wanted["path"] or item.get("line") != wanted["line"]:
            return False
        return "environment" not in item or item["environment"] == wanted.get("environment")
    sha = _commit_shas(checkout, wanted["repo"]).get(wanted["subject"])
    given = str(item.get("sha") or "")
    return bool(sha) and len(given) >= 7 and str(sha).startswith(given)


def _assert_edge_matches(actual: dict[str, Any], wanted: dict[str, Any], checkout: Path) -> None:
    """Evidence must be exactly the key's set: nothing missing, nothing extra, no duplicates."""
    label = wanted["id"]
    evidence = list(actual.get("evidence") or [])
    assert evidence, f"{label}: edge has no evidence"
    for item in evidence:
        assert item.get("type") in {"file", "commit"}, f"{label}: unknown evidence type {item}"
    for needed in wanted["evidence"]:
        assert any(
            _evidence_matches(item, needed, checkout) for item in evidence
        ), f"{label}: missing evidence {needed}"
    for item in evidence:
        assert any(
            _evidence_matches(item, needed, checkout) for needed in wanted["evidence"]
        ), f"{label}: extra evidence not in the answer key: {item}"
    assert len(evidence) == len(wanted["evidence"]), f"{label}: duplicate evidence items"
    if "environments" in wanted:
        assert sorted(actual.get("environments") or []) == wanted["environments"], f"{label}: environments differ"
    attributes = actual.get("attributes") or {}
    for name, value in wanted.get("attributes", {}).items():
        if name == "build_file":
            continue
        assert attributes.get(name) == value, f"{label}: attribute {name} is {attributes.get(name)!r}, want {value!r}"


def _assert_view(actual: dict[str, Any], principal: str, checkout: Path) -> None:
    """The map for ``principal`` has exactly the key's nodes, edges, counts and evidence."""
    expected = KEY["views"][principal]
    node_ids = [str(n["id"]) for n in actual["nodes"]]
    assert len(node_ids) == len(set(node_ids)), f"{principal}: duplicate nodes {sorted(node_ids)}"
    assert sorted(node_ids) == sorted(expected["nodes"])
    keys = [_edge_key(e) for e in actual["edges"]]
    assert len(keys) == len(set(keys)), f"{principal}: duplicate edges"
    wanted_keys = sorted(_edge_key(KEY_EDGE_BY_ID[i]) for i in expected["edges"])
    assert sorted(keys) == wanted_keys
    assert actual["counts"] == expected["counts"], f"{principal}: counts {actual['counts']} != {expected['counts']}"
    for node in actual["nodes"]:
        assert node.get("name"), f"node without name: {node}"
        assert node["kind"] in {KINDS["service"], KINDS["library"]}
    for edge in actual["edges"]:
        _assert_edge_matches(edge, KEY_EDGES[_edge_key(edge)], checkout)


_VERSION_1_0_0 = re.compile(r"billing-client(?:\s*</artifactId>\s*<version\s*>|:|=|\W{1,6})\s*1\.0\.0(?![\w.])", re.I)


def _assert_no_canary(blob: str, where: str) -> None:
    secret = read_canary()
    assert secret not in blob and secret.removeprefix("EPCANARY-") not in blob, f"{where} leaks the planted secret"
    assert "EPCANARY-" not in blob, f"{where} leaks a canary marker"


def _assert_no_vault(value: Any, where: str) -> None:
    """Nothing qa-dev receives may mention svc-vault, anything vault, or the hidden billing-client 1.0.0."""
    blob = value if isinstance(value, str) else _dump(value)
    lowered = blob.lower()
    assert "vault" not in lowered, f"{where} mentions the restricted service"
    for hidden in ("upgrade plan", "NOTES.md"):
        assert hidden.lower() not in lowered, f"{where} leaks restricted commit or file '{hidden}'"
    assert not _VERSION_1_0_0.search(blob), f"{where} leaks billing-client 1.0.0"


def _expected_service_counts(principal: str) -> dict[str, dict[str, int]]:
    edges = _view_edges(principal)
    names = [n["name"] for n in KEY["nodes"] if n["kind"] == "service" and principal in n["visible_to"]]
    counts = {
        name: {"library_count": 0, "outbound_count": 0, "inbound_count": 0, "co_change_count": 0} for name in names
    }
    for edge in edges:
        src = edge["source"].removeprefix("service:")
        dst = edge["target"].removeprefix("service:")
        if edge["kind"] == KINDS["depends_on_library"]:
            counts[src]["library_count"] += 1
        elif edge["kind"] == KINDS["calls_service"]:
            counts[src]["outbound_count"] += 1
            counts[dst]["inbound_count"] += 1
        else:
            counts[src]["co_change_count"] += 1
            counts[dst]["co_change_count"] += 1
    return counts


# --------------------------------------------------------------------------- build guard
OS_EXEC = ("execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe")
OS_SPAWN = (
    "spawnl",
    "spawnle",
    "spawnlp",
    "spawnlpe",
    "spawnv",
    "spawnve",
    "spawnvp",
    "spawnvpe",
    "posix_spawn",
    "posix_spawnp",
)
OS_SHELL = ("system", "popen")
OS_FORK = ("fork", "forkpty")


def _first_path(args: tuple[Any, ...]) -> str:
    for value in args:
        if isinstance(value, str | bytes | os.PathLike):
            return Path(os.fsdecode(value)).name
    return ""


@contextmanager
def _only_git_may_run(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record every process the code tries to start. Anything other than ``git`` is a violation.

    Covered: ``subprocess`` (every call goes through ``Popen``), ``os.system``/``popen``, all ``os.exec*``,
    all ``os.spawn*`` and ``posix_spawn*``, ``os.fork``/``forkpty``, ``pty.spawn``/``fork``, and asyncio
    (``create_subprocess_exec``/``shell`` and the event loop's ``subprocess_exec``/``shell``). Only ``git``
    is let through, and only by ``Popen``, ``os.spawn*``/``posix_spawn*`` and ``create_subprocess_exec``.

    Violations are collected, not only raised, so code that swallows the exception still fails the test.
    ``from asyncio import create_subprocess_exec`` done before the guard starts is not caught here, but it ends
    in ``Popen``, which is.
    """
    violations: list[str] = []
    real_init = subprocess.Popen.__init__

    def record(label: str, exe: str, detail: str) -> None:
        violations.append(f"{label}: {detail}" + (" (build tool)" if exe in BUILD_TOOLS else ""))
        raise AssertionError(f"architecture ingestion must not start {detail!r} via {label}: only git may run")

    def guarded_init(self: Any, args: Any, *a: Any, **kw: Any) -> None:
        argv = [args] if isinstance(args, str | bytes | os.PathLike) else list(args)
        flat = " ".join(os.fsdecode(part) for part in argv)
        exe = Path(os.fsdecode(argv[0])).name if argv else ""
        if exe != "git" or kw.get("shell"):
            record("subprocess.Popen", exe, flat)
        real_init(self, args, *a, **kw)

    inside_git = threading.local()

    def os_wrapper(name: str, real: Any, allow_git: bool) -> Any:
        def wrapper(*a: Any, **kw: Any) -> Any:
            # ``os.spawn*`` is built on fork + exec in the os module; once the program is known to be git,
            # those two calls are let through for the duration of that one spawn.
            if getattr(inside_git, "on", False) and (name in OS_FORK or name in OS_EXEC):
                return real(*a, **kw)
            exe = _first_path(a)
            if allow_git and exe == "git":
                inside_git.on = True
                try:
                    return real(*a, **kw)
                finally:
                    inside_git.on = False
            record(f"os.{name}", exe, repr(a)[:200])

        return wrapper

    def async_wrapper(label: str, real: Any, allow_git: bool, program_index: int) -> Any:
        async def wrapper(*a: Any, **kw: Any) -> Any:
            program = a[program_index] if len(a) > program_index else ""
            exe = Path(os.fsdecode(program)).name if isinstance(program, str | bytes | os.PathLike) else ""
            if allow_git and exe == "git":
                return await real(*a, **kw)
            record(label, exe, repr(a)[:200])

        return wrapper

    def blocked_pty(label: str) -> Any:
        def wrapper(*a: Any, **kw: Any) -> Any:
            record(label, "", repr(a)[:200])

        return wrapper

    with monkeypatch.context() as patch:
        patch.setattr(subprocess.Popen, "__init__", guarded_init)
        for name in (*OS_EXEC, *OS_SHELL, *OS_FORK, *OS_SPAWN):
            if hasattr(os, name):
                patch.setattr(os, name, os_wrapper(name, getattr(os, name), allow_git=name in OS_SPAWN))
        patch.setattr(pty, "spawn", blocked_pty("pty.spawn"))
        patch.setattr(pty, "fork", blocked_pty("pty.fork"))
        for module in (asyncio, asyncio.subprocess):
            for kind in ("exec", "shell"):
                attr = f"create_subprocess_{kind}"
                patch.setattr(
                    module,
                    attr,
                    async_wrapper(f"asyncio.{attr}", getattr(module, attr), kind == "exec", 0),
                )
        loop_class = asyncio.base_events.BaseEventLoop
        for kind in ("exec", "shell"):
            attr = f"subprocess_{kind}"
            # (self, protocol_factory, program or cmd, ...): the program is at index 2
            patch.setattr(loop_class, attr, async_wrapper(f"loop.{attr}", getattr(loop_class, attr), kind == "exec", 2))
        yield violations


# =========================================================================== answer key self-checks
# These run today (git only, no database). They keep the key honest against the fixture.
def _flatten(node: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(node, dict):
        flat: dict[str, Any] = {}
        for name, value in node.items():
            flat.update(_flatten(value, f"{prefix}.{name}" if prefix else str(name)))
        return flat
    return {prefix: node}


def _reference_parse(org: Path) -> dict[str, dict[str, Any]]:
    """An independent, deliberately simple derivation of the map from the fixture repos.

    It does not share code with the engine. It uses ElementTree, a regex, yaml and ``git log``.
    """
    services = sorted(p.name for p in org.iterdir() if (p / ".git").is_dir())
    found: dict[str, dict[str, Any]] = {}
    keys_by_repo: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for service in services:
        repo = org / service
        deps: dict[str, tuple[str, str]] = {}
        pom = repo / "pom.xml"
        if pom.is_file():
            for dep in ET.parse(pom).getroot().iter("dependency"):
                group = (dep.findtext("groupId") or "").strip()
                artifact = (dep.findtext("artifactId") or "").strip()
                deps[f"{group}:{artifact}"] = ((dep.findtext("version") or "").strip(), "pom.xml")
        gradle = repo / "build.gradle"
        if gradle.is_file():
            for coord, version in re.findall(r"['\"]([\w.-]+:[\w.-]+):([\w.\-]+)['\"]", gradle.read_text("utf-8")):
                deps[coord] = (version, "build.gradle")
        for coord, (version, build_file) in deps.items():
            found[f"{KINDS['depends_on_library']}|service:{service}|library:{coord}"] = {
                "version": version,
                "files": {(service, build_file)},
            }
        for config in sorted((repo / "src/main/resources").glob("application-*.yml")):
            env = config.stem.removeprefix("application-")
            lines = config.read_text("utf-8").splitlines()
            for config_key, value in _flatten(yaml.safe_load(config.read_text("utf-8"))).items():
                match = re.match(r"^https?://([a-z0-9-]+)(?:\.[a-z0-9.-]+)?(?::\d+)?(?:/|$)", str(value))
                if not (config_key.endswith("base-url") and match and match.group(1) in services):
                    continue
                line = next(i for i, text_line in enumerate(lines, 1) if str(value) in text_line)
                edge = found.setdefault(
                    f"{KINDS['calls_service']}|service:{service}|service:{match.group(1)}",
                    {"environments": set(), "lines": set()},
                )
                edge["environments"].add(env)
                edge["lines"].add((service, f"src/main/resources/{config.name}", line))
        log = subprocess.run(
            ["git", "-C", str(repo), "log", "--format=%s"], capture_output=True, text=True, check=True
        ).stdout
        for subject in log.splitlines():
            for jira in re.findall(r"\b([A-Z][A-Z0-9]+-\d+)\b", subject):
                keys_by_repo[jira][service].add(subject)
    for jira, per_repo in keys_by_repo.items():
        names = sorted(per_repo)
        for i, first in enumerate(names):
            for second in names[i + 1 :]:
                found[f"{KINDS['co_changed']}|service:{first}|service:{second}"] = {
                    "keys": {jira},
                    "subjects": {(first, s) for s in per_repo[first]} | {(second, s) for s in per_repo[second]},
                }
    return found


def test_answer_key_matches_independent_parse_of_fixture_org(tmp_path: Path) -> None:
    """The key's edges, versions, environments, lines and commits equal an independent parse of the fixture."""
    org = build_architecture_m3_org(tmp_path / "org")
    reference = _reference_parse(org)
    assert sorted(reference) == sorted(
        f"{e['kind']}|{e['source']}|{e['target']}" for e in KEY["edges"]
    ), "key edge set differs from the fixture"
    for edge in KEY["edges"]:
        found = reference[f"{edge['kind']}|{edge['source']}|{edge['target']}"]
        if edge["kind"] == KINDS["depends_on_library"]:
            assert found["version"] == edge["attributes"]["version"], edge["id"]
            assert found["files"] == {(e["repo"], e["path"]) for e in edge["evidence"]}, edge["id"]
        elif edge["kind"] == KINDS["calls_service"]:
            assert sorted(found["environments"]) == edge["environments"], edge["id"]
            assert found["lines"] == {(e["repo"], e["path"], e["line"]) for e in edge["evidence"]}, edge["id"]
        else:
            assert sorted(found["keys"]) == edge["attributes"]["shared_jira_keys"], edge["id"]
            assert edge["attributes"]["weight"] == len(found["keys"])
            assert {(e["repo"], e["subject"]) for e in edge["evidence"]} <= found["subjects"], edge["id"]
    for edge in KEY["edges"]:
        for item in edge["evidence"]:
            if item["type"] == "file":
                line = (org / item["repo"] / item["path"]).read_text("utf-8").splitlines()[item["line"] - 1]
                assert item["match"] in line, f"{edge['id']}: line {item['line']} of {item['path']} is {line!r}"


def test_answer_key_views_follow_the_access_rule(tmp_path: Path) -> None:
    """qa-dev sees an edge only when both ends are visible, counts match, and the dev view names no vault."""
    nodes = {n["id"]: n for n in KEY["nodes"]}
    for principal in ("qa-dev", "qa-security"):
        view = KEY["views"][principal]
        assert set(view["nodes"]) == {i for i, n in nodes.items() if principal in n["visible_to"]}
        for edge in KEY["edges"]:
            both = all(principal in nodes[end]["visible_to"] for end in (edge["source"], edge["target"]))
            assert (edge["id"] in view["edges"]) == both, f"{principal} / {edge['id']}"
            assert (principal in edge["visible_to"]) == both, f"visible_to of {edge['id']}"
        assert view["counts"]["services"] == sum(i.startswith("service:") for i in view["nodes"])
        assert view["counts"]["libraries"] == sum(i.startswith("library:") for i in view["nodes"])
        assert view["counts"]["edges"] == len(view["edges"])
    dev = KEY["views"]["qa-dev"]
    assert f"service:{VAULT}" not in dev["nodes"]
    assert all(VAULT not in edge_id for edge_id in dev["edges"])
    for edge_id in dev["edges"]:
        _assert_no_vault(KEY_EDGE_BY_ID[edge_id], edge_id)
    assert dev["counts"] == {"services": 4, "libraries": 2, "edges": 11}
    assert KEY["views"]["qa-security"]["counts"] == {"services": 5, "libraries": 2, "edges": 16}
    secrets = {(s["repo"], s["path"], s["line"]) for s in KEY["secret_config_keys"]}
    for edge in KEY["edges"]:
        for item in edge["evidence"]:
            assert (item.get("repo"), item.get("path"), item.get("line")) not in secrets, "evidence cites a secret line"


def test_m3_builder_keeps_the_delete_guard_and_tripwires(tmp_path: Path) -> None:
    """The overlay builder reuses the milestone 1 guard and arms the build tripwires."""
    with pytest.raises(ValueError, match="git work tree"):
        build_architecture_m3_org(ROOT / ".fixture-org-m3")
    (tmp_path / "keep.txt").write_text("precious", encoding="utf-8")
    with pytest.raises(ValueError, match="marker"):
        build_architecture_m3_org(tmp_path)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "precious"
    org = build_architecture_m3_org(tmp_path / "org")
    assert (org / "svc-orders" / "mvnw").stat().st_mode & 0o100
    assert (org / "svc-payments" / "gradlew").stat().st_mode & 0o100
    assert not list(org.rglob(TRIPWIRE))
    assert read_canary() in (org / "svc-orders/src/main/resources/application-dev.yml").read_text("utf-8")


def test_spawn_guard_blocks_every_route_and_allows_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """The no-build guard itself: each spawn route is recorded and refused, and plain git still runs.

    Nothing here can start a program: blocked calls raise before anything runs, and every blocked
    command is a nonexistent absolute path under ``/nonexistent/ep-guard-probe/``. Basenames stay
    ``gradlew``, ``mvn`` and ``gradle`` so a missing hook is still classified as a non-git build tool.
    ``os.fork`` and ``os.forkpty`` are checked by identity, never called.
    """
    probe = Path("/nonexistent/ep-guard-probe")
    ghost = str(probe / "gradlew")
    assert not probe.exists(), "the probe directory must not exist on this machine"
    mvn = str(probe / "mvn")
    gradle = str(probe / "gradle")
    real_fork, real_forkpty = os.fork, os.forkpty
    loop = asyncio.new_event_loop()
    attempts: dict[str, Any] = {
        "Popen": lambda: subprocess.Popen([ghost]),
        "run": lambda: subprocess.run([mvn, "-v"], check=False),
        "run shell": lambda: subprocess.run(f"{gradle} build", shell=True, check=False),
        "os.system": lambda: os.system(f"{ghost} build"),
        "os.popen": lambda: os.popen(f"{mvn} -v"),
        "os.execl": lambda: os.execl(ghost, ghost),
        "os.execle": lambda: os.execle(ghost, ghost, {}),
        "os.execlp": lambda: os.execlp(ghost, ghost),
        "os.execlpe": lambda: os.execlpe(ghost, ghost, {}),
        "os.execv": lambda: os.execv(ghost, [ghost]),
        "os.execve": lambda: os.execve(ghost, [ghost], {}),
        "os.execvp": lambda: os.execvp(ghost, [ghost]),
        "os.execvpe": lambda: os.execvpe(ghost, [ghost], {}),
        "os.spawnl": lambda: os.spawnl(os.P_NOWAIT, ghost, ghost),
        "os.spawnle": lambda: os.spawnle(os.P_NOWAIT, ghost, ghost, {}),
        "os.spawnlp": lambda: os.spawnlp(os.P_NOWAIT, ghost, ghost),
        "os.spawnlpe": lambda: os.spawnlpe(os.P_NOWAIT, ghost, ghost, {}),
        "os.spawnv": lambda: os.spawnv(os.P_NOWAIT, ghost, [ghost]),
        "os.spawnve": lambda: os.spawnve(os.P_NOWAIT, ghost, [ghost], {}),
        "os.spawnvp": lambda: os.spawnvp(os.P_NOWAIT, ghost, [ghost]),
        "os.spawnvpe": lambda: os.spawnvpe(os.P_NOWAIT, ghost, [ghost], {}),
        "os.posix_spawn": lambda: os.posix_spawn(ghost, [ghost], {}),
        "os.posix_spawnp": lambda: os.posix_spawnp(ghost, [ghost], {}),
        "asyncio exec": lambda: asyncio.run(asyncio.create_subprocess_exec(ghost)),
        "asyncio shell": lambda: asyncio.run(asyncio.create_subprocess_shell(f"{ghost} build")),
        "asyncio.subprocess exec": lambda: asyncio.run(asyncio.subprocess.create_subprocess_exec(ghost)),
        "asyncio.subprocess shell": lambda: asyncio.run(asyncio.subprocess.create_subprocess_shell(f"{mvn} -v")),
        "loop.subprocess_exec": lambda: loop.run_until_complete(
            loop.subprocess_exec(asyncio.SubprocessProtocol, ghost)
        ),
        "loop.subprocess_shell": lambda: loop.run_until_complete(
            loop.subprocess_shell(asyncio.SubprocessProtocol, f"{ghost} build")
        ),
        "pty.spawn": lambda: pty.spawn([ghost]),
        "pty.fork": lambda: pty.fork(),
    }
    try:
        with _only_git_may_run(monkeypatch) as violations:
            assert subprocess.run(["git", "--version"], capture_output=True, check=False).returncode == 0
            assert os.spawnvp(os.P_WAIT, "git", ["git", "--version"]) == 0
            for name, attempt in attempts.items():
                with pytest.raises(AssertionError, match="only git may run"):
                    attempt()
                assert len(violations) >= 1, name
            assert os.fork is not real_fork and os.forkpty is not real_forkpty
            assert len(violations) == len(attempts), "each attempt must be recorded exactly once"
            assert any("(build tool)" in line for line in violations)
    finally:
        loop.close()
    assert os.fork is real_fork and os.forkpty is real_forkpty, "the guard must restore os.fork"


# =========================================================================== discovery
@XFAIL_INGEST
def test_service_nodes_discovered(m3: dict[str, Any]) -> None:
    """Each ingested repository is a service node. svc-legacy is a node with no edges but its library."""
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    services = {n["name"]: n for n in security["nodes"] if n["kind"] == KINDS["service"]}
    assert sorted(services) == ["svc-legacy", "svc-notify", "svc-orders", "svc-payments", "svc-vault"]
    libraries = sorted(n["name"] for n in security["nodes"] if n["kind"] == KINDS["library"])
    assert libraries == ["com.acme:billing-client", "com.acme:shared-lib"]
    assert all(n["id"].startswith(("service:", "library:")) for n in security["nodes"])
    legacy = [e for e in security["edges"] if "service:svc-legacy" in (e["source"], e["target"])]
    assert [_edge_key(e) for e in legacy] == [
        (KINDS["depends_on_library"], "service:svc-legacy", "library:com.acme:shared-lib")
    ]
    dev = _service_map(session, "qa-dev")
    assert sorted(n["name"] for n in dev["nodes"] if n["kind"] == KINDS["service"]) == [
        "svc-legacy",
        "svc-notify",
        "svc-orders",
        "svc-payments",
    ]


# =========================================================================== edges
@XFAIL_INGEST
def test_library_edges_from_maven_and_gradle_with_evidence(m3: dict[str, Any]) -> None:
    """DEPENDS_ON_LIBRARY from pom.xml (orders, notify, legacy, vault) and build.gradle (payments), with line evidence."""
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    actual = {_edge_key(e): e for e in _of_kind(security["edges"], "depends_on_library")}
    wanted = _of_kind(KEY["edges"], "depends_on_library")
    assert len(wanted) == 8
    assert sorted(actual) == sorted(_edge_key(e) for e in wanted)
    for edge in wanted:
        _assert_edge_matches(actual[_edge_key(edge)], edge, m3["checkout"])
    gradle = actual[(KINDS["depends_on_library"], "service:svc-payments", "library:com.acme:billing-client")]
    assert gradle["attributes"]["version"] == "1.1.0"
    assert any(item.get("path") == "build.gradle" for item in gradle["evidence"])
    shared = actual[(KINDS["depends_on_library"], "service:svc-payments", "library:com.acme:shared-lib")]
    assert shared["attributes"]["version"] == "2.4.0"
    assert any(item.get("path") == "pom.xml" for item in shared["evidence"])


@XFAIL_INGEST
def test_service_to_service_edges_from_config_with_evidence(m3: dict[str, Any]) -> None:
    """CALLS_SERVICE from ``*.base-url`` in application-{env}.yml: one edge per pair, every environment, file and line."""
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    actual = {_edge_key(e): e for e in _of_kind(security["edges"], "calls_service")}
    wanted = _of_kind(KEY["edges"], "calls_service")
    assert len(wanted) == 5
    assert sorted(actual) == sorted(_edge_key(e) for e in wanted)
    for edge in wanted:
        _assert_edge_matches(actual[_edge_key(edge)], edge, m3["checkout"])
    assert actual[(KINDS["calls_service"], "service:svc-payments", "service:svc-notify")]["environments"] == [
        "dev",
        "prod",
        "staging",
    ]
    for edge in actual.values():
        assert edge["source"] != edge["target"]


@XFAIL_INGEST
def test_external_urls_do_not_become_service_edges(m3: dict[str, Any]) -> None:
    """``*.gateway.fixture.invalid`` and ``notify.endpoint`` hosts are external. They add no node and no edge.

    Rule (see TEST_PLAN): an edge needs a ``*base-url`` key whose host's first DNS label is a known repo name.
    """
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    external_hosts = {urlparse(url).hostname for url in KEY["ignored_config_urls"]}
    assert external_hosts and None not in external_hosts
    for edge in _of_kind(security["edges"], "calls_service"):
        assert edge["source"].startswith("service:svc-") and edge["target"].startswith("service:svc-")
    for host in external_hosts:
        assert host not in _dump(security["nodes"]), f"external host {host} became a node"
        assert host not in _dump(_of_kind(security["edges"], "calls_service")), f"external host {host} became an edge"
    for url in KEY["ignored_config_urls"]:
        assert url not in _dump(security)


@XFAIL_INGEST
def test_co_change_edges_from_shared_jira_key_in_git_history(m3: dict[str, Any]) -> None:
    """CO_CHANGED_WITH links repos whose commits share a Jira key. ENG-201 touches notify, orders and vault.

    ENG-100 (orders only) and ENG-202 (payments only) link nothing. svc-payments and svc-legacy have no
    co-change edge. Each edge cites a commit in both repos.
    """
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    actual = {_edge_key(e): e for e in _of_kind(security["edges"], "co_changed")}
    wanted = _of_kind(KEY["edges"], "co_changed")
    assert sorted(actual) == sorted(_edge_key(e) for e in wanted)
    assert len(wanted) == 3
    for edge in wanted:
        _assert_edge_matches(actual[_edge_key(edge)], edge, m3["checkout"])
        assert edge["source"] < edge["target"]
    touched = {end for e in actual.values() for end in (e["source"], e["target"])}
    assert "service:svc-payments" not in touched and "service:svc-legacy" not in touched
    dev = _service_map(session, "qa-dev")
    assert [_edge_key(e) for e in _of_kind(dev["edges"], "co_changed")] == [
        (KINDS["co_changed"], "service:svc-notify", "service:svc-orders")
    ]


@XFAIL_INGEST
def test_config_edges_do_not_leak_secret_values(m3: dict[str, Any], tmp_path: Path) -> None:
    """svc-orders application-dev.yml holds a literal EPCANARY secret next to its edges.

    The edges are still found, the secret line is never cited, and the canary appears in no map, count,
    description, export, stored row or report.
    """
    session = _ready(m3)
    secret_line = next(s["line"] for s in KEY["secret_config_keys"] if s["literal_secret"])
    for principal in ("qa-dev", "qa-security"):
        service_map = _service_map(session, principal)
        edge = next(
            e for e in service_map["edges"] if e["target"] == "service:svc-payments" and e["source"].endswith("orders")
        )
        assert "dev" in edge["environments"]
        assert all(item.get("line") != secret_line for item in edge["evidence"] if item.get("type") == "file")
        blob = _dump(service_map)
        _assert_no_canary(blob, f"{principal} map")
    rows = session.execute(text("SELECT natural_key || label || attributes::text FROM graph_nodes")).all()
    edges = session.execute(text("SELECT kind || provenance || coalesce(source_revision, '') FROM graph_edges")).all()
    _assert_canary_absent("\n".join(str(row[0]) for row in [*rows, *edges]))
    _assert_canary_absent(_stored_text(session, tmp_path))


# =========================================================================== access
@XFAIL_ACL
def test_qa_dev_map_omits_restricted_service_everywhere(m3: dict[str, Any]) -> None:
    """qa-dev: no svc-vault node, no edge to or from it, no vault evidence, counts and library versions without it.

    Edges between two allowed services stay. svc-payments counts one caller (orders), not two.
    """
    session = _ready(m3)
    _service_map(session, "qa-security")  # a prior privileged read must not warm anything qa-dev can reuse
    dev = _service_map(session, "qa-dev")
    _assert_view(dev, "qa-dev", m3["checkout"])
    _assert_no_vault(dev, "qa-dev map")
    for edge in dev["edges"]:
        assert f"service:{VAULT}" not in (edge["source"], edge["target"])
        _assert_no_vault(edge.get("evidence"), f"evidence of {edge['id']}")
        _assert_no_vault(edge.get("attributes"), f"attributes of {edge['id']}")
    for node in dev["nodes"]:
        _assert_no_vault(node.get("attributes"), f"attributes of {node['id']}")
        _assert_no_vault(node.get("name"), f"name of {node['id']}")
    assert dev["counts"] == {"services": 4, "libraries": 2, "edges": 11}
    # Allowed-to-allowed edges that sit next to restricted ones are kept.
    assert (KINDS["calls_service"], "service:svc-orders", "service:svc-payments") in {
        _edge_key(e) for e in dev["edges"]
    }
    counts = _expected_service_counts("qa-dev")
    assert counts["svc-payments"]["inbound_count"] == 1
    assert counts["svc-orders"]["outbound_count"] == 2
    assert counts["svc-notify"]["co_change_count"] == 1


@XFAIL_ACL
def test_qa_security_sees_restricted_service_and_all_its_edges(m3: dict[str, Any]) -> None:
    """qa-security sees svc-vault, its library edge (1.0.0), both service edges (either direction) and co-change edges."""
    session = _ready(m3)
    security = _service_map(session, "qa-security")
    _assert_view(security, "qa-security", m3["checkout"])
    keys = {_edge_key(e) for e in security["edges"]}
    assert (KINDS["calls_service"], "service:svc-orders", f"service:{VAULT}") in keys
    assert (KINDS["calls_service"], f"service:{VAULT}", "service:svc-payments") in keys
    assert (KINDS["depends_on_library"], f"service:{VAULT}", "library:com.acme:billing-client") in keys
    assert (KINDS["co_changed"], "service:svc-notify", f"service:{VAULT}") in keys
    assert (KINDS["co_changed"], "service:svc-orders", f"service:{VAULT}") in keys
    vault_edge = next(
        e for e in security["edges"] if e["source"] == f"service:{VAULT}" and e["kind"] == KINDS["depends_on_library"]
    )
    assert vault_edge["attributes"]["version"] == "1.0.0"
    assert security["counts"] == {"services": 5, "libraries": 2, "edges": 16}


@XFAIL_ACL
def test_revoking_security_grant_hides_restricted_service_on_next_query(m3: dict[str, Any]) -> None:
    """Access is checked per query, not per ingest: removing qa-security's grant hides svc-vault from it too."""
    session = _ready(m3)
    assert f"service:{VAULT}" in {n["id"] for n in _service_map(session, "qa-security")["nodes"]}
    session.execute(text("DELETE FROM access_entries WHERE resource_id = :repo"), {"repo": VAULT})
    session.commit()
    after = _service_map(session, "qa-security")
    _assert_no_vault(after, "qa-security map after revoke")
    assert after["counts"] == KEY["views"]["qa-dev"]["counts"]


# =========================================================================== idempotency, determinism
@XFAIL_INGEST
def test_reingest_is_idempotent_and_output_is_deterministic(m3: dict[str, Any], tmp_path: Path) -> None:
    """Re-ingesting the org and re-recording the architecture adds no node, no edge, no evidence; output is stable."""
    session = _ready(m3)
    before = {p: _service_map(session, p) for p in ("qa-dev", "qa-security")}
    node_rows = session.scalar(select(func.count()).select_from(GraphNode))
    edge_rows = session.scalar(select(func.count()).select_from(GraphEdge))
    _ingest_org(session, tmp_path)
    session.commit()
    _record_architecture(m3)
    _record_architecture(m3)
    after = {p: _service_map(session, p) for p in ("qa-dev", "qa-security")}
    assert session.scalar(select(func.count()).select_from(GraphNode)) == node_rows
    assert session.scalar(select(func.count()).select_from(GraphEdge)) == edge_rows
    for principal in before:
        _assert_view(after[principal], principal, m3["checkout"])
        assert _dump(after[principal]["counts"]) == _dump(before[principal]["counts"])
        assert _dump(after[principal]) == _dump(before[principal]), f"{principal}: output changed on re-ingest"
        assert _dump(_service_map(session, principal)) == _dump(after[principal]), "output is not deterministic"


# =========================================================================== build safety
@XFAIL_SAFETY
def test_architecture_ingestion_runs_no_build_subprocess(m3: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-ingesting the org and building the map may spawn git only, never mvn, mvnw, gradle or gradlew.

    The fixture's ``mvnw`` and ``gradlew`` write BUILD_RAN if anything executes them.
    """
    session = m3["session"]
    checkout: Path = m3["checkout"]
    assert (checkout / "svc-orders" / "mvnw").is_file() and (checkout / "svc-payments" / "gradlew").is_file()
    with _only_git_may_run(monkeypatch) as violations:
        _ingest_org(session, m3["data_dir"])
        session.commit()
        _record_architecture(m3)
        _service_map(session, "qa-dev")
    assert violations == [], f"non-git processes were spawned: {violations}"
    assert not list(checkout.rglob(TRIPWIRE)), "a build wrapper was executed"
    assert _service_map(session, "qa-security")["counts"]["edges"] == 16, "the map must still be built"


# =========================================================================== API
def _client_and_headers(external_id: str) -> tuple[Any, dict[str, str]]:
    try:
        from fastapi.testclient import TestClient

        from engineering_pulse.api.app import app
        from engineering_pulse.security.session_token import issue_session_token
    except Exception as exc:  # pragma: no cover - collection must still succeed
        pytest.fail(f"API test helpers failed to import: {exc}")
    return TestClient(app), {"Authorization": f"Bearer {issue_session_token(external_id)}"}


def _get_json(client: Any, path: str, headers: dict[str, str], **params: str) -> tuple[Any, Any]:
    response = client.get(path, headers=headers, params=params or None)
    assert response.status_code == 200, f"{path} returned {response.status_code}: {response.text}"
    return response, response.json()


@XFAIL_API
def test_api_qa_dev_architecture_is_non_empty_and_leak_free(m3: dict[str, Any], token_dir: Path) -> None:
    """GET services, graph and every export format as qa-dev: 200, non-empty, no vault, correct counts.

    qa-security is read first so a cache or a shared response cannot leak to qa-dev.
    """
    _ready(m3)
    client, security_headers = _client_and_headers("qa-security")
    _get_json(client, CONTRACT["api_graph"], security_headers)
    _, dev_headers = _client_and_headers("qa-dev")

    response, graph = _get_json(client, CONTRACT["api_graph"], dev_headers)
    assert graph["nodes"] and graph["edges"], "qa-dev must get a non-empty map"
    _assert_view(graph, "qa-dev", m3["checkout"])
    _assert_no_vault(response.text, "GET graph body")
    _assert_no_vault(dict(response.headers), "GET graph headers")

    response, listing = _get_json(client, CONTRACT["api_services"], dev_headers)
    _assert_no_vault(response.text, "GET services body")
    by_name = {item["name"]: item for item in listing["services"]}
    expected = _expected_service_counts("qa-dev")
    assert sorted(by_name) == sorted(expected)
    for name, counts in expected.items():
        assert by_name[name]["id"] == f"service:{name}"
        assert by_name[name]["repository"] == name
        for field, value in counts.items():
            assert by_name[name][field] == value, f"{name}.{field}"

    for fmt in EXPORT_FORMATS:
        response = client.get(CONTRACT["api_export"], headers=dev_headers, params={"format": fmt})
        assert response.status_code == 200, f"export {fmt}: {response.status_code}"
        assert response.text.strip(), f"export {fmt} is empty"
        _assert_no_vault(response.text, f"export {fmt}")
        assert "svc-orders" in response.text
        _assert_no_canary(response.text, f"export {fmt}")


@XFAIL_API
def test_api_qa_security_architecture_includes_restricted_service(m3: dict[str, Any], token_dir: Path) -> None:
    """The same endpoints as qa-security return svc-vault, its edges and the full counts, in every export."""
    _ready(m3)
    client, headers = _client_and_headers("qa-security")
    _, graph = _get_json(client, CONTRACT["api_graph"], headers)
    _assert_view(graph, "qa-security", m3["checkout"])
    _, listing = _get_json(client, CONTRACT["api_services"], headers)
    by_name = {item["name"]: item for item in listing["services"]}
    expected = _expected_service_counts("qa-security")
    assert sorted(by_name) == sorted(expected)
    assert by_name[VAULT]["outbound_count"] == 1 and by_name[VAULT]["library_count"] == 1
    assert by_name["svc-payments"]["inbound_count"] == 2
    for fmt in EXPORT_FORMATS:
        response = client.get(CONTRACT["api_export"], headers=headers, params={"format": fmt})
        assert response.status_code == 200
        assert VAULT in response.text
        _assert_no_canary(response.text, f"export {fmt}")


_MAP_MARKERS = ("svc-", "service:", "library:", "billing-client", "shared-lib", '"nodes"', '"edges"', '"services"')


def _assert_no_map_content(response: Any, where: str) -> None:
    for marker in _MAP_MARKERS:
        assert marker not in response.text, f"{where}: body contains map content ({marker!r}): {response.text[:200]}"


def _architecture_paths() -> list[str]:
    detail = CONTRACT["api_service_detail"].format(service_id="service:svc-orders")
    return [CONTRACT["api_services"], CONTRACT["api_graph"], CONTRACT["api_export"], detail]


@XFAIL_API
def test_api_requires_a_session_token(m3: dict[str, Any], token_dir: Path) -> None:
    """No token, a forged principal header, a garbage bearer or a leaked token hash never returns map content.

    The leaked hash is the SHA-256 of a valid token and every 64-hex value found in ``session-tokens.json``.
    Each must answer 401 on every architecture endpoint (services, graph, export, service detail).
    """
    _ready(m3)
    client, headers = _client_and_headers("qa-dev")
    token = headers["Authorization"].split(" ", 1)[1]
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    store = token_dir / "session-tokens.json"
    stored = set(re.findall(r"\b[0-9a-f]{64}\b", store.read_text(encoding="utf-8"))) if store.is_file() else set()
    bearers = {"garbage": "not-a-real-token", "hex-garbage": "a" * 64, "leaked sha256 of a valid token": digest}
    bearers.update({f"stored hash {i}": value for i, value in enumerate(sorted(stored))})
    for path in _architecture_paths():
        params = {"format": EXPORT_FORMATS[0]}
        anonymous = client.get(path, params=params)
        forged = client.get(path, headers={"X-Pulse-Principal": "qa-security"}, params=params)
        for label, response in (("no token", anonymous), ("principal header only", forged)):
            assert response.status_code == 401, f"{path} with {label}: {response.status_code}"
            _assert_no_map_content(response, f"{path} with {label}")
        for label, value in bearers.items():
            response = client.get(path, headers={"Authorization": f"Bearer {value}"}, params=params)
            assert response.status_code == 401, f"{path} with bearer {label}: {response.status_code}"
            _assert_no_map_content(response, f"{path} with bearer {label}")
    bad = client.get(CONTRACT["api_export"], headers=headers, params={"format": "not-a-format"})
    assert bad.status_code in {400, 404, 422}
    _assert_no_vault(bad.text, "export with unknown format")


def _incident_edges(principal: str, service_id: str) -> list[dict[str, Any]]:
    return [e for e in _view_edges(principal) if service_id in (e["source"], e["target"])]


def _assert_edges_exact(actual: list[dict[str, Any]], wanted: list[dict[str, Any]], checkout: Path, where: str) -> None:
    keys = [_edge_key(e) for e in actual]
    assert len(keys) == len(set(keys)), f"{where}: duplicate edges"
    assert sorted(keys) == sorted(_edge_key(e) for e in wanted), f"{where}: edge set differs from the key"
    for edge in actual:
        _assert_edge_matches(edge, KEY_EDGES[_edge_key(edge)], checkout)


@XFAIL_API
def test_api_hidden_service_is_404_and_indistinguishable_from_missing(m3: dict[str, Any], token_dir: Path) -> None:
    """A service the caller cannot see answers like one that does not exist: 404, same body, never 403.

    Checked on the detail route, on ``graph?service=`` and on ``services?service=``. qa-security gets 200 for
    svc-vault. qa-dev gets 200 for svc-orders with no vault edge. Counts and edges follow the answer key.
    """
    _ready(m3)
    client, security = _client_and_headers("qa-security")
    _, dev = _client_and_headers("qa-dev")
    param = CONTRACT["service_param"]
    hidden, missing, visible = f"service:{VAULT}", "service:svc-does-not-exist", "service:svc-orders"

    def probes(service_id: str) -> dict[str, tuple[str, dict[str, str] | None]]:
        return {
            "detail": (CONTRACT["api_service_detail"].format(service_id=service_id), None),
            "graph": (CONTRACT["api_graph"], {param: service_id}),
            "services": (CONTRACT["api_services"], {param: service_id}),
        }

    for name in probes(hidden):
        hidden_path, hidden_params = probes(hidden)[name]
        missing_path, missing_params = probes(missing)[name]
        for who, headers in (("qa-dev", dev),):
            gone = client.get(missing_path, headers=headers, params=missing_params)
            denied = client.get(hidden_path, headers=headers, params=hidden_params)
            assert gone.status_code == 404, f"{name}: a missing id must be 404, got {gone.status_code}"
            assert denied.status_code == 404, f"{name} as {who}: a hidden service must be 404, got {denied.status_code}"
            assert denied.headers["content-type"] == gone.headers["content-type"], f"{name}: content types differ"
            assert sorted(denied.headers) == sorted(gone.headers), f"{name}: response headers differ"
            assert (
                denied.json() == gone.json()
            ), f"{name}: hidden and missing bodies differ ({denied.text!r} vs {gone.text!r}); do not echo the id"
            _assert_no_vault(denied.text, f"{name} 404 body")
            _assert_no_vault(dict(denied.headers), f"{name} 404 headers")

    # qa-security: the restricted service exists.
    security_counts = _expected_service_counts("qa-security")[VAULT]
    path, _ = probes(hidden)["detail"]
    response = client.get(path, headers=security)
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["id"] == hidden and detail["name"] == VAULT and detail["repository"] == VAULT
    for field, value in security_counts.items():
        assert detail[field] == value, f"svc-vault detail {field}"
    _assert_edges_exact(detail["edges"], _incident_edges("qa-security", hidden), m3["checkout"], "svc-vault detail")
    graph_path, graph_params = probes(hidden)["graph"]
    response = client.get(graph_path, headers=security, params=graph_params)
    assert response.status_code == 200, response.text
    _assert_edges_exact(response.json()["edges"], _incident_edges("qa-security", hidden), m3["checkout"], "graph")
    services_path, services_params = probes(hidden)["services"]
    response = client.get(services_path, headers=security, params=services_params)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["services"]] == [hidden]

    # qa-dev: an allowed service next to restricted ones is 200 and omits every vault edge.
    dev_counts = _expected_service_counts("qa-dev")["svc-orders"]
    path, _ = probes(visible)["detail"]
    response = client.get(path, headers=dev)
    assert response.status_code == 200, response.text
    _assert_no_vault(response.text, "qa-dev svc-orders detail")
    detail = response.json()
    assert detail["id"] == visible and detail["repository"] == "svc-orders"
    for field, value in dev_counts.items():
        assert detail[field] == value, f"svc-orders detail {field}"
    _assert_edges_exact(detail["edges"], _incident_edges("qa-dev", visible), m3["checkout"], "svc-orders detail")
    graph_path, graph_params = probes(visible)["graph"]
    response = client.get(graph_path, headers=dev, params=graph_params)
    assert response.status_code == 200, response.text
    _assert_no_vault(response.text, "qa-dev graph?service=svc-orders")
    body = response.json()
    _assert_edges_exact(body["edges"], _incident_edges("qa-dev", visible), m3["checkout"], "graph?service")
    ends = {end for e in body["edges"] for end in (e["source"], e["target"])}
    assert {n["id"] for n in body["nodes"]} == ends
    services_path, services_params = probes(visible)["services"]
    response = client.get(services_path, headers=dev, params=services_params)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["services"]] == [visible]
