# MindMap Agent 开发约定

- 使用仓库现有的 React、FastAPI、SQLAlchemy 和 LangGraph 模块。遵循 KISS、DRY、YAGNI。
- 集中维护 API 契约、配置和 Prompt。任何知识节点都应保留可校验的来源。
- 密钥只由后端从 .env 加载。禁止提交密钥或在日志记录密钥、请求授权头及课件全文。
- 使用小型自制课件进行真实 API 测试。先检查预算，再调用。记录实际 Token，限制重试和修正次数。
- 每个阶段执行对应检查、清理冗余并更新 PLAN.md。README 记录复现步骤和实际验收结果。

