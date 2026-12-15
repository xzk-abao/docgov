"""检查结果模型：内置检查与外部检查共用同一套输出。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Diagnostic:
    severity: str  # "error" | "warning"
    message: str
    file: str = ""
    line: int = 0
    code: str = ""

    def to_json(self) -> dict:
        return {
            "schema_version": 1,
            "file": self.file,
            "line": self.line,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }


@dataclass
class CheckOutcome:
    check_id: str = ""
    exit_code: int = 0  # 0 pass, 1 findings, 2 config/runtime failure
    diagnostics: list[Diagnostic] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    output: str = ""  # 外部检查的非诊断文本输出（已截断）

    def errors(self) -> list[Diagnostic]:
        return [item for item in self.diagnostics if item.severity == "error"]

    def warnings(self) -> list[Diagnostic]:
        return [item for item in self.diagnostics if item.severity == "warning"]
