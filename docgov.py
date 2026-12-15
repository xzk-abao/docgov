#!/usr/bin/env python3
"""docgov 命令行入口（独立工具仓库版）。"""

import sys

from docgov.cli import main

if __name__ == "__main__":
    sys.exit(main())