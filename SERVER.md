# 服务器账号版部署

账号版在 `codex/server-accounts` 分支。以下命令适用于已经运行旧版的服务器。新实例使用独立目录、Compose 项目、端口和数据卷，可以先并行启动并验证，再切换网站的反向代理。

1. 在服务器上从旧部署目录的上一级执行：

   ```bash
   git clone --branch codex/server-accounts --single-branch https://github.com/tonydong-zt/mindmap-generator-agent.git mindmap-server
   cd mindmap-server
   cp .env.example .env
   ```

2. 编辑新目录的 `.env`，将域名换成账号版实际使用的 HTTPS 地址：

   ```dotenv
   MINDMAP_ACCOUNT_ORIGIN=https://mindmap.example.com
   MINDMAP_WEB_PORT=8090
   ```

   域名需要与浏览器地址栏一致，包含协议和非默认端口，省略路径。希望先内部试用时，可配置单独的 HTTPS 子域名。旧实例继续使用自己的端口。

3. 构建并启动账号版：

   ```bash
   docker compose -p mindmap-server -f compose.yaml -f compose.server.yaml up -d --build --wait
   ```

4. 使用服务器的 HTTPS 反向代理，把该域名转发到同一台服务器的 `http://127.0.0.1:8090`。如果反向代理也运行在容器中，请通过受控的 Docker 网络连接 Web 容器。浏览器保持同一 HTTPS 地址访问页面与 `/api/`，并允许生成进度的流式响应。用两个账号分别注册，确认各自的导图库和课件列表独立。切换公网入口后，将旧实例限定在服务器本机或管理员入口。需要回退时，管理员可通过受限入口访问旧实例。 [Docker Compose 项目名称](https://docs.docker.com/compose/how-tos/project-name/) · [OWASP 会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)

后续拉取更新可在新目录中执行：

```bash
git pull --ff-only origin codex/server-accounts
docker compose -p mindmap-server -f compose.yaml -f compose.server.yaml up -d --build --wait
```

账号名使用 3–32 位字母、数字或下划线，大小写视为同名。密码至少 12 个字符，服务器仅保存 Argon2id 哈希。账号库、会话和每个账号的独立工作区保存在 `mindmap-server_mindmap-data`。导图、历史版本、课件、索引、任务、设置和用户提交的 DeepSeek Key 都属于对应工作区。注册后可直接浏览和导入课件，需要 AI 功能时由每位用户在「API 设置」填写自己的 Key。PPT、PDF 和 Word 可使用静态预览。

旧版数据仍在旧项目的数据卷，新注册账号从空工作区开始。旧卷包含没有账号归属的内容，把它留在旧实例即可保留现有资料。备份账号版时，先停止该实例，再整体备份它的数据卷。恢复时将账号库和工作区一起恢复到同一个卷。保留旧实例时，请按旧版的访问控制安排其入口。

验收时使用隔离的数据目录和自制 PDF。20 项后端测试通过，其中账号测试覆盖了注册、登录、退出、服务重启和两账号之间的导图、任务及课件权限。生产前端构建以及 Compose、Nginx 配置检查通过。Edge 也验证了注册、重复账号提示、退出及重新登录。验收使用模拟模型，无 DeepSeek 请求。
