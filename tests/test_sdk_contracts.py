"""Executable SDK contract tests enforcing style, compatibility, public surface, and test safety."""

import ast
import inspect
import re
import tokenize
from pathlib import Path

import pytest

import diffio
from diffio import DiffioClient, RequestOptions, RestoreResult, errors, resources, types, webhooks

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src" / "diffio"
TESTS_DIR = ROOT / "tests"
PYPROJECT = ROOT / "pyproject.toml"
REQUIREMENTS = ROOT / "requirements.txt"

SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
NON_NETWORK_RESOURCE_METHODS = {("webhooks", "verify_signature")}


def _sdk_files():
    return sorted(SRC_DIR.glob("*.py"))


def _read_pyproject():
    text = PYPROJECT.read_text(encoding="utf-8")
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib is not None:
        return tomllib.loads(text)
    version_match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    deps_match = re.search(r'(?s)dependencies\s*=\s*\[(.*?)\]', text)
    deps = re.findall(r'"([^"]+)"', deps_match.group(1)) if deps_match else []
    return {
        "project": {
            "version": version_match.group(1) if version_match else None,
            "dependencies": deps,
        }
    }


def test_sdk_has_no_typing_or_annotations():
    violations = []
    for path in _sdk_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("typing", "typing_extensions"):
                        violations.append(f"{rel}:{node.lineno}: forbidden import '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                if node.module in ("typing", "typing_extensions"):
                    violations.append(f"{rel}:{node.lineno}: forbidden import from '{node.module}'")
                if node.module == "__future__" and any(a.name == "annotations" for a in node.names):
                    violations.append(f"{rel}:{node.lineno}: forbidden 'from __future__ import annotations'")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.returns is not None:
                    violations.append(f"{rel}:{node.lineno}: return type annotation on '{node.name}'")
                all_args = (
                    list(node.args.posonlyargs)
                    + list(node.args.args)
                    + list(node.args.kwonlyargs)
                )
                for arg in all_args:
                    if arg.annotation is not None:
                        violations.append(f"{rel}:{node.lineno}: type annotation on '{node.name}({arg.arg})'")
                if node.args.vararg is not None and node.args.vararg.annotation is not None:
                    violations.append(f"{rel}:{node.lineno}: vararg annotation on '{node.name}'")
                if node.args.kwarg is not None and node.args.kwarg.annotation is not None:
                    violations.append(f"{rel}:{node.lineno}: kwarg annotation on '{node.name}'")
            elif isinstance(node, ast.AnnAssign):
                violations.append(f"{rel}:{node.lineno}: variable type annotation")
    assert not violations, "SDK files must not use typing imports or type annotations:\n" + "\n".join(violations)


def test_sdk_parses_as_python_38():
    for path in _sdk_files():
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 8))


def test_four_space_indentation_and_no_tabs():
    violations = []
    for folder in (SRC_DIR, TESTS_DIR):
        for path in sorted(folder.glob("*.py")):
            rel = path.relative_to(ROOT)
            with path.open("rb") as handle:
                for token in tokenize.tokenize(handle.readline):
                    if token.type == tokenize.INDENT:
                        indent = token.string
                        if "\t" in indent or len(indent) % 4 != 0:
                            violations.append(f"{rel}:{token.start[0]}: invalid indent {indent!r}")
    assert not violations, "Use 4-space indentation without tabs:\n" + "\n".join(violations)


def test_api_objects_use_snake_case_wire_fields():
    violations = []
    for cls_name, cls in inspect.getmembers(types, inspect.isclass):
        if not issubclass(cls, types.ApiObject):
            continue
        for field in cls._fields:
            if not SNAKE_CASE_RE.match(field):
                violations.append(f"{cls_name}._fields contains non-snake_case field '{field}'")
        for nested_map_name, nested_map in (("_nested", cls._nested), ("_nested_lists", cls._nested_lists)):
            for key in nested_map:
                if not SNAKE_CASE_RE.match(key):
                    violations.append(f"{cls_name}.{nested_map_name} contains non-snake_case key '{key}'")
                if key not in cls._fields:
                    violations.append(f"{cls_name}.{nested_map_name} key '{key}' is missing from _fields")
    assert not violations, "\n".join(violations)


def test_public_methods_and_parameters_are_snake_case():
    violations = []
    client = DiffioClient("diffio_contract_test_key")

    targets = [
        ("DiffioClient", DiffioClient),
        ("RequestOptions", RequestOptions),
        ("RestoreResult", RestoreResult),
    ]
    for attr in sorted(dir(client)):
        if attr.startswith("_"):
            continue
        value = getattr(client, attr)
        if isinstance(value, resources._Resource):
            if not SNAKE_CASE_RE.match(attr):
                violations.append(f"DiffioClient.{attr} resource name is not snake_case")
            targets.append((f"DiffioClient.{attr}", type(value)))

    for label, cls in targets:
        for member_name, member in inspect.getmembers(cls, predicate=inspect.isfunction):
            if member_name.startswith("_") and member_name != "__init__":
                continue
            if member_name != "__init__" and not SNAKE_CASE_RE.match(member_name):
                violations.append(f"{label}.{member_name} method name is not snake_case")
            for param_name in inspect.signature(member).parameters:
                if param_name in ("self", "cls"):
                    continue
                if not SNAKE_CASE_RE.match(param_name):
                    violations.append(f"{label}.{member_name}({param_name}) parameter is not snake_case")

    for err_name, err_cls in inspect.getmembers(errors, inspect.isclass):
        if err_cls.__module__ != errors.__name__ or err_name.startswith("_"):
            continue
        for param_name in inspect.signature(err_cls.__init__).parameters:
            if param_name == "self":
                continue
            if not SNAKE_CASE_RE.match(param_name):
                violations.append(f"{err_name}.__init__({param_name}) parameter is not snake_case")

    for param_name in inspect.signature(webhooks.verify_webhook_signature).parameters:
        if not SNAKE_CASE_RE.match(param_name):
            violations.append(f"verify_webhook_signature({param_name}) parameter is not snake_case")

    assert not violations, "\n".join(violations)


