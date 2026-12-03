"""The emitted Android branch runtime compiles with no warning, under -Werror, and a data-field handler is still
called with its arguments and its result dropped.

Kotlin 2.5 warns "Unused return value of 'invoke'" on a call whose result is thrown away as a statement. The
runtime's `invoke` called a data-field lambda in a `when` used as a statement, so an app with allWarningsAsErrors
could not compile its unit tests. The discard is now written out (`.let { }`), not `val _ =`, which Kotlin 2.4
refuses as an experimental feature.

The compiler is the newest one in the Gradle cache (_toolchain.kotlin_jars), so the arm measures the newest Kotlin
this machine has. Pinned jars from a Gradle cache: in no CI job; run-suites.sh's Android leg owns this file.
"""
from __future__ import annotations

import subprocess

from jsonui_test_cli import branch_tests as bt
from tests import _android_runtime as android
from tests import _toolchain as tc

_KT_PROBE = '''package probe

import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestDispatcher

val log = mutableListOf<String>()

class Vm {
  val onNone: () -> Int = { log.add("none"); 7 }
  val onOne: (Any?) -> String = { a -> log.add("one " + a); "dropped" }
  val onTwo: (Any?, Any?) -> Unit = { a, b -> log.add("two " + a + " " + b) }
  val notCallable: String = "text"
  fun direct(x: Any?) { log.add("method " + x) }
}

class ProbeHarness(vm: Any, dispatcher: TestDispatcher) : BaseBranchHarness(vm, dispatcher) {
  override fun expectTransition(destination: String) {}
  override fun resolveString(key: String): String = key
}

fun main() {
  val h = ProbeHarness(Vm(), StandardTestDispatcher())
  h.invoke("onNone")
  h.invoke("onOne", "a")
  h.invoke("onTwo", "b", "c")
  h.invoke("direct", "d")
  val refused = try { h.invoke("notCallable"); "none" } catch (e: IllegalStateException) { e.message ?: "" }
  println("LOG " + log.joinToString("|"))
  println("REFUSED " + refused)
}
'''


def _compile(work, *flags: str) -> subprocess.CompletedProcess:
    compiler_cp, target_cp = android.classpath()
    work.mkdir(parents=True, exist_ok=True)
    (work / "Runtime.kt").write_text(bt.KOTLIN_RUNTIME % {"package": "probe"}, encoding="utf-8")
    (work / "Probe.kt").write_text(_KT_PROBE, encoding="utf-8")
    return subprocess.run(
        [str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", *flags,
         "-no-stdlib", "-cp", target_cp, "-d", str(work / "out"), str(work / "Runtime.kt"), str(work / "Probe.kt")],
        capture_output=True, text=True, timeout=900)


def test_the_runtime_compiles_with_warnings_as_errors(tmp_path):
    done = _compile(tmp_path / "werror", "-Werror")
    text = done.stdout + done.stderr
    assert done.returncode == 0, f"the emitted runtime does not compile under -Werror:\n{text[-4000:]}"
    assert "warning:" not in text, text[-4000:]


def test_a_data_field_handler_is_called_with_its_arguments(tmp_path):
    built = android.build(tmp_path / "run", bt.KOTLIN_RUNTIME, _KT_PROBE)
    got = android.run(built)
    assert got["LOG"] == "none|one a|two b c|method d"
    assert "'notCallable' is not invokable" in got["REFUSED"]
