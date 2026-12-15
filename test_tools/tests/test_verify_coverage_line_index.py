"""Positions from a line-start table, built once per source (06 §12.0, §8.3).

`to_index` used to count the newlines from the top of the file for every region of a
coverage export, which was quadratic in the file's length; `ios_files` resolved every
region's file name again. The answers must stay byte for byte what they were: the
counting versions are kept here as the reference and compared on every position.
"""
from __future__ import annotations

import dataclasses

import pytest

from jsonui_test_cli.verify import coverage, record, source_scan
from jsonui_test_cli.verify.source_scan import to_index, to_record
from tests.test_verify_unexecuted import SWIFT


# --- the counting versions, as they were before the table (the reference) ---


def _old_line_bounds(source, line):
    if line < 1:
        return None
    start = 0
    for _ in range(line - 1):
        nl = source.find("\n", start)
        if nl < 0:
            return None
        start = nl + 1
    end = source.find("\n", start)
    return start, (len(source) if end < 0 else end)


def _old_to_index(source, line, column, unit):
    if unit not in ("utf16-0", "utf16-1", "utf8-1"):
        raise ValueError(f"not a position unit: {unit!r}")
    bounds = _old_line_bounds(source, line)
    if bounds is None:
        return len(source)
    start, end = bounds
    target = column if unit == "utf16-0" else column - 1
    acc = 0
    for i in range(start, end):
        if acc >= target:
            return i
        ch = source[i]
        if unit == "utf8-1":
            acc += len(ch.encode("utf-8", errors="surrogatepass"))
        else:
            acc += 2 if ord(ch) > 0xFFFF else 1
    return end


def _old_to_record(source, index):
    index = max(0, min(index, len(source)))
    line = source.count("\n", 0, index) + 1
    start = source.rfind("\n", 0, index) + 1
    units = sum(2 if ord(ch) > 0xFFFF else 1 for ch in source[start:index])
    return line, units + 1


SOURCES = [
    "",
    "a",
    "\n",
    "\n\n\n",
    "one\ntwo",
    "one\ntwo\n",
    "crlf\r\nline\r\n",
    "wide: é一\U0001F600 end\n\U0001F600\n\nlast",
    SWIFT,
]


@pytest.mark.parametrize("source", SOURCES, ids=range(len(SOURCES)))
def test_every_position_is_the_one_the_counting_version_gave(source):
    lines = source.count("\n") + 1
    widest = max((len(x.encode("utf-8")) for x in source.split("\n")), default=0)
    for unit in ("utf16-0", "utf16-1", "utf8-1"):
        for line in range(-1, lines + 3):
            for column in [*range(-1, widest + 4), 10 ** 9]:
                assert to_index(source, line, column, unit) == _old_to_index(source, line, column, unit), \
                    (unit, line, column)
    for index in range(-2, len(source) + 3):
        assert to_record(source, index) == _old_to_record(source, index), index


def test_a_unit_that_is_none_of_the_three_is_still_refused():
    with pytest.raises(ValueError):
        to_index("a\n", 1, 1, "utf8-0")


def test_the_table_of_a_source_is_built_once_for_all_its_positions():
    source = "\n".join(f"let v{i} = {i}" for i in range(500))
    source_scan._line_starts.cache_clear()
    for line in range(1, 501):
        to_index(source, line, 3, "utf8-1")
        to_record(source, len(source) // line)
    info = source_scan._line_starts.cache_info()
    assert (info.misses, info.hits) == (1, 999)


def _export(tmp_path):
    src = tmp_path / "ios" / "Feature"
    src.mkdir(parents=True)
    main = src / "MainModel.swift"
    main.write_text(SWIFT, encoding="utf-8")
    other = src / "Other.swift"
    other.write_text("struct Other {\n  func f() -> Int { 1 }\n}\n", encoding="utf-8")
    alias = tmp_path / "alias.swift"
    alias.symlink_to(main)
    ctx = coverage.CoverageContext(str(tmp_path.resolve()), ((tmp_path / "ios").resolve(),), [main.resolve()], True)
    lines = SWIFT.count("\n") + 1
    regions = [[ln, 1, ln, 40, ln % 3, 0, 0, 0] for ln in range(1, lines + 1)]
    data = {"files": [{"filename": str(main), "summary": {"lines": {"covered": 7}}},
                      {"filename": str(other), "summary": {"lines": {"covered": 1}}}],
            "functions": [{"name": "body", "filenames": [str(main)], "regions": regions},
                          # the same file under another name, a file that is gone, and one outside the roots
                          {"name": "alias", "filenames": [str(alias), "/gone/Missing.swift", str(other)],
                           "regions": [[2, 1, 2, 9, 4, 0, 0, 0], [1, 1, 1, 5, 1, 1, 0, 0],
                                       [2, 3, 2, 20, 2, 2, 0, 0], [3, 1, 3, 2, 0, 0, 0, 2]]}]}
    return data, ctx, (main, other, alias)


def test_the_export_reads_the_same_regions_as_with_the_counting_positions(tmp_path):
    data, ctx, _ = _export(tmp_path)
    new = coverage.ios_files(data, ctx, to_index)
    old = coverage.ios_files(data, ctx, _old_to_index)
    assert new.measured and dataclasses.asdict(new) == dataclasses.asdict(old)
    assert sum(len(fc.raw) for fc in new.files.values()) > 10


def test_each_file_name_of_the_regions_is_resolved_once(tmp_path, monkeypatch):
    data, ctx, (main, other, alias) = _export(tmp_path)
    seen = []
    real = record.canonical_path

    def counting(path):
        seen.append(str(path))
        return real(path)

    monkeypatch.setattr(record, "canonical_path", counting)
    got = coverage.ios_files(data, ctx, to_index)
    regions = [n for n in seen if n in (str(main), str(alias))]
    # the files list resolves each file once (keeps + the record key); the regions add at most one per name
    assert regions.count(str(alias)) == 1
    assert len(seen) < 20
    # the alias lands on the file it links to
    assert {fc.abs_path.name for fc in got.files.values()} == {"MainModel.swift", "Other.swift"}