def test_resource_methods_accept_request_options():
    client = DiffioClient("diffio_contract_test_key")
    missing = []
    for attr in sorted(dir(client)):
        if attr.startswith("_"):
            continue
        resource = getattr(client, attr)
        if not isinstance(resource, resources._Resource):
            continue
        for method_name, method in inspect.getmembers(resource, predicate=inspect.ismethod):
            if method_name.startswith("_") or (attr, method_name) in NON_NETWORK_RESOURCE_METHODS:
                continue
            params = inspect.signature(method).parameters
            opt = params.get("request_options")
            if opt is None or opt.kind is not inspect.Parameter.KEYWORD_ONLY:
                missing.append(f"client.{attr}.{method_name}")
    assert not missing, "Network resource methods must accept keyword-only request_options=None: " + ", ".join(missing)


def test_public_exports_match_package_surface():
    exported = list(diffio.__all__)
    assert len(exported) == len(set(exported)), "diffio.__all__ contains duplicates"
    assert exported == sorted(exported), "diffio.__all__ must stay sorted"
    for name in exported:
        assert hasattr(diffio, name), f"diffio.__all__ lists missing attribute '{name}'"

    public_types = {
        name
        for name, cls in inspect.getmembers(types, inspect.isclass)
        if cls.__module__ == types.__name__ and not name.startswith("_")
    }
    public_errors = {
        name
        for name, cls in inspect.getmembers(errors, inspect.isclass)
        if cls.__module__ == errors.__name__ and not name.startswith("_")
    }
    assert public_types <= set(exported), f"Unexported types: {sorted(public_types - set(exported))}"
    assert public_errors <= set(exported), f"Unexported errors: {sorted(public_errors - set(exported))}"


def test_package_metadata_version_and_dependencies_match():
    data = _read_pyproject()
    project = data["project"]
    assert project["version"] == diffio.__version__

    req_lines = [
        line.strip()
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert project["dependencies"] == req_lines
    assert len(project["dependencies"]) == 1 and project["dependencies"][0].startswith("httpx")


def test_unit_tests_cannot_make_real_network_requests():
    client = DiffioClient("diffio_contract_test_key")
    with pytest.raises(RuntimeError, match="Blocked real network request"):
        client.models.list()


def test_status_tuples_match_class_docstrings_and_generation_is_finished():
    for cls, statuses in (
        (types.Project, types.ProjectStatus),
        (types.Generation, types.GenerationStatus),
        (types.GenerationExport, types.ExportStatus),
    ):
        doc = cls.__doc__ or ""
        missing = [status for status in statuses if status not in doc]
        assert not missing, f"{cls.__name__}.__doc__ is missing status value(s): {missing}"

    for status in types.GenerationStatus:
        gen = types.Generation({"id": "g", "status": status})
        expected_finished = status not in ("queued", "processing")
        assert gen.is_finished is expected_finished, (
            f"Generation(status={status!r}).is_finished was {gen.is_finished}, expected {expected_finished}"
        )


def test_id_resource_methods_reject_blank_ids():
    client = DiffioClient("diffio_contract_test_key")
    blank_calls = [
        lambda blank: client.projects.get(blank),
        lambda blank: client.projects.delete(blank),
        lambda blank: client.projects.reopen_upload(blank),
        lambda blank: client.projects.complete_upload(blank),
        lambda blank: client.generations.list(blank),
        lambda blank: client.generations.create(blank, model="diffio-flash"),
        lambda blank: client.generations.get(blank, "gen_1"),
        lambda blank: client.generations.get("proj_1", blank),
        lambda blank: client.generations.media(blank, "gen_1"),
        lambda blank: client.generations.media("proj_1", blank),
        lambda blank: client.mix.get(blank, "gen_1"),
        lambda blank: client.mix.get("proj_1", blank),
        lambda blank: client.exports.get("proj_1", "gen_1", blank),
        lambda blank: client.transcripts.get(blank, "gen_1"),
        lambda blank: client.assistant.get_turn("proj_1", "gen_1", blank),
        lambda blank: client.shares.get(blank),
        lambda blank: client.shares.get_public(blank),
    ]
    for call in blank_calls:
        for blank in ("", "   ", None):
            with pytest.raises(ValueError):
                call(blank)


def test_fake_api_idempotency_enforces_end_user_scope_and_conflict():
    from diffio import DiffioApiError
    from fake_api import API, FakeDiffioApi

    fake = FakeDiffioApi(api_key="k")
    client = DiffioClient("k", base_url=API, http_client=fake.http_client())

    p1 = client.projects.create(file_name="a.mp3", end_user="user-1", idempotency_key="shared-key")
    p2 = client.projects.create(file_name="b.mp3", end_user="user-2", idempotency_key="shared-key")
    assert p1.id != p2.id

    g1 = client.generations.create(p1.id, model="diffio-flash", end_user="user-1", idempotency_key="gen-key")
    g1_replay = client.generations.create(p1.id, model="diffio-flash", end_user="user-1", idempotency_key="gen-key")
    assert g1_replay.id == g1.id

    with pytest.raises(DiffioApiError) as conflict:
        client.generations.create(p1.id, model="diffio-pro", end_user="user-1", idempotency_key="gen-key")
    assert (conflict.value.status, conflict.value.code) == (409, "idempotency_key_conflict")

