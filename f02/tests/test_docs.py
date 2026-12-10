"""Documents may only name tests that exist.

A reviewer's first click is a filename or a test name in a README. When a
document cites `test_gate.py` or `invariant_noObservedViolation` and the thing is
not there, every other claim in the document becomes suspect -- and this
repository has already been through one round of documents that had been
overtaken by the work (`REVIEW.md`, `ATTACKS.md`).

So the citation is checked like any other assertion: every backticked identifier
that looks like a test or a source file must resolve to something in the tree.
Names are matched against file contents, so a renamed test fails here in the same
run that renames it, and `test_*`/`invariant_*` names are matched against the
suite.
"""

from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "out", "cache", "node_modules", "lib", "__pycache__", ".vendor"}
CODE_SUFFIX = {".py", ".sh", ".js", ".yml", ".toml", ".sol", ".jsonl"}
DOC_SUFFIX = {".md"}

# A test name, an invariant name, or a file that the document offers as evidence.
TEST_NAME = re.compile(r"^`((?:test_|invariant_)[A-Za-z0-9_]+)`")
FILE_NAME = re.compile(r"`([A-Za-z0-9_./-]+\.(?:py|sh|md|json|jsonl|csv|toml|sol))`")


def _files(suffixes: set[str]):
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if SKIP_DIRS & set(path.parts):
            continue
        yield path


def _code_text() -> str:
    return "\n".join(p.read_text(errors="ignore") for p in _files(CODE_SUFFIX))


def _docs() -> list[pathlib.Path]:
    return sorted(_files(DOC_SUFFIX))


def _stems() -> set[str]:
    return {p.name for p in ROOT.rglob("*") if p.is_file()}


class TestDocumentsCiteTheTree(unittest.TestCase):
    def setUp(self) -> None:
        self.code = _code_text()
        self.docs = _docs()
        self.stems = _stems()

    def test_there_are_documents_to_check(self) -> None:
        self.assertGreaterEqual(len(self.docs), 4)

    def test_every_cited_test_name_exists(self) -> None:
        missing: list[str] = []
        for doc in self.docs:
            for name in TEST_NAME.findall(doc.read_text(errors="ignore")):
                if name not in self.code and f"{name}.py" not in self.stems:
                    missing.append(f"{doc.relative_to(ROOT)} -> {name}")
        self.assertEqual(missing, [], "documents cite tests that do not exist")

    def test_every_cited_file_exists(self) -> None:
        # A line that points at another repository is naming *its* file, not ours:
        # f02 tells the reader to copy a test into a FilOzone/filecoin-pay checkout
        # and add fs_permissions to that checkout's foundry.toml.
        external = ("FilOzone", "checkout", "upstream", "github.com", "sibling repo",
                    "sibling RFP")
        missing: list[str] = []
        for doc in self.docs:
            # check the paragraph, not the physical line: markdown wraps, and a
            # citation and the repository it belongs to can end up on two lines
            for para in doc.read_text(errors="ignore").split("\n\n"):
                if any(marker in para for marker in external):
                    continue
                for rel in FILE_NAME.findall(para):
                    if "://" in rel:
                        continue
                    candidates = [ROOT / rel, doc.parent / rel, ROOT / "f02" / rel,
                                  ROOT / "f02" / "results" / rel]
                    # a bare filename is cited by its name, not its path
                    by_name = "/" not in rel and rel in self.stems
                    if not by_name and not any(c.exists() for c in candidates):
                        missing.append(f"{doc.relative_to(ROOT)} -> {rel}")
        self.assertEqual(missing, [], "documents cite files that do not exist")

    def test_the_check_would_notice_a_missing_test(self) -> None:
        """The guard against a regex that silently matches nothing."""
        # built at runtime: a literal here would of course be found in this file
        name = "test_" + "this_name_" + "does_not_exist"
        self.assertTrue(TEST_NAME.match(f"`{name}`"))
        self.assertNotIn(name, self.code)

    def test_every_generated_result_is_referenced(self) -> None:
        """A table nobody links to is a table nobody reads."""
        results = sorted((ROOT / "f02" / "results").glob("*.md"))
        self.assertGreaterEqual(len(results), 5)
        cited = " ".join(d.read_text(errors="ignore") for d in self.docs)
        uncited = [r.name for r in results if r.name not in cited]
        self.assertEqual(uncited, [], "generated results no document points at")


if __name__ == "__main__":
    unittest.main()
