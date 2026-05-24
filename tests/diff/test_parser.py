"""Tests for `agent.diff` — parser, helpers, and edge cases.

All fixtures are real unified-diff text so we exercise the actual parser,
not a mock of it. Each block of input is what `git diff` would emit for
the situation described.
"""

from __future__ import annotations

import pytest

from agent.diff import (
    DiffFile,
    DiffHunk,
    DiffLine,
    FileStatus,
    ParsedDiff,
    is_reviewable,
    iter_changed_lines,
    parse_diff,
    validate_line_anchor,
)

# ─── Fixtures ────────────────────────────────────────────────────────────────

SIMPLE_MOD = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -1,3 +1,4 @@
 def foo():
-    return 1
+    return 2
+    # new comment
 print(foo())
"""

MULTI_HUNK = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -1,3 +1,3 @@
 line1
-line2
+line2-changed
 line3
@@ -10,3 +10,4 @@
 line10
-line11
+line11-changed
+line11.5-new
 line12
"""

ADDED_FILE = """\
diff --git a/src/new.py b/src/new.py
new file mode 100644
index 0000000..1234567
--- /dev/null
+++ b/src/new.py
@@ -0,0 +1,3 @@
+line 1
+line 2
+line 3
"""

DELETED_FILE = """\
diff --git a/src/old.py b/src/old.py
deleted file mode 100644
index 1234567..0000000
--- a/src/old.py
+++ /dev/null
@@ -1,3 +0,0 @@
-line 1
-line 2
-line 3
"""

RENAMED_NO_CONTENT = """\
diff --git a/src/old.py b/src/new.py
similarity index 100%
rename from src/old.py
rename to src/new.py
"""

RENAMED_WITH_CONTENT = """\
diff --git a/src/old.py b/src/new.py
similarity index 85%
rename from src/old.py
rename to src/new.py
index 1234567..89abcde 100644
--- a/src/old.py
+++ b/src/new.py
@@ -1,3 +1,3 @@
 line 1
-line 2
+line 2 changed
 line 3
"""

BINARY_FILE = """\
diff --git a/img.png b/img.png
index 1234567..89abcde 100644
Binary files a/img.png and b/img.png differ
"""

NO_NEWLINE_MARKER = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -1,2 +1,2 @@
 line1
-line2
\\ No newline at end of file
+line2-changed
\\ No newline at end of file
"""

MULTI_FILE = """\
diff --git a/a.py b/a.py
index 1234567..89abcde 100644
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-a
+aa
diff --git a/b.js b/b.js
index 2345678..9abcdef 100644
--- a/b.js
+++ b/b.js
@@ -1 +1 @@
-b
+bb
"""

SINGLE_LINE_HUNK = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -5 +5 @@
-old
+new
"""

SECTION_HEADING = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -10,3 +10,3 @@ def my_function():
 line10
-line11
+line11-new
 line12
