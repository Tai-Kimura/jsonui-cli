"""Scaffold mock definition files from OpenAPI specs, and report drift (--check).

Layout::

    <mockDir>/<tag-slug>/<operationId>.mock.json             hand-written
    <mockDir>/generated/<tag-slug>/<operationId>.mock.json   generated

`generated/` is a pure function of the swagger: it is wiped and rewritten on
every `mock generate`, so a contract change shows up as a regeneration rather
than as a hand-merge, and the directory can be gitignored — what a repository
owes is the input (the swagger), not 188 placeholder bodies.

Anything outside `generated/` is hand-written and is never touched. `mock
serve` reads both and lets the hand-written side win, scenario by scenario:
a hand-written file carries only the scenarios its tests drive, and the
routine `error_403` / `empty` variants come from the generated side.

--check reports adds/removes/schema drift without writing. Findings on the
generated side are warnings (regenerating fixes them); findings on the
hand-written side are errors (a person has to decide).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .openapi import OpenApiDoc, Operation, number_bounds, schema_bound, slugify


def _write_whole(target: Path, text: str) -> None:
    """The whole text or nothing: written beside target under a temporary name, then put in its place. A mock
    written straight into its file was left half written when the writing failed part way (ticket 2026-10-23-jsonui-
    test-mock-generate-yaml-traceback: an unquoted YAML date stopped json.dump at its key)."""
    import os
    import tempfile

    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        try:   # the mode the file had, or the one a plain write gives (mkstemp's is 0600)
            mode = os.stat(target).st_mode & 0o777
        except FileNotFoundError:
            mask = os.umask(0)
            os.umask(mask)
            mode = 0o666 & ~mask
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
from .scope import PathScope


def mock_relpath(op: Operation) -> str:
    """Relative path (from mockDir) a freshly scaffolded mock is written to.

    A *naming convention*, not an identity. Files are matched by their
    `source` route — see `route_key` — because that is what the server routes
    on, and a project is free to name them however it likes.
    """
    return f"{slugify(op.tag)}/{op.operation_id}.mock.json"


#: Subdirectory of mockDir that `mock generate` owns outright.
GENERATED_DIR = "generated"

#: Filename of the editor schema every generated mock points `$schema` at.
#: A relative sibling is the one spelling an editor resolves with no project
#: configuration: the schema's `$id` is an identifier, not a fetchable address
#: (nothing serves it), and a repo-relative path would depend on where the
#: mockDir sits. Dot-prefixed because it is tool output living among authored
#: files.
EDITOR_SCHEMA_FILENAME = ".mock.schema.json"

#: Name the same schema ships under inside the package.
_BUNDLED_SCHEMA = "mock.schema.json"

#: The one spelling a mock's `$schema` may use. A copy is placed in *every*
#: directory that holds mocks, so the schema is always a sibling — which makes
#: `../.mock.schema.json` a reference to a file that is never written there.
#: Both spellings resolved to nothing while no copy existed anywhere, so the
#: split was invisible until the copies landed.
EDITOR_SCHEMA_REF = f"./{EDITOR_SCHEMA_FILENAME}"


def editor_schema_text() -> str:
    """The packaged editor schema, read the way `static/panel.html` is read.

    `static/*` ships as package-data (pyproject), so this resolves from a
    wheel or an editable install regardless of cwd. It is not read to
    validate anything — validation is the Python constants in
    `validation/mock.py` — so a broken install must degrade, never fail.
    """
    from importlib.resources import files
    return (files("jsonui_test_cli") / "static" / _BUNDLED_SCHEMA).read_text("utf-8")


def place_editor_schema(mock_dir: Path) -> list[str]:
    """Write the editor schema into every directory that holds mock files.

    Each mock says `"$schema": "./.mock.schema.json"`, so the copy has to sit
    beside the file naming it — at whatever depth, generated and hand-written
    alike. Placing one per directory is what keeps that single spelling true
    without the mock files having to know how deep they are, and without the
    generator computing `../..` chains.

    Returns the paths actually written (an unchanged copy is left alone, so a
    re-run reports nothing and touches no mtimes).
    """
    written: list[str] = []
    text = editor_schema_text()
    for directory in sorted({p.parent for p in mock_dir.rglob("*.mock.json")}):
        target = directory / EDITOR_SCHEMA_FILENAME
        try:
            if target.read_text(encoding="utf-8") == text:
                continue
        except (OSError, UnicodeDecodeError):
            pass
        _write_whole(target, text)
        written.append(str(target.relative_to(mock_dir)))
    return written


def editor_schema_drift(mock_dir: Path):
    """How many editor-schema copies are behind, and which way they are wrong.

    `place_editor_schema` is called from `mock generate` (twice, below) and
    from `validate` — but only when validate finds generated mocks missing
    or stale and rebuilds them (the rebuild goes through the same update
    path). Measured on the day this shipped: one face's red-check deleted a
    generated mock, the rebuild refreshed 36 copies, and the face then
    reported the notice's stale count as wrong. A project that neither
    generates nor triggers a rebuild keeps the copy it was first given.

    THE TWO DIRECTIONS ARE NOT EQUALLY BAD, so they are counted apart.

    A copy that allows a key the CLI has since dropped only lets an author
    write something the CLI answers with one warning and exit 0. A copy that
    LACKS a key the CLI has since added is worse: the copies declare
    `additionalProperties: false`, so the editor marks a correctly written
    declaration invalid — and an author whose editor is red has a reason to
    delete a line that was right. Measured across every consumer on one
    machine the day this landed: 162 copies, 0 fresh, and 64 of them missing
    `skipRequestValidation`, which had shipped one version earlier.

    Returns (total, stale, missing_a_shipped_key). Silent — never raises —
    because this runs inside a summary line: a project with no mocks, an
    unreadable copy, or a copy that is not JSON must not fail the gate that
    was reporting on something else.
    """
    if mock_dir is None:
        return (0, 0, 0)
    try:
        text = editor_schema_text()
        shipped = set(json.loads(text)["properties"]["scenarios"]
                      ["additionalProperties"]["properties"])
    except Exception:
        return (0, 0, 0)
    # ONLY COPIES WITH A READER. Each mock names its copy via
    # `"$schema": "./.mock.schema.json"`, so a copy in a directory holding
    # no mocks has no reader and the harm this function reports — an editor
    # showing a correct declaration as invalid — cannot occur there. Three
    # faces independently hit the other reading on day one: an orphan copy
    # left behind by an old cleanup (deleting `*.mock.json` does not take
    # the hidden schema along) sat in a directory `mock generate` never
    # visits, so the note it produced could never be cleared by the remedy
    # the note itself named. Counting it answered "is this directory still
    # needed?" with a predicate built for "will an editor mislead here?" —
    # two different questions through one test.
    #
    # This also matches the WRITER's denominator (place_editor_schema walks
    # directories holding *.mock.json), so the remedy line below is true for
    # every copy this counts. The window that remains: a hand-written mock
    # placed in such a directory without running generate briefly gives the
    # old copy a reader — an operational shape, judged too weak to widen the
    # denominator for; the prose names the hand instead.
    total = stale = missing = 0
    try:
        copies = sorted(
            copy for copy in Path(mock_dir).rglob(EDITOR_SCHEMA_FILENAME)
            if any(copy.parent.glob("*.mock.json")))
    except OSError:
        return (0, 0, 0)
    for copy in copies:
        total += 1
        try:
            found = copy.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            stale += 1
            continue
        if found == text:
            continue
        stale += 1
        try:
            keys = set(json.loads(found)["properties"]["scenarios"]
                       ["additionalProperties"]["properties"])
        except Exception:
            # Unparseable or differently shaped: it cannot be honouring the
            # shipped vocabulary, so it counts on the side that misleads.
            missing += 1
            continue
        if shipped - keys:
            missing += 1
    return (total, stale, missing)


def is_generated(rel) -> bool:
    """True for a path inside the generated tree (relative to mockDir)."""
    return Path(rel).parts[:1] == (GENERATED_DIR,)


def normalize_path_key(path: str) -> str:
    """Positional path normalization: /users/{user_id} -> /users/{}
    and trailing-slash insensitivity.

    A path template's variable *names* are not part of the URL it matches, and
    OpenAPI forbids two paths that differ only in them — so the name is
    documentation, and two spellings of one route have to compare equal.

    This is not a new rule: `builtin:openapi-diff` has paired doc-side and
    impl-side operations this way from the start
    (`jsonui_doc_cli/check/openapi_normalize.py`). The two tools are
    distributed independently and cannot import each other, so this is a
    second implementation of one decision — `test_normalize_path_key_parity`
    is what keeps it from becoming a second decision.
    """
    normalized = "/".join(
        "{}" if seg.startswith("{") and seg.endswith("}") else seg
        for seg in (path or "").split("/")
    )
    if len(normalized) > 1 and normalized.endswith("/"):
        normalized = normalized[:-1]
    return normalized


def route_match_order(path: str) -> tuple:
    """The order routes are tried in: fully static paths first, then by path.

    `mock serve` answers a request with the first route whose pattern matches
    it, and the generated branch tests record a call under the first route
    that matches — so both have to try routes in ONE order, or a call to
    `/items/export` is served by the export mock and recorded as a fetch of
    an item called "export" (or the reverse). This is that order, for both.
    """
    return ("{" in (path or ""), path or "")


def route_key(method, path) -> tuple:
    """The identity of a mock: the route it serves.

    `mock serve` resolves a request by `source.method` + `source.path` and
    only falls back to the filename for a display id. The checker used to
    identify mocks by filename instead, so a project that names its files
    after the path rather than the operationId had every mock reported as
    both MISSING and ORPHAN — and the body comparison, which only runs on
    files matched to an operation, never executed at all.

    Matched on the normalized path for the same reason: renaming a path
    variable in the swagger (an edit that changes no HTTP contract) detached
    every hand-written mock on that route, and a detached mock is not
    reported as wrong — it is reported as ORPHAN and its body stops being
    checked at all.
    """
    return ((method or "GET").upper(), normalize_path_key(path or "/"))


def read_route(path: Path) -> tuple | None:
    """`route_key` of a mock file, or None when it is unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    src = data.get("source") or {}
    return route_key(src.get("method"), src.get("path"))


# NOTE: there deliberately is no route->single-file index helper anymore.
# A route can hold two files under the overlay model, so every consumer of
# "the mock for this route" has to say WHICH view it wants (hand-written
# only, generated only, or the serve-time union) — a one-file collapse
# answers by directory sort order, which produced four separate shadowing
# defects before it was removed.


