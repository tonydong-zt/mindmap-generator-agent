import io
import re
import shutil
import subprocess
import unicodedata
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile, ZipFile

import pypdfium2 as pdfium
from docx import Document
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from PIL import Image, ImageOps, UnidentifiedImageError
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from .config import Settings

FORMATS = {"pdf", "pptx", "docx"}
SOURCE_CHARS = 1300
CHUNK_CHARS = 4900
PDFIUM_LOCK = Lock()


class DocumentError(Exception):
    pass


@dataclass(frozen=True)
class Fragment:
    id: str
    locator: str
    page: int | None
    text: str
    ocr: bool = False

    def evidence(self) -> dict[str, str]:
        return {"id": self.id, "location": self.locator, "text": self.text}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\x00", ""))
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def split_text(text: str):
    while len(text) > SOURCE_CHARS:
        ends = [text.rfind(mark, SOURCE_CHARS // 2, SOURCE_CHARS) for mark in "\n。！？.!? "]
        end = max(ends) + 1 or SOURCE_CHARS
        yield text[:end].strip()
        text = text[end:].strip()
    if text:
        yield text


def outline(fragments: list[Fragment]) -> list[str]:
    """Use a recurring multi-line agenda as the shared vocabulary for every chunk."""
    candidates = Counter(item.text for item in fragments if item.page is not None and not item.ocr
                         and 3 <= len(item.text.splitlines()) <= 16 and len(item.text) <= 400)
    if candidates:
        text, count = candidates.most_common(1)[0]
        if count >= 3 and all(any(char.isalpha() for char in line) for line in text.splitlines()):
            return text.splitlines()
    return []


def chunks(fragments: list[Fragment]) -> list[list[Fragment]]:
    # Repeated slide headings and agenda blocks remain in the source index.
    # Send each verbatim block once, keeping distinct explanations and OCR intact.
    repeated = Counter(item.text for item in fragments if not item.ocr and item.page is not None
                       and len(item.text) <= 400 and any(char.isalpha() for char in item.text))
    seen = set()
    result: list[list[Fragment]] = []
    size = 0
    for fragment in fragments:
        text = fragment.text
        if not fragment.ocr and repeated[text] >= 3:
            if text in seen:
                continue
            seen.add(text)
        length = len(fragment.text) + len(fragment.locator) + 80
        if not result or size + length > CHUNK_CHARS or len(result[-1]) >= 24:
            result.append([])
            size = 0
        result[-1].append(fragment)
        size += length
    return result


@dataclass(frozen=True)
class Segment:
    locator: str
    text: str
    page: int | None = None
    ocr: bool = False


def check_format(path: Path, kind: str) -> None:
    if kind == "pdf":
        with path.open("rb") as file:
            if b"%PDF-" not in file.read(1024):
                raise DocumentError("文件内容不是有效的 PDF")
        return

    required = {"pptx": "ppt/presentation.xml", "docx": "word/document.xml"}
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 12_000 or sum(entry.file_size for entry in entries) > 150 * 1024**2:
                raise DocumentError("Office 文件解压后超过大小限制")
            if required[kind] not in archive.namelist() or any(entry.flag_bits & 1 for entry in entries):
                raise DocumentError("Office 文件类型不符或内容已加密")
    except BadZipFile as error:
        raise DocumentError("Office 文件损坏或已加密") from error


def ocr(image: Image.Image, config: Settings) -> str:
    executable = shutil.which(config.tesseract_cmd)
    if not executable:
        raise DocumentError("未找到 Tesseract，请安装 OCR 引擎及中英文语言包")
    image = ImageOps.grayscale(image)
    image.thumbnail((2800, 2800))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    command = [executable, "stdin", "stdout", "-l", config.tesseract_lang, "--psm", "6"]
    if config.tessdata_dir:
        command.extend(["--tessdata-dir", str(config.tessdata_dir.resolve())])
    try:
        result = subprocess.run(
            command,
            input=stream.getvalue(), capture_output=True, timeout=25, check=True,
        )
    except (subprocess.SubprocessError, OSError) as error:
        raise DocumentError("OCR 失败或超时，请检查语言包及图片质量") from error
    return clean(result.stdout.decode("utf-8", errors="replace"))


def parse_pdf(path: Path, config: Settings, warnings: list[str]):
    with PDFIUM_LOCK, open_pdf(path, config) as pdf:
        for index in range(len(pdf)):
            yield from pdf_page_segments(pdf, index + 1, config, warnings)


def open_pdf(path: Path, config: Settings):
    check_format(path, "pdf")
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as error:
        raise DocumentError("PDF 文件无法读取，可能已损坏或受到密码保护") from error
    if len(pdf) > config.max_pages:
        pdf.close()
        raise DocumentError(f"PDF 超过 {config.max_pages} 页")
    return pdf


def pdf_page_segments(pdf, number: int, config: Settings, warnings: list[str]):
    location = f"第 {number} 页"
    with closing(pdf[number - 1]) as page:
        with closing(page.get_textpage()) as text_page:
            text = clean(text_page.get_text_bounded())
        if text:
            yield Segment(location, text, number)
        if sum(character.isalnum() for character in text) >= 12:
            return
        try:
            width, height = page.get_size()
            scale = min(2.6, 2800 / max(width, height, 1))
            with closing(page.render(scale=scale)) as bitmap:
                recognized = ocr(bitmap.to_pil(), config)
            if recognized and recognized != text:
                yield Segment(location, recognized, number, True)
            elif not text:
                warnings.append(f"{location}未识别到文字")
        except DocumentError as error:
            warnings.append(f"{location}：{error}")


def slide_shapes(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from slide_shapes(shape.shapes)
        else:
            yield shape


def open_pptx(path: Path, config: Settings):
    check_format(path, "pptx")
    try:
        deck = Presentation(path)
    except Exception as error:
        raise DocumentError("PPTX 文件无法读取，可能已损坏或受到密码保护") from error
    if len(deck.slides) > config.max_pages:
        raise DocumentError(f"PPTX 超过 {config.max_pages} 张幻灯片")
    return deck


def slide_segments(slide, number: int, config: Settings, warnings: list[str], *, include_images: bool = True):
    location = f"幻灯片 {number}"
    has_content = False
    for shape in slide_shapes(slide.shapes):
        text = ""
        recognized = False
        if shape.has_text_frame:
            text = shape.text
        elif shape.has_table:
            text = "\n".join(" | ".join(cell.text for cell in row.cells) for row in shape.table.rows)
        elif include_images and shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            try:
                with Image.open(io.BytesIO(shape.image.blob)) as image:
                    if image.width * image.height > 25_000_000:
                        warnings.append(f"{location}有一张图片超过 OCR 像素限制")
                        continue
                    if min(image.size) >= 28:
                        text = ocr(image, config)
                        recognized = True
            except (DocumentError, UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError) as error:
                message = str(error) if isinstance(error, DocumentError) else "嵌入图片无法识别"
                warnings.append(f"{location}：{message}")
        if cleaned := clean(text):
            has_content = True
            yield Segment(location, cleaned, number, recognized)
    if not has_content:
        warnings.append(f"{location}未提取到文字")


def parse_pptx(path: Path, config: Settings, warnings: list[str]):
    for number, slide in enumerate(open_pptx(path, config).slides, 1):
        yield from slide_segments(slide, number, config, warnings)


@dataclass(frozen=True)
class WordBlock:
    number: int
    section: str
    locator: str
    text: str
    paragraph: CT_P


def open_docx(path: Path):
    check_format(path, "docx")
    try:
        return Document(path)
    except Exception as error:
        raise DocumentError("Word 文件无法读取，可能已损坏或受到密码保护") from error


def word_blocks(document, config: Settings):
    title = "正文"
    paragraph_number = 0
    table_number = 0
    for index, block in enumerate(document.iter_inner_content(), 1):
        if index > config.max_document_units:
            raise DocumentError(f"DOCX 超过 {config.max_document_units} 个内容块")
        if isinstance(block, Table):
            table_number += 1
            table = "\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows)
            first = next((paragraph for row in block.rows for cell in row.cells for paragraph in cell.paragraphs), None)
            if first is not None:
                yield WordBlock(index, title, f"{title} · 表格 {table_number}", table, first._p)
        else:
            paragraph_number += 1
            if not clean(block.text):
                continue
            name = block.style.name if block.style else ""
            is_heading = name.startswith(("Heading", "标题")) or name == "Title"
            if is_heading:
                title = clean(block.text)[:120]
            yield WordBlock(index, title, f"{title} · 段落 {paragraph_number}", block.text, block._p)


def parse_docx(path: Path, config: Settings, warnings: list[str]):
    for block in word_blocks(open_docx(path), config):
        yield Segment(block.locator, block.text)


PARSERS = {"pdf": parse_pdf, "pptx": parse_pptx, "docx": parse_docx}


def parse(path: Path, kind: str, document_id: str, config: Settings) -> tuple[list[Fragment], list[str]]:
    warnings: list[str] = []
    fragments: list[Fragment] = []
    total_chars = 0
    seen: set[tuple[str, str]] = set()
    try:
        for segment in PARSERS[kind](path, config, warnings):
            text = clean(segment.text)
            key = (segment.locator, text)
            if not text or key in seen:
                continue
            seen.add(key)
            total_chars += len(text)
            if total_chars > config.max_document_chars:
                raise DocumentError("提取文本超过限制，请拆分课件后上传")
            for part in split_text(text):
                fragment_id = f"{document_id}-{len(fragments) + 1}"
                fragments.append(Fragment(fragment_id, segment.locator, segment.page, part, segment.ocr))
    except DocumentError:
        raise
    except Exception as error:
        raise DocumentError("课件无法读取，可能已损坏或受到密码保护") from error
    if not fragments:
        detail = f"。{warnings[0]}" if warnings else ""
        raise DocumentError(f"课件没有可提取的文字{detail}")
    return fragments, list(dict.fromkeys(warnings))

