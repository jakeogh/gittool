"""Work time read from commit history: commits no further apart than a
window are one block of work, and a block of one commit counts for a fixed
time."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from pathlib import Path

import click

from .history import PERIOD
from .history import period_cutoff

WORK_INSTANT_METAVAR = "[DATE|PERIOD]"
STAMP = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class Commit:
    repo: Path
    hash: str
    date: datetime
    author: str
    email: str
    subject: str
    added: int
    deleted: int


@dataclass(frozen=True)
class WorkBlock:
    start: datetime
    end: datetime
    commits: tuple[Commit, ...]

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass(frozen=True)
class Tally:
    commits: int
    added: int
    deleted: int
    first: datetime | None
    last: datetime | None


@dataclass(frozen=True)
class WorkReport:
    """The commits of `repos` inside [since, until) by the chosen authors,
    oldest first, and the work blocks they fall into."""

    repos: tuple[Path, ...]
    since: datetime | None
    until: datetime | None
    window: timedelta
    isolated: timedelta
    authors: tuple[str, ...]
    excluded: tuple[str, ...]
    commits: tuple[Commit, ...]
    blocks: tuple[WorkBlock, ...]

    @property
    def seconds(self) -> float:
        return sum(b.seconds for b in self.blocks)

    def by_repo(self) -> dict[Path, Tally]:
        return {r: tally([c for c in self.commits if c.repo == r]) for r in self.repos}

    def by_author(self) -> dict[tuple[str, str], Tally]:
        keys = sorted({(c.author, c.email) for c in self.commits})
        return {
            k: tally([c for c in self.commits if (c.author, c.email) == k])
            for k in keys
        }

    def as_dict(self) -> dict[str, object]:
        total = tally(self.commits)
        return {
            "since": None if self.since is None else self.since.isoformat(),
            "until": None if self.until is None else self.until.isoformat(),
            "window_seconds": self.window.total_seconds(),
            "isolated_seconds": self.isolated.total_seconds(),
            "authors": list(self.authors),
            "excluded_authors": list(self.excluded),
            "total_commits": total.commits,
            "total_added": total.added,
            "total_deleted": total.deleted,
            "total_blocks": len(self.blocks),
            "total_seconds": self.seconds,
            "repos": [
                {"path": str(repo), **tally_dict(t)}
                for repo, t in self.by_repo().items()
            ],
            "seen_authors": [
                {"name": name, "email": email, **tally_dict(t)}
                for (name, email), t in self.by_author().items()
            ],
            "blocks": [
                {
                    "start": b.start.isoformat(),
                    "end": b.end.isoformat(),
                    "seconds": b.seconds,
                    "commits": [
                        {
                            "hash": c.hash,
                            "repo": str(c.repo),
                            "date": c.date.isoformat(),
                            "author": c.author,
                            "email": c.email,
                            "subject": c.subject,
                            "added": c.added,
                            "deleted": c.deleted,
                        }
                        for c in b.commits
                    ],
                }
                for b in self.blocks
            ],
        }

    def text(self) -> str:
        total = tally(self.commits)
        lines = [
            f"since:     {'the first commit' if self.since is None else stamp(self.since)}",
            f"until:     {'the last commit' if self.until is None else stamp(self.until)}",
            f"window:    {format_duration(self.window.total_seconds())}",
            f"isolated:  {format_duration(self.isolated.total_seconds())}",
            f"authors:   {', '.join(self.authors) or 'all'}",
        ]
        if self.excluded:
            lines.append(f"excluded:  {', '.join(self.excluded)}")

        lines += ["", f"repos ({len(self.repos)}):"]
        lines += table(
            ["commits", "added", "deleted", "first", "last", "repo"],
            [
                [t.commits, t.added, t.deleted, stamp(t.first), stamp(t.last), repo]
                for repo, t in self.by_repo().items()
            ],
        )

        authors = self.by_author()
        lines += ["", f"authors ({len(authors)}):"]
        lines += table(
            ["commits", "added", "deleted", "first", "last", "author"],
            [
                [
                    t.commits,
                    t.added,
                    t.deleted,
                    stamp(t.first),
                    stamp(t.last),
                    f"{name} <{email}>",
                ]
                for (name, email), t in authors.items()
            ],
        )

        lines += ["", f"work blocks ({len(self.blocks)}):"]
        lines += table(
            ["block", "start", "end", "duration", "commits", "first commit"],
            [
                [
                    i,
                    stamp(b.start),
                    stamp(b.end),
                    format_duration(b.seconds),
                    len(b.commits),
                    f"{b.commits[0].hash[:8]} {b.commits[0].subject}",
                ]
                for i, b in enumerate(self.blocks, 1)
            ],
        )

        lines += [
            "",
            f"total commits:  {total.commits}",
            f"total lines:    +{total.added} -{total.deleted}",
            f"total blocks:   {len(self.blocks)}",
            f"total work:     {format_duration(self.seconds)} ({self.seconds / 3600:.2f} hours)",
        ]
        return "\n".join(lines)


def tally(commits: Sequence[Commit]) -> Tally:
    return Tally(
        len(commits),
        sum(c.added for c in commits),
        sum(c.deleted for c in commits),
        min((c.date for c in commits), default=None),
        max((c.date for c in commits), default=None),
    )


def tally_dict(t: Tally) -> dict[str, object]:
    return {
        "commits": t.commits,
        "added": t.added,
        "deleted": t.deleted,
        "first": None if t.first is None else t.first.isoformat(),
        "last": None if t.last is None else t.last.isoformat(),
    }


def stamp(when: datetime | None) -> str:
    return "-" if when is None else when.astimezone().strftime(STAMP)


def format_duration(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    """Aligned columns, numbers to the right, the last column unpadded."""
    cells = [[str(c) for c in row] for row in rows]
    last = len(headers) - 1
    widths = [
        max([len(h), *(len(row[i]) for row in cells)]) for i, h in enumerate(headers)
    ]
    right = [
        bool(rows) and all(isinstance(row[i], int) for row in rows)
        for i in range(len(headers))
    ]

    def pad(i: int, cell: str) -> str:
        if i == last:
            return cell
        return cell.rjust(widths[i]) if right[i] else cell.ljust(widths[i])

    def line(row: Sequence[str]) -> str:
        return "  " + "  ".join(pad(i, cell) for i, cell in enumerate(row))

    return [line(headers), *(line(row) for row in cells)]


def parse_instant(value: str) -> datetime:
    """A period back from now (6months), or an ISO 8601 date or datetime,
    local when it names no zone and midnight when it names no time."""
    if m := PERIOD.fullmatch(value):
        return period_cutoff(int(m[1]), m[2])
    return datetime.fromisoformat(value).astimezone()


def click_work_instant(
    ctx: click.Context,
    param: click.Parameter,
    value: str | None,
) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_instant(value)
    except ValueError as e:
        raise click.BadParameter(
            f"expected a period (6months) or an ISO 8601 date or datetime (2024-11-04), got {value!r}"
        ) from e


def repo_commits(repo: Path) -> list[Commit]:
    """Every commit reachable from any ref of repo, by author date, with
    the lines it added and deleted (binary files count for none)."""
    out = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "log",
            "--all",
            "--numstat",
            "--format=%x00%H%x1f%aI%x1f%aN%x1f%aE%x1f%s",
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    commits: list[Commit] = []
    for record in out.split("\0")[1:]:
        head, _, stats = record.partition("\n")
        sha, date, author, email, subject = head.split("\x1f", 4)
        added = deleted = 0
        for line in stats.split("\n"):
            if not line:
                continue
            plus, minus, _ = line.split("\t", 2)
            if plus != "-":
                added += int(plus)
                deleted += int(minus)
        commits.append(
            Commit(
                repo,
                sha,
                datetime.fromisoformat(date),
                author,
                email,
                subject,
                added,
                deleted,
            )
        )
    return commits


def work_blocks(
    commits: Sequence[Commit],
    window: timedelta,
    isolated: timedelta,
) -> list[WorkBlock]:
    """commits, oldest first, cut wherever two are further apart than
    window; a block spans its first commit to its last, and a block of one
    commit spans `isolated`."""
    runs: list[list[Commit]] = []
    for commit in commits:
        if runs and commit.date - runs[-1][-1].date <= window:
            runs[-1].append(commit)
        else:
            runs.append([commit])
    return [
        WorkBlock(
            run[0].date,
            run[-1].date if len(run) > 1 else run[0].date + isolated,
            tuple(run),
        )
        for run in runs
    ]


def calculate_work(
    repos: Sequence[Path],
    since: datetime | None,
    until: datetime | None,
    window: timedelta,
    isolated: timedelta,
    authors: Sequence[str],
    excluded: Sequence[str],
) -> WorkReport:
    """The work report of repos taken together. A commit several repos
    hold is counted once, for the first repo that holds it. authors and
    excluded match an author's name or email exactly; no authors means
    all of them."""
    unique: dict[str, Commit] = {}
    for repo in repos:
        for commit in repo_commits(repo):
            unique.setdefault(commit.hash, commit)

    chosen = sorted(
        (
            c
            for c in unique.values()
            if (since is None or c.date >= since)
            and (until is None or c.date < until)
            and (not authors or c.author in authors or c.email in authors)
            and c.author not in excluded
            and c.email not in excluded
        ),
        key=lambda c: (c.date, c.hash),
    )
    return WorkReport(
        tuple(repos),
        since,
        until,
        window,
        isolated,
        tuple(authors),
        tuple(excluded),
        tuple(chosen),
        tuple(work_blocks(chosen, window, isolated)),
    )
