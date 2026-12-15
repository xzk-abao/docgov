# <repo> · AI 协作规则

## 0. 读的顺序与事实归属

1. 先读根 `README.md` 的「事实入口」，确认结论、数值、过程记录分别以哪里为准。
2. 再读本文件，按边界、命令、验证执行。
3. 结构/位置类事实以 README 为准；操作/边界类规则以本文件为准。冲突时先看「事实入口」指向的权威页，再报告，不自行二选一。

## 1. 项目边界

- 项目根：. （本文件所在目录；不写机器相关绝对路径）
- 版本控制：项目根或子项目可以是 Git 仓库，也可以不是；非 Git 目录不需要 `git` 命令或提交钩子。
- 可写范围：项目内；按任务需要修改，不碰无关文件。
- 禁止修改：`.env`、凭据、证书、构建产物；按项目补充。
- 项目外修改：先征得用户同意。

### 生成物收纳

- 根目录只放入口与工程配置；新增 Markdown 默认进 `docs/`，不落根目录。
- AI 临时脚本、草稿、导出文件：放 `.tmp/`（如使用 Git，在 `.gitignore` 排除）或系统临时目录，任务结束删除。
- 过程记录：`docs/changes/YYYY-MM-DD-主题/`，写完冻结。
- 交付物：放项目约定目录，并在 README 目录地图登记。
- 提交前看 `git status`，禁止 `git add .`；临时文件不得进暂存区。

## 2. 分支与提交

- 主分支：<branch>
- 提交前：`python scripts/doc_health.py` 通过；再看 `git status` 与 `git diff --cached`。
- commit / push 授权：仅用户明确要求后执行。

## 3. 验证

- 测试：未配置（按项目补充）
- 构建：未配置（按项目补充）
- lint：未配置（按项目补充）
- 文档治理：Claude Code / Codex 的 PostToolUse 全局钩子会在编辑后自动执行 `scripts/docgov_hook.py`（防抖）；没有钩子机制的 Agent 收尾前必须运行 `python scripts/docgov_hook.py --full`。
- 完成声明必须附测试输出、命令退出码或 diff；没跑就写“未运行”和原因。

## 4. 敏感信息

- 不写入：密钥、账号密码、内网地址、客户/公司业务数据。
- 禁止提交：`.env`、证书、数据文件、私人材料。
- 暂存规则：禁止 `git add .`；提交前检查暂存清单。

## 5. 任务纪律

- 复杂任务先只读分析、给方案，确认后再改。
- 不擅自启动用户服务；需要时先提示用户。
- 不编造用户决策；不确定就提问。

## 6. 过期、停用与子目录

- 系统停用/恢复：同一轮改 README 状态与 `docs/changes/` 记录。
- 子目录 `AGENTS.md` 只写 delta，开头写 `父契约：[../AGENTS.md](../AGENTS.md)`；没有差异不建文件。

## 7. 常用命令

```bash
python scripts/doc_health.py        # 按 contract.yaml 的 checks 注册表执行全部检查
python scripts/docgov_hook.py --full  # Agent 编辑钩子同一入口（跳过防抖）
python scripts/check_contract.py .  # 只跑项目契约检查
```

单项命令按项目补充（测试 / 构建 / lint）。
