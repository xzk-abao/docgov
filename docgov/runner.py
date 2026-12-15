"""检查编排器：按 contract.yaml 的 checks 注册表逐项执行并汇总。

退出码：0 全部通过；1 有检查发现（findings）；2 配置/运行失败。
未登记的脚本不会被执行；注册了但缺失或超时按失败处理，不会静默通过。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .checks import builtin_names, run_builtin
from .config import CheckSpec, Contract, parse_contract
from .paths import inside
from .results import CheckOutcome, Diagnostic

MAX_OUTPUT_CHARS = 64 * 1024


@dataclass
class RunReport:
    root: Path
    contract: Contract
    outcomes: list[CheckOutcome] = field(default_factory=list)
    config_errors: list[str] = field(default_factory=list)
    config_warnings: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        if self.config_errors:
            return 2
        codes = [item.exit_code for item in self.outcomes]
        if any(code == 2 for code in codes):
            return 2
        if any(code == 1 for code in codes):
            return 1
        return 0

    def to_json(self) -> dict:
        return {
            "root": str(self.root),
            "exit_code": self.exit_code,
            "config_errors": self.config_errors,
            "config_warnings": self.config_warnings,
            "checks": [
                {
                    "id": item.check_id,
                    "exit_code": item.exit_code,
                    "stats": item.stats,
                    "output": item.output,
                    "diagnostics": [d.to_json() for d in item.diagnostics],
                }
                for item in self.outcomes
            ],
        }


def _validate_spec(spec: CheckSpec, root: Path) -> list[str]:
    errors: list[str] = []
    if spec.runtime == "builtin":
        if spec.path not in builtin_names():
            errors.append(
                f"检查 {spec.check_id}：未知内置检查 {spec.path}（可用：{'、'.join(builtin_names())}）"
            )
        return errors
    rel = spec.path.replace("\\", "/")
    if os.path.isabs(rel) or rel.startswith("/") or ".." in Path(rel).parts:
        errors.append(f"检查 {spec.check_id}：path 必须是项目内相对路径：{spec.path}")
        return errors
    target = root / rel
    if not inside(root, target):
        errors.append(f"检查 {spec.check_id}：path 指向项目外：{spec.path}")
        return errors
    if not target.is_file():
        errors.append(f"检查 {spec.check_id}：脚本不存在：{spec.path}")
        return errors
    if spec.runtime == "node" and not shutil.which("node"):
        errors.append(f"检查 {spec.check_id}：需要 node，但系统中找不到 node")
    return errors


def _validate(contract: Contract, root: Path) -> list[str]:
    errors: list[str] = list(contract.errors)
    if not contract.path.is_file():
        errors.append("缺少 contract.yaml（项目根契约配置）")
        return errors
    if not contract.saw_checks_key:
        errors.append(
            "contract.yaml 未登记 checks（需要显式列出检查项，未登记的脚本不会执行）"
        )
        return errors
    if not contract.checks and not contract.errors:
        errors.append("contract.yaml 的 checks 为空")
    seen: set[str] = set()
    for spec in contract.checks:
        if spec.check_id in seen:
            errors.append(f"checks 中 id 重复：{spec.check_id}")
        seen.add(spec.check_id)
        if spec.enabled:
            errors.extend(_validate_spec(spec, root))
    if contract.checks and not contract.enabled_checks():
        errors.append("contract.yaml 的 checks 全部被禁用，没有可执行的检查")
    return errors


def _run_external(spec: CheckSpec, root: Path) -> CheckOutcome:
    if spec.runtime == "python":
        interpreter = sys.executable or "python"
    elif spec.runtime == "node":
        interpreter = shutil.which("node") or "node"
    else:
        return CheckOutcome(
            check_id=spec.check_id,
            exit_code=2,
            output=f"不支持的 runtime：{spec.runtime}",
        )
    script = (root / spec.path.replace("\\", "/")).resolve()
    command = [interpreter, str(script), *spec.args]
    env = dict(os.environ)
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "DOCGOV_PROJECT_ROOT": str(root),
            "DOCGOV_CHECK_ID": spec.check_id,
        }
    )
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=spec.timeout,
        )
    except subprocess.TimeoutExpired:
        return CheckOutcome(
            check_id=spec.check_id,
            exit_code=2,
            output=f"检查超时（{spec.timeout}s）：{spec.path}",
        )
    except OSError as error:
        return CheckOutcome(
            check_id=spec.check_id,
            exit_code=2,
            output=f"无法启动检查脚本 {spec.path}：{error}",
        )

    diagnostics: list[Diagnostic] = []
    text_lines: list[str] = []
    for raw in proc.stdout.splitlines():
        stripped = raw.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                data = None
            if (
                isinstance(data, dict)
                and data.get("schema_version") == 1
                and isinstance(data.get("message"), str)
                and data.get("severity") in {"error", "warning"}
            ):
                line_value = data.get("line", 0)
                diagnostics.append(
                    Diagnostic(
                        severity=data["severity"],
                        message=data["message"],
                        file=str(data.get("file", "")),
                        line=line_value if isinstance(line_value, int) else 0,
                        code=str(data.get("code", "")),
                    )
                )
                continue
        text_lines.append(raw)

    combined = "\n".join(item for item in ("\n".join(text_lines), proc.stderr.strip()) if item)
    if len(combined) > MAX_OUTPUT_CHARS:
        combined = combined[:MAX_OUTPUT_CHARS] + "\n…（输出过长已截断）"

    if proc.returncode == 0:
        exit_code = 0
    elif proc.returncode == 1:
        exit_code = 1
        if not diagnostics:
            diagnostics.append(
                Diagnostic(
                    "error",
                    "检查脚本报告 findings（退出码 1，但未输出 JSONL 诊断）",
                    code="EXTERNAL-FINDINGS",
                )
            )
    elif proc.returncode == 2:
        exit_code = 2
        diagnostics.append(
            Diagnostic(
                "error",
                f"检查脚本运行/配置失败（退出码 2）：{spec.path}",
                code="EXTERNAL-FAILURE",
            )
        )
    else:
        exit_code = 2
        diagnostics.append(
            Diagnostic(
                "error",
                f"检查脚本异常退出（退出码 {proc.returncode}）：{spec.path}",
                code="EXTERNAL-FAILURE",
            )
        )
    return CheckOutcome(
        check_id=spec.check_id,
        exit_code=exit_code,
        diagnostics=diagnostics,
        output=combined,
    )


def _run_one(spec: CheckSpec, root: Path, contract: Contract) -> CheckOutcome:
    if spec.runtime == "builtin":
        try:
            outcome = run_builtin(spec.path, root, contract)
        except Exception as error:  # 内置检查崩溃按运行失败处理，不拖垮汇总
            return CheckOutcome(
                check_id=spec.check_id,
                exit_code=2,
                output=f"内置检查 {spec.path} 异常：{type(error).__name__}: {error}",
            )
        outcome.check_id = spec.check_id
        if outcome.stats.get("files_scanned") == 0 and outcome.exit_code == 0:
            outcome.exit_code = 2
            outcome.output = (outcome.output + "\n" if outcome.output else "") + (
                "内置检查扫描 0 个文件，按配置失败处理（检查 contract.yaml 范围配置）"
            )
        return outcome
    outcome = _run_external(spec, root)
    outcome.check_id = spec.check_id
    return outcome


def run_all(root: Path) -> RunReport:
    root = Path(root).resolve()
    contract = parse_contract(root / "contract.yaml")
    report = RunReport(root=root, contract=contract)
    report.config_warnings = list(contract.warnings)
    if not root.is_dir():
        report.config_errors.append(f"项目根不存在或不是目录：{root}")
        return report
    errors = _validate(contract, root)
    if errors:
        report.config_errors = errors
        return report
    for spec in contract.enabled_checks():
        report.outcomes.append(_run_one(spec, root, contract))
    return report


def _format_stats(stats: dict[str, int]) -> str:
    if not stats:
        return ""
    parts = [f"{key}={value}" for key, value in stats.items()]
    return "（" + ", ".join(parts) + "）"


def format_report(report: RunReport) -> str:
    lines = [f"项目体检：{report.root}"]
    if report.config_errors:
        lines.append("配置错误（检查未执行）：")
        for item in report.config_errors:
            lines.append(f"  [FAIL] {item}")
        lines.append(f"结论：{len(report.config_errors)} 个配置错误，检查未通过")
        return "\n".join(lines)

    if report.config_warnings:
        lines.append("配置警告：")
        for item in report.config_warnings:
            lines.append(f"  [WARN] {item}")

    total_errors = 0
    total_warnings = len(report.config_warnings)
    for outcome in report.outcomes:
        spec = next(
            (item for item in report.contract.checks if item.check_id == outcome.check_id),
            None,
        )
        source = f"{spec.runtime}:{spec.path}" if spec else ""
        if outcome.exit_code == 0:
            if outcome.stats:
                status = "通过" if not outcome.warnings() else "通过（有警告）"
            else:
                status = "通过"
        elif outcome.exit_code == 1:
            status = "有发现"
        else:
            status = "运行失败"
        errors = outcome.errors()
        warnings = outcome.warnings()
        total_errors += len(errors)
        total_warnings += len(warnings)
        lines.append(
            f"[{status}] {spec.label if spec else outcome.check_id} ({source})"
            + _format_stats(outcome.stats)
        )
        for item in errors:
            location = f"{item.file}:{item.line} " if item.file and item.line else (
                f"{item.file} " if item.file else ""
            )
            lines.append(f"  [FAIL] {location}{item.message}")
        for item in warnings:
            location = f"{item.file}:{item.line} " if item.file and item.line else (
                f"{item.file} " if item.file else ""
            )
            lines.append(f"  [WARN] {location}{item.message}")
        if outcome.output:
            for line in outcome.output.splitlines()[:60]:
                lines.append(f"  | {line}")
            remaining = len(outcome.output.splitlines()) - 60
            if remaining > 0:
                lines.append(f"  | … 另有 {remaining} 行输出")
    failures = sum(1 for item in report.outcomes if item.exit_code == 2)
    lines.append(
        f"结论：{total_errors} 个错误，{total_warnings} 个警告，{failures} 个检查运行失败"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="文档治理体检（按 contract.yaml 注册表执行）")
    parser.add_argument("--root", type=Path, default=None, help="项目根目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--hook", action="store_true", help="兼容旧钩子调用；不改变检查行为")
    args = parser.parse_args(argv)
    base = args.root or root or Path.cwd()
    report = run_all(base)
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return report.exit_code