def build_mock_definition(doc: OpenApiDoc, op: Operation) -> dict:
    """Build a fresh mock definition (all scenarios) for one operation."""
    media, content_type = doc.success_media(op)
    success_code = _first_success_code(op)

    default_scenario: dict = {"status": success_code}
    if content_type and content_type != "application/json":
        # Non-JSON success response (PDF/CSV/ZIP/...): author supplies a file.
        default_scenario["contentType"] = content_type
        default_scenario["bodyFile"] = None
    elif media is not None and (media.get("schema") is not None
                                or doc.media_example(media)[0]):
        default_scenario["body"] = doc.body_for_media(media)
    elif content_type is None and success_code == 204:
        pass  # no body
    else:
        default_scenario["body"] = {}

    headers = _scenario_headers(doc, op, success_code)
    if headers:
        default_scenario["headers"] = headers
    scenarios: dict = {"default": default_scenario}

    # An empty variant helps test empty-state UI when the body is a collection: drawn from the schema as an empty
    # result (OpenApiDoc.empty_for_schema), never from the default's body — that one is the example's since 2.3.20,
    # and emptying its array alone left its counts and flags as they were. With no schema, only a body that is an
    # array has an empty form ([]).
    schema = media.get("schema") if media is not None and content_type == "application/json" else None
    if schema is not None:
        if doc.has_top_level_array(schema):
            scenarios["empty"] = {"status": success_code, "body": doc.empty_for_schema(schema)}
    elif isinstance(default_scenario.get("body"), list):
        scenarios["empty"] = {"status": success_code, "body": []}

    # Synthesize error scenarios from declared 4xx/5xx responses.
    for code in doc.error_codes(op):
        err_media, err_ct = _response_media(op, code)
        scen = {"status": int(code)}
        if err_ct == "application/json" and (
                err_media.get("schema") is not None
                or doc.media_example(err_media)[0]):
            scen["body"] = doc.body_for_media(err_media)
        else:
            scen["body"] = {"detail": f"HTTP {code}"}
        headers = _scenario_headers(doc, op, code)
        if headers:
            scen["headers"] = headers
        scenarios[f"error_{code}"] = scen

    return {
        "$schema": EDITOR_SCHEMA_REF,
        "source": {
            "swagger": doc.source_path,
            "operationId": op.operation_id,
            "method": op.method,
            "path": op.path,
        },
        "activeScenario": "default",
        "scenarios": scenarios,
    }


def _first_success_code(op: Operation) -> int:
    for code in sorted(op.responses.keys()):
        if code.startswith("2"):
            return int(code)
    return 200


def _response_obj(op: Operation, code) -> dict:
    """The response object declared for one status code, or the `default`
    response, which OpenAPI allows in place of an explicit code ({} for none)."""
    resp = op.responses.get(str(code))
    if resp is None:
        resp = op.responses.get("default")
    return resp if isinstance(resp, dict) else {}


def _scenario_headers(doc: OpenApiDoc, op: Operation, code) -> dict:
    """The `headers` a generated scenario serves for one status code: each
    header the response declares that has a value (OpenApiDoc.header_value) —
    every required one, an optional one only with an example. Strings, as a
    response sends them (ticket
    2026-10-24-jsonui-test-mock-scenario-cannot-set-response-headers)."""
    out = {}
    for name, header in doc.response_headers(_response_obj(op, code)).items():
        found, value = doc.header_value(header, required=header.get("required") is True)
        if found:
            out[name] = value
    return out


def _response_media(op: Operation, code):
    """(media_type_object, content_type) for one declared status code, or
    (None, None).

    Falls back to the `default` response, which OpenAPI allows in place of an
    explicit code.
    """
    resp = _response_obj(op, code)
    content = resp.get("content") or {}
    if "application/json" in content:
        return content["application/json"] or {}, "application/json"
    if content:
        ctype = next(iter(content.keys()))
        return content[ctype] or {}, ctype
    return None, None


def _response_schema(op: Operation, code):
    """(schema, content_type) for one declared status code, or (None, None)."""
    media, ctype = _response_media(op, code)
    return (media.get("schema") if media is not None else None), ctype


@dataclass
class GenerateReport:
    created: list[str]     # written into generated/
    #: hand-written mocks that overlay a generated route. The route is still
    #: generated — the generated side supplies the routine scenarios the
    #: hand-written file deliberately omits (the serve-side overlay model).
    #: Until 1.7.21 this was `skipped` and the route was NOT generated; that
    #: branch only ever ran on a fresh clone, because the detection feeding
    #: it was shadowed by the previous run's generated tree — two defects
    #: cancelling into the correct behaviour.
    overlaid: list[str]
    warnings: list[str]
    #: routes the project's path scope excludes — not scaffolded
    out_of_scope: list[str] = field(default_factory=list)
    #: editor schema copies written this run (see `place_editor_schema`)
    schemas: list[str] = field(default_factory=list)


def _clear_generated(gen_root: Path) -> None:
    """Empty the generated tree, leaving anything that is not a mock alone."""
    if not gen_root.is_dir():
        return
    for path in gen_root.rglob("*.mock.json"):
        path.unlink()
    # The placed editor schemas go with them: they are tool output, they are
    # rewritten right after, and leaving one behind would keep a tag directory
    # that no longer has any mocks from ever being pruned.
    for path in gen_root.rglob(EDITOR_SCHEMA_FILENAME):
        path.unlink()
    # Prune the directories that emptied out, deepest first.
    for path in sorted(gen_root.rglob("*"), key=lambda p: -len(p.parts)):
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()


def generate(
    swagger_paths: list[str],
    mock_dir: str | Path,
    check: bool = False,
    strict: bool = False,
    scope: PathScope | None = None,
) -> GenerateReport | "CheckReport":
    """Regenerate `<mockDir>/generated/`, or (check=True) diff without writing.

    Deterministic: the same swagger and the same tool version produce the same
    bytes, which is what lets `generated/` be gitignored and rebuilt on a
    fresh clone rather than committed.

    `scope` narrows the swagger to the endpoints the project declares it
    consumes. Endpoints outside it are neither scaffolded nor counted as
    missing: a shared swagger's other realms are not this project's debt.
    """
    mock_dir = Path(mock_dir)
    scope = scope or PathScope()
    if check:
        return _check(swagger_paths, mock_dir, strict=strict, scope=scope)

    created: list[str] = []
    overlaid: list[str] = []
    warnings: list[str] = []
    out_of_scope: list[str] = []
    # Hand-written mocks are recognised by the route they serve, not by
    # filename, so a project's own naming keeps working. Collected directly,
    # skipping generated/ file by file: `index_existing` collapses to one
    # entry per route LAST-WINS, and `generated/...` sorts after most tag
    # directories, so the previous run's generated copy shadowed the
    # hand-written entry out of the index before the filter could keep it —
    # detection read 0 hand-written mocks on every run but the first.
    hand_written: dict = {}
    if mock_dir.exists():
        for hw_path in sorted(mock_dir.rglob("*.mock.json")):
            rel = str(hw_path.relative_to(mock_dir))
            if is_generated(rel):
                continue
            hw_key = read_route(hw_path)
            if hw_key is not None:
                hand_written[hw_key] = rel

    gen_root = mock_dir / GENERATED_DIR
    _clear_generated(gen_root)
    # The report names generated/ as the output tree even when zero routes
    # are in scope (a new sub-project whose API face is not in the shared
    # swagger yet is a legitimate state, not an error). Create it
    # unconditionally so `mock serve` can start — deferring the mkdir to
    # the first file write left serve's "run 'mock generate' first" hint
    # pointing at a command that had just exited 0 without changing
    # anything, a loop with no exit.
    gen_root.mkdir(parents=True, exist_ok=True)

    for swagger in swagger_paths:
        doc = OpenApiDoc.load(swagger)
        if not doc.is_api_spec():
            warnings.append(f"{swagger}: no paths (DB-model spec?) — skipped")
            continue
        for op in doc.operations():
            if not scope.covers(op.path):
                out_of_scope.append(f"{op.method} {op.path}")
                continue
            if op.id_was_synthesized:
                warnings.append(
                    f"{op.method} {op.path}: missing operationId -> synthesized '{op.operation_id}'"
                )
            covered = hand_written.get(route_key(op.method, op.path))
            if covered is not None:
                # Overlaid, not skipped: the generated side is still written.
                # It supplies the routine scenarios (`empty` / `error_*` /
                # the current `default` body) that a thin hand-written
                # overlay deliberately omits — serve reads generated first
                # and lets the hand-written file win per scenario name.
                # Suppressing generation here left the route with only the
                # scenarios its tests drive, which contradicts the model.
                overlaid.append(covered)
            rel = f"{GENERATED_DIR}/{mock_relpath(op)}"
            target = mock_dir / rel
            definition = build_mock_definition(doc, op)
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_whole(target, json.dumps(definition, ensure_ascii=False, indent=2) + "\n")
            created.append(rel)

    schemas = _place_editor_schema_quietly(mock_dir, warnings)
    return GenerateReport(created=created, overlaid=overlaid, warnings=warnings,
                          out_of_scope=sorted(out_of_scope), schemas=schemas)


def _place_editor_schema_quietly(mock_dir: Path, warnings: list) -> list:
    """Place the editor schema, downgrading any failure to a warning.

    The schema is an authoring aid; the mocks it sits next to are the work.
    A packaging fault or a read-only tree must not fail a generation that
    otherwise succeeded — it must say so and leave the mocks in place.
    """
    try:
        return place_editor_schema(mock_dir)
    except (FileNotFoundError, ModuleNotFoundError, OSError) as exc:
        warnings.append(
            f"editor schema not placed ({exc}) — the mocks are fine, but the "
            f"`$schema` line in them will not resolve in an editor")
        return []