"""


# ─── parse_diff: structure and line numbers ──────────────────────────────────


def test_simple_modification_structure() -> None:
    parsed = parse_diff(SIMPLE_MOD)

    assert isinstance(parsed, ParsedDiff)
    assert parsed.raw_size_bytes == len(SIMPLE_MOD.encode("utf-8"))
    assert len(parsed.files) == 1

    file = parsed.files[0]
    assert file.old_path == "src/foo.py"
    assert file.new_path == "src/foo.py"
    assert file.status is FileStatus.MODIFIED
    assert file.is_binary is False
    assert file.language == "python"
    assert len(file.hunks) == 1


def test_simple_modification_line_numbers() -> None:
    [file] = parse_diff(SIMPLE_MOD).files
    [hunk] = file.hunks

    assert hunk.old_start == 1
    assert hunk.old_count == 3
    assert hunk.new_start == 1
    assert hunk.new_count == 4
    assert [(line.kind, line.old_line_no, line.new_line_no) for line in hunk.lines] == [
        ("context", 1, 1),
        ("removed", 2, None),
        ("added", None, 2),
        ("added", None, 3),
        ("context", 3, 4),
    ]


def test_multi_hunk_line_numbers_stay_correct() -> None:
    [file] = parse_diff(MULTI_HUNK).files
    assert len(file.hunks) == 2

    first, second = file.hunks
    # First hunk anchors at line 1, second at line 10.
    assert first.new_start == 1
    assert second.new_start == 10
    # The second hunk inserts an extra line, so its added lines sit at 12 and 13.
    added_new_lines = [line.new_line_no for line in second.lines if line.kind == "added"]
    assert added_new_lines == [11, 12]


# ─── parse_diff: file statuses ───────────────────────────────────────────────


def test_added_file() -> None:
    [file] = parse_diff(ADDED_FILE).files

    assert file.status is FileStatus.ADDED
    assert file.old_path is None
    assert file.new_path == "src/new.py"
    assert len(file.hunks) == 1

    [hunk] = file.hunks
    assert hunk.old_start == 0
    assert hunk.old_count == 0
    assert hunk.new_start == 1
    assert hunk.new_count == 3
    assert all(line.kind == "added" for line in hunk.lines)
    assert [line.new_line_no for line in hunk.lines] == [1, 2, 3]


def test_deleted_file() -> None:
    [file] = parse_diff(DELETED_FILE).files

    assert file.status is FileStatus.DELETED
    assert file.old_path == "src/old.py"
    assert file.new_path is None
    assert len(file.hunks) == 1

    [hunk] = file.hunks
    assert hunk.new_start == 0
    assert hunk.new_count == 0
    assert all(line.kind == "removed" for line in hunk.lines)


def test_renamed_file_no_content_change() -> None:
    [file] = parse_diff(RENAMED_NO_CONTENT).files

    assert file.status is FileStatus.RENAMED
    assert file.old_path == "src/old.py"
    assert file.new_path == "src/new.py"
    assert file.hunks == []


def test_renamed_file_with_content_change() -> None:
    [file] = parse_diff(RENAMED_WITH_CONTENT).files

    assert file.status is FileStatus.RENAMED
    assert file.old_path == "src/old.py"
    assert file.new_path == "src/new.py"
    assert len(file.hunks) == 1
    assert any(line.kind == "added" for line in file.hunks[0].lines)


def test_binary_file_does_not_crash_and_has_no_hunks() -> None:
    [file] = parse_diff(BINARY_FILE).files

    assert file.is_binary is True
    assert file.hunks == []
    assert file.new_path == "img.png"


# ─── parse_diff: format edge cases ───────────────────────────────────────────


def test_multi_file_diff() -> None:
    parsed = parse_diff(MULTI_FILE)

    assert len(parsed.files) == 2
    assert parsed.files[0].new_path == "a.py"
    assert parsed.files[0].language == "python"
    assert parsed.files[1].new_path == "b.js"
    assert parsed.files[1].language == "javascript"


def test_no_newline_marker_is_skipped() -> None:
    [file] = parse_diff(NO_NEWLINE_MARKER).files
    [hunk] = file.hunks

    # The "\ No newline at end of file" lines must not appear as content.
    assert all(not line.content.startswith("\\ No newline") for line in hunk.lines)
    # The diff has one context line, one removed, one added — three total.
    assert len(hunk.lines) == 3
    kinds = [line.kind for line in hunk.lines]
    assert kinds == ["context", "removed", "added"]


def test_single_line_hunk_with_omitted_counts() -> None:
    [file] = parse_diff(SINGLE_LINE_HUNK).files
    [hunk] = file.hunks

    # Omitted counts default to 1 per the unified-diff spec.
    assert hunk.old_start == 5
    assert hunk.old_count == 1
    assert hunk.new_start == 5
    assert hunk.new_count == 1


def test_section_heading_is_captured() -> None:
    [file] = parse_diff(SECTION_HEADING).files
    [hunk] = file.hunks

    assert hunk.section_heading == "def my_function():"


def test_empty_diff_returns_empty_parseddiff() -> None:
    parsed = parse_diff("")

    assert parsed.files == []
    assert parsed.raw_size_bytes == 0


# ─── Language detection ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/foo.py", "python"),
        ("src/foo.pyi", "python"),
        ("web/app.tsx", "typescript"),
        ("web/app.ts", "typescript"),
        ("web/app.jsx", "javascript"),
        ("web/app.js", "javascript"),
        ("cmd/main.go", "go"),
        ("src/lib.rs", "rust"),
        ("Foo.java", "java"),
        ("app.rb", "ruby"),
        ("README.md", None),
        ("data.json", None),
        ("no_extension", None),
    ],
)
def test_language_detection(path: str, expected: str | None) -> None:
    diff = (
        f"diff --git a/{path} b/{path}\n"
        f"index 1234567..89abcde 100644\n"
        f"--- a/{path}\n"
        f"+++ b/{path}\n"
        f"@@ -1 +1 @@\n"
        f"-x\n"
        f"+y\n"
    )
    [file] = parse_diff(diff).files
    assert file.language == expected


# ─── iter_changed_lines ──────────────────────────────────────────────────────


def test_iter_changed_lines_yields_only_added_lines() -> None:
    [file] = parse_diff(SIMPLE_MOD).files

    changed = list(iter_changed_lines(file))
    assert changed == [
        (2, "    return 2"),
        (3, "    # new comment"),
    ]


def test_iter_changed_lines_walks_all_hunks() -> None:
    [file] = parse_diff(MULTI_HUNK).files

    line_numbers = [line_no for line_no, _ in iter_changed_lines(file)]
    assert line_numbers == [2, 11, 12]


def test_iter_changed_lines_empty_for_binary() -> None:
    [file] = parse_diff(BINARY_FILE).files
    assert list(iter_changed_lines(file)) == []


# ─── is_reviewable ───────────────────────────────────────────────────────────


def test_is_reviewable_true_for_normal_modified_file() -> None:
    [file] = parse_diff(SIMPLE_MOD).files
    assert is_reviewable(file, ignore_globs=[]) is True


def test_is_reviewable_false_for_binary() -> None:
    [file] = parse_diff(BINARY_FILE).files
    # Binary "img.png" has no language anyway, but the binary check fires first.
    assert is_reviewable(file, ignore_globs=[]) is False


def test_is_reviewable_false_for_deleted() -> None:
    [file] = parse_diff(DELETED_FILE).files
    assert is_reviewable(file, ignore_globs=[]) is False


def test_is_reviewable_false_for_unknown_language() -> None:
    # JSON has no entry in the language map.
    diff = (
        "diff --git a/config.json b/config.json\n"
        "index 1234567..89abcde 100644\n"
        "--- a/config.json\n"
        "+++ b/config.json\n"
        "@@ -1 +1 @@\n"
        '-{"a": 1}\n'
        '+{"a": 2}\n'
    )
    [file] = parse_diff(diff).files
    assert file.language is None
    assert is_reviewable(file, ignore_globs=[]) is False


def test_is_reviewable_false_for_glob_match() -> None:
    [file] = parse_diff(SIMPLE_MOD).files

    assert is_reviewable(file, ignore_globs=["src/*.py"]) is False
    assert is_reviewable(file, ignore_globs=["unrelated/**"]) is True


# ─── validate_line_anchor ────────────────────────────────────────────────────


def test_validate_line_anchor_true_for_added_line() -> None:
    [file] = parse_diff(SIMPLE_MOD).files
    # Added at new line numbers 2 and 3.
    assert validate_line_anchor(file, 2) is True
    assert validate_line_anchor(file, 3) is True


def test_validate_line_anchor_true_for_context_line() -> None:
    [file] = parse_diff(SIMPLE_MOD).files
    # Context at new line numbers 1 and 4.
    assert validate_line_anchor(file, 1) is True
    assert validate_line_anchor(file, 4) is True


def test_validate_line_anchor_false_for_removed_lines_old_number() -> None:
    # The removed line in MULTI_HUNK was at OLD line 2; the new file does
    # not have a line 2 sourced from that removed line — the new line 2
    # is the *added* replacement. So validation should still pass for
    # line 2 (it exists as an added line). We test a number that is only
    # present on the old side and not on the new side.
    diff = """\
