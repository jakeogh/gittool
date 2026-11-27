"""A repository and its history, cut to a period, a size, or both, for
handing on: copied into another tree, or zipped with its working tree."""

from __future__ import annotations

import calendar
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from pathlib import Path

import click

PERIOD = re.compile(r"(\d+)(day|week|month|year)s?")
SIZE = re.compile(r"(\d+(?:\.\d+)?)(b|kb|mb|gb|kib|mib|gib)", re.IGNORECASE)
UNITS = {
    "b": 1,
    "kb": 10**3,
    "mb": 10**6,
    "gb": 10**9,
    "kib": 2**10,
    "mib": 2**20,
    "gib": 2**30,
}
GIT_LIMIT_METAVAR = "[all|PERIOD|SIZE]"


@dataclass(frozen=True)
class GitLimit:
    """How much history to keep: commits since `cutoff`, and no more than
    `cap` bytes of .git, whichever is stricter; neither, all of it."""

    cutoff: datetime | None
    cap: int | None

    @property
    def everything(self) -> bool:
        return self.cutoff is None and self.cap is None


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, check=True, text=True
    ).stdout.strip()


def tree_files(root: Path) -> list[Path]:
    """Every file, symlink and empty directory under root; root itself
    when it is not a directory."""
    if not root.is_dir():
        return [root]
    return sorted(
        p
        for p in root.rglob("*")
        if p.is_symlink() or not p.is_dir() or not any(p.iterdir())
    )


