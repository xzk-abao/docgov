# 变更记录

## 未发布

- 治理不再以 Git 为前提：非 Git 项目根与非 Git 子项目/子仓同样适用；`init` 仅在存在未挂 pre-commit 的 git 子仓时告警，纯非 Git 项目不再提示未安装钩子。
- `contract` 的 README frontmatter 与 `AGENTS.md` 要求不再因项目根不是 git 仓库而降级为警告。
- 文档明确 `scan_dirs` 可纳入非 Git 子项目/子仓；git 子仓自动纳入一层扫描并检查未提交改动。

## 0.1.0 — 2026-12-15

首个公开版本：

- 通用基座 + 项目专属检查分层；`contract.yaml` 显式 `checks` 注册表（`builtin` / `python` / `node`）。
- 四个内置槽位：`contract`、`workspace`、`freshness`、`links`，均为配置驱动、标准库实现。
- 外部检查协议：退出码 0/1/2 + 可选 JSON Lines 诊断；固定 cwd、超时、输出上限、路径约束、不经 shell。
- 托管文件清单 `scripts/.docgov.json`（schema 2）：版本、上游提交、哈希、权限；`sync --check` / `sync` / `doctor` / `audit`。
- `pre-commit` 失败关闭；未登记脚本不自动执行。
- `freshness` 默认不扫描记忆目录；围栏代码块与行内反引号示例不算现状值；带日期的文件或目录视为当日快照不扫；文件遍历与读取带符号链接和大小边界。
- 标准库 `unittest` 测试套件、MIT 许可证、安全基线文档。
