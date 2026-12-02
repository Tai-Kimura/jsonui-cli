"""The switched Kotlin sources compile with -Werror (07 §17.3): the fixture's RegisterViewModel.kt and
PasswordStrength.kt with every mutant behind the switch, with the type-only partners. Uses the Gradle cache's Kotlin
compiler (tests/_android_runtime: skipped without it, FAILS with JSONUI_REQUIRE_ANDROID_JARS)."""
from __future__ import annotations

import subprocess

from tests import _verify_mutator as F


def test_the_switched_kotlin_sources_compile_with_werror(tmp_path):
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    rendered = F.render_all("android", tmp_path / "work")
    files = []
    for path, text in rendered.items():
        p = tmp_path / "src" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files.append(str(p))
    files += [str(F.SOURCES / "types" / "Repositories.kt"), str(F.SOURCES / "types" / "RegisterData.kt")]
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(tmp_path / "out"), *files],
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