def tracked_files(repo: Path) -> tuple[list[str], list[str]]:
    """The index's files and its submodules, repo-relative."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--stage"],
        capture_output=True,
        check=True,
        text=True,
    )
    files: list[str] = []
    submodules: list[str] = []
    for entry in proc.stdout.split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        if meta.split()[0] == "160000":
            submodules.append(path)
        else:
            files.append(path)
    return files, submodules


def untracked_files(repo: Path) -> list[str]:
    """Files in the working tree git does not track and does not ignore."""
    out = git("-C", str(repo), "ls-files", "-z", "--others", "--exclude-standard")
    return [p for p in out.split("\0") if p]


def period_cutoff(n: int, unit: str) -> datetime:
    now = datetime.now().astimezone()
    if unit in ("day", "week"):
        return now - timedelta(days=n * (7 if unit == "week" else 1))
    year, month = divmod(
        now.year * 12 + now.month - 1 - n * (12 if unit == "year" else 1), 12
    )
    month += 1
    return now.replace(
        year=year, month=month, day=min(now.day, calendar.monthrange(year, month)[1])
    )


def parse_git_limit(values: Sequence[str]) -> GitLimit:
    """'all' alone, or at most one period (6months) and one size (100MB)."""
    if tuple(values) == ("all",):
        return GitLimit(None, None)
    cutoff: datetime | None = None
    cap: int | None = None
    for value in values:
        if (m := PERIOD.fullmatch(value)) and cutoff is None:
            cutoff = period_cutoff(int(m[1]), m[2])
        elif (m := SIZE.fullmatch(value)) and cap is None:
            cap = int(float(m[1]) * UNITS[m[2].lower()])
        else:
            raise ValueError(
                f"expected 'all' alone, or at most one period (6months) and one size (100MB), got {tuple(values)!r}"
            )
    return GitLimit(cutoff, cap)


def click_git_limit(
    ctx: click.Context,
    param: click.Parameter,
    values: tuple[str, ...],
) -> GitLimit | None:
    """A repeatable [all|PERIOD|SIZE] option's limit; None when it was
    not given."""
    if not values:
        return None
    try:
        return parse_git_limit(values)
    except ValueError as e:
        raise click.BadParameter(str(e)) from e


def build_git(
    repo: Path,
    dest: Path,
    cutoff: datetime,
) -> int:
    """dest/.git: every branch and tag of repo with a commit since cutoff,
    and HEAD, shallow at cutoff; the number of refs left out."""
    gitdir = str(dest / ".git")
    url = f"file://{repo}"
    since = f"--shallow-since={cutoff.isoformat()}"
    floor = cutoff.timestamp()

    if (dest / ".git").exists():
        shutil.rmtree(dest / ".git")
    fmt = git(
        "-C",
        str(repo),
        "rev-parse",
        "--show-object-format",
    )
    git(
        "init",
        "--quiet",
        "--bare",
        "--template=",
        f"--object-format={fmt}",
        gitdir,
    )

    refs: list[str] = []
    dropped = 0
    listing = git(
        "-C",
        str(repo),
        "for-each-ref",
        "--format=%(refname) %(committerdate:unix) %(*committerdate:unix)",
        "refs/heads",
        "refs/tags",
    )
    for line in listing.splitlines():
        ref, _, stamps = line.partition(" ")
        stamp = stamps.split()
        if stamp and int(stamp[0]) >= floor:
            refs.append(ref)
        else:
            dropped += 1
    if refs:
        git(
            "--git-dir",
            gitdir,
            "fetch",
            "--quiet",
            "--no-tags",
            since,
            url,
            *(f"+{r}:{r}" for r in refs),
        )

    stale = int(git("-C", str(repo), "log", "-1", "--format=%ct", "HEAD")) < floor
    git(
        "--git-dir",
        gitdir,
        "fetch",
        "--quiet",
        "--no-tags",
        "--depth=1" if stale else since,
        url,
        "+HEAD:refs/dev/head",
    )
    head = git(
        "-C",
        str(repo),
        "rev-parse",
        "--symbolic-full-name",
        "HEAD",
    )
    if head == "HEAD":
        git(
            "--git-dir",
            gitdir,
            "update-ref",
            "--no-deref",
            "HEAD",
            "refs/dev/head",
        )
    else:
        if head not in refs:
            git(
                "--git-dir",
                gitdir,
                "update-ref",
                head,
                "refs/dev/head",
            )
        git(
            "--git-dir",
            gitdir,
            "symbolic-ref",
            "HEAD",
            head,
        )
    git(
        "--git-dir",
        gitdir,
        "update-ref",
        "-d",
        "refs/dev/head",
    )
    (dest / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
    git(
        "--git-dir",
        gitdir,
        "repack",
        "-a",
        "-d",
        "-q",
        "--no-write-bitmap-index",
    )

    common = Path(
        git("-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir")
    )
    shutil.copy2(common / "config", dest / ".git" / "config")
    git(
        "-C",
        str(dest),
        "read-tree",
        "HEAD",
    )
    return dropped


def limited_git(
    repo: Path,
    dest: Path,
    limit: GitLimit,
) -> None:
    """dest/.git cut to the limit: the earliest cutoff whose build fits
    the cap, found by bisecting the commit times."""
    cuts = [limit.cutoff or datetime.fromtimestamp(0).astimezone()]
    if limit.cap is not None:
        log = git(
            "-C",
            str(repo),
            "log",
            "--format=%ct",
            "--branches",
            "--tags",
            "HEAD",
        )
        stamps = sorted({int(s) for s in log.split()})
        cuts += [
            datetime.fromtimestamp(s).astimezone()
            for s in stamps
            if s > cuts[0].timestamp()
        ]
        cuts.append(datetime.fromtimestamp(stamps[-1] + 1).astimezone())

    at, size, dropped, builds = -1, 0, 0, 0

    def fits(i: int) -> bool:
        nonlocal at, size, dropped, builds
        dropped = build_git(repo, dest, cuts[i])
        at, size, builds = (
            i,
            sum(p.lstat().st_size for p in tree_files(dest / ".git")),
            builds + 1,
        )
        return limit.cap is None or size <= limit.cap

    lo, hi = 0, len(cuts) - 1
    if not fits(lo) and fits(hi):
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if fits(mid):
                hi = mid
            else:
                lo = mid
        if at != hi:
            fits(hi)

    if limit.cap is not None and at == len(cuts) - 1:
        span = "HEAD only"
    elif at == 0 and limit.cutoff is None:
        span = "full history"
    else:
        span = f"since {cuts[at]:%Y-%m-%d}"
    capped = (
        f", {limit.cap / 1e6:.2f}MB cap hit after {builds} builds"
        if limit.cap is not None and at > 0
        else ""
    )
    print(f"  git {span} ({size / 1e6:.2f}MB{capped}): {repo / '.git'}")
    if dropped:
        print(f"  dropping {dropped} refs older than cutoff")
    if limit.cap is not None and size > limit.cap:
        print(
            f"WARNING: {repo / '.git'} is {size / 1e6:.2f}MB with HEAD alone, over the {limit.cap / 1e6:.2f}MB cap",
            file=sys.stderr,
        )


def copy_git(repo: Path, dest: Path, limit: GitLimit) -> list[str]:
    """repo's .git as dest/.git: all of it as it is, or cut to the limit;
    the paths written, dest-relative."""
    if not (repo / ".git").exists():
        print(f"  ERROR no .git: {repo}", file=sys.stderr)
        sys.exit(1)
    if limit.everything:
        print(f"  including git dir: {repo / '.git'}")
        written: list[str] = []
        for source in tree_files(repo / ".git"):
            rel = source.relative_to(repo).as_posix()
            target = dest / rel
            if source.is_dir() and not source.is_symlink():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target, follow_symlinks=False)
            written.append(rel)
        return written
    limited_git(repo, dest, limit)
    return [p.relative_to(dest).as_posix() for p in tree_files(dest / ".git")]


def export_repo(repo: Path, archive: Path, limit: GitLimit, root: str) -> list[str]:
    """repo as one zip under `root`: its working tree as it is now, every
    file git tracks or does not ignore, and its history cut to the limit;
    the members written."""
    repo = repo.resolve()
    files, submodules = tracked_files(repo)
    for sub in submodules:
        print(f"  skipping submodule: {sub}")
    # a tracked file deleted from the working tree is not in the tree as it is now
    present = [rel for rel in files if (repo / rel).is_symlink() or (repo / rel).exists()]
    members: list[str] = []
    with tempfile.TemporaryDirectory() as staging, zipfile.ZipFile(
        archive,
        "w",
        zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as zf:
        for rel in sorted(set(present) | set(untracked_files(repo))):
            zf.write(repo / rel, f"{root}/{rel}")
            members.append(f"{root}/{rel}")
        stage = Path(staging)
        for rel in copy_git(repo, stage, limit):
            zf.write(stage / rel, f"{root}/{rel}")
            members.append(f"{root}/{rel}")
    return members