@dataclass
class UpdateReport:
    updated: list[str]    # files whose default scenario or source changed
    unchanged: list[str]
    skipped: list[str]    # in swagger, no mock file — `generate` creates those
    #: `rel -> [added paths]`, so the caller can say what it actually did.
    added: dict = field(default_factory=dict)
    #: Findings a merge cannot fix — wrong types, undeclared fields.
    needs_review: list = field(default_factory=list)
    #: `rel -> [scenario names]` this run would actually change the BODY of.
    #:
    #: Narrower than `updated`, on purpose. `updated` also holds files whose
    #: only change was the `source` route, and the merge only ever touches
    #: `default` — so `updated` cannot answer "will running this close that
    #: finding?", which is the question `--check` has to answer before it
    #: prints `--update-default` as the remedy. Answered here, by the merge
    #: itself, rather than re-derived from the kind of drift: a second
    #: implementation of "what a merge can decide" diverges silently the day
    #: this one's policy changes.
    repaired: dict = field(default_factory=dict)
    #: editor schema copies written this run (see `place_editor_schema`)
    schemas: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def add_missing_required(doc: OpenApiDoc, schema, body, path: str = "",
                         _depth: int = 0, keep_absent=()) -> list:
    """Fill in required fields the body lacks. Never touches a value it finds.

    A repair, not a regeneration. The `default` scenario is where a project
    grows the data its tests read — `mock generate` only ever scaffolds
    `default`, so there is nowhere else for that data to live — and replacing
    it with schema samples turns `"R-0000-00001"` back into `"string"` and
    reds out every assertion on it.

    `keep_absent` are paths the scenario declares it omits ON PURPOSE
    (`contractViolations.missing`). Filling those in would repair away the
    very condition a negative scenario exists to reproduce, and the test
    reading it would keep passing while proving nothing.
    """
    added: list = []
    keep = [(text, _violation_matcher(text)) for text in keep_absent]
    if _depth > 12:
        return added
    schema = doc.resolve_schema(schema, _depth)
    if not isinstance(schema, dict):
        return added

    stype = schema.get("type")
    if stype is None and "properties" in schema:
        stype = "object"
    if isinstance(stype, list):
        stype = next((t for t in stype if t != "null"), None)

    if stype == "object" and isinstance(body, dict):
        properties = schema.get("properties") or {}
        for name in schema.get("required") or []:
            child_path = f"{path}.{name}"
            if name not in body and name in properties:
                if any(rx.match(child_path) for _, rx in keep):
                    continue  # declared as an intentional omission
                body[name] = doc.sample_for_schema(properties[name])
                added.append(child_path)
        for name, child in properties.items():
            if name in body:
                added += add_missing_required(
                    doc, child, body[name], f"{path}.{name}", _depth + 1,
                    keep_absent)
    elif stype == "array" and isinstance(body, list):
        items = schema.get("items")
        if items is not None:
            for index, element in enumerate(body):
                added += add_missing_required(
                    doc, items, element, f"{path}[{index}]", _depth + 1,
                    keep_absent)
    return added


def update_default(
    swagger_paths: list[str],
    mock_dir: str | Path,
    dry_run: bool = False,
    scope: PathScope | None = None,
) -> UpdateReport:
    """Repair the `default` scenario of each existing mock, in place.

    Adds the required fields the contract has and the body lacks, refreshes
    the `source` route, and **changes nothing else** — no existing value is
    overwritten and no field is removed. Other scenarios are not touched at
    all.

    Violations a merge cannot decide — a value of the wrong type, a field the
    contract does not have — are reported rather than guessed at.

    `scope` is the project's declared API paths, and this command honours it
    the same way `generate` and `--check` do: an endpoint outside it is not
    visited at all. It used to be read in one branch only — whether an absent
    file counts as a gap in `skipped` — so a mock for an excluded route was
    still opened and written to. The narrow role was DECLARED here, matching
    the code, which is why the gap survived review: a reader checking that
    scope was handled found a sentence saying it was, for the case it
    covered.
    """
    mock_dir = Path(mock_dir)
    scope = scope or PathScope()
    updated: list[str] = []
    unchanged: list[str] = []
    skipped: list[str] = []
    added: dict = {}
    needs_review: list = []
    repaired: dict = {}
    # A route can hold two files under the overlay model (generated
    # counterpart + hand-written overlay), so the repair target is picked by
    # WHICH file's `default` actually serves — serve lets a hand-written
    # `default` override the generated one, otherwise the generated side
    # supplies it. The old single `index_existing` collapse picked the
    # target by directory sort order, which could inject a scaffolded
    # default into a thin overlay that deliberately omits one (forking the
    # very body the layout exists to keep unforked).
    hand_index: dict = {}
    gen_index: dict = {}
    if mock_dir.exists():
        for p in sorted(mock_dir.rglob("*.mock.json")):
            k = read_route(p)
            if k is None:
                continue
            rel_p = str(p.relative_to(mock_dir))
            (gen_index if is_generated(rel_p) else hand_index)[k] = rel_p

    def _declares_default(rel_path: str) -> bool:
        try:
            with open(mock_dir / rel_path, "r", encoding="utf-8") as f:
                return "default" in (json.load(f).get("scenarios") or {})
        except (OSError, json.JSONDecodeError):
            return False

    for swagger in swagger_paths:
        doc = OpenApiDoc.load(swagger)
        if not doc.is_api_spec():
            continue
        for op in doc.operations():
            if not scope.covers(op.path):
                # `generate` and `_check` both drop out-of-scope routes in
                # the body of their loop; this one used `scope` in a single
                # branch — whether an ABSENT file counts as a gap — and wrote
                # to the ones that were present. Measured: on a project
                # excluding /api/legacy/*, one run of `--check` called
                # `legacy/legacyPing.mock.json` "safe to delete" and
                # `--update-default` then edited that file and nothing else,
                # reporting "Repaired the default scenario of 1 mock file(s)"
                # while the file that made the check red was untouched. Two
                # commands of one tool disagreeing about whether a file
                # belongs to the project leaves the reader to pick one.
                continue
            # Located by route, so a project's own file naming is honoured.
            key = route_key(op.method, op.path)
            hand_rel = hand_index.get(key)
            if hand_rel is not None and _declares_default(hand_rel):
                rel = hand_rel                # the served default is this one
            elif key in gen_index:
                rel = gen_index[key]          # thin overlay / no hand file
            else:
                rel = hand_rel or mock_relpath(op)
            target = mock_dir / rel
            if not target.exists():
                skipped.append(rel)
                continue
            try:
                with open(target, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                skipped.append(rel)
                continue

            fresh = build_mock_definition(doc, op)
            before = json.dumps(data, ensure_ascii=False, sort_keys=True)

            # Only the ROUTE is regenerated. `swagger` records where the file
            # was authored from, and `operationId` is the key test files use
            # to select a scenario (`mocks: { "<operationId>": ... }`) — the
            # server routes by method+path and only reports a naming
            # difference, so renaming it here silently detaches every
            # reference to it while `scenario-set` still answers 200.
            source = dict(data.get("source") or {})
            source["method"] = fresh["source"]["method"]
            source["path"] = fresh["source"]["path"]
            source.setdefault("operationId", fresh["source"]["operationId"])
            source.setdefault("swagger", fresh["source"]["swagger"])
            data["source"] = source

            scenarios = data.get("scenarios")
            scenarios_before = json.dumps(scenarios, ensure_ascii=False,
                                          sort_keys=True)
            if isinstance(scenarios, dict):
                current = scenarios.get("default")
                if not isinstance(current, dict):
                    # Nothing to repair in place — scaffold the whole scenario.
                    scenarios["default"] = fresh["scenarios"]["default"]
                else:
                    fresh_default = fresh["scenarios"]["default"]
                    schema, content_type = _response_schema(
                        op, current.get("status", fresh_default.get("status")))
                    if "body" not in current and "body" in fresh_default:
                        current["body"] = fresh_default["body"]
                        report_added = ["<body>"]
                    elif (schema is not None
                          and content_type == "application/json"
                          and current.get("body") is not None):
                        declared = ViolationDeclaration.parse(
                            current.get("contractViolations"))
                        report_added = add_missing_required(
                            doc, schema, current["body"],
                            keep_absent=(declared.paths["missing"]
                                         if declared is not None else ()))
                    else:
                        report_added = []
                    report_added = report_added + add_missing_headers(
                        doc, op, current.get("status", fresh_default.get("status")), current)
                    if report_added:
                        added[rel] = report_added
                    if schema is not None and current.get("body") is not None:
                        problems = validate_against_schema(
                            doc, schema, current["body"])
                        # Everything the merge just fixed is gone from this
                        # list; what remains needs a person.
                        if problems:
                            needs_review.append((rel, problems))

            # Measured, not assumed: the body is compared before and after,
            # so a run that only refreshed the `source` route does not claim
            # to have repaired a scenario.
            if json.dumps(scenarios, ensure_ascii=False,
                          sort_keys=True) != scenarios_before:
                repaired.setdefault(rel, []).append("default")

            if json.dumps(data, ensure_ascii=False, sort_keys=True) == before:
                unchanged.append(rel)
                continue
            if not dry_run:
                _write_whole(target, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            updated.append(rel)

    # `--update-default` is the other half of the same command, and it is the
    # one a project runs after hand-writing a mock in a new directory — the
    # directory `generate` has no reason to revisit.
    warnings: list = []
    schemas = [] if dry_run else _place_editor_schema_quietly(mock_dir, warnings)
    return UpdateReport(updated=updated, unchanged=unchanged, skipped=skipped,
                        added=added, needs_review=needs_review,
                        repaired=repaired, schemas=schemas, warnings=warnings)


@dataclass
class BodyFindings:
    """What one body is, measured against its schema."""

    violations: list = field(default_factory=list)  # wrong type / enum / null
    missing: list = field(default_factory=list)     # required, absent
    optional: list = field(default_factory=list)    # optional, absent
    extra: list = field(default_factory=list)       # not in the contract

    def merge(self, other: "BodyFindings") -> "BodyFindings":
        self.violations += other.violations
        self.missing += other.missing
        self.optional += other.optional
        self.extra += other.extra
        return self


#: JSON types a schema `type` accepts.
_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,   # a oneOf / anyOf's null branch takes null only
}


def _declares_null(schema) -> bool:
    """Whether the schema AS WRITTEN admits null, before any `$ref` is followed.

    `resolve_schema` returns a `$ref`'s target, and the keywords beside the
    `$ref` go with it — so `{"$ref": X, "nullable": true}` read as X, and a
    null there was a violation. The API codegen reads `nullable` on the
    property itself (jui_cli/core/openapi_loader.py `_extract_fields`,
    `prop_body.get("nullable")`), so the two tools disagreed about one
    property. Read here the same way: on the schema as written.

    A `oneOf` / `anyOf` with a null branch (`{"type": "null"}`, a `null` type
    member, `nullable`) admits null whichever position the branch takes;
    `resolve_schema` keeps only the first branch, so `[null, X]` passed and
    `[X, null]` did not. (The codegen reads the same null unions as X,
    nullable — one non-null member plus `{"type": "null"}` under `anyOf` /
    `oneOf`, and `type: [T, "null"]` — and stops on every other anyOf.)
    """
    if not isinstance(schema, dict):
        return False
    if schema.get("nullable") is True:
        return True
    types = schema.get("type")
    if types == "null" or (isinstance(types, list) and "null" in types):
        return True
    branches = schema.get("oneOf") or schema.get("anyOf")
    return isinstance(branches, list) and any(_declares_null(b) for b in branches)


def _union_branches(doc: OpenApiDoc, schema) -> list:
    """The branches of a oneOf / anyOf, through any `$ref` to it; [] for any other schema."""
    for _ in range(12):
        if not isinstance(schema, dict) or "$ref" not in schema:
            break
        schema = doc._resolve_ref(schema["$ref"])
    branches = schema.get("oneOf") or schema.get("anyOf") if isinstance(schema, dict) else None
    return branches if isinstance(branches, list) else []


def _same_value(a, b) -> bool:
    """JSON equality: `true` is not `1`, as Python's `==` would have it."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return a == b


def compare_to_schema(doc: OpenApiDoc, schema, value, path: str = "",
                      _depth: int = 0) -> BodyFindings:
    """Walk a body and its schema together.

    Together, not as two flattened key sets. A set difference has to pick one
    representative shape for a whole array, which produced two false
    positives: a `nullable` array holding `null` was asked for its element
    shape, and one empty element made the OTHER elements' fields read as
    undeclared. Descending per element with an indexed path removes the class
    — and says which element is at fault.
    """
    out = BodyFindings()
    if _depth > 12:
        return out
    if value is None and _declares_null(schema):
        return out
    branches = _union_branches(doc, schema)
    if len(branches) > 1:
        # oneOf / anyOf: the value is the contract's when one branch takes it whole. `resolve_schema` keeps the
        # first branch only, so a value of the second (a `const` of its own, another type) read as drift.
        tried = [compare_to_schema(doc, branch, value, path, _depth + 1) for branch in branches]
        return next((t for t in tried if not t.violations and not t.missing), tried[0])
    schema = doc.resolve_schema(schema, _depth)
    if not isinstance(schema, dict):
        return out

    types = schema.get("type")
    type_list = types if isinstance(types, list) else [types]
    if value is None:
        # `nullable` is OpenAPI 3.0; 3.1 spells it as a `null` type member.
        # Either way there is no substructure to compare — an absent array is
        # not an array of absent elements.
        if schema.get("nullable") or "null" in type_list or types is None:
            return out
        out.violations.append(f"{path or '.'}: null, contract says {types}")
        return out

    stype = types
    if stype is None and "properties" in schema:
        stype = "object"
    if isinstance(stype, list):
        stype = next((t for t in stype if t != "null"), None)

    check = _TYPE_CHECKS.get(stype)
    if check is not None and not check(value):
        out.violations.append(
            f"{path or '.'}: {type(value).__name__}, contract says {stype}")
        return out  # a wrong container makes everything under it noise

    enum = schema.get("enum")
    if isinstance(enum, list) and enum and value not in enum:
        out.violations.append(f"{path or '.'}: {value!r} is not one of {enum}")
    if "const" in schema and not _same_value(value, schema["const"]):
        out.violations.append(f"{path or '.'}: {value!r} is not the contract's const {schema['const']!r}")
    out.violations += range_violations(schema, stype, value, path)

    if stype == "object":
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        additional = schema.get("additionalProperties")
        for name, child in properties.items():
            child_path = f"{path}.{name}"
            if name in value:
                out.merge(compare_to_schema(doc, child, value[name], child_path, _depth + 1))
            elif name in required:
                out.missing.append(child_path)
            else:
                out.optional.append(child_path)
        if properties and additional is not True and not isinstance(additional, dict):
            for name in value:
                if name not in properties:
                    out.extra.append(f"{path}.{name}")
    elif stype == "array":
        items = schema.get("items")
        if items is not None:
            for index, element in enumerate(value):
                out.merge(compare_to_schema(
                    doc, items, element, f"{path}[{index}]", _depth + 1))
    return out


def range_violations(schema: dict, stype, value, path: str = "") -> list:
    """A value outside the range its schema declares: a number's bounds and `multipleOf`, a string's length, an
    array's element count. `pattern` is not read: the generator cannot draw a value for a pattern in general, so
    checking it would report the generator's own output."""
    where = path or "."
    out: list = []
    if stype in ("integer", "number") and isinstance(value, (int, float)) and not isinstance(value, bool):
        low, low_open, high, high_open = number_bounds(schema, stype)
        if low is not None and (value < low or (low_open and value <= low)):
            out.append(f"{where}: {value!r} is below the contract's {'exclusive ' if low_open else ''}minimum {low!r}")
        if high is not None and (value > high or (high_open and value >= high)):
            out.append(f"{where}: {value!r} is above the contract's {'exclusive ' if high_open else ''}maximum {high!r}")
        step = schema_bound(schema, "multipleOf")
        if step and step > 0 and abs(value / step - round(value / step)) > 1e-9:
            out.append(f"{where}: {value!r} is not a multiple of {step!r}")
    elif stype == "string" and isinstance(value, str):
        low, high = schema_bound(schema, "minLength"), schema_bound(schema, "maxLength")
        if low is not None and len(value) < low:
            out.append(f"{where}: {len(value)} characters, the contract's minLength is {low!r}")
        if high is not None and len(value) > high:
            out.append(f"{where}: {len(value)} characters, the contract's maxLength is {high!r}")
    elif stype == "array" and isinstance(value, list):
        low, high = schema_bound(schema, "minItems"), schema_bound(schema, "maxItems")
        if low is not None and len(value) < low:
            out.append(f"{where}: {len(value)} elements, the contract's minItems is {low!r}")
        if high is not None and len(value) > high:
            out.append(f"{where}: {len(value)} elements, the contract's maxItems is {high!r}")
    return out


#: Categories of `contractViolations`, named after the `BodyDrift` field each
#: one subtracts from.
_VIOLATION_CATEGORIES = ("missing", "extra", "violations")


@dataclass
class ViolationDeclaration:
    """A scenario's declared, intentional contract violations.

    Some scenarios exist BECAUSE the body breaks the contract: a mock that
    omits a required field is how a test proves the client fails closed
    when the server omits it. Without a way to say so, those scenarios
    read as drift, the check never reaches zero, and a check that cannot
    reach zero stops being read — the same reasoning `BodyDrift.optional`
    already carries, applied to a violation the author put there on
    purpose.

    Declaring is deliberately narrow: name the paths, not the scenario. An
    undeclared violation in the same scenario still fails, because a
    negative scenario is exactly where an accidental drift hides best.
    """

    paths: dict          # category -> tuple[str, ...] as written
    reason: str
    errors: list = field(default_factory=list)   # malformed declaration

    @classmethod
    def parse(cls, raw) -> "ViolationDeclaration | None":
        if raw is None:
            return None
        errors: list = []
        paths: dict = {c: () for c in _VIOLATION_CATEGORIES}
        reason = ""
        if not isinstance(raw, dict):
            return cls(paths, "", ["contractViolations must be an object"])
        reason = raw.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            # The ledger records WHY, or it is a suppression dump. A
            # violation nobody can explain is usually one nobody fixed.
            errors.append("contractViolations needs a non-empty 'reason'")
            reason = ""
        for key, value in raw.items():
            if key == "reason":
                continue
            if key not in _VIOLATION_CATEGORIES:
                errors.append(
                    f"unknown contractViolations key {key!r} "
                    f"(expected: {', '.join(_VIOLATION_CATEGORIES)}, reason)")
                continue
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list) or not all(
                    isinstance(p, str) for p in value):
                errors.append(f"contractViolations.{key} must be a list of paths")
                continue
            paths[key] = tuple(value)
        if not any(paths.values()) and not errors:
            errors.append(
                "contractViolations declares no paths — remove it, or name "
                "the paths this scenario violates on purpose")
        return cls(paths, reason.strip(), errors)


