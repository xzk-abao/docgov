# 贡献指南

## 本地验证

```bash
python -m unittest discover -s tests -v
python docgov.py run .
```

只依赖 Python 3.10+ 标准库；不要引入第三方运行时依赖。

## 分层约定

| 改动类型 | 放哪里 |
|---|---|
| 所有项目通用的检查能力与配置项 | `docgov/checks/` + `contract.yaml` 解析 + 测试 |
| 托管到项目的入口与文档骨架 | `templates/project/`、`templates/skeleton/`（同步更新 `docgov/manifest.py` 的 `PACKAGE_FILES`） |
| 只属于某个项目的规则 | 项目自己的 `scripts/local/` 并在该项目 `contract.yaml` 登记；不要加进本仓库 |

## 加检查项的步骤

1. 新增或修改 `docgov/checks/*.py`：`run(root, contract) -> CheckOutcome`；退出码 0 通过 / 1 发现 / 2 配置或运行失败；需要扫描文件的检查在 `stats["files_scanned"]` 报告真实数量。
2. 在 `docgov/checks/__init__.py` 的 `builtin_names()` 与 `run_builtin()` 注册。
3. 在 `tests/` 补正反例；同时检查 `docgov/manifest.py` 的 `PACKAGE_FILES` 是否包含新文件。
4. 更新 `README.md` 的槽位说明与 `CHANGELOG.md`。

## 提交要求

- 一个提交只做一件事；提交信息说明改了什么、为什么。
- 不提交临时文件、缓存或个人路径。
- 改动托管文件后，运行测试确认 `init` / `sync` / `doctor` 行为仍然一致。
- 提交信息不带署名尾行。
