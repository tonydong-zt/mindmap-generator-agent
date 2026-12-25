import json
import logging
import shutil
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from xml.etree import ElementTree

import pypdfium2 as pdfium
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.sqlite import insert

from .config import Settings
from .documents import (PDFIUM_LOCK, DocumentError, check_format, clean, open_docx, open_pdf,
                        open_pptx, pdf_page_segments, slide_segments, word_blocks)
from .store import Deck, Document, Job, MindMap, Slide, Source, Store, remove_maps

logger = logging.getLogger("mindmap.presentations")
SECTION_NS = {"p14": "http://schemas.microsoft.com/office/powerpoint/2010/main"}


def section_names(xml: bytes) -> dict[str, str]:
    root = ElementTree.fromstring(xml)
    return {
        slide.get("id", ""): clean(section.get("name", ""))[:180]
        for section in root.findall(".//p14:sectionLst/p14:section", SECTION_NS)
        for slide in section.findall("p14:sldIdLst/p14:sldId", SECTION_NS)
    }


def entry(deck: Deck, page: int, title: str, section: str, text: str, hidden: bool = False) -> Slide:
    return Slide(deck_id=deck.id, page=page, title=title, section=section, text=text,
                 search_text=f"{deck.name}\n{title}\n{section}\n{text}".casefold(), hidden=hidden)


def index_slides(path: Path, deck: Deck, source_pages: dict[int, list[str]], config: Settings):
    document = open_pptx(path, config)
    sections = section_names(document.part.blob)
    if not len(document.slides):
        raise DocumentError("课件没有幻灯片")
    warnings: list[str] = []
    for number, slide in enumerate(document.slides, 1):
        title_shape = slide.shapes.title
        title = clean(title_shape.text).replace("\n", " ")[:160] if title_shape is not None else ""
        title = title or f"幻灯片 {number}"
        section = sections.get(str(slide.slide_id), "")
        pieces = source_pages.get(number)
        if not pieces:
            pieces = [segment.text for segment in slide_segments(
                slide, number, config, warnings, include_images=not source_pages,
            )]
        text = "\n".join(dict.fromkeys(pieces))
        yield entry(deck, number, title, section, text, slide.element.get("show") in {"0", "false"})


def index_pdf(path: Path, deck: Deck, source_pages: dict[int, list[str]], config: Settings):
    warnings: list[str] = []
    with PDFIUM_LOCK, open_pdf(path, config) as pdf:
        sections: dict[int, str] = {}
        for bookmark in pdf.get_toc():
            target = bookmark.get_dest()
            if target is not None and 0 <= (index := target.get_index()) < len(pdf):
                sections.setdefault(index + 1, clean(bookmark.get_title())[:180])
        section = ""
        for number in range(1, len(pdf) + 1):
            section = sections.get(number) or section
            pieces = source_pages.get(number) or [part.text for part in pdf_page_segments(pdf, number, config, warnings)]
            yield entry(deck, number, sections.get(number) or f"第 {number} 页", section, "\n".join(dict.fromkeys(pieces)))


def index_word(path: Path, deck: Deck, _source_pages: dict[int, list[str]], config: Settings):
    for block in word_blocks(open_docx(path), config):
        if text := clean(block.text):
            yield entry(deck, block.number, block.locator, block.section, text)


