#!/usr/bin/env python3
import os
import sys
from pathlib import Path
from signal import SIG_DFL
from signal import SIGPIPE
from signal import signal

import click
import hs
from asserttool import ic
from asserttool import icp
from click_auto_help import AHGroup
from clicktool import click_add_options
from clicktool import click_global_options
from clicktool import tvic
from dulwich.repo import Repo
from walkup_until_found import walkup_until_found
from with_chdir import chdir

from .history import GIT_LIMIT_METAVAR
from .history import GitLimit
from .history import click_git_limit
from .history import export_repo
from .strip_comments import strip_repo_copy

signal(SIGPIPE, SIG_DFL)


def _stdin_paths() -> list[bytes]:
    return [line for line in sys.stdin.buffer.read().split(b"\n") if line]


def find_repo_root(path: Path) -> Path:
    ic(path)
    return walkup_until_found(path=path, name=".git").parent


def get_repo_hashes(path: Path) -> list[str]:
    ic(path)
    with chdir(path):
        results = hs.Command("git")(["rev-list", "--all", "--full-history"])
    return results.splitlines()


def timestamp_for_commit(commit: str) -> int:
    _tsc = hs.Command("git")
    _tsc.bake("log")
    _tsc.bake("-1", commit, "--pretty=format:%ct")
    return int(str(_tsc(_tty_out=False)).strip())


def seconds_between_commits(commit1: str, commit2: str) -> int:
    return abs(timestamp_for_commit(commit2) - timestamp_for_commit(commit1))


def unstaged_commits_exist(path: Path) -> bool:
    repo_root = find_repo_root(path=path)
    ic(path, repo_root)
    with chdir(repo_root):
        # diff-index answers from the index's stat data, so a file rewritten
        # with the content it already had -- what an editor does on every
        # save -- reads as modified until the index is reconciled with the
        # working tree. Exits non-zero when entries needed updating, which is
        # the ordinary case for the file just saved.
        hs.Command("git")("update-index", "--refresh", _ok_code=[0, 1])
        git_command = hs.Command("git")
        git_command.bake("diff-index", "HEAD")
        ic(git_command)
        results = git_command(_tty_out=False).splitlines()
        icp(results)
        relative_path = path.relative_to(repo_root)
        for result in results:
            ic(result)
            # ":<mode> <mode> <sha> <sha> <status>\t<path>". Matching the tail
            # of the line instead matched a/b.py against xa/b.py as well.
            if result.split("\t", 1)[-1] == relative_path.as_posix():
                return True
    return False


def get_remotes(repo_path: Path) -> list[dict[str, str]]:
    repo = Repo(repo_path)
    remotes = []
    for config_file in repo.get_config_stack().backends:
        for k, v in config_file.items():
            ic(f"{k=}", f"{v=}")
            if k[0] == b"remote":
                remotes.append({k[1].decode("utf8"): v[b"url"].decode("utf8")})
    return remotes


def commits_between_inclusive(commit1: str, commit2: str) -> int:
    assert commit1 != commit2
    assert len(commit1) == len(commit2)
    _rev_list_command = hs.Command("git")
    _rev_list_command.bake("rev-list")
    _rev_list_command.bake("--count", f"{commit1}..{commit2}")
    _commit_count = abs(int(str(_rev_list_command(_tty_out=False)).strip())) + 1
    ic(_commit_count)
    return _commit_count


@click.group(no_args_is_help=True, cls=AHGroup)
@click_add_options(click_global_options)
@click.pass_context
def cli(
    ctx,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
):
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )


