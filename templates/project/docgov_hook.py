#!/usr/bin/env python3
"""Agent 编辑钩子入口（由 docgov 托管，勿手改；本地改动会被 sync --check 发现）。

读取 agent 的 PostToolUse JSON，按项目根做防抖后执行完整体检；
退出码 0 通过/跳过，2 有发现或运行失败。
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

from docgov.hook import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(root=ROOT))
