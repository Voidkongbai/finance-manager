# 本地开发与版本记录

当前进行中快照：认证、迁移及演示工具已实现初稿，目录正在重排；Vue框架尚未交付，整体未完成验证。Git首次快照不代表可交付版本，不回填不存在的历史。

Git只保存代码、配置、文档及经审查的合成测试报告。运行数据库、账号密码、会话、演示秘密、备份、虚拟环境、缓存和构建产物不进入Git。数据库恢复必须使用SQLite一致性备份，不能用Git代替。

日常查看：`git status --short`、`git diff`、`git log --oneline`。回退代码前先备份数据库；优先以 `git worktree add ../finance-manager-review <commit>` 建立独立查看副本，或针对已提交变更使用 `git revert <commit>`。禁止用破坏性清理覆盖未提交工作。当前仅本地仓库，不创建远程或推送。

进行中阶段更新：目录已分离backend/frontend/deploy/artifacts；Vue页面、Cookie+CSRF会话、离线用户管理、v1→v2迁移与演示工具已接通。已实际通过81项后端测试、TypeScript检查、Vue构建，前端交互用例继续补充；真实浏览器登录/改密及两个用户隔离已跑通，最终安装包和综合验收仍在进行。