@cli.command("list-paths")
@click.argument("repo_paths", type=str, nargs=-1)
@click_add_options(click_global_options)
@click.pass_context
def list_paths(
    ctx,
    repo_paths: tuple[str, ...],
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    iterator = repo_paths if repo_paths else _stdin_paths()
    for index, _path in enumerate(iterator):
        repo_path = Path(os.fsdecode(_path)).resolve()
        repo = Repo(repo_path)
        for entry in repo.open_index():
            repo_file_path = repo_path / Path(os.fsdecode(entry))
            ic(index, repo_path, repo_file_path)
            encoded = os.fsencode(repo_file_path.as_posix())
            print({entry: encoded} if dict_output else encoded, flush=True)


@cli.command("list-remotes")
@click.argument("repo_paths", type=str, nargs=-1)
@click_add_options(click_global_options)
@click.pass_context
def list_remotes(
    ctx,
    repo_paths: tuple[str, ...],
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    iterator = repo_paths if repo_paths else _stdin_paths()
    for _path in iterator:
        repo_path = Path(os.fsdecode(_path)).resolve()
        for remote in get_remotes(repo_path=repo_path):
            print({None: remote} if dict_output else remote, flush=True)


@cli.command("unstaged-commit")
@click.argument("path", type=str, nargs=1)
@click_add_options(click_global_options)
@click.pass_context
def unstaged_commit(
    ctx,
    path: str,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    result = unstaged_commits_exist(path=Path(path).resolve())
    print({None: result} if dict_output else result, flush=True)


@cli.command()
@click.argument("commit1", type=str, nargs=1)
@click.argument("commit2", type=str, nargs=1)
@click_add_options(click_global_options)
@click.pass_context
def count_commits(
    ctx,
    commit1: str,
    commit2: str,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    _count = commits_between_inclusive(commit1, commit2)
    print({None: _count} if dict_output else _count, flush=True)


@cli.command("seconds-between-commits")
@click.argument("commit1", type=str, nargs=1)
@click.argument("commit2", type=str, nargs=1)
@click_add_options(click_global_options)
@click.pass_context
def _seconds_between_commits(
    ctx,
    commit1: str,
    commit2: str,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    _count = seconds_between_commits(commit1, commit2)
    print({None: _count} if dict_output else _count, flush=True)


@cli.command("head")
@click_add_options(click_global_options)
@click.pass_context
def _head(
    ctx,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    _rev_parse = hs.Command("git")
    _rev_parse.bake("rev-parse", "HEAD")
    _rev_parse_result = str(_rev_parse(_tty_out=False)).strip()
    print({None: _rev_parse_result} if dict_output else _rev_parse_result, flush=True)


@cli.command("strip-comments")
@click.argument("repo_path", type=str, nargs=1)
@click.argument("dest_path", type=str, nargs=1)
@click_add_options(click_global_options)
@click.pass_context
def _strip_comments(
    ctx,
    repo_path: str,
    dest_path: str,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    stripped = strip_repo_copy(
        repo_path=Path(repo_path).resolve(),
        dest_path=Path(dest_path).resolve(),
    )
    for _path in stripped:
        print({None: _path.as_posix()} if dict_output else _path.as_posix(), flush=True)


@cli.command("export")
@click.argument(
    "repo_path",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    nargs=1,
)
@click.argument("archive", type=click.Path(dir_okay=False, path_type=Path), nargs=1)
@click.option(
    "--git",
    "limit",
    multiple=True,
    is_flag=False,
    flag_value="all",
    default=("all",),
    metavar=GIT_LIMIT_METAVAR,
    callback=click_git_limit,
    help="history to include, all of it by default; repeat to limit it by period "
    "(7days) and/or size (5MB), whichever is stricter",
)
@click.option(
    "--root",
    type=str,
    default=None,
    help="folder the zip holds the repo under, the repo's name by default",
)
@click_add_options(click_global_options)
@click.pass_context
def _export(
    ctx,
    repo_path: Path,
    archive: Path,
    limit: GitLimit,
    root: str | None,
    verbose_inf: bool,
    dict_output: bool,
    verbose: bool = False,
) -> None:
    tty, verbose = tvic(
        ctx=ctx,
        verbose=verbose,
        verbose_inf=verbose_inf,
        ic=ic,
    )

    export_repo(repo_path, archive, limit, root or repo_path.resolve().name)
    print({None: archive.as_posix()} if dict_output else f"wrote: {archive}", flush=True)
