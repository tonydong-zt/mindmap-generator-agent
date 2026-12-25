import asyncio
import json
import logging
import shutil
from hmac import compare_digest
from contextlib import asynccontextmanager
from contextvars import ContextVar
from itertools import islice
from pathlib import Path
from re import fullmatch
from time import time
from typing import Annotated
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.sqlite import insert
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import prompts
from .accounts import SESSION_AGE, SESSION_COOKIE, Accounts, Credentials, token_hash
from .agent import Agent
from .config import Settings, custom_key, save_custom_key, settings
from .deepseek import DeepSeek, ModelError
from .documents import FORMATS, DocumentError, clean
from .office import download_authorized, playback_source_url, player_configuration
from .presentations import word_bookmark
from .schema import (AiEdit, ChatAnswer, ChatRequest, Detail, Language, Mode, Node,
                     Preferences, RestoreMap, SaveMap, validate_tree, walk)
from .store import (Deck, Document, Job, MindMap, Preference, Revision, Slide, Source, Store,
                    Usage, now, remove_maps, snapshot, uid)
from .workspaces import Workspace, Workspaces

TERMINAL = {"completed", "partial", "failed", "interrupted"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1", "testserver"}
CHAT_JOB = "workbench-chat"
logger = logging.getLogger("mindmap")


def run_job(store: Store, agent: Agent, job_id: str, options: Preferences,
            documents: list[tuple[str, str, str]], focus: str = "") -> None:
    groups = [[item] for item in documents] if options.mode == "independent" else [documents]
    maps: list[str] = []
    errors: list[dict[str, str]] = []
    for index, group in enumerate(groups):
        title = "、".join(name for _, name, _ in group)
        store.change_job(job_id, status="running", current=title, completed=index)

        def report(stage: str, step: int = 0, steps: int = 0) -> None:
            store.change_job(job_id, stage=stage, step=step, steps=steps)

        try:
            result = agent.compile(report).invoke({
                "job_id": job_id, "options": options, "topics": group, "rounds": 0, "issues": [], "focus": focus,
            })
            maps.append(result["map_id"])
        except (DocumentError, ModelError, ValueError) as error:
            errors.append({"file": title, "message": str(error)})
        except Exception:
            logger.exception("Mind map job %s failed", job_id)
            errors.append({"file": title, "message": "生成任务发生内部错误，请检查后端日志"})
        store.change_job(job_id, map_ids=maps.copy(), errors=errors.copy(), completed=index + 1)
    status = "partial" if maps and errors else "completed" if maps else "failed"
    store.change_job(job_id, status=status, stage=status, current="", step=0, steps=0)


def require_record(session, model, identifier):
    record = session.get(model, identifier)
    if record is None:
        raise HTTPException(404, "未找到记录")
    return record


def create_app(config: Settings | None = None, model_factory=DeepSeek) -> FastAPI:
    config = config or settings()
    origin = config.mindmap_account_origin
    account_playback = bool(origin and config.onlyoffice_account_playback and config.onlyoffice_jwt_secret.get_secret_value())
    if config.mindmap_accounts_required and not origin:
        raise ValueError("服务器部署须配置 MINDMAP_ACCOUNT_ORIGIN")
    secure_cookie = origin.startswith("https://")
    if origin:
        config = config.model_copy(update={"deepseek_api_key": SecretStr("")})
    workspace = ContextVar[Workspace]("workspace")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        workspaces = Workspaces(config, model_factory)
        application.state.workspaces = workspaces
        try:
            if origin:
                application.state.accounts = Accounts(config.mindmap_data_dir)
            else:
                await asyncio.to_thread(workspaces.get)
            yield
        finally:
            await asyncio.to_thread(workspaces.close)

    app = FastAPI(title="MindMap Agent", version="1.0.0", lifespan=lifespan)
    allowed_hosts = ["localhost", "127.0.0.1", "testserver"]
    if account_playback:
        allowed_hosts.append(config.onlyoffice_storage_url.host)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware("http")
    async def protect_workspace(request: Request, call_next):
        request_origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            same_site = request_origin == origin if origin else (
                not request_origin or urlparse(request_origin).hostname in LOCAL_HOSTS
            )
            if not same_site or request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "请从当前工作台执行此操作"}, status_code=403)

        path = request.url.path
        if not path.startswith("/api/") or path in {"/api/health", "/api/auth/session", "/api/auth/login",
                                                    "/api/auth/register", "/api/auth/logout"}:
            return await call_next(request)

        account_id = ""
        if origin:
            account = await asyncio.to_thread(app.state.accounts.current, request.cookies.get(SESSION_COOKIE, ""))
            if not account:
                return JSONResponse({"detail": "请先登录"}, status_code=401, headers={"Cache-Control": "no-store"})
            account_id = account[0]
        scope = workspace.set(await asyncio.to_thread(app.state.workspaces.get, account_id))
        try:
            response = await call_next(request)
            if origin:
                response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            workspace.reset(scope)

    @app.get("/api/auth/session")
    def auth_session(request: Request):
        account = app.state.accounts.current(request.cookies.get(SESSION_COOKIE, "")) if origin else None
        return JSONResponse({"enabled": bool(origin), "username": account[1] if account else None},
                            headers={"Cache-Control": "no-store"})

    async def authenticate(request: Request, *, register: bool):
        if not origin:
            raise HTTPException(404, "当前工作台未启用账号")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 4096:
                raise HTTPException(413, "账号请求过大")
            body.extend(chunk)
        try:
            credentials = Credentials.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "账号名须为 3–32 位字母、数字或下划线，密码须为 12–128 字符") from None
        username, token = await asyncio.to_thread(app.state.accounts.authenticate, credentials, register=register,
                                                  previous=request.cookies.get(SESSION_COOKIE, ""))
        response = JSONResponse({"enabled": True, "username": username}, headers={"Cache-Control": "no-store"})
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_AGE, secure=secure_cookie,
                            httponly=True, samesite="strict")
        return response

    @app.post("/api/auth/register")
    async def register(request: Request):
        return await authenticate(request, register=True)

    @app.post("/api/auth/login")
    async def login(request: Request):
        return await authenticate(request, register=False)

    @app.post("/api/auth/logout")
    def logout(request: Request):
        if not origin:
            raise HTTPException(404, "当前工作台未启用账号")
        app.state.accounts.logout(request.cookies.get(SESSION_COOKIE, ""))
        response = JSONResponse({"enabled": True, "username": None}, headers={"Cache-Control": "no-store"})
        response.delete_cookie(SESSION_COOKIE, secure=secure_cookie, httponly=True, samesite="strict")
        return response

    def store() -> Store:
        return workspace.get().store

    def require_model() -> None:
        if not workspace.get().model.configured:
            raise HTTPException(422, "请先在 API 设置中添加 DeepSeek API Key")

    def job_snapshot(job_id: str, owner_store: Store) -> dict:
        with owner_store.session() as session:
            return snapshot(require_record(session, Job, job_id))

    @app.get("/api/health")
    def health():
        return {"ok": True, "model_configured": not origin and app.state.workspaces.get().model.configured,
                "ocr_available": shutil.which(config.tesseract_cmd) is not None}

    @app.get("/api/settings/deepseek-key")
    def key_status():
        source = "custom" if custom_key(store().directory) else (
            "environment" if config.deepseek_api_key.get_secret_value() else "unconfigured"
        )
        return JSONResponse({"source": source}, headers={"Cache-Control": "no-store"})

    @app.put("/api/settings/deepseek-key")
    async def put_key(request: Request):
        try:
            data = await request.json()
        except ValueError as error:
            raise HTTPException(422, "请输入 DeepSeek API Key") from error
        if not isinstance(data, dict) or not isinstance(data.get("key"), str):
            raise HTTPException(422, "请输入 DeepSeek API Key")
        try:
            await asyncio.to_thread(save_custom_key, store().directory, data["key"].strip())
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return key_status()

    @app.delete("/api/settings/deepseek-key")
    def remove_key():
        (store().directory / ".env").unlink(missing_ok=True)
        return key_status()

    @app.post("/api/chat", response_model=ChatAnswer)
    def chat(payload: ChatRequest):
        question = payload.question.strip()
        if not question:
            raise HTTPException(422, "请输入想问的问题")
        require_model()
        data = {"question": question, "history": [message.model_dump() for message in payload.history]}
        with store().session.begin() as session:
            usage_job = CHAT_JOB
            if payload.map_id:
                record = require_record(session, MindMap, payload.map_id)
                root = Node.model_validate(record.content["root"])
                branch = root if payload.node_id is None else next(
                    (node for node, _ in walk(root) if node.id == payload.node_id), None
                )
                if branch is None:
                    raise HTTPException(404, "选中的导图节点已不存在")
                points = [node for node, _ in islice(walk(branch), 16)]
                refs = list(dict.fromkeys(ref for node in points for ref in node.sources))[:16]
                excerpts = session.execute(select(Source, Document.name).join(Document)
                                           .where(Source.id.in_(refs), Source.document_id.in_(record.document_ids)))
                data["map"] = {"title": record.title, "branch": branch.title,
                               "topics": [{"title": node.title, "text": node.body[:400], "latex": node.latex}
                                          for node in points],
                               "evidence": [{"file": name, "location": source.locator, "text": source.text[:550]}
                                            for source, name in excerpts]}
                usage_job = record.job_id
            else:
                session.execute(insert(Job).values(id=CHAT_JOB, options={}, total=1, completed=1,
                                                   status="completed", stage="completed").on_conflict_do_nothing())
        try:
            return workspace.get().model.request(usage_job, "chat", prompts.CHAT, data, ChatAnswer, 1800)
        except ModelError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/preferences")
    def preferences():
        with store().session() as session:
            row = session.get(Preference, 1)
            return row.value if row else Preferences().model_dump()

    @app.put("/api/preferences")
    def save_preferences(payload: Preferences):
        with store().session.begin() as session:
            session.merge(Preference(id=1, value=payload.model_dump()))
        return payload

    @asynccontextmanager
    async def save_uploads(files: list[UploadFile], formats: set[str]):
        if not 1 <= len(files) <= config.max_files:
            raise HTTPException(422, f"每次可上传 1 至 {config.max_files} 份课件")
        items: list[tuple[str, str, str]] = []
        paths: list[Path] = []
        total_size = 0
        try:
            for file in files:
                name = Path((file.filename or "").replace("\\", "/")).name
                kind = Path(name).suffix.lower().lstrip(".")
                if len(name) > 240 or kind not in formats:
                    accepted = "、".join(extension.upper() for extension in sorted(formats))
                    raise HTTPException(415, f"请上传文件名有效的课件，支持 {accepted}")
                document_id = uid()[:16]
                path = store().uploads / f"{document_id}.{kind}"
                paths.append(path)
                size = 0
                with path.open("xb") as output:
                    while block := await file.read(256 * 1024):
                        size += len(block)
                        total_size += len(block)
                        if size > config.max_file_bytes or total_size > config.max_batch_bytes:
                            raise HTTPException(413, "单份课件限 25 MB，单次上传总量限 80 MB")
                        output.write(block)
                items.append((document_id, name, kind))
            yield items
        except BaseException:
            for path in paths:
                path.unlink(missing_ok=True)
            raise
        finally:
            for file in files:
                await file.close()

    @app.post("/api/jobs", status_code=202)
    async def create_job(
        files: Annotated[list[UploadFile], File()],
        mode: Annotated[Mode, Form()] = "independent",
        language: Annotated[Language, Form()] = "zh",
        detail: Annotated[Detail, Form()] = "standard",
        focus: Annotated[str, Form(max_length=800)] = "",
    ):
        require_model()
        options = Preferences(mode=mode, language=language, detail=detail)
        job_id = uid()
        with_date = now()
        async with save_uploads(files, FORMATS) as items:
            presentations = [{"id": doc_id, "name": name, "created_at": with_date} for doc_id, name, _ in items]
            with store().session.begin() as session:
                session.add(Job(id=job_id, options=options.model_dump(), created_at=with_date,
                                total=len(items) if mode == "independent" else 1))
                session.flush()
                session.add_all(Document(id=doc_id, name=name, kind=kind, job_id=job_id)
                                for doc_id, name, kind in items)
                session.merge(Preference(id=1, value=options.model_dump()))
                workspace.get().library.register(session, presentations)

        owner = workspace.get()

        def finish_job():
            try:
                run_job(owner.store, owner.agent, job_id, options, items, focus.strip())
            finally:
                for deck in presentations:
                    owner.library.enqueue_index(deck["id"])

        app.state.workspaces.pool.submit(finish_job)
        return job_snapshot(job_id, owner.store)

    @app.get("/api/presentations")
    def decks():
        with store().session() as session:
            linked = {}
            for row in session.execute(select(MindMap.id, MindMap.title, MindMap.document_ids)):
                for doc_id in row.document_ids:
                    linked.setdefault(doc_id, []).append({"id": row.id, "title": row.title})
            rows = session.scalars(select(Deck).order_by(Deck.created_at.desc(), Deck.id))
            return [{**snapshot(row), "kind": row.kind, "maps": linked.get(row.id, [])} for row in rows]

    @app.delete("/api/presentations/{deck_id}")
    def delete_deck(deck_id: str, map_ids: Annotated[list[str] | None, Query()] = None):
        try:
            if not workspace.get().library.remove(deck_id, set(map_ids or [])):
                raise HTTPException(404, "课件不在资料库中")
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except OSError as error:
            raise HTTPException(503, "课件文件暂时无法删除，请稍后重试") from error
        return {"deleted": True}

    @app.post("/api/presentations", status_code=202)
    async def upload_decks(files: Annotated[list[UploadFile], File()]):
        async with save_uploads(files, FORMATS) as items:
            rows = [{"id": doc_id, "name": name} for doc_id, name, _ in items]
            with store().session.begin() as session:
                workspace.get().library.register(session, rows)
        for row in rows:
            workspace.get().library.enqueue_index(row["id"])
        return rows

    @app.get("/api/presentations/search")
    def search_decks(q: Annotated[str, Query(max_length=120)] = "", deck_id: str | None = None):
        terms = clean(q).casefold().split()
        if not terms:
            return []
        with store().session() as session:
            query = select(Slide, Deck).join(Deck).where(
                *(Slide.search_text.contains(term, autoescape=True) for term in terms)
            )
            if deck_id:
                query = query.where(Slide.deck_id == deck_id)
            rows = session.execute(query.order_by(Deck.created_at.desc(), Deck.id, Slide.page).limit(120))
            hits = []
            for slide, deck in rows:
                folded = slide.text.casefold()
                start = min((folded.index(term) for term in terms if term in folded), default=0)
                start = max(start - 36, 0)
                hits.append({"deck_id": slide.deck_id, "name": deck.name, "kind": deck.kind, "page": slide.page,
                             "title": slide.title, "section": slide.section,
                             "excerpt": slide.text[start:start + 210]})
            return hits

    @app.get("/api/presentations/{deck_id}")
    def deck_detail(deck_id: str):
        with store().session() as session:
            deck = require_record(session, Deck, deck_id)
            slides = session.execute(select(Slide.page, Slide.title, Slide.section, Slide.hidden)
                                     .where(Slide.deck_id == deck.id).order_by(Slide.page)).mappings()
            entries = [dict(row) for row in slides]
            if deck.kind == "docx":
                for item in entries:
                    item["anchor"] = word_bookmark(deck.id, item["page"])
            return {**snapshot(deck), "kind": deck.kind, "slides": entries}

    @app.post("/api/presentations/{deck_id}/preview", status_code=202)
    def prepare_preview(deck_id: str):
        status = workspace.get().library.request_preview(deck_id)
        if status is None:
            raise HTTPException(404, "课件不在资料库中")
        return {"status": status}

    @app.get("/api/presentations/{deck_id}/player")
    def presentation_player(deck_id: str, request: Request):
        if not config.onlyoffice_jwt_secret.get_secret_value() or (origin and not account_playback):
            raise HTTPException(503, "PPT 放映服务未启用")
        with store().session() as session:
            deck = require_record(session, Deck, deck_id)
            if deck.kind != "pptx":
                raise HTTPException(415, "放映窗口只支持 PPTX")
            original = workspace.get().library.original(deck)
            if not original.is_file():
                raise HTTPException(404, "原课件已不在本机")
            ticket = None
            if account_playback:
                ticket = app.state.accounts.start_playback(request.cookies.get(SESSION_COOKIE, ""), deck.id)
                if not ticket:
                    raise HTTPException(401, "请先登录")
            data = player_configuration(deck, original.stat().st_mtime_ns, config, ticket)
            return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.get("/api/office-access")
    def office_access(request: Request):
        if not account_playback:
            raise HTTPException(403)
        path = request.headers.get("x-mindmap-office-path", "")
        if any(character in path for character in "%\\?#"):
            raise HTTPException(403)
        parts = path.split("/")
        if len(parts) < 4 or parts[:2] != ["", "office"]:
            raise HTTPException(403)
        ticket = parts[2]
        playback = app.state.accounts.playback(ticket)
        if not playback or not compare_digest(playback.session_hash, token_hash(request.cookies.get(SESSION_COOKIE, ""))):
            raise HTTPException(403)
        resource = parts[3:]
        if fullmatch(r"\d+\.\d+\.\d+(?:[-.][A-Za-z0-9]+)*", resource[0]):
            resource = resource[1:]
        if resource[:1] == ["doc"]:
            allowed = len(resource) > 1 and resource[1] == ticket
        elif resource[:3] == ["cache", "files", "data"]:
            allowed = len(resource) > 3 and resource[3] == ticket
        else:
            allowed = (resource in [["plugins.json"], ["themes.json"]]
                       or bool(resource and resource[0] in {"web-apps", "sdkjs", "sdkjs-plugins", "fonts", "dictionaries"}))
        if not allowed:
            raise HTTPException(403)
        return Response(status_code=204)

    @app.get("/internal/office-source/{ticket}")
    def office_source(ticket: str, request: Request):
        if not account_playback or not download_authorized(
            request.headers.get("authorization", ""), playback_source_url(config, ticket),
            config.onlyoffice_jwt_secret.get_secret_value(),
        ):
            raise HTTPException(404)
        playback = app.state.accounts.playback(ticket)
        if not playback or time() - playback.created_at > 300:
            raise HTTPException(404)
        owner = app.state.workspaces.get(playback.account_id)
        with owner.store.session() as session:
            deck = require_record(session, Deck, playback.deck_id)
            path = owner.library.original(deck)
            if deck.kind != "pptx" or not path.is_file():
                raise HTTPException(404)
        return FileResponse(path, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/presentations/{deck_id}/preview")
    def preview(deck_id: str):
        with store().session() as session:
            deck = require_record(session, Deck, deck_id)
            path = workspace.get().library.pdf(deck)
            if deck.preview_status != "ready" or not path.is_file():
                raise HTTPException(409, "课件预览尚未就绪")
        return FileResponse(path, media_type="application/pdf")

    @app.get("/api/jobs")
    def jobs():
        with store().session() as session:
            records = session.scalars(select(Job).where(Job.id != CHAT_JOB).order_by(Job.created_at.desc()).limit(40))
            return [snapshot(record) for record in records]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        return job_snapshot(job_id, store())

    @app.get("/api/jobs/{job_id}/events")
    async def events(job_id: str, request: Request):
        owner_store = store()
        token = request.cookies.get(SESSION_COOKIE, "")
        first = await asyncio.to_thread(job_snapshot, job_id, owner_store)

        async def stream():
            current = first
            previous = None
            idle = 0
            while not await request.is_disconnected():
                if current != previous:
                    yield f"data: {json.dumps(current, ensure_ascii=False)}\n\n"
                    previous = current
                    idle = 0
                if current["status"] in TERMINAL:
                    return
                if idle >= 30:
                    yield ": keep-alive\n\n"
                    idle = 0
                idle += 1
                await asyncio.sleep(0.4)
                if origin and not await asyncio.to_thread(app.state.accounts.current, token):
                    return
                current = await asyncio.to_thread(job_snapshot, job_id, owner_store)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/maps")
    def maps():
        with store().session() as session:
            rows = session.execute(select(MindMap.id, MindMap.title, MindMap.created_at, MindMap.updated_at,
                                          MindMap.revision, MindMap.job_id, MindMap.document_ids)
                                   .order_by(MindMap.created_at, MindMap.id)).mappings().all()
            ids = {doc_id for row in rows for doc_id in row["document_ids"]}
            names = dict(session.execute(select(Document.id, Document.name).where(Document.id.in_(ids))).all())
            return [{**{key: value for key, value in row.items() if key != "document_ids"},
                     "source_names": [names[doc_id] for doc_id in row["document_ids"] if doc_id in names]}
                    for row in rows]

    @app.get("/api/maps/{map_id}")
    def map_detail(map_id: str):
        with store().session() as session:
            return snapshot(require_record(session, MindMap, map_id))

    @app.delete("/api/maps/{map_id}")
    def delete_map(map_id: str, revision: int | None = None):
        with store().session.begin() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            record = require_record(session, MindMap, map_id)
            if revision is not None and record.revision != revision:
                raise HTTPException(409, "导图已有新版本，请刷新后再删除")
            try:
                remove_maps(session, [record])
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
        return {"deleted": True}

    def persist(map_id: str, expected: int, content: dict, kind: str) -> dict:
        with store().session.begin() as session:
            result = session.execute(update(MindMap).where(MindMap.id == map_id, MindMap.revision == expected)
                                     .values(revision=expected + 1, content=content,
                                             title=content["root"]["title"], updated_at=now()))
            if not result.rowcount:
                require_record(session, MindMap, map_id)
                raise HTTPException(409, "已有较新的版本，请重新载入后再编辑")
            session.add(Revision(map_id=map_id, revision=expected + 1, content=content, kind=kind))
        return map_detail(map_id)

    @app.put("/api/maps/{map_id}")
    def save_map(map_id: str, payload: SaveMap):
        with store().session() as session:
            record = require_record(session, MindMap, map_id)
            allowed = set(session.scalars(select(Source.id).where(Source.document_id.in_(record.document_ids))))
        try:
            validate_tree(payload.root, allowed)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return persist(map_id, payload.revision, payload.model_dump(exclude={"revision"}), "edit")

    @app.get("/api/maps/{map_id}/versions")
    def versions(map_id: str):
        with store().session() as session:
            require_record(session, MindMap, map_id)
            rows = session.execute(select(Revision.revision, Revision.kind, Revision.created_at)
                                   .where(Revision.map_id == map_id).order_by(Revision.revision.desc()))
            return [dict(row._mapping) for row in rows]

    @app.post("/api/maps/{map_id}/versions/{revision}/restore")
    def restore_map(map_id: str, revision: int, payload: RestoreMap):
        with store().session() as session:
            content = require_record(session, Revision, (map_id, revision)).content
        return persist(map_id, payload.revision, content, "restore")

    @app.post("/api/maps/{map_id}/ai")
    def propose_edit(map_id: str, payload: AiEdit):
        with store().session() as session:
            record = require_record(session, MindMap, map_id)
            if record.revision != payload.revision:
                raise HTTPException(409, "导图已有新版本，请重新载入后再请求 AI 修改")
        root = Node.model_validate(record.content["root"])
        node = next((item for item, _ in walk(root) if item.id == payload.node_id), None)
        if node is None:
            raise HTTPException(404, "未找到要修改的分支")
        require_model()
        try:
            proposed = workspace.get().agent.edit(record, node, payload.instruction, root)
        except (ModelError, ValueError) as error:
            raise HTTPException(422, str(error)) from error
        return {"revision": payload.revision, "node_id": node.id, "branch": proposed}

    @app.get("/api/maps/{map_id}/sources")
    def sources(map_id: str):
        with store().session() as session:
            record = require_record(session, MindMap, map_id)
            rows = session.execute(select(Source, Document.name, Document.kind).join(Document)
                                   .where(Source.document_id.in_(record.document_ids)))
            return [{**snapshot(source), "filename": name, "kind": kind} for source, name, kind in rows]

    @app.get("/api/documents/{doc_id}")
    def download(doc_id: str):
        with store().session() as session:
            row = session.get(Document, doc_id)
            deck = require_record(session, Deck, doc_id) if row is None else None
            name, kind = (row.name, row.kind) if row is not None else (deck.name, deck.kind)
            path = store().uploads / f"{doc_id}.{kind}"
            if not path.is_file():
                raise HTTPException(404, "原课件已不在本机")
            return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.get("/api/usage")
    def usage(job_id: str | None = None):
        with store().session() as session:
            clauses = [Usage.job_id == job_id] if job_id else []
            rows = session.scalars(select(Usage).where(*clauses).order_by(Usage.id))
            items = [snapshot(row) for row in rows]
            total = session.scalar(select(func.coalesce(func.sum(Usage.cost_micro), 0)))
            return {"items": items, "total_upper_yuan": total / 1_000_000,
                    "budget_yuan": config.mindmap_budget_yuan}

    return app


app = create_app()