diff --git a/x.py b/x.py
index 1234567..89abcde 100644
--- a/x.py
+++ b/x.py
@@ -1,4 +1,2 @@
 keep
-drop1
-drop2
 tail
"""
    [file] = parse_diff(diff).files
    # New file has two lines: keep (1), tail (2). Old line 4 (tail-old)
    # has no anchor in the new file, even though new_line_no=2 does.
    assert validate_line_anchor(file, 1) is True
    assert validate_line_anchor(file, 2) is True
    assert validate_line_anchor(file, 3) is False
    assert validate_line_anchor(file, 4) is False


def test_validate_line_anchor_false_for_arbitrary_line() -> None:
    [file] = parse_diff(SIMPLE_MOD).files
    # Lines outside any hunk.
    assert validate_line_anchor(file, 999) is False
    assert validate_line_anchor(file, 5) is False


# ─── Model invariants (defensive — these guard against future regressions) ───


def test_diffline_added_requires_new_line_no() -> None:
    with pytest.raises(ValueError, match="added"):
        DiffLine(kind="added", content="x", old_line_no=1, new_line_no=None)


def test_diffline_context_requires_both_line_numbers() -> None:
    with pytest.raises(ValueError, match="context"):
        DiffLine(kind="context", content="x", old_line_no=None, new_line_no=1)


def test_difffile_added_status_forbids_old_path() -> None:
    with pytest.raises(ValueError, match="added files"):
        DiffFile(
            old_path="a.py",
            new_path="a.py",
            status=FileStatus.ADDED,
            hunks=[],
        )


def test_diffhunk_allows_zero_counts() -> None:
    # Added files have `-0,0` headers; deleted files have `+0,0`. Both
    # must construct cleanly.
    DiffHunk(old_start=0, old_count=0, new_start=1, new_count=3, lines=[])
    DiffHunk(old_start=1, old_count=3, new_start=0, new_count=0, lines=[])
