# Vendored canonical test schemas (test-only fixtures)

These are **verbatim copies** of the canonical JSON Schemas that live in the
`jsonui-test-runner` repository (`schemas/`). They are the source of truth for
test-file shape; the `jsonui_test_cli` validator re-encodes the same rules as
Python constants (`jsonui_test_cli/schema.py`, `jsonui_test_cli/report.py`).

## Why they are here

The validator (jsonui-cli) and the schemas (jsonui-test-runner) are a cross-repo
mirror. Nothing at runtime reads a schema file — validation is driven entirely by
the Python constants — so the two can silently drift apart. `test_schema_drift.py`
loads these vendored copies and asserts the constants still match the schemas,
turning drift into a CI failure.

- **Test-only.** These files are NOT packaged (`pyproject` package-data is
  `static/*` only) and NOT read at runtime. Vendoring them keeps D2 "case A"
  intact (the shipped CLI has no schema-file dependency).
- **Not the canonical copy.** Never hand-edit these to make a test pass. The
  canonical schemas live in `jsonui-test-runner/schemas/`; edit there, then
  re-vendor.

## Source provenance

- Source repo: `Tai-Kimura/jsonui-test-runner`
- Source path: `schemas/{actions,screen-test,flow-test,results,description,progress,verify-record}.schema.json`, and `specs/vectors/verify-record/`
- `progress.schema.json` vendored at commit: `49b4eb0` (jsonui-test-runner v1.15.0: the per-line progress record the three drivers emit for `jui viz`; first written as `d3048cf`, rebased onto main as `49b4eb0`, byte-identical). ⚠️ Order: this copy must reach jsonui-cli's main **before or with** the canonical file reaching jsonui-test-runner's main — the CI job `Canonical sync` checks out jsonui-test-runner unpinned and fails for a canonical schema with no copy here, while an extra copy here is not checked.
- `results.schema.json` vendored at commit: `0b0f447` (jsonui-test-runner branch feat/results-run-app-file: optional `run` / `app` / `suites[].file`, written only in a driver's default-location file; re-point this line if it lands under another SHA). ⚠️ Byte-identical copy: the canonical file and this one must land together, or `Canonical sync` is red in between.
- `actions.schema.json` vendored at commit: `cc65daf` (jsonui-test-runner branch docs/move-item-edge-rule: moveItem's release note reads the reorder rule's edge, ticket jui-collection-reorder-target-lags-one-row-behind-finger; re-point this line if it lands on main under another SHA). Byte-identical to the canonical file on that branch.
- `verify-record.schema.json` (the `jsonui-test verify` record) vendored at commit: `48129b0` (jsonui-test-runner branch fix/verify-record-run-phases: the optional run.phases, 01 §6.1 runPhases, on main's a506f62; re-point this line if it lands on main under another SHA). First vendored at `02e6956c8a68f9af0b7946ec2a11f1fec830d3f6` (v1.23.0). ⚠️ Order for a later change: canonical `specs/vectors/verify-record/` first, then this copy (schema, samples, guard), then the canonical schema — `Canonical sync` is red for a canonical schema with no copy here, and for a vendored vector dir with no canonical dir.
- `test_tools/tests/fixtures/verify-record/` (the shared verify-record samples: `vectors.json`, `expect.json`, `valid/`, `tolerated/`, `invalid/`) vendored from `specs/vectors/verify-record/` at commit: `48129b0` (jsonui-test-runner branch fix/verify-record-run-phases, adds `valid/phases.web.run.json`, `invalid/phases-negative/` and `invalid/phases-missing-key/`; re-point this line if it lands on main under another SHA; first vendored at `a8a0fb41ad6c5047cda2d33a415b419579a99644`, v1.23.0). Guarded both ways, file by file, by `check_vector_dirs` in `dev-guide/ci/check-canonical-sync.py`.
- Vendored at commit: `0eecf91` (feat/test-state-launch: f4e903a's initialState / launch / `state` texts, plus a4d3436's `when.state` reads the bridge and `condition.state.path` follows the state path rule; re-point this line if the contract lands under another SHA)

  ⚠️ Nothing reads that line. The byte guard is
  `dev-guide/ci/check-canonical-sync.py`, which compares the FILES; the
  stamp is prose beside it. If the canonical commit lands under a
  different SHA — a cherry-pick, a rebase — this line has to be
  re-pointed by hand and no gate will say it is wrong.

## `mock.schema.json` is not here

It is the one schema the CLI **ships**: `jsonui_test_cli/static/mock.schema.json`,
placed next to the mocks by `mock generate` so the `"$schema": "./.mock.schema.json"`
line in each mock resolves in an editor. Its copy of the re-vendor step is
`cp "$TR/schemas/mock.schema.json" test_tools/jsonui_test_cli/static/mock.schema.json`,
and `test_schema_drift.py` reads it through `generate.editor_schema_text()` —
the bytes a project receives are the bytes under test.

A test-only vendored copy would make three copies of one schema with a gate
between only two of them, which is the hole this whole directory exists to
close. There are exactly two: canonical (jsonui-test-runner) and shipped.

## Re-vendor procedure

When the canonical schemas change in jsonui-test-runner:

```bash
TR=/path/to/jsonui-test-runner
for s in actions screen-test flow-test results description verify-record; do
  cp "$TR/schemas/$s.schema.json" test_tools/tests/schema_fixtures/$s.schema.json
done
cp -R "$TR/specs/vectors/verify-record/." test_tools/tests/fixtures/verify-record/
cp "$TR/schemas/mock.schema.json" test_tools/jsonui_test_cli/static/mock.schema.json
# update the "Vendored at commit" line above to `git -C "$TR" rev-parse HEAD`
python -m pytest test_tools/tests/test_schema_drift.py   # must pass, or a real drift exists
```

If `test_schema_drift.py` fails after re-vendoring, the canonical schema and the
validator constants genuinely disagree — fix `schema.py` / `report.py` (or the
schema) so the mirror holds, do not loosen the test.

Then confirm the two mock-schema copies are still one file:

```bash
dev-guide/ci/check-canonical-sync.py "$TR"
```

**That line is a convenience, not the guard.** A step in a procedure runs when
somebody remembers it, and the failure this closes is precisely somebody not
remembering: `skipRequestValidation` was added to the shipped copy alone and
would have been reverted by the next `cp` with every gate green, and the two
copies then drifted a SECOND time within minutes when the same sentence was
hand-written into both and differed by one `\u2014` escape. The gate is the
`Canonical sync` step in `ci.yml`, which checks this repo out and runs the same
script on every push. Running it here just saves you a round trip.
