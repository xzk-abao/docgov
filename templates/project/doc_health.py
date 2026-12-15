#!/usr/bin/env python3
"""项目体检入口（由 docgov 托管，勿手改；本地改动会被 sync --check 发现）。

按项目根 contract.yaml 的 checks 注册表执行；退出码 0 通过 / 1 有发现 / 2 配置或运行失败。
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

from docgov.runner import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(root=ROOT))