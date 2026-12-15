#!/usr/bin/env python3
"""项目契约检查单跑入口（由 docgov 托管，勿手改）。用法：[path] [--strict] [--json]"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

from docgov.checks.contract import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())