def convert_office(original: Path, output: Path, config: Settings, filter_name: str, flags: dict) -> Path:
    executable = shutil.which(config.libreoffice_cmd)
    if not executable:
        raise DocumentError("未找到 LibreOffice，无法生成预览")
    options = {name: {"type": "boolean", "value": str(value).lower()} for name, value in flags.items()}
    command = [
        executable, f"-env:UserInstallation={(output / 'profile').as_uri()}",
        "--headless", "--norestore", "--convert-to", f"pdf:{filter_name}:" + json.dumps(options),
        "--outdir", str(output), str(original),
    ]
    try:
        subprocess.run(command, timeout=120, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as error:
        raise DocumentError("生成课件预览超时，可以重试") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise DocumentError("LibreOffice 无法转换这份课件") from error
    temporary = output / f"{original.stem}.pdf"
    if not temporary.is_file():
        raise DocumentError("LibreOffice 未能生成预览，可下载原课件查看")
    return temporary


def convert_deck(original: Path, destination: Path, config: Settings) -> None:
    expected_pages = len(open_pptx(original, config).slides)
    if not expected_pages:
        raise DocumentError("课件没有幻灯片")
    with TemporaryDirectory(prefix="render-", dir=destination.parent) as directory:
        temporary = convert_office(original, Path(directory), config, "impress_pdf_Export",
                                   {"ExportHiddenSlides": True, "ExportNotesPages": False})
        with PDFIUM_LOCK, pdfium.PdfDocument(temporary) as pdf:
            if len(pdf) != expected_pages:
                raise DocumentError("预览页数与原件不符，无法可靠定位幻灯片")
        temporary.replace(destination)


def word_bookmark(document_id: str, number: int) -> str:
    return f"MindMap{document_id}B{number}"


def convert_word(original: Path, destination: Path, config: Settings) -> None:
    document = open_docx(original)
    ids = [mark.get(qn("w:id"), "") for mark in document.element.iter(qn("w:bookmarkStart"))]
    last_id = max((int(value) for value in ids if value.isdecimal()), default=0)
    for block in word_blocks(document, config):
        bookmark_id = str(last_id + block.number)
        start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
        start.set(qn("w:name"), word_bookmark(original.stem, block.number))
        start.set(qn("w:id"), bookmark_id)
        end.set(qn("w:id"), bookmark_id)
        offset = int(block.paragraph.pPr is not None)
        block.paragraph.insert(offset, start)
        block.paragraph.insert(offset + 1, end)
    with TemporaryDirectory(prefix="render-", dir=destination.parent) as directory:
        output = Path(directory)
        copy = output / original.name
        document.save(copy)
        temporary = convert_office(copy, output, config, "writer_pdf_Export", {"ExportBookmarksToPDFDestination": True})
        temporary.replace(destination)


INDEXERS = {"pptx": index_slides, "pdf": index_pdf, "docx": index_word}


class PresentationLibrary:
    def __init__(self, store: Store, config: Settings,
                 pools: tuple[ThreadPoolExecutor, ThreadPoolExecutor]):
        self.store = store
        self.config = config
        self.previews = store.directory / "presentation-previews"
        self.previews.mkdir(exist_ok=True)
        self._index_pool, self._preview_pool = pools
        self._pending_indexes: set[str] = set()
        self._lock = Lock()

    @staticmethod
    def register(session, items: list[dict]) -> None:
        if items:
            session.execute(insert(Deck).on_conflict_do_nothing(index_elements=["id"]), items)

    def backfill(self) -> None:
        with self.store.session.begin() as session:
            self.register(session, [
                {"id": doc_id, "name": name, "created_at": created}
                for doc_id, name, created in session.execute(
                    select(Document.id, Document.name, Job.created_at).join(Job).where(Document.kind.in_(INDEXERS))
                )
            ])
            session.execute(update(Deck).where(Deck.index_status == "indexing").values(index_status="queued"))
            session.execute(update(Deck).where(Deck.preview_status == "rendering").values(preview_status="idle"))
            pending = list(session.scalars(select(Deck.id).where(Deck.index_status == "queued").order_by(Deck.created_at)))
        for deck_id in pending:
            self.enqueue_index(deck_id)

    def original(self, deck: Deck) -> Path:
        return self.store.uploads / f"{deck.id}.{deck.kind}"

    def pdf(self, deck: Deck) -> Path:
        return self.original(deck) if deck.kind == "pdf" else self.previews / f"{deck.id}.pdf"

    def remove(self, deck_id: str, confirmed_maps: set[str]) -> bool:
        # Serialize deletion with preview requests and protect the reference check from concurrent writes.
        with self._lock, self.store.session.begin() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            deck = session.get(Deck, deck_id)
            if deck is None:
                return False
            if deck.index_status in {"queued", "indexing"} or deck.preview_status == "rendering":
                raise ValueError("课件正在处理，请完成后再删除")
            document = session.get(Document, deck_id)
            if document and session.get(Job, document.job_id).status in {"queued", "running"}:
                raise ValueError("课件正在生成导图，请完成后再删除")
            documents = func.json_each(MindMap.document_ids).table_valued("value", joins_implicitly=True)
            linked = list(session.scalars(select(MindMap).where(documents.c.value == deck_id)))
            if {row.id for row in linked} != confirmed_maps:
                raise ValueError("课件关联的导图有变化，请刷新资料库并确认删除范围")
            remove_maps(session, linked)
            session.execute(delete(Slide).where(Slide.deck_id == deck_id))
            session.execute(delete(Source).where(Source.document_id == deck_id))
            if document:
                session.delete(document)
            session.delete(deck)
            session.flush()
            if deck.kind != "pdf":
                self.pdf(deck).unlink(missing_ok=True)
            self.original(deck).unlink(missing_ok=True)
            return True

    def enqueue_index(self, deck_id: str) -> None:
        with self._lock:
            if deck_id in self._pending_indexes:
                return
            self._pending_indexes.add(deck_id)
            self._index_pool.submit(self._index, deck_id)

    def _index(self, deck_id: str) -> None:
        try:
            with self.store.session.begin() as session:
                deck = session.get(Deck, deck_id)
                if deck is None or deck.index_status != "queued":
                    return
                deck.index_status = "indexing"
                indexed_sources = session.execute(
                    select(Source.page, Source.text).where(Source.document_id == deck_id, Source.page.is_not(None))
                    .order_by(Source.page, func.length(Source.id), Source.id)
                )
                sources: dict[int, list[str]] = defaultdict(list)
                for page, text in indexed_sources:
                    sources[page].append(text)
            original = self.original(deck)
            if not original.is_file():
                raise DocumentError("原课件已不在本机")
            rows = []
            characters = 0
            with closing(INDEXERS[deck.kind](original, deck, sources, self.config)) as entries:
                for row in entries:
                    characters += len(row.text)
                    if characters > self.config.max_document_chars:
                        raise DocumentError("课件文字超过索引限制，请拆分后上传")
                    rows.append(row)
            with self.store.session.begin() as session:
                record = session.get(Deck, deck_id)
                record.index_status = "ready"
                record.page_count = len(rows)
                session.add_all(rows)
        except Exception as error:
            message = str(error) if isinstance(error, DocumentError) else "无法为这份课件构建目录和索引"
            logger.warning("Courseware index failed for document %s", deck_id)
            with self.store.session.begin() as session:
                session.execute(update(Deck).where(Deck.id == deck_id)
                                .values(index_status="failed", index_error=message))
        finally:
            with self._lock:
                self._pending_indexes.discard(deck_id)

    def request_preview(self, deck_id: str) -> str | None:
        with self._lock:
            with self.store.session.begin() as session:
                deck = session.get(Deck, deck_id)
                if deck is None:
                    return None
                if deck.preview_status == "rendering":
                    return "rendering"
                if deck.preview_status == "ready" and self.pdf(deck).is_file():
                    return "ready"
                original = self.original(deck)
                if not original.is_file():
                    deck.preview_status, deck.preview_error = "failed", "原课件已不在本机"
                    return "failed"
                if deck.kind == "pdf":
                    try:
                        check_format(original, "pdf")
                    except DocumentError as error:
                        deck.preview_status, deck.preview_error = "failed", str(error)
                        return "failed"
                    deck.preview_status, deck.preview_error = "ready", ""
                    return "ready"
                deck.preview_status = "rendering"
                deck.preview_error = ""
            self._preview_pool.submit(self._render, deck)
            return "rendering"

    def _render(self, deck: Deck) -> None:
        status, message = "ready", ""
        try:
            convert = convert_word if deck.kind == "docx" else convert_deck
            convert(self.original(deck), self.pdf(deck), self.config)
        except Exception as error:
            status = "failed"
            message = str(error) if isinstance(error, DocumentError) else "无法生成幻灯片预览"
            logger.warning("Courseware preview failed for document %s", deck.id)
        with self.store.session.begin() as session:
            session.execute(update(Deck).where(Deck.id == deck.id)
                            .values(preview_status=status, preview_error=message))
