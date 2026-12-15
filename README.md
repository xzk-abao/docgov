---
owner: docgov contributors
status: active
last_verified: 2026-12-15
review_due: 2027-03-15
---

# docgov

项目根文件夹的文档治理工具：**通用基座 + 项目专属检查**，只依赖 Python 标准库（3.10+）。

- 通用基座（本仓库，唯一事实源）：四个内置检查槽位、检查编排器、托管文件清单与同步/诊断命令、Agent 编辑钩子入口。
- 项目专属逻辑：各项目 `scripts/local/` 下的检查器或文档工具，在项目自己的 `contract.yaml` 显式登记后才执行。
- 不替项目决定业务语义：知识库、文档中心等专属规则留在项目侧；基础检查只通过 `contract.yaml` 配置范围。
- 治理单位是项目根文件夹，**不要求项目根是 Git 仓库，子项目/子仓也不要求是 Git 仓库**。Git 只是可选增强：Git 仓库才安装/提示 `pre-commit`，git 子仓才检查未提交状态；非 Git 子项目用 `scan_dirs` 纳入一层扫描。

## 快速开始

```bash
python docgov.py init <项目路径>              # 安装托管基座、生成契约骨架、挂 pre-commit
cd <项目路径>
python scripts/doc_health.py                  # 按 contract.yaml 的 checks 注册表体检
python scripts/docgov_hook.py --full          # Agent 钩子入口，也可手动/无钩子 agent 调用
```

已有项目升级或核对托管文件：

```bash
python docgov.py sync <项目路径> --check      # 只查看差异，不写入
python docgov.py sync <项目路径>              # 同步未被本地改动的托管文件
python docgov.py doctor <项目路径>            # 诊断安装、清单与检查注册表
python docgov.py audit <项目路径>             # 审计治理缺口与未登记的本地脚本
python docgov.py hook <项目路径>              # 防抖执行一次体检（agent 钩子同一入口）
python docgov.py agent-hook check             # 核对全局 docgov-on-edit.js 副本与模板是否一致
python docgov.py agent-hook install           # 把模板复制到全局钩子脚本位置（旧内容先备份）
python docgov.py agent-hook install --register  # 同时登记到 Claude/Codex 配置的 PostToolUse（先备份）
```

常用选项：`init --dry-run` 预览；`init --force` 覆盖内容不同的托管文件（不碰其他文件）；`init --no-hooks` 不设钩子；`init --subrepo-hooks` 给项目根下的 git 子仓挂共享 pre-commit（非 Git 子目录不需要提交钩子）；`init --no-docs` 不生成文档中心索引。

## 目录地图

| 路径 | 用途 |
|---|---|
| `docgov.py` | 命令行入口（init / check / run / audit / sync / doctor） |
| `docgov/cli.py` | 初始化、审计与命令分发 |
| `docgov/agent_hook.py` | 全局 Agent 钩子脚本副本的一致性检查与安装 |
| `docgov/hook.py` | Agent 编辑钩子：解析 PostToolUse JSON、按项目根防抖、执行体检 |
| `docgov/config.py` | `contract.yaml` 零依赖解析（标量、列表、`checks` 注册表） |
| `docgov/gitutil.py` | git 子进程统一入口（失败返回 `None`，供各检查复用） |
| `docgov/manifest.py` | 托管文件清单、哈希/权限、`sync` 与 `doctor` |
| `docgov/runner.py` | 检查编排器：固定 cwd、超时、输出上限、退出码汇总 |
| `docgov/checks/` | 四个内置通用检查器：`contract`、`workspace`、`freshness`、`links` |
| `templates/project/` | 安装到项目的托管文件：`doc_health.py`、`docgov_hook.py`、`check_contract.py`、`pre-commit` |
| `templates/agent/` | Agent 钩子适配脚本：`docgov-on-edit.js`（Claude Code / Codex 共用） |
| `templates/skeleton/` | 新项目契约骨架：README / AGENTS / CLAUDE / contract.yaml / scripts README |
| `tests/` | 标准库 `unittest` 测试套件与夹具 |
| `.github/workflows/` | GitHub Actions CI：ubuntu/windows × Python 3.10/3.12，跑测试与自检 |
| `contract.yaml` | 本仓库自用契约（dogfooding） |

## 使用方式

### 检查注册表

只有 `contract.yaml` 的 `checks` 里登记的检查才会执行；未登记的脚本不会被自动发现或执行。四类 runtime：

