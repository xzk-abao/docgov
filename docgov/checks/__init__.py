"""内置检查器注册表。项目专属逻辑不要加到这里，放项目自己的 scripts/local/。"""

from __future__ import annotations

from pathlib import Path

from ..config import Contract
from ..results import CheckOutcome


def builtin_names() -> list[str]:
    return ["contract", "workspace", "freshness", "links"]


def run_builtin(check_id: str, root: Path, contract: Contract) -> CheckOutcome:
    if check_id == "contract":
        from . import contract as module
    elif check_id == "workspace":
        from . import workspace as module
    elif check_id == "freshness":
        from . import freshness as module
    elif check_id == "links":
        from . import links as module
    else:
        return CheckOutcome(
            check_id=check_id,
            exit_code=2,
            output=f"未知内置检查：{check_id}（可用：{'、'.join(builtin_names())}）",
        )
    return module.run(root, contract)