def _declares_undeclared_status(scenario: dict) -> bool:
    """True when the scenario says its undeclared status is on purpose.

    A sibling key of `contractViolations` rather than one of its categories:
    those name PATHS inside a body, and this is a statement about the
    scenario's status code. `reason` is required for the same reason it is
    there — a suppression nobody can explain is usually one nobody fixed.

    Optional, because the gate is A and C only, and both lanes that measured
    their corpora can turn it on without writing a single declaration. It
    exists so that a scenario which genuinely has to answer a borrowed code
    — a fail-open regression, an edge case the contract will never state —
    has somewhere to say so. Without it the gate would have a state it can
    never leave, and a red that cannot be cleared is a red people learn to
    skip past.

    Only the object form silences it. A bare `true` is tempting to accept as
    a convenience and would be a second, looser spelling of a declaration
    the schema states one way — and the checker being more permissive than
    the schema is how a project ends up with a suppression the schema calls
    invalid and the gate honours.
    """
    raw = scenario.get("undeclaredStatus")
    if not isinstance(raw, dict):
        return False
    reason = raw.get("reason")
    return isinstance(reason, str) and bool(reason.strip())


def _violation_matcher(declared: str):
    """Compile one declared path.

    `[]` matches any index at that level so a violation shared by every
    element of an array is one line; `[0]` still pins a single element.
    """
    parts = declared.split("[]")
    return re.compile("".join(
        re.escape(part) + (r"\[\d+\]" if index < len(parts) - 1 else "")
        for index, part in enumerate(parts)
    ) + r"\Z")


def _subtract_declared(found: "BodyFindings", decl: "ViolationDeclaration | None"):
    """Split findings into (still reported, declared paths that matched).

    A `violations` entry reads ``<path>: <what is wrong>``; the declared
    path is matched against the path half, so a declaration names a place,
    never a message the checker is free to reword.
    """
    if decl is None:
        return found, set()
    matchers = {
        category: [(text, _violation_matcher(text)) for text in decl.paths[category]]
        for category in _VIOLATION_CATEGORIES
    }
    used: set = set()
    kept = BodyFindings(optional=list(found.optional))
    for category in _VIOLATION_CATEGORIES:
        for entry in getattr(found, category):
            subject = entry.split(":", 1)[0] if category == "violations" else entry
            hit = next(
                (text for text, rx in matchers[category] if rx.match(subject)), None)
            if hit is None:
                getattr(kept, category).append(entry)
            else:
                used.add((category, hit))
    return kept, used


