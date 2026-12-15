---
owner: [你的名字]
status: active
last_verified: YYYY-MM-DD
review_due: YYYY-MM-DD
---

# [项目名]

一句话定位：这是什么、不是什么。

## 快速开始

1. 按项目技术栈准备环境。
2. 运行 `python scripts/doc_health.py` 确认文档体检通过。

## 目录地图

| 目录 | 用途 |
|---|---|
| `docs/` | 过程记录与说明 |
| `scripts/` | 检查与自动化脚本 |
| `...` | 项目内容 |

## 事实入口

- 结构/口径：本文件与 `AGENTS.md`
- 实时数值：`python scripts/doc_health.py`
- 过程记录：`docs/changes/`、`docs/incidents/`
- 生成物：临时文件进 `.tmp/`；交付物进约定目录
- 历史归档：`docs/archive/`（如有）

## 验证

```bash
python scripts/doc_health.py
```

预期：退出码 0；关键输出：`结论：0 个错误，0 个警告，0 个检查运行失败`。

## 状态

- owner：
- 最后核对：
- 下次复核：
- 已知停用/退役：无（有则写名称、停用日、替代、记录）
