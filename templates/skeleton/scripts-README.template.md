# scripts/ 脚本索引

本目录只放现役、可复用的脚本；每个文件都必须在本页登记，`check_contract.py` 会阻断未登记脚本。不再维护的脚本移出本目录并归档到项目约定的历史目录。

| 文件 | 用途 | 命令 / 说明 |
|---|---|---|
| `check_contract.py` | 项目契约检查单跑入口（由 docgov 托管） | `python scripts/check_contract.py .` |
| `doc_health.py` | 一键体检入口，按 `contract.yaml` 的 `checks` 注册表执行（由 docgov 托管） | `python scripts/doc_health.py` |
| `docgov_hook.py` | Agent 编辑钩子入口，读取 PostToolUse JSON 并防抖执行体检（由 docgov 托管） | 由 agent 钩子调用 |
| `git-hooks/pre-commit` | 提交钩子：项目根识别、分支保护、调用 `doc_health.py`（由 docgov 托管） | 由 `core.hooksPath` 调用 |
| `git-hooks/deny-branches` | 可选：禁止提交的分支名（每行一个） | 按项目需要创建 |

`scripts/docgov/` 是 docgov 托管基座内部模块，由 `scripts/.docgov.json` 清单管理，无需逐个登记；`scripts/local/` 放项目专属检查器，必须在 `contract.yaml` 的 `checks` 注册后才会执行。`.docgov.json` 无需手工登记。新增/移动/删除脚本后同步更新本表。
