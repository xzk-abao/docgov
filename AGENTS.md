# docgov · AI 协作规则

## 0. 读的顺序与事实归属

1. 先读根 `README.md`，确认结构、口径与验证方式。
2. 再读本文件，按边界、命令、验证执行。
3. 事实冲突时以源码与测试实测为准，不凭记忆复述版本号或行为。

## 1. 项目边界

- 项目根：本仓库。
- 可写范围：项目内；不碰无关文件。
- 禁止写入：密钥、令牌、个人绝对路径、内网地址、任何具体项目的数据目录清单。
- 项目外修改：先征得用户同意。

### 生成物收纳

- 临时脚本、实验输出放 `.tmp/`（已忽略），任务结束删除。
- 新增入口文件或顶层目录前先在 `README.md` 目录地图登记，并同步 `contract.yaml` 的 `root_allow`。
- 提交前看 `git status`，禁止 `git add .`；临时文件不得进暂存区。

## 2. 分支与提交

- 主分支：main。
- 提交前：`python -m unittest discover -s tests` 与 `python docgov.py run .` 通过；再看 `git status` 与 `git diff --cached`。
- commit / push 授权：仅用户明确要求后执行；提交信息不带署名尾行。

## 3. 验证

- 测试：`python -m unittest discover -s tests -v`
- 自检：`python docgov.py run .`
- 完成声明必须附测试输出、命令退出码或 diff；没跑就写“未运行”和原因。

## 4. 敏感信息

- 不写入：密钥、账号密码、内网地址、客户/公司业务数据。
- 不提交：`.env`、证书、数据文件、私人材料。
- 暂存规则：禁止 `git add .`；提交前检查暂存清单。

## 5. 任务纪律

- 复杂任务先只读分析、给方案，确认后再改。
- 不擅自启动用户服务；需要时先提示用户。
- 不编造用户决策；不确定就提问。
- 只写“为什么”的注释；过程归属放变更说明或提交历史。

## 6. 过期、停用与子目录

- 行为或契约变更：同一轮更新 `README.md`、`CHANGELOG.md` 与测试。
- 子目录 `AGENTS.md` 只写 delta，开头写 `父契约：[../AGENTS.md](../AGENTS.md)`；没有差异不建文件。

## 7. 常用命令

```bash
python -m unittest discover -s tests -v   # 全量测试
python docgov.py run .                    # 用本仓库 contract.yaml 自检
python docgov.py audit .                  # 审计治理缺口
```
