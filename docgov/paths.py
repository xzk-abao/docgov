"""路径约束：项目内操作、符号链接与大小边界。"""

from __future__ import annotations

import os
from pathlib import Path

MAX_TEXT_BYTES = 2 * 1024 * 1024


def inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def read_text_status(
    path: Path, *, max_bytes: int = MAX_TEXT_BYTES
) -> tuple[str, str | None]:
    """读取文本并返回 (text, skip_reason)；reason 非空时调用方必须报告而未读到内容。"""
    if path.is_symlink() and not inside(path.parent, path):
        return "", "符号链接指向项目外，未读取"
    try:
        if path.stat().st_size > max_bytes:
            return "", f"文件超过 {max_bytes // (1024 * 1024)} MiB，未读取"
        data = path.read_bytes()
    except OSError as error:
        return "", f"无法读取：{error}"
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding), None
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore"), None


def read_text(path: Path, *, max_bytes: int = MAX_TEXT_BYTES) -> str:
    return read_text_status(path, max_bytes=max_bytes)[0]


def walk_files(
    root: Path,
    base: Path,
    suffixes: tuple[str, ...] = (".md",),
    *,
    skip_dirs: set[str] | frozenset[str] | None = None,
):
    """遍历时不跟随目录符号链接，不离开项目根；skip_dirs 在遍历阶段剪枝。"""
    if not base.is_dir() or not inside(root, base):
        return
    hard_skip = {".git", "node_modules", "__pycache__"}
    skip = hard_skip | {name.lower() for name in (skip_dirs or ())}
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name
            for name in dirnames
            if name.lower() not in skip
            and not (current / name).is_symlink()
        ]
        for name in sorted(filenames):
            path = current / name
            if path.is_symlink() and not inside(root, path):
                continue
            if path.suffix.lower() in suffixes:
                yield path