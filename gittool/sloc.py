"""Source lines of code in the files a repository tracks: the lines with
code left on them once strip_comments takes their comments out, by
language."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .history import tracked_files
from .strip_comments import source_encoding
from .strip_comments import source_language
from .strip_comments import strip_source
from .work import table


@dataclass(frozen=True)
class Lines:
    files: int
    blank: int
    comment: int
    code: int

    def __add__(self, other: Lines) -> Lines:
        return Lines(
            self.files + other.files,
            self.blank + other.blank,
            self.comment + other.comment,
            self.code + other.code,
        )


NO_LINES = Lines(0, 0, 0, 0)
SKIPPED_EXAMPLES = 3


def file_type(rel: str) -> str:
    """rel's suffix, or its name when it has none, as LICENSE or .gitignore."""
    path = Path(rel)
    return path.suffix or path.name


@dataclass(frozen=True)
class RepoLines:
    """The lines of repo's tracked files by language, and its tracked files
    in no language strip_comments knows, relative to repo."""

    repo: Path
    languages: dict[str, Lines]
    skipped: tuple[str, ...]

    @property
    def total(self) -> Lines:
        return sum(self.languages.values(), NO_LINES)


@dataclass(frozen=True)
class SlocReport:
    repos: tuple[RepoLines, ...]

    @property
    def total(self) -> Lines:
        return sum((r.total for r in self.repos), NO_LINES)

    def by_language(self) -> dict[str, Lines]:
        out: dict[str, Lines] = {}
        for r in self.repos:
            for language, lines in r.languages.items():
                out[language] = out.get(language, NO_LINES) + lines
        return dict(sorted(out.items()))

    def skipped_by_type(self) -> dict[str, list[str]]:
        """The skipped files as repo/path by file_type, commonest type first."""
        out: dict[str, list[str]] = {}
        for r in self.repos:
            for rel in r.skipped:
                out.setdefault(file_type(rel), []).append(f"{r.repo.name}/{rel}")
        return dict(sorted(out.items(), key=lambda item: (-len(item[1]), item[0])))

    def text(self) -> str:
        lines = [f"repos ({len(self.repos)}):"]
        lines += table(
            ["files", "blank", "comment", "code", "skipped", "repo"],
            [
                [t.files, t.blank, t.comment, t.code, len(r.skipped), r.repo]
                for r in self.repos
                for t in (r.total,)
            ],
        )

        languages = self.by_language()
        lines += ["", f"languages ({len(languages)}):"]
        lines += table(
            ["files", "blank", "comment", "code", "language"],
            [
                [t.files, t.blank, t.comment, t.code, language]
                for language, t in languages.items()
            ],
        )

        by_type = self.skipped_by_type()
        lines += ["", f"skipped by type ({len(by_type)}):"]
        lines += table(
            ["files", "type", "examples"],
            [
                [len(paths), kind, ", ".join(paths[:SKIPPED_EXAMPLES])]
                for kind, paths in by_type.items()
            ],
        )

        total = self.total
        skipped = sum(len(r.skipped) for r in self.repos)
        lines += [
            "",
            f"total files:    {total.files} ({skipped} skipped, in no language strip_comments knows)",
            f"total blank:    {total.blank}",
            f"total comment:  {total.comment}",
            f"total code:     {total.code}",
        ]
        return "\n".join(lines)


def non_blank(src: str) -> int:
    return sum(1 for line in io.StringIO(src) if line.strip())


def file_lines(language: str, data: bytes) -> Lines:
    """A line with code and a comment on it counts as code; a shebang and
    an encoding declaration count as comments."""
    encoding, errors = source_encoding(language, data)
    src = data.decode(encoding, errors)
    total = len(io.StringIO(src).readlines())
    blank = total - non_blank(src)
    code = non_blank(strip_source(language, src, keep_directives=False))
    comment = total - blank - code
    assert comment >= 0, (language, total, blank, code)
    return Lines(1, blank, comment, code)


def repo_lines(repo: Path) -> RepoLines:
    """The working tree's copy of each tracked file; symlinks, submodules
    and tracked files deleted from the working tree count for nothing."""
    files, _ = tracked_files(repo)
    languages: dict[str, Lines] = {}
    skipped: list[str] = []
    for rel in files:
        path = repo / rel
        if path.is_symlink() or not path.exists():
            continue
        language = source_language(path)
        if language is None:
            skipped.append(rel)
            continue
        languages[language] = languages.get(language, NO_LINES) + file_lines(
            language, path.read_bytes()
        )
    return RepoLines(repo, dict(sorted(languages.items())), tuple(skipped))


def calculate_sloc(repos: Sequence[Path]) -> SlocReport:
    return SlocReport(tuple(repo_lines(repo) for repo in repos))
