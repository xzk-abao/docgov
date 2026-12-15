# 变更记录

## 0.5.0 — 2026-12-15

- `docgov.py agent-hook install` 新增 `--register`：复制脚本后，按 JSON 语义在 Claude Code / Codex 已有配置的 `hooks.PostToolUse` 追加 `docgov-on-edit.js` 条目（`matcher` 覆盖编辑工具、超时 30 秒）。写入前先备份为 `*.bak-时间戳`，回读校验新增登记；已注册则不重复追加；配置缺失跳过；解析失败或结构不支持时一个文件都不改。
- `agent-hook` 新增 `--dsh-hooks`（或环境变量 `DOCGOV_DSH_HOOKS`）：把 DSH 通过 `dsh-hooks-claude-code` 桥接插件使用的 Claude 风格钩子配置文件纳入检查与 `--register` 登记；`docgov.py hook` 支持 DSH `apply_patch` 的 `tool_input.input` 负载解析。

## 0.4.0 — 2026-12-15

- 新增 `docgov.py agent-hook check`：读取 Claude Code 与 Codex 全局钩子配置的 PostToolUse 条目，核对其中引用的 `docgov-on-edit.js` 副本是否存在、是否与 `templates/agent/docgov-on-edit.js` 一致；漂移时输出期望/实际 sha256 并以退出码 1 结束，配置文件缺失按跳过处理，只读不改配置。
- 新增 `docgov.py agent-hook install`：把模板复制到已注册的钩子脚本目录（或 `--dir` 指定目录，无法推断时退回 `~/.claude/hooks`）；内容一致时不写，覆盖前把旧内容备份为 `*.bak-时间戳`；不修改 Claude/Codex 的 JSON 配置。

## 0.3.0 — 2026-12-15

- 新增 Agent 编辑钩子：`scripts/docgov_hook.py` / `docgov.py hook` 读取 PostToolUse JSON，定位项目根，按时间窗防抖后执行完整体检；通过静默，失败退出 2 并输出报告。
- 防抖默认 10 秒，`--debounce` / `--full` / `DOCGOV_HOOK_DEBOUNCE` 可调；状态文件放系统临时目录，不写项目。
- 新增 `templates/agent/docgov-on-edit.js`：Claude Code 与 Codex 共用同一套钩子协议，向上查找项目内 `scripts/docgov_hook.py` 并转交原始 JSON；没有 docgov 的项目静默跳过。
- 托管文件新增 `scripts/docgov_hook.py`（`0755`），`managed_sources` 与清单同步；`scripts/README.md` 模板补登记。
- 检查保持全量而非按文件增量：链接和契约正确性是项目级的，只查改动文件会漏掉被删除或改名的链接目标。
- GitHub Actions CI 动作升级到 `actions/checkout@v7` 与 `actions/setup-python@v7`（node24），消除 Node.js 20 弃用告警；补齐 `v0.1.0` / `v0.2.0` / `v0.3.0` 版本标签。

## 0.2.0 — 2026-12-15

- 治理不再以 Git 为前提：非 Git 项目根与非 Git 子项目/子仓同样适用；`init` 仅在存在未挂 pre-commit 的 git 子仓时告警，纯非 Git 项目不再提示未安装钩子。
- `contract` 的 README frontmatter 与 `AGENTS.md` 要求不再因项目根不是 git 仓库而降级为警告。
- 文档明确 `scan_dirs` 可纳入非 Git 子项目/子仓；git 子仓自动纳入一层扫描并检查未提交改动。
- 治理边界收紧：自身带 `contract.yaml` 的目录视为治理单位，不再要求父契约（修复项目根嵌在无关 Git 仓库时的误报）；子契约父链接必须是真实可解析的 Markdown 链接，模板中的示例文本不再算数；子契约目录只校验父链接，不再套用项目根的 README/产物/脚本索引要求。
- 根目录临时文件由 `contract` 独占报告，`workspace` 不再重复告警；`root_entries` 与 `contract` 的根入口允许清单统一。
- `freshness` / `links` 对超大或不可读文件输出 `FRESH-SKIPPED` / `LINK-SKIPPED` 警告，不再静默通过；排除目录在遍历阶段剪枝；`links` 不再对未读完的文件误报锚点缺失。
- `contract.yaml` 未知顶层键产生配置警告（不阻断），并计入 `run` 总结论；`doctor` 展示检查项 `description`，`upstream_dirty` 明确标注为安装时快照。
- 托管清单新增 `upstream_dirty`；`init` 生成的 `AGENTS.md` 项目根改为相对路径 `.`。
- `links` 支持 `<...>` 目标与大小写不敏感的 URL scheme；`sync --check` 与 `--force` 改为互斥。
- `git` 子进程调用收敛到 `docgov/gitutil.py`；移除未使用的 `artifact_dirs`、`safe_existing`；`runner --hook` 保留为旧钩子兼容参数；`pre-commit` 逃生口更名为 `DOCGOV_SKIP=1`（`FRESHNESS_SKIP=1` 仍兼容）。
- `audit` 的 `README.md` 日期占位检查忽略代码示例；诊断行号为 `0` 时不再渲染 `:0`。
- 新增 GitHub Actions CI：ubuntu/windows × Python 3.10/3.12，执行全量测试与仓库自检。

## 0.1.0 — 2026-12-15

首个公开版本：

- 通用基座 + 项目专属检查分层；`contract.yaml` 显式 `checks` 注册表（`builtin` / `python` / `node`）。
- 四个内置槽位：`contract`、`workspace`、`freshness`、`links`，均为配置驱动、标准库实现。
- 外部检查协议：退出码 0/1/2 + 可选 JSON Lines 诊断；固定 cwd、超时、输出上限、路径约束、不经 shell。
- 托管文件清单 `scripts/.docgov.json`（schema 2）：版本、上游提交、哈希、权限；`sync --check` / `sync` / `doctor` / `audit`。
- `pre-commit` 失败关闭；未登记脚本不自动执行。
- `freshness` 默认不扫描记忆目录；围栏代码块与行内反引号示例不算现状值；带日期的文件或目录视为当日快照不扫；文件遍历与读取带符号链接和大小边界。
- 标准库 `unittest` 测试套件、MIT 许可证、安全基线文档。