@dataclass
class BodyDrift:
    """One scenario whose body no longer matches the schema it came from."""

    rel: str
    scenario: str
    missing: list[str]  # required by the contract, mock lacks
    extra: list[str]    # mock has, swagger lacks
    violations: list = field(default_factory=list)  # right keys, invalid values
    #: Optional fields the mock simply does not spell out. A note, not drift:
    #: omitting an optional field is a valid instance of the schema, and
    #: filling them in to silence the check is actively harmful — a
    #: mechanical merge puts null into non-nullable slots and manufactures
    #: real violations.
    optional: list = field(default_factory=list)
    #: A finding in generated/ is a warning — regenerating usually fixes it.
    #: One in a hand-written mock is an error: a person has to decide what it
    #: should be.
    generated: bool = False
    #: False when the file on disk already IS what regeneration produces, so
    #: the advice "regenerate" is a no-op. A remedy that cannot work is
    #: worse than none: the reader runs it, nothing changes, and the warning
    #: becomes permanent — which is how a warning stops being read.
    regenerating_helps: bool = True
    #: Problems with the scenario's own `contractViolations` block: a
    #: declaration with no reason, a malformed one, or one that no longer
    #: matches anything. The last is the important one — when a declared
    #: violation stops happening, a negative scenario has quietly become a
    #: positive one and the test that reads it is no longer testing what it
    #: says. That has to be acted on, so these count as violations.
    declaration: list = field(default_factory=list)

    @property
    def is_note_only(self) -> bool:
        """True when nothing here is a contract violation."""
        return not (self.missing or self.extra or self.violations
                    or self.declaration)

    def __str__(self) -> str:
        lines = [f"{self.rel}  {self.scenario}"]
        if self.missing:
            lines.append(f"    missing (required): {', '.join(self.missing)}")
        if self.extra:
            lines.append(f"    mock has, swagger lacks: {', '.join(self.extra)}")
        for violation in self.violations:
            lines.append(f"    {violation}")
        for problem in self.declaration:
            lines.append(f"    {problem}")
        if self.optional:
            lines.append(f"    missing (optional): {', '.join(self.optional)}")
        return "\n".join(lines)


#: The buckets that fail the check, and what to call each one in the summary.
#:
#: One declaration, read by BOTH `has_drift` and `drift_summary`. They used to
#: be written separately — `has_drift` read five lists while the summary line
#: counted four — and the cost is not cosmetic: a run gated by the fifth
#: printed
#:
#:     Drift detected: 0 missing, 0 orphaned, 0 drifted, 0 stale body(ies)
#:     exit 1
#:
#: Four zeroes and a failure. A consumer greps that line in CI and reads the
#: red as a false positive. Both categories added on 2026-09-01 opened the
#: same hole, one of them in a shipped release, which is what says the shape
#: is wrong rather than the two edits: adding a gating bucket must not be able
#: to leave the account of it behind. Order is the printing order.
GATING_BUCKETS: tuple = (
    ("missing", "missing"),
    ("orphaned", "orphaned"),
    ("drifted", "drifted"),
    ("errors", "stale body(ies)"),
    ("absent_generated", "declared but absent from generated/"),
    ("unmatched_generated", "undeclared in generated/"),
    ("unmatched_borrowed", "borrowed an undeclared status"),
    ("extra_generated", "in generated/ but not produced by generation"),
)


@dataclass
class CheckReport:
    missing: list[str]   # in swagger, no mock file
    orphaned: list[str]  # mock file, not in swagger
    drifted: list[str]   # unreadable mock files
    bodies: list        # scenario bodies that no longer match the schema
    unmatched: list[str]  # scenarios whose status is not declared — not compared
    misnamed: list[str] = field(default_factory=list)  # right route, other filename
    #: Findings in generated/: reported, but they do not fail the check.
    warnings: list[str] = field(default_factory=list)
    #: Mocks for routes the swagger declares but this project's scope excludes.
    #: Reported so an unused file is visible, never failed: the mirror image of
    #: the noise this scoping exists to remove.
    out_of_scope: list[str] = field(default_factory=list)
    #: How many swagger endpoints the scope filtered out, for the summary line.
    scope_excluded: int = 0
    #: Human-readable scope, echoed when it is in effect.
    scope_note: str = ""
    #: When set, a scenario that only omits optional fields counts as drift.
    strict: bool = False
    #: How many scenario bodies were compared to a schema. The denominator
    #: for everything else here: findings say what is wrong, this says how
    #: much was looked at, and the two failures this check has shipped were
    #: both "the comparison did not happen" rather than "it passed".
    compared: int = 0
    #: Scenarios whose status IS declared but which declare no response
    #: body — the contract stops before the payload. A debt, fixable in
    #: the swagger, not a property of the payload.
    no_schema: list = field(default_factory=list)
    #: Scenarios whose DECLARED response is not JSON (a file, a stream,
    #: html). Structurally not comparable, so silence here is correct.
    #:
    #: Split from `no_schema` on a consumer's measurement: of 105 in one
    #: project 94 were the debt and 11 the correct silence, and in another
    #: all 22 were debt. Merged, the number could not be acted on — the
    #: same "a true gap and a correct silence share one bucket" shape the
    #: sibling-operation clause carries a warning about. The split is made
    #: from the DECLARATION, which can itself be wrong (a framework that
    #: auto-declares application/json for a streaming route lands a file
    #: response in the other bucket), so this says what the contract says,
    #: not what the endpoint returns.
    non_json: list = field(default_factory=list)
    #: Scenario entries that are not objects at all — a defect in the mock
    #: file rather than in the contract.
    malformed: list = field(default_factory=list)
    #: Declared scenarios that no file on the route provides, on a route
    #: whose generated/ copy exists. Gating: generated/ is a pure function
    #: of the swagger, so there is no legitimate state in which one of its
    #: scenarios is missing — it was edited, or generation was interrupted.
    absent_generated: list = field(default_factory=list)
    #: The same, on a route served only by hand-written mocks. Absence
    #: there can be the author's choice, so it is reported, not gated.
    absent_handwritten: list = field(default_factory=list)
    #: The subset of `unmatched` that lives in generated/ — a scenario for a
    #: status the swagger NO LONGER declares. The mirror of
    #: `absent_generated`: absence was gated because generated/ is a pure
    #: function of the swagger, and excess is the same claim read the other
    #: way. Hand-written excess stays a warning, because an extra scenario
    #: there can be deliberate.
    unmatched_generated: list = field(default_factory=list)
    #: Hand-written scenarios whose status the operation does not declare,
    #: but which the contract declares SOMEWHERE — form A (a realm twin has
    #: it) or form C (unrelated operations have it, the twin does not).
    #: Both mean a code was borrowed from elsewhere in the contract, which
    #: is the shape of the one incident anyone has measured. Form B — a code
    #: no operation declares — stays in `unmatched` as a warning; gating it
    #: instead would invert the result, failing two lanes' benign 500s and
    #: passing the real one.
    unmatched_borrowed: list = field(default_factory=list)
    #: Scenarios in generated/ that generation does not produce, whose
    #: status IS declared. The mirror of `absent_generated`, and the half
    #: that was missing: deleting one of generation's scenarios failed the
    #: check, adding one passed it — and the next `mock generate` discarded
    #: the addition without a word. The sequence that costs is "the check
    #: was green" followed by "it vanished", because the green is what
    #: makes the disappearance hard to explain.
    #:
    #: Gating, like its mirror and like `unmatched_generated`. The argument
    #: for warning instead — a deletion loses coverage, an addition is only
    #: undone by regeneration — does not separate this from the bucket
    #: beside it: `unmatched_generated` is equally undone by regeneration
    #: and gates. One rule, both directions: generated/ holds exactly what
    #: generation produces.
    extra_generated: list = field(default_factory=list)

    @property
    def absent(self) -> list:
        """Declared scenarios nothing on the route serves.

        Every other bucket is filled by walking the files, so all of them
        answer "of what is on disk, how much was compared". A scenario that
        was deleted is in none of them: it is not drift, not unmatched, not
        malformed — it is simply not there, and the run's own total shrinks
        to match. Measured on a consumer: deleting a declared scenario from
        a generated mock moved `compared` from 3 to 2 with every bucket at
        zero, and both gates stayed green.

        This is the one bucket sourced from the DECLARATION rather than
        from the disk, which is what lets the total close against a fixed
        denominator instead of against itself.
        """
        return self.absent_generated + self.absent_handwritten

    @property
    def scenarios_seen(self) -> int:
        """Every scenario the run opened, by construction of the buckets."""
        return (self.compared + len(self.unmatched) + len(self.no_schema)
                + len(self.non_json) + len(self.malformed)
                + len(self.absent))

    @property
    def contract_summary(self) -> str:
        """One line naming what the run measured. Printed whether or not
        anything was found — a gate that only speaks when it fails cannot be
        distinguished from one that measured nothing.

        Every bucket is named and the buckets close: a scenario that
        belonged to none of them used to vanish between "compared" and "not
        compared", and the line still read as a full account."""
        parts = [f"{self.compared} compared"]
        if self.unmatched:
            parts.append(f"{len(self.unmatched)} not compared "
                         "(status not declared)")
        if self.no_schema:
            parts.append(f"{len(self.no_schema)} not compared "
                         "(no response body declared)")
        if self.non_json:
            parts.append(f"{len(self.non_json)} not compared "
                         "(declared non-JSON response)")
        if self.malformed:
            parts.append(f"{len(self.malformed)} not compared "
                         "(malformed scenario)")
        if self.absent:
            parts.append(f"{len(self.absent)} not compared "
                         "(declared but absent)")
        if self.stale_generated:
            parts.append(f"{len(self.stale_generated)} generated body(ies) stale")
        return (f"mock contract: {self.scenarios_seen} scenario(s) — "
                + ", ".join(parts))

    @property
    def errors(self) -> list:
        """Findings a person has to act on.

        Not every entry in `bodies` is one: a scenario that merely does not
        spell out some optional fields is recorded so it is visible, but a
        check that fails on it is a check that gets switched off — and then
        the real violations it also reports go with it.
        """
        return [b for b in self.bodies
                if not b.generated and (self.strict or not b.is_note_only)]

    @property
    def stale_generated(self) -> list:
        """Body drift in generated/ — reported, never gating.

        Regenerating fixes these, so they do not fail the check (the ORPHAN
        convention). But they were detected and then shown NOWHERE: the
        errors property excluded them (correct) and the printer's note path
        filtered them too (the leftover), so `--check` said "No drift:
        mocks are in sync with swagger" over bodies it had just measured as
        stale. Detection must reach the reader on the same channel the
        sibling findings use.
        """
        return [b for b in self.bodies
                if b.generated and (self.strict or not b.is_note_only)]

    @property
    def unmatched_notes(self) -> list:
        """`unmatched` minus the entries that are already gated as
        `unmatched_generated`.

        The gating subset is a subset, so a generated scenario for an
        undeclared status was printed twice — once as `[EXTRA]` (gating) and
        once as `[NOTE] ... — not compared`, which reads as the opposite
        claim about the same line. `unmatched` stays whole because it is the
        denominator; only the reporting channel splits.
        """
        gated = set(self.unmatched_generated) | set(self.unmatched_borrowed)
        return [n for n in self.unmatched if n not in gated]

    @property
    def gating(self) -> list:
        """`(label, count)` for every bucket that fails the check."""
        return [(label, len(getattr(self, name)))
                for name, label in GATING_BUCKETS]

    @property
    def has_drift(self) -> bool:
        return any(count for _, count in self.gating)

    @property
    def drift_summary(self) -> str:
        """The line that has to add up to the exit code."""
        return "Drift detected: " + ", ".join(
            f"{count} {label}" for label, count in self.gating)


