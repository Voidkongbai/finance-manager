# 开发、目录与Git

当前0.2已将Python移到backend/src/finance_manager、测试和精确Python依赖放backend；Vue源码按frontend/src/{views,components,api,composables,types}拆分。App.vue只组织登录后布局、账本入口和路由，金融页面和安全状态不集中在一个大组件。

本地一条启动：`./scripts/dev.sh`，构建后同源8000；热更新`--hot`，界面5173/static/、后端8000、代理保留Host及Origin。完整检查`./scripts/test.sh`，报告在artifacts/reports/auth。Node只用于开发/构建，wheel独立运行不需Node。前端有精确package-lock，格式化`npm --prefix frontend run format`，类型检查/构建/交互测试分别有独立脚本。

## 实际版本历史

| 提交 | 当时状态 |
| --- | --- |
| 9a123fe | 创建本地仓库后的真实进行中快照；认证和目录重排初稿，Vue/整体未验收，明确WIP，没有回填先前历史 |
| 5690a47 | Vue业务页面、客户端/状态/类型、目录和会话接通；当时81项后端、构建/类型检查已过，综合发行验证仍在进行 |
| 最终验收提交（git log最新） | 当前完整测试、真实浏览器、代理与安装包证据齐全，作为可回退的认证版基线；具体ID见交付报告 |

仓库只在本机，无远程、无推送。沿用已有Git身份；若缺失，仅本仓库使用明确机器人身份，不修改全局配置。提交前审查候选与暂存路径及敏感内容；数据库、WAL/SHM、备份、.env、演示/测试凭据、会话、环境、node_modules、缓存、构建/发行ZIP和临时日志全部排除，公开报告与合成预览按清单跟踪。

## 日常检查与安全回退

```bash
git status --short
git diff
git log --oneline
```

查看旧代码优先`git worktree add ../finance-manager-review <commit>`建独立副本；撤销已提交改动优先`git revert <commit>`形成新历史，先检查并保全未提交工作。不要用reset --hard、clean或重写历史覆盖工作。切换代码前先对数据库做SQLite一致性备份，在独立数据库副本验证模式兼容；Git不保存、不恢复财务数据库或密码。v2不能直接交给v1旧程序打开。

首个WIP明确不保证可运行，最终验收提交才是当前完整交付基线。克隆/新worktree需要执行setup重新生成被忽略的静态构建资源。
