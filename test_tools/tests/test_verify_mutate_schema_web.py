"""The switched TypeScript sources load and run under the pinned vitest through the config outside the project
(07 §17.3, §7.3): the baseline (JUI_MUTANT=0) passes and the reach record holds the row's mark."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from jsonui_test_cli.verify import engine_web as ew
from jsonui_test_cli.verify.mutant_switch import web_module

from tests import _verify_mutator as F
from tests.test_verify_run_executes_web import _pin


def test_the_switched_web_sources_run(tmp_path):
    node_modules = _pin()
    project = tmp_path / "project"
    for path, text in F.fixture_sources("web").items():
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_text(text, encoding="utf-8")
    (project / "src" / "repositories").mkdir(parents=True)
    (project / "src" / "repositories" / "UserRepository.ts").write_text(
        (F.SOURCES / "types" / "UserRepository.ts").read_text(encoding="utf-8"), encoding="utf-8")
    (project / "tests").mkdir()
    (project / "tests" / "register.test.ts").write_text(
        (F.SOURCES / "types" / "register.test.ts").read_text(encoding="utf-8"), encoding="utf-8")
    (project / "node_modules").symlink_to(node_modules, target_is_directory=True)
    work = tmp_path / "work"
    web = work / "web"
    for d in ("node_modules", "src", "out", "vite-cache"):
        (web / d).mkdir(parents=True)
    (work / "tmp").mkdir()
    mapping = {}
    for i, (path, text) in enumerate(sorted(F.render_all("web", work).items()), start=1):
        (web / "src" / f"{i}.ts").write_text(text, encoding="utf-8")
        mapping[os.path.realpath(project / path)] = str(web / "src" / f"{i}.ts")
    (web / "map.json").write_text(json.dumps(mapping), encoding="utf-8")
    (web / "helper.mjs").write_text(web_module(), encoding="utf-8")
    cwd = os.path.realpath(project)
    (web / "vitest.mutate.config.mjs").write_text(ew.config_text(ew.base_config(Path(cwd)), cwd, web),
                                                  encoding="utf-8")
    reach = work / "reach.tsv"
    reach.write_text("", encoding="utf-8")
    out = web / "out" / "1.json"
    env = {**os.environ, "JUI_MUTANT": "0", "JUI_MUTANT_REACH": str(reach), "CI": "1", "NO_COLOR": "1",
           "TMPDIR": str(work / "tmp") + "/"}
    env.pop("FORCE_COLOR", None)
    done = subprocess.run(["node", str(node_modules / "vitest" / "vitest.mjs"), "run", "tests/register.test.ts",
                           "--root", cwd, "--config", str(web / "vitest.mutate.config.mjs"), "--reporter=json",
                           f"--outputFile={out}", "--coverage.enabled=false"],
                          cwd=cwd, env=env, capture_output=True, text=True, timeout=600)
    doc = json.loads(out.read_text(encoding="utf-8"))
    statuses = [a["status"] for tr in doc["testResults"] for a in tr["assertionResults"]]
    assert done.returncode == 0 and statuses == ["passed"], done.stdout[-2000:] + done.stderr[-2000:]
    marks = reach.read_text(encoding="utf-8").splitlines()
    mine = [m for m in marks if m.startswith('register.onSubmit > branch 2: data.email=""\t')]
    assert mine and any(int(m.split("\t")[1]) < 0 for m in mine)
