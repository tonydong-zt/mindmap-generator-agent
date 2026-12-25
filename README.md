# MindMap Agent

把 PDF、PPTX 或 DOCX 课件转成可编辑的思维导图。支持中英文输出、三档详细程度、逐份生成和跨课件合并。扫描 PDF 和幻灯片内嵌图片由本机 Tesseract 识别。PDF 和 PPTX 的引用带原页码或幻灯片编号，DOCX 通过章节标题与段落、表格定位。

## Docker Compose 启动

已运行旧版、希望在服务器上启用注册登录和账号数据隔离时，请使用 [服务器账号版部署指南](SERVER.md)。

1. 启动 Docker Desktop 或 Docker Engine。
2. 执行 `docker compose up -d --build --wait`，打开 [本机工作台](http://127.0.0.1:8080)。首次启动时 DeepSeek API Key 默认为空，可以直接查看示例导图、编辑本机已有导图和使用课件资料库。
3. 需要生成导图、提问或 AI 修改时，在页面左下角的「API 设置」填写自己的 Key。也可以在项目根目录复制 `.env.example` 为 `.env`，在后端设置默认 `DEEPSEEK_API_KEY`。
4. 可执行 `docker compose logs -f backend web` 查看日志，使用 `docker compose stop` 停止服务。

Compose 已包含 Tesseract 中英语言包。Nginx 提供静态页面并将 `/api/` 同源转发给 FastAPI，关闭 SSE 的代理缓冲。宿主机只绑定 `127.0.0.1:8080`。应用为个人本机使用，无登录界面。

## 启用 PPT 放映

服务器账号版请按 [PPT 动画放映部署步骤](SERVER.md#启用-ppt-动画放映) 启用。以下步骤适用于本机版。

1. 在项目根目录的 `.env` 为 `ONLYOFFICE_JWT_SECRET` 设置一个独立的随机密钥。FastAPI 和本机 ONLYOFFICE 容器共享这项配置。
2. 如课件使用特殊字体，将本机有权使用的字体文件放入 `data/onlyoffice-fonts/`。目录会以只读方式挂载到放映容器。添加字体后重启 ONLYOFFICE 以重新建立字体索引。
3. 运行 `docker compose --profile onlyoffice up -d --build --wait`。放映服务使用 `127.0.0.1:8081`，工作台仍使用 `127.0.0.1:8080`。首次启动需要下载社区版镜像并建立字体索引。

从课件目录、搜索结果或导图来源打开 PPTX 后，窗口会加载原件、定位到引用页，并进入放映。点击幻灯片可触发课件自己的动画，目录和底部按钮用于直接跳页。点击「静态预览」可切换到 PDF 预览；放映服务不可用时会自动切换。原件通过 Compose 内网读取。 [ONLYOFFICE 放映说明](https://helpcenter.onlyoffice.com/docs/userguides/presentation-editor/working-with-slides/preview-presentation)

如镜像源不可达，可在当前终端设置 `PYTHON_IMAGE`、`NODE_IMAGE`、`NGINX_IMAGE` 为可达且兼容的镜像，再构建。Python 镜像需要 Python 3.13、Debian 和 `apt-get`，前端构建镜像使用 Node.js 24。变更镜像时优先使用可信发布方提供的镜像。

## Windows 本机开发

需要 Python 3.13、Node.js 24 和 npm。以下命令从项目根目录运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn backend.mindmap.app:app --host 127.0.0.1 --port 8000
```

在另一个终端运行前端，打开 [本机开发页面](http://127.0.0.1:5173)。

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

在 Windows 上安装 Tesseract 5 并确保 `tesseract --list-langs` 包含 `chi_sim` 和 `eng`。也可在 `.env` 中设置 `TESSERACT_CMD` 指定可执行文件路径，设置 `TESSDATA_DIR` 指定语言文件所在目录。文本课件解析可独立于 OCR 运行。 [Tesseract 安装](https://tesseract-ocr.github.io/tessdoc/Installation) · [语言数据](https://github.com/tesseract-ocr/tessdata_fast)

## 使用和计费

- 建树阶段的模型输出未通过校验时，系统在剩余返工额度内纠正一次。仍失败时，系统用已验证引用的知识点按提取顺序生成「待核对草稿」，保留原文定位。点击节点展开「生成提示」可查看失败原因、已纳入的知识点数量及节点上限造成的遗漏。草稿跳过自动复核，可手动编辑。此流程适用于新任务。
- 「新建导图」进入学习工作台。可将 PDF、PPTX 或 DOCX 拖到工作台，也可通过底部的回形针添加课件。添加后可填写生成重点，在「生成设置」中选择语言、详细程度及逐份或合并生成。直接发送文字会发起问答，编辑画布中的「问当前节点」会带入所选节点的摘要和部分来源摘录。问答保留当前页面会话的近期上下文。
- 侧栏可以展开或收为图标栏。侧栏和导图库均按创建时间从早到晚显示导图。一次任务生成多张导图时自动组成文件夹，命名取该批首张导图对应的课件名。已有任务会按同一规则归类。
- 「API 设置」保存的 DeepSeek Key 只写入后端数据目录的 `.env`，优先于部署时的默认 Key。移除自定义 Key 后自动回到默认配置。页面只显示来源状态，问答、生成和 AI 修改共用原有用量预算。
- [课件资料库](http://127.0.0.1:8080/presentations)可独立导入 PPTX、PDF 和 Word（DOCX）。已有课件会补建索引。搜索可跨课件或限定到单份课件，点击结果直接打开对应幻灯片、PDF 原页或 Word 段落和表格。
- PPT 目录沿用原件分节和页标题，PDF 使用原有书签和页码，Word 按标题组织段落和表格。目录支持跳转，预览可用按钮或左右方向键翻页，点击关闭或按 Esc 即可返回。导图节点的「来源与原文」复用这些定位。
- PDF 直接预览原文件，扫描页由本地 OCR 建立索引。PPT 优先使用已启用的 ONLYOFFICE 放映。PPT 静态预览和 Word 预览分别使用 LibreOffice Impress 和 Writer 生成带定位的 PDF，之后复用缓存。PPT 静态预览保留隐藏页；Word 从原有段落和表格定位到预览位置，预览页数以 LibreOffice 和可用字体为准。Docker 镜像内置转换器及中文字体，Windows 本机开发可将 LibreOffice 加入 PATH，或在 `.env` 设置 `LIBREOFFICE_CMD` 为 `soffice.exe` 的绝对路径。资料库操作均在本地完成，无需调用 DeepSeek。
- 一次可上传 10 份课件，单份限 25 MB，总量限 80 MB。PDF/PPTX 单份限 200 页或幻灯片。对更长的课件，可按章节拆分。
- 点击节点查看和编辑说明、LaTeX 与来源。节点拖动、折叠和内容修改会自动保存。版本面板可把历史版本恢复为新版本。AI 局部修改先显示预览，点击应用后保存。
- PNG 和 SVG 导出当前展开的画布，包含已调整的位置和公式。Markdown 和 JSON 包含完整知识树与引用。原课件可在来源面板下载。
- 生成和 AI 修改会将必要的课件文本发送给 DeepSeek。OCR 和原文件保存发生在本机。实时任务状态可在刷新后恢复查看，服务重启时中断的任务可重新上传。
- `MINDMAP_BUDGET_YUAN` 默认 10 元。每次调用前按 Flash 峰值费率预留上界，收到用量后按缓存命中、未命中和输出 Token 计算保守费用。用量未知时保留预留值。可通过本机 `GET /api/usage` 查询用量和已占用预算。 [DeepSeek 官方计价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

| 生成阶段 | 单次输出 Token 上限 |
| --- | ---: |
| 分块提取 | 4,800 |
| 建树（简洁／标准／详细） | 8,000／14,000／24,000 |
| 质量检查 | 5,000 |
| 分支修正与 AI 编辑 | 12,000 |

生成流程会将结构化输出校验反馈送回失败的分块或阶段，每次纠错只重试一次，每张图最多追加三次纠错请求。遇到输出截断时，纠错请求的输出额度为原额度的 1.5 倍，依然先检查预算。知识内容的检查与修正保持最多两轮。部分分块、检查或修正仍失败时，若已有通过来源与结构校验的图，会保存为待核对草稿，并在节点面板的生成提示中列出未覆盖的分块或未完成的步骤。

## 本机数据与备份

- Compose 使用本机 Docker 卷 `mindmap-agent_mindmap-data`。停止或重建容器会保留该卷。另一台机器克隆仓库并首次运行时会创建自己的空卷。
- 直接运行 FastAPI 时，新装实例默认写到仓库外。Windows 使用 `%LOCALAPPDATA%\mindmap-agent`，macOS 使用 `~/Library/Application Support/mindmap-agent`，Linux 使用 `$XDG_DATA_HOME/mindmap-agent` 或 `~/.local/share/mindmap-agent`。已有 `data/mindmap.db` 的工作区会继续读取原目录。需要另存时，在本机 `.env` 中设置 `MINDMAP_DATA_DIR`。
- 导图、版本、索引和课件保存在本机数据目录。Git 和 Docker 构建上下文均排除运行目录、`.env`、SQLite 文件及 `uploads/`、`exports/` 目录。若要把手动导出的文件暂存到仓库目录，可放入 `exports/`。
- 停止写入后备份数据库和 `uploads/`。数据目录的 `.env` 保存页面设置的自定义 Key，项目根目录的 `.env` 可包含默认 Key。两份文件均按凭据单独保管。

## 分类与逻辑关系验收

生成时保留分类路径、同级成员和有向关系。后端展开清单，按知识点 ID 核对覆盖情况并还原来源。保存的导图继续使用原有节点格式。详见 [工作流设计](WORKFLOW_DESIGN.md)。

复现时用 Word 新建小型 DOCX，标题为「热传递方式」，正文写「热传递分为热传导、热对流和热辐射三种方式」。分别为三种方式建立二级标题，写入粒子相互作用、流体整体运动和电磁波传递能量的说明。热辐射段补充「不需要介质，因此真空中仍能发生」。在配置好后端 Key 的独立测试工作区检查预算后，选择中文、标准、逐份生成，核对三个并列节点、真空条件和来源。通过用量记录核对各阶段消耗。

本地真实验收使用 3 元测试预算。最终一次生成共 3 次调用，提取、建树、复核分别使用 1,021、902、1,196 Token，合计 3,119 Token，账本计费 0.007918 元。三种方式各自成节点，热辐射保留真空条件，复核无警告。前一次调试使用 9,130 Token，计费 0.025050 元。两次共 12,249 Token，计费 0.032968 元。

## 结构节点

生成时用 `kind: "group"` 表示只组织下级内容的标题。结构节点不存正文、公式或直接来源，详情面板汇总其下级来源。生成时非根分组至少有两个子节点，根分组至少有一个。分组计入节点数和深度。旧图缺少 `kind` 时按知识节点处理。

在已保存导图中选择结构节点，可折叠、改名、移动或转换为知识节点。无正文、公式和来源的知识节点在具备足够子节点时可转回结构节点。移走最后一个子节点时自动转为普通标题。

运行下方后端测试及前端构建，再在本地服务运行时执行 `npm.cmd test -- --grep "group headings"`。本轮 Edge 测试 6 项通过，8 项依赖额外课件或付费配置的用例跳过。结构节点用例覆盖下级来源去重、折叠和双向转换。

真实验收用小型自制 DOCX，分别测试实验记录、岩石分类和实验安全。每次调用前检查独立测试预算 3 元。8 次生成共 86,241 Token，账本计费 0.230678 元。实验安全课件以「实验前」「实验后」为二级标题，每个标题下分别列出两项操作。一次生成保留两个结构节点，复核仍有两条警告。最终复测使用 8,917 Token，计费 0.022624 元，保留两个阶段和四项操作，复核无警告，模型将阶段写成了带说明的知识节点。

## 删除导图与课件

在导图库或课件资料库，点击对应条目右侧的垃圾桶并确认。删除导图会清除全部版本和任务中的结果链接，保留课件。删除课件会清除服务器上的原文件、预览、搜索索引和原文片段。若有引用该课件的导图，需先勾选同时删除列出的导图及其版本。合并导图会整张删除，其他课件保留。操作不可恢复。

后端在当前工作区校验关联范围，拒绝删除正在生成、索引或渲染的资料。用量记录保留。可用下方后端测试和浏览器测试复现。验收覆盖跨账号删除拒绝、关联范围校验、文件与索引清理、重启后不再出现已删除课件，以及取消和确认操作。Edge 默认用例 7 项通过，8 项需额外配置的用例跳过。

## 重复节点和建树降级验收

分块时保留原文索引，重复出现的短标题和目录仅送入提取一次。建树返回结构和知识点 ID，后端补齐内容，合并同名层级。建树失败时跨分支分配节点预算，按实际父节点深度控制层数。

复现时使用中文简洁档逐份生成，检查主要章节、父子同名、公式和来源。用下方后端测试覆盖重复目录、同名层级和超限保护。强制降级验证可用受控模型响应让两次建树都失败，再核对草稿与生成提示。

本地隔离验证使用用户提供的 chapter9.pptx，保留 247 个原文片段。四轮真实调用均使用独立的 3 元预算，每次调用前检查预留额度。累计 303,208 Token，计费 0.886040 元。最后一轮使用 97,525 Token，计费 0.287131 元。生成结果与复用该轮提取结果的强制失败草稿均为 36 个节点、4 层，覆盖五个主要主题，完全同名的节点为零，桶哈希各出现一次。草稿纳入 42/91 个知识点。真实生成的局部修正未通过字段校验，保留了建树结果和 12 条警告。部分中英文同义标题仍需核对。

## 测试与排查

以下命令分别运行本地后端测试和前端生产构建。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
Set-Location frontend
npm.cmd run build
npm.cmd test
```

浏览器测试默认使用本机 Microsoft Edge 和 `http://127.0.0.1:8080`。可用 `MINDMAP_E2E_URL` 指定页面地址。设置 `MINDMAP_E2E_MAP` 为专用于验收的导图 ID 后，浏览器会编辑、导出并恢复该图。

从仓库根目录执行 `.\.venv\Scripts\python.exe -m pytest backend/tests/test_workbench.py -q -k fresh_workspace` 可复验空目录、空 Key 启动与旧目录兼容。在空数据实例运行浏览器测试时，可将 `MINDMAP_E2E_KEY_SETTINGS` 设为 `1`，一并检查无 Key 导航和测试 Key 的保存、移除。本轮通过 19 项后端测试和 5 项 Edge 测试，隔离实例的导图、课件和任务列表初始为空，未调用 DeepSeek。本机 8080 更新后仍有 21 张原有导图及原版本。

配色验收可在仓库根目录执行 `docker compose up -d --no-deps --build --wait web`，再进入 `frontend` 执行 `npm.cmd test`。本机 8080 已验证中性色侧栏、原版图标和导图节点配色、画布与 SVG 的纯白底色，以及 PNG 下载。4 项默认 Edge 用例通过，8 项需额外设置的用例跳过。

在「编辑画布」点选节点，详情会浮在全宽画布上。按住顶部栏的空白处可移动窗口，拖动左下角可调整宽高，也可以聚焦该手柄后用方向键调整。点右上角关闭按钮，或在窗口内按 Esc 即可关闭。默认 Edge 回归已验证顶部拖动、缩放、标签切换、关闭以及弹窗前后的画布宽度。

预览验收用例只调用本机服务。可从根目录执行 `.\.venv\Scripts\python.exe -m backend.tests.fixtures data/courseware-acceptance --previews`，并将 `MINDMAP_E2E_PPTX`、`MINDMAP_E2E_PDF`、`MINDMAP_E2E_DOCX` 分别设为生成的 `slide-preview.pptx`、`pdf-preview.pdf`、`word-preview.docx` 的绝对路径。
设置 `MINDMAP_E2E_UPLOAD` 为自制课件的绝对路径可另行启用付费浏览器上传验收。加设 `MINDMAP_E2E_UPLOAD_SECOND` 可同时检查自动文件夹。将 `MINDMAP_E2E_AI` 设为 `1` 可在验收导图上启用付费 AI 分支验收。

从根目录执行以下命令可进行付费联调。脚本会创建小型自制课件并调用当前运行实例，测试用量沿用该实例的预算记录。

```powershell
.\.venv\Scripts\python.exe -m backend.tests.acceptance --base-url http://127.0.0.1:8080
```

联调明细写入 `data/acceptance/api-results.json`。最终验收见 [TEST_RESULTS.md](TEST_RESULTS.md)。

| 现象 | 检查 |
| --- | --- |
| 生成、问答或 AI 修改提示缺少 Key | 在「API 设置」添加 DeepSeek API Key。页面保存后立即生效。 |
| 扫描件无文字或 PPTX 图片未识别 | 检查 OCR 语言列表、图片分辨率和生成提示。 |
| 首次启动卡在拉取镜像或下载 Debian 软件包 | 检查 Docker Desktop 的网络和镜像源，可用 `docker compose config --quiet` 单独验证配置。若 Debian 软件包下载慢，可通过 `DEBIAN_MIRROR` 指定可达的 Debian 镜像根地址。 |
| PPT 或 Word 预览无法生成 | Windows 本机开发请确认 LibreOffice Impress 或 Writer 可运行。若原课件已移走，需从备份恢复 `uploads/` 中的原文件。 |
| 编辑提示版本已更新 | 重新载入最新版本后继续编辑。 |

