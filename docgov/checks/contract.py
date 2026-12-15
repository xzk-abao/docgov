#!/usr/bin/env python3
"""项目契约检查：入口文件、必需小节、保鲜、根目录产物、scripts 索引、子契约父链接。

契约内容来自 contract.yaml（由 docgov.config 解析）。只报问题，不改文件。
退出码：0 无错误；1 有错误（strict 时警告也算错误）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from ..config import Contract, parse_contract
from ..paths import read_text
from ..results import CheckOutcome, Diagnostic

README_SPEC = {
    "error": [("事实入口", r"事实入口|权威入口|where.*truth|source of truth")],
    "warn": [
        ("快速开始", r"快速开始|quick ?start|getting started"),
        ("目录地图", r"目录|结构|structure|layout"),
        ("验证", r"验证|verify|verification"),
        ("状态", r"状态|status"),
    ],
}
AGENTS_SPEC = {
    "error": [("命令", r"命令|commands?"), ("边界", r"边界|boundaries|禁止|do not")],
    "warn": [
        ("读的顺序", r"读的顺序|read order|read first"),
        ("验证", r"验证|verification|done"),
        ("提交", r"提交|commit"),
        ("生成物收纳", r"生成物|临时产物|临时文件|scratch|artifacts?"),
    ],
}
CHILD_AGENTS_SPEC = {"error": [], "warn": []}
FRONTMATTER_KEYS = ("owner", "status", "last_verified", "review_due")
STATUSES = {"active", "maintenance", "deprecated", "archived"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEADING_RE = re.compile(r"^#{1,3}\s+(.+)$")
STALE_DAYS = 90
ROOT_MD_ALLOW = {
    "readme.md",
    "agents.md",
    "claude.md",
    "changelog.md",
    "contributing.md",
    "security.md",
    "code_of_conduct.md",
    "license.md",
    "notice.md",
}
TEMP_FILE_PATTERNS = (
    re.compile(r".*\.(?:tmp|temp|bak|backup|orig|rej|swp|swo)$", re.I),
    re.compile(r".*~$"),
    re.compile(r"^(?:新建|未命名|无标题|副本).*$", re.I),
    re.compile(r"^(?:copy of|copy_of)\b.*$", re.I),
    re.compile(r".*副本(?:\.[^.]+)?$", re.I),
)
TEMP_FILE_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
TEMP_DIRS = {".tmp", "tmp"}
# 根目录台账：标准入口与工具目录不要求逐条写进 README
STANDARD_ROOT = {
    "readme.md", "agents.md", "claude.md", "contract.yaml", ".gitignore",
    ".gitattributes", ".editorconfig", ".claudeignore", ".dockerignore",
    ".git", ".claude", ".github", ".vscode", ".idea", ".obsidian",
    ".venv", ".tmp", ".agents", ".codegraph", "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "scripts", "docs",
}
# 日志/字节码/转储；临时文件由 is_temp_name 单独判断
JUNK_PATTERNS = (re.compile(r".*\.(?:log|pyc|pyo|dump)$", re.I),)

SCRIPT_INDEX_EXEMPT_NAMES = {"README.md", ".gitkeep", ".docgov.json"}
SCRIPT_INDEX_EXEMPT_SUFFIXES = {".pyc", ".pyo"}
# 托管基座内部模块不逐个写进项目 scripts/README.md
SCRIPT_INDEX_DEFAULT_EXEMPT = ("scripts/docgov",)


def read(path: Path) -> str:
    return read_text(path)


def run_git(path: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def parse_frontmatter(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if match:
            out[match.group(1)] = match.group(2).strip().strip("\"'")
    return out


def has_heading(text: str, pattern: str) -> bool:
    for line in text.splitlines():
        match = HEADING_RE.match(line)
        if match and re.search(pattern, match.group(1), re.I):
            return True
    return False


def check_headings(name: str, text: str, spec: dict, errors: list, warnings: list) -> None:
    for label, pattern in spec["error"]:
        if not has_heading(text, pattern):
            errors.append(f"{name} 缺少必需小节：{label}")
    for label, pattern in spec["warn"]:
        if not has_heading(text, pattern):
            warnings.append(f"{name} 缺少建议小节：{label}")


def check_readme_freshness(
    text: str, is_git: bool, errors: list, warnings: list, today: dt.date
) -> None:
    meta = parse_frontmatter(text)
    missing = [key for key in FRONTMATTER_KEYS if not meta.get(key)]
    if missing:
        message = f"README frontmatter 缺字段：{', '.join(missing)}"
        (errors if is_git else warnings).append(message)
        return

    status = meta["status"].lower()
    if status not in STATUSES:
        errors.append(
            f"README status 非法：{meta['status']}（允许 {'/'.join(sorted(STATUSES))}）"
        )

    parsed = {}
    for key in ("last_verified", "review_due"):
        value = meta[key]
        if not DATE_RE.match(value):
            errors.append(f"README {key} 不是 YYYY-MM-DD：{value}")
            continue
        try:
            parsed[key] = dt.date.fromisoformat(value)
        except ValueError:
            errors.append(f"README {key} 不是有效日期：{value}")

    if "review_due" in parsed and parsed["review_due"] < today:
        errors.append(f"README review_due 已过期：{parsed['review_due']}")
    if "last_verified" in parsed and (today - parsed["last_verified"]).days > STALE_DAYS:
        warnings.append(f"README last_verified 超过 {STALE_DAYS} 天：{parsed['last_verified']}")

    if status in {"deprecated", "archived"} and not re.search(
        r"后继|已被|归档到|successor|superseded", text, re.I
    ):
        warnings.append("README 标记为 deprecated/archived，但没有写后继或归档去向")


def is_temp_name(name: str) -> bool:
    if name.lower() in TEMP_FILE_NAMES:
        return True
    return any(pattern.match(name) for pattern in TEMP_FILE_PATTERNS)


def is_ignored(name: str, gitignore: str) -> bool:
    lowered = name.lower()
    for raw in gitignore.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern = line.rstrip("/").lower()
        if pattern.startswith("/"):
            pattern = pattern[1:]
        if pattern and (pattern == lowered or fnmatch.fnmatchcase(lowered, pattern)):
            return True
    return False


def root_allowed(name: str, patterns: list[str]) -> bool:
    lowered = name.lower()
    return any(
        fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in patterns if pattern
    )


def check_artifacts(
    path: Path, is_git: bool, contract: Contract, errors: list, warnings: list
) -> None:
    """只查项目根：临时文件、非入口 Markdown、未忽略的临时目录。"""
    try:
        entries = list(path.iterdir())
    except OSError:
        return
    allow = contract.list_value("root_allow")
    gitignore = read(path / ".gitignore").lstrip("﻿") if is_git else ""

    for entry in entries:
        name = entry.name
        if entry.is_dir() and not entry.is_symlink():
            if name.lower() in TEMP_DIRS and is_git and not is_ignored(name, gitignore):
                warnings.append(f"根目录临时目录 {name}/ 未在 .gitignore 排除")
            continue
        if is_temp_name(name):
            errors.append(f"根目录存在临时/草稿文件：{name}（移入 .tmp/ 或删除）")
            continue
        if name.lower().endswith(".md") and name.lower() not in ROOT_MD_ALLOW:
            if not root_allowed(name, allow):
                warnings.append(
                    f"根目录存在非入口 Markdown：{name}（确认是否入口；否则移入 docs/）"
                )


def _boundary_char(char: str) -> bool:
    """只把 ASCII 字母数字和 ._- 当作名字内部字符，避免中文相邻误判。"""
    return char.isascii() and (char.isalnum() or char in "._-")


def _mentioned(name: str, text: str) -> bool:
    """README 里是否把 name 当作独立条目提到（允许 河段数据 这类中文相邻）。"""
    lowered, needle = text.lower(), name.lower()
    start = 0
    while True:
        index = lowered.find(needle, start)
        if index < 0:
            return False
        before = lowered[index - 1] if index else ""
        after = lowered[index + len(needle)] if index + len(needle) < len(lowered) else ""
        if not _boundary_char(before) and not _boundary_char(after):
            return True
        start = index + 1


def _root_entry_allowed(name: str, readme_text: str, patterns: list[str]) -> bool:
    lowered = name.lower()
    if lowered in STANDARD_ROOT:
        return True
    if any(fnmatch.fnmatchcase(lowered, p.lower()) for p in patterns if p):
        return True
    return _mentioned(name, readme_text)


def _is_junk_file(name: str) -> bool:
    return is_temp_name(name) or any(p.match(name) for p in JUNK_PATTERNS)


def check_scripts_index(path: Path, contract: Contract, errors: list[str]) -> None:
    """scripts/ 下文件必须在 scripts/README.md 登记，防止目录回潮。"""
    scripts = path / "scripts"
    if not scripts.is_dir():
        return
    readme = scripts / "README.md"
    exempt_prefixes = tuple(
        item.strip("/") for item in contract.list_value("scripts_index_exempt")
    ) + SCRIPT_INDEX_DEFAULT_EXEMPT
    files: list[Path] = []
    for item in sorted(scripts.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        if "__pycache__" in item.parts:
            continue
        if item.suffix.lower() in SCRIPT_INDEX_EXEMPT_SUFFIXES:
            continue
        if item.name in SCRIPT_INDEX_EXEMPT_NAMES:
            continue
        rel = item.relative_to(path).as_posix()
        if any(rel.startswith(prefix + "/") for prefix in exempt_prefixes):
            continue
        files.append(item)
    if not files and not readme.is_file():
        return
    if not readme.is_file():
        errors.append("scripts/README.md 缺失（scripts/ 下文件必须在索引中登记用途）")
        return
    text = read(readme)
    for item in files:
        if item.name not in text:
            rel = item.relative_to(path).as_posix()
            errors.append(
                f"scripts/ 下未登记脚本：{rel}（在 scripts/README.md 补用途/状态）"
            )


def find_parent_agents(path: Path, git_root: Path | None) -> Path | None:
    parent = path.parent
    while True:
        candidate = parent / "AGENTS.md"
        if candidate.is_file():
            return candidate
        if parent == parent.parent:
            return None
        if git_root is not None and os.path.normcase(str(parent)) == os.path.normcase(str(git_root)):
            return None
        parent = parent.parent


def check_child_parent(path: Path, errors: list, warnings: list) -> None:
    git_root_text = run_git(path, "rev-parse", "--show-toplevel")
    if not git_root_text:
        return
    git_root = Path(git_root_text).resolve()
    try:
        current = path.resolve()
    except OSError:
        return
    if os.path.normcase(str(current)) == os.path.normcase(str(git_root)):
        return

    agents = path / "AGENTS.md"
    if not agents.is_file():
        return
    parent = find_parent_agents(current, git_root)
    if parent is None:
        warnings.append("子目录 AGENTS.md 未找到父契约 AGENTS.md")
        return
    text = read(agents)
    if not re.search(r"父契约|parent", text, re.I) or "AGENTS.md" not in text:
        errors.append(f"子契约 {agents} 缺少父契约链接（父：{parent}）")


def check_claude_adapter(path: Path, errors: list, warnings: list) -> None:
    claude = path / "CLAUDE.md"
    agents = path / "AGENTS.md"
    if not claude.is_file():
        return
    if agents.is_file():
        if "@AGENTS.md" not in read(claude):
            warnings.append("CLAUDE.md 没有 @AGENTS.md 导入；Claude 与共享规则可能分叉")
    else:
        warnings.append("只有 CLAUDE.md，没有 AGENTS.md；Codex/DSH 读不到共享规则")


def run(
    root: Path,
    contract: Contract,
    *,
    strict: bool = False,
    today: dt.date | None = None,
) -> CheckOutcome:
    root = Path(root).resolve()
    today = today or dt.date.today()
    errors: list[str] = list(contract.errors)
    warnings: list[str] = []

    if not root.is_dir():
        errors.append(f"路径不是目录：{root}")
    else:
        git_root_text = run_git(root, "rev-parse", "--show-toplevel")
        is_git = git_root_text is not None
        is_subdir = False
        if git_root_text:
            try:
                is_subdir = os.path.normcase(str(root)) != os.path.normcase(
                    str(Path(git_root_text).resolve())
                )
            except OSError:
                is_subdir = False
        readme = root / "README.md"
        agents = root / "AGENTS.md"

        if not readme.is_file():
            errors.append("缺少 README.md")
        else:
            text = read(readme)
            check_headings("README.md", text, README_SPEC, errors, warnings)
            check_readme_freshness(text, is_git, errors, warnings, today)

        if not agents.is_file():
            (errors if is_git else warnings).append("缺少 AGENTS.md")
        else:
            agents_text = read(agents)
            has_parent = bool(re.search(r"父契约|parent", agents_text, re.I)) and "AGENTS.md" in agents_text
            spec = CHILD_AGENTS_SPEC if (is_subdir and has_parent) else AGENTS_SPEC
            check_headings("AGENTS.md", agents_text, spec, errors, warnings)

        check_child_parent(root, errors, warnings)
        check_claude_adapter(root, errors, warnings)
        check_artifacts(root, is_git, contract, errors, warnings)
        check_scripts_index(root, contract, errors)

    diagnostics = [Diagnostic("error", item, code="CONTRACT") for item in errors]
    diagnostics += [Diagnostic("warning", item, code="CONTRACT") for item in warnings]
    failed = bool(errors) or (strict and bool(warnings))
    checked = 0
    if root.is_dir():
        try:
            checked = sum(1 for _ in root.iterdir())
        except OSError:
            checked = 0
    return CheckOutcome(
        check_id="contract",
        exit_code=1 if failed else 0,
        diagnostics=diagnostics,
        stats={"root_entries": checked},
    )


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="项目契约检查")
    parser.add_argument("path", nargs="?", default=".", help="项目根目录")
    parser.add_argument("--strict", action="store_true", help="警告也算失败")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    path = Path(args.path).resolve()
    contract = parse_contract(path / "contract.yaml")
    outcome = run(path, contract, strict=args.strict)
    errors = [item.message for item in outcome.diagnostics if item.severity == "error"]
    warnings = [item.message for item in outcome.diagnostics if item.severity == "warning"]
    if args.json:
        payload = {
            "path": str(path),
            "errors": errors,
            "warnings": warnings,
            "ok": outcome.exit_code == 0,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"检查 {path}")
        for item in errors:
            print(f"  [FAIL] {item}")
        for item in warnings:
            print(f"  [WARN] {item}")
        print(f"结论：{len(errors)} 个错误，{len(warnings)} 个警告")
    return outcome.exit_code


if __name__ == "__main__":
    sys.exit(main())