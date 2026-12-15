"""信息保鲜检查：会过期的值是否带从属标记、核对日是否超期。

只报疑似，不自动改，不扫描任何记忆目录。扫描范围完全由 contract.yaml 决定：
  freshness_include          必填，目录或文件相对路径清单
  freshness_exclude          跳过任意层级中名称命中的目录/文件段
  freshness_exclude_prefixes 跳过相对路径前缀
  freshness_exclude_files    跳过文件名
  freshness_days             核对日超过多少天视为待复核（默认 90）
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from ..config import Contract
from ..paths import inside, read_text_status, walk_files
from ..results import CheckOutcome, Diagnostic

HARD_SKIP_PARTS = {
    ".git", ".obsidian", ".claude", ".venv", "node_modules", "__pycache__",
    ".codegraph",
}
DATED_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")
MARKER = re.compile(r"↳\s*源")
CHECK_DATE = re.compile(r"核对\s*(\d{4}-\d{2}-\d{2})")
BANNER_LINES = 15

# 前后不许接数字或点，否则 IP（100.122.207.36）会被当成版本号
FACT_PATTERNS = [
    ("版本号", re.compile(r"(?<![.\d])\d+\.\d+\.\d+(?![\d.])"), True),
    ("端口/本机地址", re.compile(r"\b(?:127\.0\.0\.1|localhost):\d{2,5}\b"), False),
    ("金额", re.compile(r"[¥$]\s?\d|\d+(?:\.\d+)?\s*元"), True),
    (
        "额度百分比",
        re.compile(r"(?:额度|余额|已用|用量|credits?)[^\n]{0,20}?\d{1,3}(?:\.\d+)?\s*%", re.I),
        False,
    ),
]
# 只对"现状类"断言报警：整行得在讲配置/运行/计费，而非方案、报价、目录编号
CONFIG_HINT = re.compile(
    r"版本|安装|运行|部署|监听|端口|额度|余额|到期|价格|单价|计费|用量|配置|绑定|组员|模型|升级|续费"
)


def _iter_notes(
    root: Path, contract: Contract
) -> tuple[list[tuple[Path, str]], list[str]]:
    include = contract.list_value("freshness_include")
    exclude_parts = HARD_SKIP_PARTS | set(contract.list_value("freshness_exclude"))
    exclude_prefixes = [
        item.replace("\\", "/").strip("/")
        for item in contract.list_value("freshness_exclude_prefixes")
        if item.strip("/")
    ]
    exclude_files = set(contract.list_value("freshness_exclude_files"))
    missing: list[str] = []
    notes: dict[str, Path] = {}

    for entry in include:
        rel = entry.replace("\\", "/").strip("/")
        target = root / rel
        if not inside(root, target):
            missing.append(f"freshness_include 指向项目外：{entry}")
            continue
        if target.is_file() and target.suffix.lower() == ".md":
            if not target.is_symlink() or inside(root, target):
                notes[rel] = target
            continue
        if not target.is_dir():
            missing.append(f"freshness_include 路径不存在：{entry}")
            continue
        for path in walk_files(root, target, (".md",), skip_dirs=exclude_parts):
            try:
                rel_file = path.relative_to(root).as_posix()
            except ValueError:
                continue
            notes.setdefault(rel_file, path)

    result: list[tuple[Path, str]] = []
    for rel_file in sorted(notes):
        path = notes[rel_file]
        parts = rel_file.split("/")
        if any(part in exclude_parts for part in parts[:-1]):
            continue
        if any(
            rel_file == prefix or rel_file.startswith(prefix + "/")
            for prefix in exclude_prefixes
        ):
            continue
        if path.name in exclude_files:
            continue
        # 带日期的文件/目录是当日快照，值只代表当天，不算现状
        if any(DATED_NAME.search(part) for part in parts):
            continue
        result.append((path, rel_file))
    return result, missing


def _has_banner(lines: list[str]) -> bool:
    """整篇横幅只认非标题行；标题行上的标记只管辖该节。"""
    return any(
        MARKER.search(line) and not line.lstrip().startswith("#")
        for line in lines[:BANNER_LINES]
    )


def _find_closing_ticks(line: str, start: int, run: int) -> int:
    """找与开启反引号等长的闭合串起点；找不到返回 -1。"""
    i, n = start, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        span = 1
        while i + span < n and line[i + span] == "`":
            span += 1
        if span == run:
            return i
        i += span
    return -1


def _mask_inline_code(line: str) -> str:
    """行内代码包住的命令/版本只是示例，不算现状值；未闭合的反引号按字面处理。"""
    chars = list(line)
    i, n = 0, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        run = 1
        while i + run < n and line[i + run] == "`":
            run += 1
        closing = _find_closing_ticks(line, i + run, run)
        if closing == -1:
            i += run
            continue
        for j in range(i, closing + run):
            chars[j] = " "
        i = closing + run
    return "".join(chars)


def scan_note(text: str, days: int, today: dt.date):
    lines = text.splitlines()
    governed = _has_banner(lines)
    unmarked, stale = [], []
    in_fence = False
    section_governed = False
    for no, line in enumerate(lines, 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # 标记写在标题行上，只管辖这一节；下一个标题就解除
        is_heading = line.lstrip().startswith("#")
        if is_heading and MARKER.search(line):
            section_governed = True
        elif is_heading:
            section_governed = False
        # 核对日先查，标题行上的节级标记也要能超期
        match = CHECK_DATE.search(line)
        if match:
            try:
                age = (today - dt.date.fromisoformat(match.group(1))).days
            except ValueError:
                age = None
            if age is not None and age > days:
                stale.append((no, age, line.strip()[:100]))
        if governed or section_governed or MARKER.search(line) or is_heading:
            continue
        prose = _mask_inline_code(line)
        for label, pattern, needs_hint in FACT_PATTERNS:
            if not pattern.search(prose):
                continue
            if needs_hint and not CONFIG_HINT.search(line):
                continue
            unmarked.append((no, label, line.strip()[:100]))
            break
    return unmarked, stale


def run(root: Path, contract: Contract) -> CheckOutcome:
    root = Path(root).resolve()
    include = contract.list_value("freshness_include")
    if not include:
        return CheckOutcome(
            check_id="freshness",
            exit_code=2,
            output="contract.yaml 未配置 freshness_include（信息保鲜检查需要明确扫描范围）",
        )
    days_raw = contract.scalar("freshness_days", 90)
    days = days_raw if isinstance(days_raw, int) and days_raw > 0 else 90

    notes, missing = _iter_notes(root, contract)
    if missing:
        return CheckOutcome(
            check_id="freshness",
            exit_code=2,
            output="；".join(missing),
        )
    if not notes:
        return CheckOutcome(
            check_id="freshness",
            exit_code=2,
            output="扫描 0 篇笔记（检查 contract.yaml 的 freshness_include / 排除规则）",
        )

    today = dt.date.today()
    diagnostics: list[Diagnostic] = []
    skipped = 0
    for path, rel in notes:
        atext, skip_reason = read_text_status(path)
        if skip_reason:
            skipped += 1
            diagnostics.append(
                Diagnostic(
                    "warning",
                    f"未扫描：{skip_reason}",
                    file=rel,
                    code="FRESH-SKIPPED",
                )
            )
            continue
        unmarked, stale = scan_note(atext, days, today)
        for no, label, snippet in unmarked:
            diagnostics.append(
                Diagnostic(
                    "warning",
                    f"疑似无标记的可变量 [{label}]：{snippet}",
                    file=rel,
                    line=no,
                    code="FRESH-UNMARKED",
                )
            )
        for no, age, snippet in stale:
            diagnostics.append(
                Diagnostic(
                    "warning",
                    f"核对日超期（已 {age} 天）：{snippet}",
                    file=rel,
                    line=no,
                    code="FRESH-STALE",
                )
            )
    return CheckOutcome(
        check_id="freshness",
        exit_code=1 if diagnostics else 0,
        diagnostics=diagnostics,
        stats={"files_scanned": len(notes), "files_skipped": skipped, "findings": len(diagnostics)},
    )