```yaml
checks:
  - id: contract            # 唯一标识（重复即配置错误）
    name: 项目契约
    runtime: builtin        # builtin | python | node
    path: contract          # builtin 名，或项目内脚本相对路径
  - id: docs-links
    name: 文档中心链接
    runtime: node
    path: docs/tools/check-links.mjs
    args: [--strict]
    timeout: 120
    enabled: true
```

- `builtin` 可用：`contract`、`workspace`、`freshness`、`links`。
- `python` / `node` 脚本必须是项目内相对路径（拒绝绝对路径与 `..` 逃逸），由编排器以固定 `cwd=项目根` 启动，不经 shell，带超时与输出上限。
- 检查项的 `description` 会在 `doctor` 输出中展示；`contract.yaml` 未知顶层键按配置警告列出（不阻断，但会提示拼写错误）。
- 未配置 `checks`、全部被禁用、登记了缺失脚本、重复 id、`freshness`/`links` 扫描 0 个文件都按配置失败处理（退出码 2），不会静默通过。

### 外部检查协议

- 退出码：`0` 通过；`1` 有发现（findings）；`2` 配置/运行失败；其他非零按失败处理。
- 可选 JSON Lines 诊断（每行一个 JSON 对象）：`{"schema_version":1,"file":"docs/a.md","line":3,"severity":"error|warning","code":"X1","message":"..."}`。非 JSON 输出原样展示（截断到 64 KiB）。
- 环境变量：`DOCGOV_PROJECT_ROOT`、`DOCGOV_CHECK_ID`、`PYTHONUTF8=1`。

### 四个内置槽位

| 槽位 | 查什么 | 主要配置 |
|---|---|---|
| `contract` | README/AGENTS/CLAUDE 入口、必需小节、README frontmatter 保鲜、根目录临时文件、`scripts/README.md` 登记、子契约父链接（父链接必须是真实可解析的 Markdown 链接；自身是治理单位时不要求；独立子契约目录只校验父链接，不套项目根要求） | `root_allow`、`root_entries`、`scripts_index_exempt` |
| `workspace` | 根目录登记、垃圾文件、根/扫描目录符号链接越界、大文件阈值；`scan_dirs` 可纳入非 Git 子项目/子仓（只扫一层），git 子仓自动纳入并检查未提交改动；不要求项目根是 git 仓库；根目录临时文件归 `contract` 独占，避免重复报告 | `root_allow`、`root_entries`、`scan_dirs`、`data_dirs`、`ignore`、`workspace_large_warn_mb`、`workspace_large_error_mb` |
| `freshness` | 会过期的值是否带 `↳ 源` 标记、`核对 YYYY-MM-DD` 是否超期；围栏代码块与行内反引号示例不算现状值，带日期的文件或目录视为当日快照不扫；不扫描任何记忆目录；超大/不可读文件按 `FRESH-SKIPPED` 告警 | `freshness_include`（必填）、`freshness_exclude`、`freshness_exclude_prefixes`、`freshness_exclude_files`、`freshness_days` |
| `links` | Markdown 相对链接可达、不越出项目根（Markdown `#锚点` 不校验）；可选 Obsidian 风格 wikilink/嵌入/附件/锚点；支持 `<...>` 目标与大小写不敏感的 URL scheme；超大/不可读文件按 `LINK-SKIPPED` 告警，且不对其误报锚点缺失 | `link_include`（必填）、`link_exclude`、`link_wikilinks`、`link_anchors`、`link_attachments_dir` |

### 托管文件与清单

`init` 把通用基座安装到项目的 `scripts/docgov/`、`scripts/doc_health.py`、`scripts/docgov_hook.py`、`scripts/check_contract.py`、`scripts/git-hooks/pre-commit`，并写入 `scripts/.docgov.json`：schema 版本、工具版本、上游提交与未提交标记（`upstream_dirty`）、每个托管文件的 sha256 与权限位。`init` 生成的 `AGENTS.md` 把项目根写成相对路径 `.`，不写入机器相关绝对路径。

