"""Which command runs compiled Kotlin (`_toolchain.kotlin_runner`).

`kotlinr` when the machine has it: Homebrew's `kotlin` took to printing a
deprecation line on stderr, which the compiler arms read line by line.
`kotlin` when it has only that: a toolchain older than `kotlinr` still runs.
`shutil.which` is swapped for a table, so neither real launcher is needed.
"""

from tests import _toolchain as tc


def _which(found: dict[str, str]):
    return lambda name: found.get(name)


def test_kotlinr_is_chosen_when_the_machine_has_it(monkeypatch):
    monkeypatch.setattr(tc.shutil, "which",
                        _which({"kotlinr": "/bin/kotlinr", "kotlin": "/bin/kotlin"}))
    assert tc.kotlin_runner() == "/bin/kotlinr"


def test_kotlin_is_chosen_when_kotlinr_is_missing(monkeypatch):
    monkeypatch.setattr(tc.shutil, "which", _which({"kotlin": "/bin/kotlin"}))
    assert tc.kotlin_runner() == "/bin/kotlin"


def test_no_runner_when_neither_is_there(monkeypatch):
    monkeypatch.setattr(tc.shutil, "which", _which({}))
    assert tc.kotlin_runner() is None
