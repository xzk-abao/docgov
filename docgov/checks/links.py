"""内部链接检查：相对 Markdown 链接；可选 Obsidian 风格 wikilink/嵌入。

配置项（contract.yaml）：
  link_include          必填，要扫描的目录或 Markdown 文件相对路径
  link_exclude          跳过任意层级中名称/前缀命中的路径
  link_wikilinks        off（默认）| obsidian
  link_attachments_dir  附件目录（obsidian 模式下查嵌入附件）
  link_anchors          obsidian 模式下是否校验 #标题 / #^块id（默认 true）
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote

from ..config import Contract
from ..paths import inside, read_text_status, walk_files
from ..results import CheckOutcome, Diagnostic

HARD_SKIP_PARTS = {
    ".git", ".obsidian", ".claude", "node_modules", ".codegraph",
    "__pycache__", ".venv",
}
LINK = re.compile(r"\]\((?:<([^>\n]+)>|([^)\s]+))\)")
WIKI = re.compile(r"!?\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
SCHEME = re.compile(r"^(?:http|https|mailto|file|vscode-file):", re.I)
ATTACH_EXT = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf", ".canvas", ".mp4", ".webm",
    ".mp3", ".wav",
)


def _link_target(match: re.Match) -> str:
    return match.group(1) or match.group(2) or ""


def _is_external(target: str) -> bool:
    return target.startswith("#") or bool(SCHEME.match(target))


def _in_code(text: str, pos: int) -> bool:
    """匹配点是否落在行内代码或围栏代码块里（按反引号/围栏计数判断）。"""
    line_start = text.rfind("\n", 0, pos) + 1
    line_end = text.find("\n", pos)
    if line_end == -1:
        line_end = len(text)
    fence = text.count("```", 0, line_start)
    if fence % 2 == 1:
        return True
    return text.count("`", line_start, pos) % 2 == 1


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _collect(
    root: Path, contract: Contract
) -> tuple[dict[str, Path], list[str]]:
    include = contract.list_value("link_include")
    exclude = set(contract.list_value("link_exclude")) | HARD_SKIP_PARTS
    missing: list[str] = []
    notes: dict[str, Path] = {}
    for entry in include:
        rel = entry.replace("\\", "/").strip("/")
        target = root / rel
        if not inside(root, target):
            missing.append(f"link_include 指向项目外：{entry}")
            continue
        if target.is_file() and target.suffix.lower() == ".md":
            notes[rel] = target
            continue
        if not target.is_dir():
            missing.append(f"link_include 路径不存在：{entry}")
            continue
        for path in walk_files(root, target, (".md",), skip_dirs=exclude):
            try:
                rel_file = path.relative_to(root).as_posix()
            except ValueError:
                continue
            notes.setdefault(rel_file, path)

    result: dict[str, Path] = {}
    for rel_file in sorted(notes):
        parts = rel_file.split("/")
        if any(part in exclude for part in parts[:-1]):
            continue
        if any(rel_file == e or rel_file.startswith(e.rstrip("/") + "/") for e in exclude):
            continue
        result[rel_file] = notes[rel_file]
    return result, missing


def _index_assets(root: Path, contract: Contract) -> dict[str, Path]:
    assets: dict[str, Path] = {}
    rel = str(contract.scalar("link_attachments_dir", "") or "").strip().strip("/")
    if not rel:
        return assets
    base = root / rel
    if not base.is_dir() or not inside(root, base):
        return assets
    for path in walk_files(root, base, ATTACH_EXT, skip_dirs=HARD_SKIP_PARTS):
        assets.setdefault(path.name, path)
    return assets


def run(root: Path, contract: Contract) -> CheckOutcome:
    root = Path(root).resolve()
    include = contract.list_value("link_include")
    if not include:
        return CheckOutcome(
            check_id="links",
            exit_code=2,
            output="contract.yaml 未配置 link_include（链接检查需要明确扫描范围）",
        )
    mode = str(contract.scalar("link_wikilinks", "off") or "off").strip().lower()
    if mode not in {"off", "obsidian"}:
        return CheckOutcome(
            check_id="links",
            exit_code=2,
            output=f"link_wikilinks 非法：{mode}（允许 off/obsidian）",
        )
    check_anchors = bool(contract.scalar("link_anchors", True))

    notes, missing = _collect(root, contract)
    if missing:
        return CheckOutcome(check_id="links", exit_code=2, output="；".join(missing))
    if not notes:
        return CheckOutcome(
            check_id="links",
            exit_code=2,
            output="扫描 0 篇 Markdown（检查 contract.yaml 的 link_include / link_exclude）",
        )

    texts: dict[str, str] = {}
    headings: dict[str, set[str]] = {}
    by_name: dict[str, str] = {}
    skipped: set[str] = set()
    diagnostics: list[Diagnostic] = []
    for rel_file, path in notes.items():
        text, skip_reason = read_text_status(path)
        if skip_reason:
            skipped.add(rel_file)
            diagnostics.append(
                Diagnostic("warning", f"未扫描：{skip_reason}", file=rel_file, code="LINK-SKIPPED")
            )
        texts[rel_file] = text
        by_name.setdefault(path.stem, rel_file)
        heads: set[str] = set()
        for line in text.splitlines():
            stripped = line.lstrip()
            if stripped.startswith("#"):
                heads.add(stripped.lstrip("#").strip().rstrip("#").strip())
        headings[rel_file] = heads

    assets = _index_assets(root, contract) if mode == "obsidian" else {}
    broken: list[tuple[str, int, str]] = []
    checked = 0

    for rel_file, path in notes.items():
        text = texts[rel_file]
        if rel_file in skipped:
            continue
        dirname = path.parent
        for match in LINK.finditer(text):
            target = _link_target(match)
            if _is_external(target) or _in_code(text, match.start()):
                continue
            bare = unquote(target.split("#")[0]).replace("%20", " ")
            if not bare:
                continue
            checked += 1
            candidate = Path(os.path.normpath(os.path.join(str(dirname), bare)))
            if not inside(root, candidate):
                broken.append((rel_file, _line_of(text, match.start()), match.group(0) + "  ← 指向项目外"))
            elif not candidate.exists():
                broken.append((rel_file, _line_of(text, match.start()), match.group(0)))
        if mode != "obsidian":
            continue
        for match in WIKI.finditer(text):
            target = match.group(1).strip()
            if target.endswith("/") or _in_code(text, match.start()):
                continue
            if target.lower().endswith(ATTACH_EXT):
                checked += 1
                if os.path.basename(target) not in assets:
                    broken.append(
                        (
                            rel_file,
                            _line_of(text, match.start()),
                            match.group(0) + "  ← 附件不存在",
                        )
                    )
                continue
            note, _, anchor = target.partition("#")
            if "/" in note and (root / note.split("/")[0]).is_dir():
                candidate_md = root / (note + ".md")
                resolved = note + ".md" if candidate_md.is_file() else (
                    note if (root / note).is_file() else ""
                )
            else:
                resolved = by_name.get(note.strip(), "")
            is_embed = match.group(0).startswith("!")
            # 普通 wikilink 的短名指向"待写主题"是允许的；嵌入指向不存在的笔记一定是坏链
            if not resolved and not is_embed:
                continue
            checked += 1
            if not resolved:
                broken.append((rel_file, _line_of(text, match.start()), match.group(0)))
                continue
            if resolved in skipped:
                # 目标文件未读完，无法校验锚点；文件级 LINK-SKIPPED 已报告
                continue
            if check_anchors and anchor and not anchor.startswith("^"):
                if anchor.strip() not in headings.get(resolved, set()):
                    broken.append(
                        (
                            rel_file,
                            _line_of(text, match.start()),
                            match.group(0) + "  ← 标题不存在",
                        )
                    )
            elif check_anchors and anchor.startswith("^"):
                if ("^" + anchor[1:].strip()) not in texts.get(resolved, ""):
                    broken.append(
                        (
                            rel_file,
                            _line_of(text, match.start()),
                            match.group(0) + "  ← 块 id 不存在",
                        )
                    )

    diagnostics += [
        Diagnostic("error", item, file=rel, line=line, code="LINK-BROKEN")
        for rel, line, item in broken
    ]
    return CheckOutcome(
        check_id="links",
        exit_code=1 if diagnostics else 0,
        diagnostics=diagnostics,
        stats={
            "files_scanned": len(notes),
            "files_skipped": len(skipped),
            "links_checked": checked,
        },
    )