- `sync --check` 列出缺失、可更新与本地改动冲突，并显示 unified diff；`--check` 与 `--force` 互斥。
- `sync` 只写未被本地改动的托管文件；存在本地改动冲突时**一个文件都不写**，除非显式 `--force`。从不删除或覆盖未托管文件。
- `doctor` 检查 Python 版本、契约解析、检查注册表、托管文件哈希是否与清单一致，以及已安装版本是否落后于当前工具仓；`contract.yaml` 的未知配置项与检查项 `description` 也在该命令输出中展示。
- `pre-commit` 在找不到 Python、找不到项目根或体检非零时一律阻断提交，不再静默跳过（`DOCGOV_SKIP=1` 是唯一显式逃生口，旧名 `FRESHNESS_SKIP=1` 仍兼容）。

### Agent 编辑钩子

`scripts/docgov_hook.py` 是 Agent 中立的入口：读取 PostToolUse JSON，定位项目根，按时间窗防抖后执行完整体检。Claude Code、Codex 使用同一套钩子事件协议；DSH 装了 `@deepseek-ai/dsh-hooks-claude-code` 桥接插件时也复用 Claude 风格钩子配置；没有接入 docgov 的项目静默跳过。

- 防抖默认 10 秒，可用 `--debounce`、`DOCGOV_HOOK_DEBOUNCE` 或 `--full` 调整；状态文件放系统临时目录，不写项目。
- 检查保持全量：链接和契约正确性是项目级的，只查改动文件会漏掉被删除或改名的链接目标。
- 通过时静默，失败时把报告写到 stderr 并退出 2，由 Agent 继续修复。
- 全局钩子脚本 `templates/agent/docgov-on-edit.js` 负责向上查找 `scripts/docgov_hook.py` 并转交原始 JSON。它需要放在项目外的固定路径，属于受管副本而非项目托管文件：模板更新后用 `python docgov.py agent-hook install` 重写副本（旧内容先备份为 `*.bak-时间戳`），用 `python docgov.py agent-hook check` 核对副本哈希与 PostToolUse 注册情况；`install` 默认写到配置里已注册的脚本目录（可用 `--dir` 指定），只推断目录、不改 JSON 配置。加 `--register` 时会在复制后按 JSON 语义向 Claude Code / Codex 已有配置的 `hooks.PostToolUse` 追加登记（先备份原配置、回读校验；已注册不重复追加，配置缺失跳过，解析失败或结构不支持时整体不写入）；文件不存在的配置不会新建。`check` 在副本漂移、脚本缺失或未注册时退出 1，配置不存在则跳过。DSH 使用同一命令并加 `--dsh-hooks <dsh-hooks.json>`（或设环境变量 `DOCGOV_DSH_HOOKS`），其中路径来自其桥接插件的 `configPath`。Claude Code 与 Codex 的 `hooks.json` 里加入同一段：

```json
{
  "matcher": "Write|Edit|MultiEdit|NotebookEdit|apply_patch",
  "hooks": [
    {
      "type": "command",
      "command": "node \"<绝对路径>/docgov-on-edit.js\"",
      "timeout": 30
    }
  ]
}
```

没有钩子机制的 Agent 在项目 `AGENTS.md` 里约定收尾前执行 `python scripts/docgov_hook.py --full` 或 `python scripts/doc_health.py --hook`；`pre-commit` 与 CI 仍作为最后闸门。

## 事实入口

- 结构/口径：本文件；安装与清单行为以 `docgov/` 源码为准。
- 版本号：唯一来源是 `docgov/__init__.py` 的 `__version__`。
- 过程记录：本仓库提交历史；变更说明见 `CHANGELOG.md`。
- 安全基线：`SECURITY.md`。
- 已知不在本仓库范围：文档中心（`gen-index.mjs` 等）暂缓；项目侧文档工具通过 `checks` 注册接入。

## 验证

```bash
python -m unittest discover -s tests        # 标准库 unittest；Windows 无符号链接权限时 1 项跳过
python docgov.py run .                      # 用本仓库 contract.yaml 自检
```

预期：测试输出 `OK`；`docgov.py run .` 退出码 0。`doctor` 用于已执行 `init` 安装托管基座的目标项目，本源仓库本身就是基座，无需自我安装。

CI：`.github/workflows/ci.yml` 在 push / PR 时跑 ubuntu-latest 与 windows-latest，Python 3.10 与 3.12 矩阵，执行全量测试与自检。

## 状态

- owner：docgov contributors
- 最后核对：2026-12-15
- 下次复核：2027-03-15
- 许可证：MIT（见 `LICENSE`）
- 不包含：任何个人路径、内网地址、凭据或特定项目的数据目录清单
