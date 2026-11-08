import io
import os
import re
import shutil
import subprocess
import tempfile
import tokenize
from pathlib import Path

from asserttool import ic

_CODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")


def _eol(src: str, i: int) -> int:
    if src.startswith("\r\n", i):
        return i + 2
    if i < len(src) and src[i] in "\r\n":
        return i + 1
    return i


def _pop_blanks(out: list[str]) -> None:
    while out and out[-1] in " \t":
        out.pop()


def _quoted(src: str, i: int, out: list[str], *, splice: bool) -> int:
    quote = src[i]
    out.append(quote)
    i += 1
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in "\r\n":
            return i
        out.append(ch)
        i += 1
        if ch == "\\":
            if i < n and src[i] not in "\r\n":
                out.append(src[i])
                i += 1
            elif splice and i < n:  # backslash-newline splice inside a C literal
                j = _eol(src, i)
                out.append(src[i:j])
                i = j
            continue
        if ch == quote:
            return i
    return i


def strip_c(src: str) -> str:
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        if src.startswith("//", i):
            _pop_blanks(out)
            i += 2
            while i < n and src[i] not in "\r\n":
                if src[i] == "\\" and (j := _eol(src, i + 1)) > i + 1:  # spliced // comment
                    i = j
                else:
                    i += 1
            if not out or out[-1] == "\n":
                i = _eol(src, i)
        elif src.startswith("/*", i):
            i += 2
            while i < n and not src.startswith("*/", i):
                i += 1
            i = min(i + 2, n)
            if i >= n or src[i] in "\r\n":
                _pop_blanks(out)
                if not out or out[-1] == "\n":
                    i = _eol(src, i)
            elif out and out[-1] not in " \t\n":
                out.append(" ")  # int/*x*/y -> int y
        elif src[i] == '"' or (src[i] == "'" and not (out and out[-1].isdigit())):  # digit guard: C23 1'000'000
            i = _quoted(src, i, out, splice=True)
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


def strip_zig(src: str) -> str:
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        if src.startswith("//", i):
            _pop_blanks(out)
            while i < n and src[i] not in "\r\n":
                i += 1
            if not out or out[-1] == "\n":
                i = _eol(src, i)
        elif src.startswith("\\\\", i):  # multiline string line: rest of line is literal
            while i < n and src[i] not in "\r\n":
                out.append(src[i])
                i += 1
        elif src[i] in "\"'":
            i = _quoted(src, i, out, splice=False)
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


def strip_python(src: str) -> str:
    lines = src.splitlines(keepends=True)
    drop: list[int] = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type != tokenize.COMMENT:
            continue
        row, col = tok.start[0] - 1, tok.start[1]
        line = lines[row]
        if line[:col].strip():
            lines[row] = line[:col].rstrip(" \t") + line[tok.end[1]:]
        elif not (row == 0 and tok.string.startswith("#!")) and not (
            row < 2 and _CODING.match(line)  # PEP 263 declaration must survive
        ):
            drop.append(row)
    for row in reversed(drop):
        del lines[row]
    return "".join(lines)


def strip_file(path: Path) -> bool:
    data = path.read_bytes()
    match path.suffix:
        case ".py" | ".pyi":
            enc, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
            out = strip_python(data.decode(enc)).encode(enc)
        case ".c" | ".h":
            out = strip_c(data.decode("utf-8", errors="surrogateescape")).encode(
                "utf-8", errors="surrogateescape"
            )
        case ".zig" | ".zon":
            out = strip_zig(data.decode("utf-8", errors="surrogateescape")).encode(
                "utf-8", errors="surrogateescape"
            )
        case _:
            return False
    if out == data:
        return False
    path.write_bytes(out)
    return True


def strip_repo_copy(repo_path: Path, dest_path: Path) -> list[Path]:
    ic(repo_path, dest_path)
    git_dir = repo_path / ".git"
    if not git_dir.is_dir():
        raise ValueError(f"{git_dir} is not a directory (linked worktree or submodule?)")
    dest_path.mkdir(parents=True, exist_ok=True)
    if any(dest_path.iterdir()):
        raise ValueError(f"refusing to write into non-empty {dest_path}")
    # private index: materializes exactly HEAD (not staged changes), never writes into repo .git
    with tempfile.TemporaryDirectory() as tmp:
        env = os.environ | {
            "GIT_DIR": os.fspath(git_dir),
            "GIT_WORK_TREE": os.fspath(dest_path),
            "GIT_INDEX_FILE": f"{tmp}/index",
        }
        subprocess.run(["git", "read-tree", "HEAD"], env=env, check=True)
        subprocess.run(["git", "checkout-index", "-a"], env=env, check=True)
    stripped = [
        _path
        for _path in sorted(dest_path.rglob("*"))
        if _path.is_file() and not _path.is_symlink() and strip_file(_path)
    ]
    shutil.copytree(git_dir, dest_path / ".git", symlinks=True)  # last, so the walk above never enters it
    return stripped
