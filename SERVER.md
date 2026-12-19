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

## 启用 PPT 动画放映

在服务器上执行以下命令。第三行只在 `.env` 中还没有放映密钥时生成一个。应用、放映服务和现有 HTTPS 入口共用同一站点，浏览器通过 `/office/` 加载播放器。

```bash
cd ~/mindmap-server
git pull --ff-only origin codex/server-accounts
grep -q '^ONLYOFFICE_JWT_SECRET=.' .env || printf '\nONLYOFFICE_JWT_SECRET=%s\n' "$(openssl rand -hex 32)" >> .env
docker compose -p mindmap-server -f compose.yaml -f compose.server.yaml -f compose.ppt.yaml --profile onlyoffice up -d --build --wait --wait-timeout 240
```

首次启动会拉取 ONLYOFFICE 镜像。之后更新运行中的放映版也使用上述 Compose 参数。登录后从课件资料库或导图引用打开带动画的 PPTX，点击幻灯片即可触发动画。放映服务不可用时会切换到静态预览。确认 HTTPS 反向代理允许 WebSocket，并将 `/office/` 一并转发到工作台。ONLYOFFICE 运行在 Compose 内网，课件原件只接受带有效放映授权的服务请求。播放链接只对发起放映的登录会话有效。 [ONLYOFFICE 反向代理说明](https://helpcenter.onlyoffice.com/docs/configuration/community/docker/proxy) · [文件取件签名说明](https://api.onlyoffice.com/docs/docs-api/additional-api/signature/request/token-in-header)

隔离 Docker 环境中已使用自制动画课件验收。Edge 测试验证了打开指定幻灯片、点击触发动画、切换幻灯片，以及另一账号访问课件和复制的播放器地址时被拒绝。后端测试验证了无签名取件、签名用途或地址不符的取件请求被拒绝，并验证了退出后原播放授权失效。

账号名使用 3–32 位字母、数字或下划线，大小写视为同名。密码至少 12 个字符，服务器仅保存 Argon2id 哈希。账号库、会话和每个账号的独立工作区保存在 `mindmap-server_mindmap-data`。导图、历史版本、课件、索引、任务、设置和用户提交的 DeepSeek Key 都属于对应工作区。注册后可直接浏览和导入课件，需要 AI 功能时由每位用户在「API 设置」填写自己的 Key。PPT、PDF 和 Word 可使用静态预览。

旧版数据仍在旧项目的数据卷，新注册账号从空工作区开始。旧卷包含没有账号归属的内容，把它留在旧实例即可保留现有资料。备份账号版时，先停止该实例，再整体备份它的数据卷。恢复时将账号库和工作区一起恢复到同一个卷。保留旧实例时，请按旧版的访问控制安排其入口。

验收时使用隔离的数据目录和自制 PDF。20 项后端测试通过，其中账号测试覆盖了注册、登录、退出、服务重启和两账号之间的导图、任务及课件权限。生产前端构建以及 Compose、Nginx 配置检查通过。Edge 也验证了注册、重复账号提示、退出及重新登录。验收使用模拟模型，无 DeepSeek 请求。