def expected_generated_relpaths(
    swagger_paths: list[str], scope: PathScope | None = None,
) -> set[str]:
    """Every file a generation run would write under `generated/`.

    Shared with the rebuild trigger so there is one definition of what the
    generated tree should contain. The trigger's own question — "is the
    tree current" — cannot be answered by mtimes alone: a DELETED file has
    no mtime to be stale, so a comparison of timestamps reports a complete
    tree whatever is missing from it.
    """
    scope = scope or PathScope()
    out: set[str] = set()
    for swagger in swagger_paths:
        try:
            doc = OpenApiDoc.load(swagger)
        except (OSError, ValueError, KeyError):
            # The trigger must not fail on an unreadable swagger; generation
            # reports that in its own voice.
            continue
        if not doc.is_api_spec():
            continue
        for op in doc.operations():
            if scope.covers(op.path):
                out.add(f"{GENERATED_DIR}/{mock_relpath(op)}")
    return out


def _check(swagger_paths: list[str], mock_dir: Path, strict: bool = False,
           scope: PathScope | None = None) -> CheckReport:
    scope = scope or PathScope()
    expected: dict[tuple, tuple[OpenApiDoc, Operation]] = {}
    #: normalized key -> the spelling that side wrote, for messages
    shown_swagger: dict[tuple, str] = {}
    shown_mock: dict[str, str] = {}
    excluded: dict[tuple, Operation] = {}
    all_ops: dict[tuple, Operation] = {}
    for swagger in swagger_paths:
        doc = OpenApiDoc.load(swagger)
        if not doc.is_api_spec():
            continue
        for op in doc.operations():
            key = route_key(op.method, op.path)
            # Routes are matched normalized, but every message shows the
            # spelling its own side actually wrote: a report that answers
            # `/api/items/{}` sends the reader looking for a path that is in
            # neither file.
            shown_swagger[key] = f"{key[0]} {op.path}"
            # Every operation the swagger declares, in scope or not: the
            # mirrored endpoint that answers "was this status forgotten?"
            # usually belongs to another realm, which is exactly the half
            # the scope filters out.
            all_ops[key] = op
            if scope.covers(op.path):
                expected[key] = (doc, op)
            else:
                excluded[key] = op

    drifted: list[str] = []
    existing: dict = {}
    op_ids: dict = {}
    if mock_dir.exists():
        for path in sorted(mock_dir.rglob("*.mock.json")):
            rel = str(path.relative_to(mock_dir))
            key = read_route(path)
            if key is None:
                drifted.append(f"{rel}: unreadable")
                continue
            existing.setdefault(key, []).append(rel)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    source = (json.load(f).get("source") or {})
            except (OSError, json.JSONDecodeError):
                source = {}
            shown_mock[rel] = f"{key[0]} {source.get('path') or key[1]}"
            op_id = source.get("operationId")
            if op_id:
                op_ids.setdefault(op_id, key)
    # Hand-written first within a route, so a route-level message names the
    # file a person owns rather than the derived copy beside it.
    for key, rels in existing.items():
        existing[key] = sorted(rels, key=lambda r: (is_generated(r), r))

    missing_keys = [k for k in expected if k not in existing]
    orphan_keys = [k for k in existing if k not in expected]

    # An endpoint whose path changed upstream would otherwise read as one
    # deleted mock plus one new one. Pairing them by operationId keeps the
    # old, more actionable message.
    paired: set = set()
    for key in sorted(missing_keys):
        _doc, op = expected[key]
        was = op_ids.get(op.operation_id)
        if was is not None and was in set(orphan_keys):
            rel = existing[was][0]
            drifted.append(
                f"{rel}: source {shown_mock[rel]} "
                f"!= swagger {shown_swagger[key]}"
            )
            paired.add(key)
            paired.add(was)

    warnings: list[str] = []
    missing = sorted(
        f"{mock_relpath(expected[k][1])} ({shown_swagger[k]})"
        for k in missing_keys if k not in paired
    )
    # A mock for a route the scope excludes is not an orphan — the swagger
    # still declares it, the project just does not consume it. Saying so
    # separately keeps ORPHAN meaning "no such endpoint any more", and lets
    # the file read as deletable without turning the gate red for it.
    out_of_scope = sorted(
        f"{rel} ({shown_mock[rel]})"
        for k in orphan_keys if k not in paired and k in excluded
        for rel in existing[k]
    )
    orphan_keys = [k for k in orphan_keys if k not in excluded]

    # A stale entry in generated/ is fixed by regenerating, so it is reported
    # rather than failed. One outside it needs a decision.
    #
    # Per file, not per route: a route can hold both a hand-written mock and
    # the generated copy it overlays, and the two need opposite treatment.
    orphaned = sorted(
        f"{rel} ({shown_mock[rel]})"
        for k in orphan_keys if k not in paired
        for rel in existing[k] if not is_generated(rel)
    )
    warnings += sorted(
        f"{rel} ({shown_mock[rel]}) — stale generated mock, regenerate"
        for k in orphan_keys if k not in paired
        for rel in existing[k] if is_generated(rel)
    )

    bodies: list[BodyDrift] = []
    unmatched: list[str] = []
    no_schema: list[str] = []
    non_json: list[str] = []
    malformed: list[str] = []
    misnamed: list[str] = []
    absent_generated: list[str] = []
    absent_handwritten: list[str] = []
    extra_generated: list[str] = []
    unmatched_generated: list[str] = []
    unmatched_borrowed: list[str] = []
    compared = 0
    for key in sorted(set(expected) & set(existing)):
        doc, op = expected[key]
        _collect_absent(doc, op, mock_dir, existing[key],
                        absent_generated, absent_handwritten,
                        extra_generated)
        # Every file on the route, not one of them. The index used to fold a
        # route to a single entry, last spelling wins over the sorted paths —
        # and `generated/` sorts after most tag directories, so the generated
        # copy displaced the hand-written mock it overlays. The hand-written
        # body is the one `mock serve` actually sends (generated is the base,
        # hand-written scenarios overwrite it by name), so the check was
        # comparing the derived file and skipping the served one: on the
        # reporting project all ten hand-written `default` bodies went
        # uncompared while the run printed "mocks are in sync with swagger".
        #
        # Both are checked rather than only the served merge, so a generated
        # scenario a hand-written file happens to shadow keeps its `[WARN]`.
        # `generated` is per file, so the weights (WARN vs gating BODY) stay
        # attached to the file a reader would open.
        for rel in existing[key]:
            # Naming is a convention, not identity — reported so a rename is
            # visible, never as drift. Generated files always follow it.
            if not is_generated(rel) and rel != mock_relpath(op):
                misnamed.append(
                    f"{rel} (scaffolding would name it {mock_relpath(op)})")
            try:
                with open(mock_dir / rel, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                drifted.append(f"{rel}: unreadable")
                continue
            before = len(bodies)
            compared += _check_bodies(doc, op, rel, data, bodies, unmatched,
                                      no_schema, non_json, malformed,
                                      generated=is_generated(rel),
                                      all_ops=all_ops,
                                      unmatched_generated=unmatched_generated,
                                      unmatched_borrowed=unmatched_borrowed,
                                      scope=scope)
            if is_generated(rel) and len(bodies) > before:
                # The advice attached to a generated finding is "regenerate".
                # Check that it would do something: when the file already
                # equals what generation produces, the drift comes from the
                # generator's own synthesis and regenerating is a no-op —
                # measured as a loop a consumer ran twice and reported. The
                # comparison is against the freshly built definition, not
                # against a claim about it.
                fresh = build_mock_definition(doc, op)
                for drift in bodies[before:]:
                    fresh_body = (fresh.get("scenarios", {})
                                  .get(drift.scenario, {}).get("body"))
                    on_disk = (data.get("scenarios", {})
                               .get(drift.scenario, {}).get("body"))
                    if fresh_body == on_disk:
                        drift.regenerating_helps = False

    return CheckReport(
        missing=missing, orphaned=orphaned, drifted=drifted,
        bodies=bodies, unmatched=unmatched, misnamed=misnamed,
        warnings=warnings, out_of_scope=out_of_scope,
        compared=compared, no_schema=no_schema,
        non_json=non_json, malformed=malformed,
        absent_generated=absent_generated,
        absent_handwritten=absent_handwritten,
        unmatched_generated=unmatched_generated,
        unmatched_borrowed=unmatched_borrowed,
        extra_generated=extra_generated,
        scope_excluded=len(excluded),
        scope_note=scope.describe() if scope.is_active() else "",
        strict=strict,
    )


def _status_context(op: Operation, status, all_ops: dict,
                    scope: PathScope | None = None) -> tuple:
    """What the rest of the swagger says about *status*, when it says anything.

    A mock has to name one concrete status for a failure the contract states
    only as "an error", and that choice was never compared to anything. Two
    facts are cheap here, and each is evidence about which of the two this
    is — a status the swagger forgot, or one this endpoint genuinely does
    not have:

    - a mirrored endpoint declares it (same method and shape, differing in
      one leading segment — the realm — with the same tail; failing that,
      the same operationId elsewhere). An asymmetry between realms reads as
      an omission on one side.
    - *no* operation anywhere declares it. Then the mock did not borrow from
      a neighbour, it introduced a class of failure the contract has nowhere
      — which is the harder one to notice by reading, because the code it
      picked can still be a real code from elsewhere in the product.

    Three outcomes, and they are returned as a FORM rather than as prose,
    because they are acted on differently and two of them gate:

    ==== ==================================== ======= ======================
    form what the rest of the swagger says    weight  what the reader does
    ==== ==================================== ======= ======================
    A    a realm twin declares it             gate    fix the twin's swagger
    B    no operation anywhere declares it     warn    nothing (convention)
    C    others declare it, no twin does       gate    check the impl branch
    ==== ==================================== ======= ======================

    A and C gate because in both the mock BORROWED a code that exists
    somewhere in the contract and attached it to an operation that does not
    declare it — which is the shape the one measured incident had. B is a
    warning: measured on two lanes, both of their B findings were 500, and
    "any endpoint may 500" is a premise rather than a declaration; making
    every operation write it down is noise.

    The obvious split — gate whatever the contract has nowhere — inverts
    exactly this. It would have gated those two benign 500s and let the real
    incident through, because the code it borrowed (409) was declared by the
    neighbouring operation.

    Returning prose was not enough. A reader could only tell the forms apart
    by whether the line ended in a bracket and what was inside it, and the
    consumer who first split them had to read this function to do it — so
    the caller writes the REMEDY into the finding, and the mechanism (which
    twin, or that nothing declares it) is evidence beside it.
    """
    want = str(status)
    siblings: list[str] = []
    anywhere = False
    segments = op.path.split("/")
    scope = scope or PathScope()
    for other in all_ops.values():
        if want not in other.responses:
            continue
        if other.path == op.path and other.method == op.method:
            continue
        if scope.covers(other.path):
            # B is "this project's contract has this code nowhere", not "the
            # shared swagger has it nowhere". A shared swagger is sliced by
            # scope per front-end, and a code declared only in a realm this
            # project never calls is no evidence that its author borrowed
            # it. Measured on one shared swagger: three operations declare
            # 500, one of them inside one consumer's scope and none inside
            # another's — so the same finding is a declaration debt for the
            # first (gate) and a premise for the second (warning), and a
            # whole-swagger denominator collapses them.
            #
            # The TWIN search below is deliberately not narrowed: the twin
            # that answers "was this status forgotten here?" is nearly
            # always in the realm the scope filters out, which is the reason
            # this function is given every operation in the first place.
            anywhere = True
        theirs = other.path.split("/")
        realm = (other.method == op.method and len(theirs) == len(segments)
                 and sum(a != b for a, b in zip(segments, theirs)) == 1
                 and segments[-1] == theirs[-1])
        if realm or other.operation_id == op.operation_id:
            # Sorted, not first-seen: swagger order is not stable enough to
            # put the same sibling in the message on two different machines.
            siblings.append(f"{other.method} {other.path}")
    if siblings:
        return "A", sorted(siblings)[0]
    if not anywhere:
        return "B", None
    return "C", None


#: What a reader does about each form, written into the finding. The bracket
#: said which twin declares the code — the mechanism — and left deriving the
#: action to the reader, who has to know that A means the swagger is wrong
#: and C means the mock may be. The two remedies are opposite.
_STATUS_FORM_REMEDY = {
    "A": ("{sibling} declares {status} and this operation does not — an "
          "asymmetry between realms, so fix the swagger for this operation"),
    # No instruction. B does not gate and takes no declaration: the ruling is
    # that a code no operation declares is a premise rather than a
    # declarable, so there is nothing for the reader to do.
    #
    # It used to end "declare it on the scenario if it is deliberate", and a
    # consumer followed it. `undeclaredStatus` is read on the gating path
    # only, so the output did not change by a single byte — and the reader's
    # next move was to assume they had written the key wrong and go read the
    # generator. An instruction that does nothing is worse than none,
    # because the tool stays silent about being inapplicable and the failure
    # gets attributed to the reader.
    #
    # This is the same defect as the `--update-default` remedy that could
    # not fix a non-default scenario, which is the ticket that opened this
    # release. Shipped a fresh instance of it in the fix's own release.
    "B": ("no operation in this swagger declares {status}, so there is "
          "nothing to compare against"),
    "C": ("other operations declare {status} but this operation's realm twin "
          "does not — the code was borrowed, so confirm the implementation "
          "has this branch"),
}

#: What a finding says about this scenario's `undeclaredStatus`, if
#: anything. Kept OUT of `_STATUS_FORM_REMEDY`, which describes the form —
#: the same C finding gets a different one of these depending on what the
#: scenario wrote, and baking one into the C string printed "if it is
#: deliberate, say so" at a scenario that had already said so.
#:
#: Three cases, three sentences, each true only of its own:
_DECLARATION_CLAUSE = {
    # The reader who has not written the key. Named at all because the
    # alternative was measured: with no spelling anywhere in the finding, a
    # reader who guessed `undeclaredStatus: true` got output BYTE-IDENTICAL
    # to writing nothing.
    "absent": ('if it is deliberate, say so on the scenario as '
               '`undeclaredStatus: {"reason": "..."}`'),
    # The reader already in the trap. Same measurement, other side: the tool
    # did not distinguish "did not declare" from "declared in a shape that
    # does nothing", so the unchanged red is attributed to the reader, who
    # goes to read this file. That is the defect the B comment above records
    # — this module was carrying an instance of it.
    "unusable": ("this scenario's `undeclaredStatus` is not the object form "
                 'the schema requires (`{"reason": "..."}`), so it does not '
                 "suppress this finding"),
}


def _declaration_clause(scenario: dict) -> str | None:
    """The clause for this scenario's declaration, or None when honoured.

    None is the third case and it is a sentence deliberately not written: a
    scenario whose declaration IS honoured has nothing to be told, and the
    finding it appears on is a `[WARN]` it already chose to accept.

    Not the negation of `_declares_undeclared_status`, which cannot tell
    "wrote nothing" from "wrote something unusable" — the two get opposite
    sentences.
    """
    if "undeclaredStatus" not in scenario:
        return _DECLARATION_CLAUSE["absent"]
    if _declares_undeclared_status(scenario):
        return None
    return _DECLARATION_CLAUSE["unusable"]

#: The forms that fail the check on a hand-written mock.
GATING_STATUS_FORMS = ("A", "C")


#: The two shapes an unmatched note can take. Declared here, beside the
#: code that builds them, because `cli.py` has to read a note back to say
#: whether the reader can act on it — and a reader that pattern-matches a
#: string the producer is free to reword is a reader that goes quietly
#: wrong. Same shape as `GATING_BUCKETS`: one declaration, every consumer.
NO_STATUS_NOTE = ": no status"

#: What a note in `unmatched_notes` means for the person reading it. The
#: three are NOT one thing, and collapsing them loses which:
#:
#:   "actionable"  a scenario with no status at all. Adding one clears it —
#:                 the editor schema already marks it required, so this is
#:                 a project authoring without that schema.
#:   "no-remedy"   form B: a status no operation declares. The ruling is
#:                 that this is a premise rather than a declarable, so
#:                 `_STATUS_FORM_REMEDY` deliberately has no B entry and
#:                 there is nothing for anyone to do.
#:   "declared"    forms A and C that reached here rather than the gate,
#:                 which happens exactly when the scenario declares its own
#:                 `undeclaredStatus`. Deliberate; clearing it would undo
#:                 the author's decision.
#:
#: "cannot be cleared" and "should not be cleared" are different sentences.
#: Written as one, a reader takes the second for the first and waits for a
#: release that makes it fixable.
UNMATCHED_NOTE_CLASSES = ("actionable", "no-remedy", "declared")


def classify_unmatched_note(note: str) -> str:
    """Which of `UNMATCHED_NOTE_CLASSES` this note is."""
    if note.endswith(NO_STATUS_NOTE):
        return "actionable"
    if "[B]" in note:
        return "no-remedy"
    return "declared"


def _collect_absent(
    doc: OpenApiDoc,
    op: Operation,
    mock_dir: Path,
    rels: list[str],
    absent_generated: list[str],
    absent_handwritten: list[str],
    extra_generated: list[str] | None = None,
) -> None:
    """Declared scenarios that no file on the route serves.

    The reference is what generation PRODUCES, not what the swagger
    declares. Measured: an operation declaring 200/204/302/409/500/default
    yields three scenarios, so reading the denominator off `op.responses`
    would report three absences on a correct route — a check that invents
    findings on healthy input is switched off before it finds a real one.

    Coverage is asked of the whole route rather than of each file, because
    the overlay model serves the union: generated/ is the base and a
    hand-written scenario overrides it by name. Asking each file
    separately would report every status a hand-written mock does not
    happen to cover, which is the normal state of every hand-written mock
    in every project.

    The two sides are asked different questions, because they are held to
    different things:

    `generated/` is a pure function of the swagger, so it must hold exactly
    the scenarios generation produces, BY NAME. Reading it by status instead
    closes only the case where a status loses its last scenario: an
    operation declaring 200 twice (`default` and `empty`) kept answering
    "in sync" with `empty` deleted, because 200 was still served — and the
    run's own total shrank from 7 to 6 to match. That is the generator's own
    output being deleted while both gates call the tree synchronised.

    Hand-written mocks are held to STATUSES, over the union of the route.
    They carry only the scenarios their tests drive, so a name generation
    happens to use is not owed by anyone, and coverage is a property of the
    route rather than of a file: the overlay model serves generated/ as the
    base with hand-written scenarios overriding by name. Asking each file
    separately would report every status a hand-written mock does not happen
    to cover, which is the normal state of every hand-written mock in every
    project. A hand-written `no_refund` at 409 covers the declared 409 that
    generation calls `error_409`.
    """
    try:
        fresh = build_mock_definition(doc, op)
    except (KeyError, TypeError, ValueError):
        # Synthesis can fail on shapes the generator cannot build (self
        # reference); nothing to hold the route to in that case.
        return
    produced = {name: s for name, s in (fresh.get("scenarios") or {}).items()
                if isinstance(s, dict) and s.get("status") is not None}
    if not produced:
        return

    def _scenarios(rel):
        try:
            with open(mock_dir / rel, "r", encoding="utf-8") as f:
                return (json.load(f).get("scenarios") or {})
        except (OSError, json.JSONDecodeError):
            # Reported as drift by the caller; an unreadable file cannot be
            # held to serve anything, and calling its whole contract absent
            # would bury one finding under a list of derived ones.
            return None

    generated_rels = [rel for rel in rels if is_generated(rel)]
    if generated_rels:
        for rel in generated_rels:
            present = _scenarios(rel)
            if present is None:
                return
            for name in sorted(produced):
                if name not in present:
                    # Worded per scenario, because that is what is missing.
                    # The status wording this replaced was inherited from
                    # when the check identified findings BY status, and it
                    # survives into a false sentence: delete `empty` while
                    # `default` remains and both serve 200, and the line
                    # claims the file does not serve 200 with the proof that
                    # it does sitting two lines above it in the same file.
                    # A reader who opens the file refutes the gate in one
                    # line, which is how a gate stops being read.
                    absent_generated.append(
                        f"{rel}  {name}: generation produces this scenario "
                        f"(status {produced[name]['status']}), and this file "
                        "does not have it")
            if extra_generated is not None:
                # The other direction of the same set difference. Scenarios
                # whose status is not declared at all are already reported
                # as `unmatched_generated`; reporting them here as well
                # would print one edit as two findings.
                declared_statuses = {str(s["status"]) for s in produced.values()}
                for name in sorted(present):
                    scenario = present[name]
                    if name in produced or not isinstance(scenario, dict):
                        continue
                    status = scenario.get("status")
                    if status is None or str(status) not in declared_statuses:
                        continue
                    extra_generated.append(
                        f"{rel}  {name}: generation does not produce this "
                        f"scenario (status {status}), and the next "
                        "`mock generate` will drop it")
        return

    served: set[str] = set()
    for rel in rels:
        present = _scenarios(rel)
        if present is None:
            return
        for scenario in present.values():
            if isinstance(scenario, dict) and scenario.get("status") is not None:
                served.add(str(scenario.get("status")))

    declared = {str(s["status"]): name for name, s in produced.items()}
    where = ", ".join(sorted(rels))
    for status in sorted(declared):
        if status not in served:
            absent_handwritten.append(
                f"{where}  {declared[status]}: status {status} is declared "
                "but no scenario on this route serves it")


def _check_bodies(
    doc: OpenApiDoc,
    op: Operation,
    rel: str,
    data: dict,
    bodies: list,
    unmatched: list[str],
    no_schema: list[str],
    non_json: list[str],
    malformed: list[str],
    generated: bool = False,
    all_ops: dict | None = None,
    unmatched_generated: list | None = None,
    unmatched_borrowed: list | None = None,
    scope: PathScope | None = None,
) -> int:
    """Compare every scenario body against the schema for its status code.

    Scenarios are matched by their declared `status`, never by name: a
    scenario called `not_found` is an error shape because it says 404, and a
    name-based rule mangles exactly those.

    Returns how many scenarios were actually compared, so a run can say what
    it measured rather than only what it found. A scenario the contract has
    no JSON body for goes to the bucket naming its reason. Every scenario
    lands in exactly one of compared / unmatched / no_schema / non_json /
    malformed, so the buckets add up to what was on disk — a scenario that fell into none of them
    was invisible in a line whose whole purpose is to account for the
    corpus (measured: a PDF receipt mock sat outside both counts, and the
    summary read as though 405 + 1 were everything).
    """
    scenarios = data.get("scenarios")
    if not isinstance(scenarios, dict):
        return 0
    compared = 0

    for name, scenario in scenarios.items():
        if not isinstance(scenario, dict):
            malformed.append(f"{rel}  {name}: not an object")
            continue
        decl = ViolationDeclaration.parse(scenario.get("contractViolations"))
        decl_problems = list(decl.errors) if decl is not None else []
        if decl is not None and generated:
            # `generated/` is rewritten wholesale from the swagger, so a
            # declaration here is deleted the next time anyone regenerates
            # — silently, and the scenario goes red again with no trace of
            # what was decided. Say so where it can still be moved.
            decl_problems.append(
                "contractViolations in a generated/ mock is deleted on the "
                "next regeneration — declare it on the hand-written mock "
                "that overlays this route")
        status = scenario.get("status")
        if status is None:
            unmatched.append(f"{rel}  {name}{NO_STATUS_NOTE}")
            continue
        if str(status) not in op.responses and "default" not in op.responses:
            form, sibling = (_status_context(op, status, all_ops, scope)
                             if all_ops else ("B", None))
            remedy = _STATUS_FORM_REMEDY[form].format(
                sibling=sibling, status=status)
            # Appended to the note BEFORE it is appended anywhere, because
            # `unmatched_notes` subtracts `unmatched_borrowed` from
            # `unmatched` BY VALUE. Extending one copy and not the other
            # would put the same scenario on screen twice under two labels
            # that contradict each other, which is the exact double-print
            # that property exists to prevent.
            #
            # Only for the gating forms: B never consults the declaration
            # at all, so neither "declare it" nor "your declaration is
            # malformed" is true there — a CORRECT declaration does nothing
            # on a B finding either, which is the incident the B remedy's
            # own comment above records.
            note = (f"{rel}  {name}: status {status} not declared "
                    f"[{form}] — {remedy}")
            clause = (_declaration_clause(scenario)
                      if form in GATING_STATUS_FORMS else None)
            if clause:
                note += f" — {clause}"
            unmatched.append(note)
            if generated and unmatched_generated is not None:
                # generated/ holding a status the swagger no longer declares
                # is the mirror of it missing one: the tree is derived, so
                # neither state can be reached by anything but an edit or an
                # interrupted run — whatever form it is. A consumer measured
                # the cost of the other direction: a mock answering 409 for a
                # path the implementation had no branch for, with the
                # end-to-end suite green against a case production cannot
                # produce.
                unmatched_generated.append(note)
            elif (not generated and form in GATING_STATUS_FORMS
                  and unmatched_borrowed is not None
                  and not _declares_undeclared_status(scenario)):
                # A and C both mean the mock took a status code that exists
                # elsewhere in the contract and attached it to an operation
                # that does not declare it. The one incident anyone has
                # measured is exactly that, and it is invisible by reading:
                # the code is real, it is just real somewhere else.
                unmatched_borrowed.append(note)
            _report_declaration_only(rel, name, decl_problems, bodies, generated)
            continue

        # The headers first: a file response (a CSV's Content-Disposition) has
        # no body to compare and still has its headers.
        heads = header_findings(doc, op, status, scenario)
        schema, content_type = _response_schema(op, status)
        if content_type is not None and content_type != "application/json":
            # binary/file response — the author supplies the fixture
            non_json.append(
                f"{rel}  {name}: declared {content_type}, no JSON body to compare")
            _report_headers_only(rel, name, heads, decl, decl_problems, bodies, generated)
            continue
        if schema is None:
            no_schema.append(
                f"{rel}  {name}: status {status} declares no response body")
            _report_headers_only(rel, name, heads, decl, decl_problems, bodies, generated)
            continue

        actual_body = scenario.get("body")
        if actual_body is None:
            compared += 1
            heads, _ = _subtract_declared(heads, decl)
            bodies.append(BodyDrift(rel, name, ["<body>"] + sorted(heads.missing), sorted(heads.extra),
                                    violations=heads.violations, generated=generated,
                                    declaration=decl_problems))
            continue

        compared += 1
        found = compare_to_schema(doc, schema, actual_body).merge(heads)
        found, used = _subtract_declared(found, decl)
        if decl is not None and not decl.errors:
            # A declaration that matches nothing is the dangerous half: the
            # body now satisfies the contract, so the scenario no longer
            # exercises the defence it was written for.
            decl_problems += [
                f"contractViolations.{category} declares {text!r}, which this "
                f"scenario no longer violates — the negative case it was "
                f"written for is gone; remove the line or restore the case"
                for category in _VIOLATION_CATEGORIES
                for text in decl.paths[category]
                if (category, text) not in used
            ]
        if (found.missing or found.optional or found.extra or found.violations
                or decl_problems):
            bodies.append(
                BodyDrift(
                    rel, name, sorted(found.missing), sorted(found.extra),
                    violations=found.violations, generated=generated,
                    optional=sorted(found.optional),
                    declaration=decl_problems,
                )
            )
    return compared


def _report_headers_only(rel: str, name: str, heads: "BodyFindings", decl,
                         problems: list, bodies: list, generated: bool) -> None:
    """A scenario with no body to compare: its headers' findings, less what
    its `contractViolations` declares (a line that matches nothing is named,
    as on a body — its headers are what such a declaration can be for). With
    neither it is `_report_declaration_only`."""
    if not (heads.missing or heads.extra or heads.violations) and decl is None:
        _report_declaration_only(rel, name, problems, bodies, generated)
        return
    heads, used = _subtract_declared(heads, decl)
    if decl is not None and not decl.errors:
        problems = problems + [
            f"contractViolations.{category} declares {text!r}, which this "
            f"scenario no longer violates — the negative case it was "
            f"written for is gone; remove the line or restore the case"
            for category in _VIOLATION_CATEGORIES
            for text in decl.paths[category]
            if (category, text) not in used
        ]
    if heads.missing or heads.extra or heads.violations or problems:
        bodies.append(BodyDrift(rel, name, sorted(heads.missing), sorted(heads.extra),
                                violations=heads.violations, generated=generated,
                                declaration=list(problems)))


def _report_declaration_only(rel: str, name: str, problems: list,
                             bodies: list, generated: bool) -> None:
    """Surface declaration problems on a scenario whose body is not compared.

    Nothing here is subtracted from, so a declaration on such a scenario is
    always wrong — but staying silent would let it rot unseen."""
    if problems:
        bodies.append(BodyDrift(rel, name, [], [], generated=generated,
                                declaration=list(problems)))


def header_findings(doc: OpenApiDoc, op: Operation, status, scenario: dict) -> "BodyFindings":
    """A scenario's `headers` against the ones its response declares, by name
    whatever its case (HTTP's rule): one the response does not declare is
    extra, a required one absent is missing, a value its schema does not take
    (read as the declared type, as a query value is) a violation — each at
    `headers.<name>`, so a `contractViolations` line subtracts it as it does a
    body's."""
    from .contract import _coerce
    found = BodyFindings()
    given = scenario.get("headers")
    given = given if isinstance(given, dict) else {}
    declared = doc.response_headers(_response_obj(op, status))
    by_lower = {name.lower(): (name, header) for name, header in declared.items()}
    for name, value in given.items():
        hit = by_lower.get(str(name).lower())
        if hit is None:
            found.extra.append(f"headers.{name}")
            continue
        schema = hit[1].get("schema")
        if isinstance(schema, dict) and isinstance(value, str):
            resolved = doc.resolve_schema(schema)
            found.violations += compare_to_schema(
                doc, schema, _coerce(resolved, value), f"headers.{name}").violations
    lowered = {str(n).lower() for n in given}
    for name, header in declared.items():
        if header.get("required") is True and name.lower() not in lowered:
            found.missing.append(f"headers.{name}")
    return found


def add_missing_headers(doc: OpenApiDoc, op: Operation, status, scenario: dict) -> list:
    """Adds to a scenario the required headers its response declares and it
    lacks (the generated value, OpenApiDoc.header_value), as `add_missing_required`
    adds a body's; nothing it has is changed. Returns the paths added."""
    given = scenario.get("headers")
    if given is not None and not isinstance(given, dict):
        return []
    lowered = {str(n).lower() for n in (given or {})}
    added = {}
    for name, header in doc.response_headers(_response_obj(op, status)).items():
        if header.get("required") is True and name.lower() not in lowered:
            added[name] = doc.header_value(header, required=True)[1]
    if added:
        scenario["headers"] = {**(given or {}), **added}
    return [f"headers.{name}" for name in added]


def validate_against_schema(doc: OpenApiDoc, schema, value, path: str = "") -> list:
    """Violations only — wrong types, absent `required`, bad enum members.

    The repair path uses this to report what it could not merge; the check
    path wants the notes too and calls `compare_to_schema` directly.
    """
    found = compare_to_schema(doc, schema, value, path)
    return found.violations + [
        f"{p}: required by the contract, missing" for p in sorted(found.missing)
    ]


