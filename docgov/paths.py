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


def safe_existing(root: Path, rel: str) -> Path | None:
    """只接受项目内已存在的普通路径；符号链接逃逸到项目外时拒绝。"""
    candidate = root / rel
    if not inside(root, candidate) or not candidate.exists():
        return None
    return candidate


def read_text(path: Path, *, max_bytes: int = MAX_TEXT_BYTES) -> str:
    if path.is_symlink() and not inside(path.parent, path):
        return ""
    try:
        if path.stat().st_size > max_bytes:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def walk_files(root: Path, base: Path, suffixes: tuple[str, ...] = (".md",)):
    """遍历时不跟随目录符号链接，不离开项目根。"""
    if not base.is_dir() or not inside(root, base):
        return
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name
            for name in dirnames
            if not (current / name).is_symlink()
            and (current / name).name not in {".git", "node_modules", "__pycache__"}
        ]
        for name in sorted(filenames):
            path = current / name
            if path.is_symlink() and not inside(root, path):
                continue
            if path.suffix.lower() in suffixes:
                yield path