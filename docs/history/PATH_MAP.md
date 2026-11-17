# 目录重排对应表

历史报告、命令与截图保持当时内容，不伪造原验证路径。当前命令以根README为准。

| 原位置 | 现位置 |
| --- | --- |
| finance_manager/ | backend/src/finance_manager/ |
| tests/、pyproject.toml、requirements*.lock、MANIFEST.in | backend/对应名称 |
| REQUIREMENTS.md、UI_REQUIREMENTS.md、AUTH_REQUIREMENTS.md | docs/specs/ |
| Dockerfile、compose.yaml、.env.example | deploy/；构建上下文规则为Dockerfile.dockerignore |
| 根目录旧XML/JSON报告 | artifacts/reports/history/对应原文件名 |
| 根目录构建/依赖日志 | artifacts/logs/ |
| dist及旧交付ZIP | artifacts/releases/history/ui-0.1.0/ |
| 新认证/框架验收报告 | artifacts/reports/auth/ |

此前主管的docs/UI_REVIEW.md、ui-review-test-results.xml及主管截图都保留，没有用新结果覆盖其历史内容。历史旧版脚本在文件首部标注不适用0.2；本次没有执行Docker脚本。
