from argparse import ArgumentParser
from pathlib import Path

import pypdfium2 as pdfium
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.oxml import parse_xml
from pptx.util import Inches


def write_text_pdf(path: Path) -> None:
    stream = (
        b"BT /F1 24 Tf 50 734 Td (Water Cycle: Evaporation) Tj "
        b"/F1 14 Tf 0 -38 Td (Solar energy converts liquid water to vapor.) Tj "
        b"0 -24 Td (The rate depends on temperature and humidity.) Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
        b"<< /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    buffer = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(buffer))
        buffer.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(buffer)
    buffer.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        buffer.extend(f"{offset:010d} 00000 n \n".encode())
    buffer.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    path.write_bytes(buffer)


def write_docx(path: Path) -> None:
    doc = Document()
    doc.add_heading("Condensation and clouds", level=1)
    doc.add_paragraph("Condensation changes water vapor into liquid droplets when air cools to the dew point.")
    table = doc.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [("Condition", "Result"), ("Cooling", "Cloud formation")]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    doc.add_heading("Collection", level=1)
    doc.add_paragraph("Water collects in lakes and returns to the ocean through surface runoff.")
    doc.save(path)


def write_preview_docx(path: Path) -> None:
    doc = Document()
    doc.add_heading("雨水循环概览", level=1)
    doc.add_paragraph("第一页介绍蒸发过程。")
    doc.add_page_break()
    doc.add_heading("地下蓄水", level=1)
    doc.add_paragraph("地下含水层储存和传递地下水。")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "饱和含水层"
    table.cell(0, 1).text = "岩石孔隙"
    doc.save(path)


def write_preview_pdf(path: Path, folder: Path) -> None:
    sources = make_fixtures(folder)
    with pdfium.PdfDocument.new() as result:
        for name in ("scan", "text"):
            with pdfium.PdfDocument(sources[name]) as original:
                result.import_pages(original)
        result.save(path)


def write_preview_pptx(path: Path) -> None:
    deck = Presentation()
    slides = deck.slides
    for title, body in [
        ("水循环导读", "蒸发和降水推动地球水循环。"),
        ("地下水", "地下水补给来自地表水渗入。"),
        ("", ""),
        ("地表径流", "河流汇集将地表水输送到海洋。"),
    ]:
        slide = slides.add_slide(deck.slide_layouts[1 if title else 6])
        if title:
            slide.shapes.title.text = title
            slide.placeholders[1].text = body
    slides[1].element.set("show", "0")
    sections = [
        ("水的补给", "{23232323-0000-0000-0000-000000000001}", list(slides)[:2]),
        ("水的汇集", "{23232323-0000-0000-0000-000000000002}", list(slides)[2:]),
    ]
    entries = []
    for title, section_id, pages in sections:
        ids = "".join(f'<p14:sldId id="{slide.slide_id}"/>' for slide in pages)
        entries.append(f'<p14:section name="{title}" id="{section_id}"><p14:sldIdLst>{ids}</p14:sldIdLst></p14:section>')
    deck.part._element.append(parse_xml(
        '<p:extLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
        '<p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><p14:sectionLst>'
        + "".join(entries) + '</p14:sectionLst></p:ext></p:extLst>'
    ))
    deck.save(path)


def font_file() -> Path | None:
    paths = [
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    return next((path for path in paths if path.is_file()), None)


def make_fixtures(folder: Path) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / "water-cycle-text.pdf"
    scan = folder / "water-cycle-scan.pdf"
    presentation = folder / "precipitation.pptx"
    document = folder / "condensation.docx"
    picture = folder / "precipitation.png"
    write_text_pdf(pdf)
    write_docx(document)
    font = font_file()
    image = Image.new("RGB", (1200, 600), "white")
    drawing = ImageDraw.Draw(image)
    if font:
        drawing.text((95, 90), "水循环与地表径流", font=ImageFont.truetype(str(font), 78), fill="black")
        drawing.text((95, 320), "雨水沿地表向低处流动。", font=ImageFont.truetype(str(font), 45), fill="black")
    drawing.text((95, 225), "Surface Runoff", font=ImageFont.load_default(size=57), fill="black")
    image.save(scan, resolution=160)
    image = Image.new("RGB", (1150, 420), "white")
    drawing = ImageDraw.Draw(image)
    title = "降水 Precipitation" if font else "Precipitation"
    drawing.text((60, 70), title, font=ImageFont.truetype(str(font), 60) if font else ImageFont.load_default(size=60),
                 fill="black")
    drawing.text((60, 195), "Rain, snow, and hail are forms of precipitation.",
                 font=ImageFont.load_default(size=34), fill="black")
    image.save(picture)
    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[5])
    slide.shapes.title.text = "Infiltration and Precipitation"
    slide.shapes.add_picture(str(picture), Inches(1.1), Inches(2.2), width=Inches(7.6))
    box = slide.shapes.add_textbox(Inches(1), Inches(5), Inches(8), Inches(.6))
    box.text_frame.text = "Infiltration is the entry of water into soil."
    slides.save(presentation)
    return {"text": pdf, "scan": scan, "pptx": presentation, "docx": document}


if __name__ == "__main__":
    cli = ArgumentParser(description="Create original bilingual courseware fixtures")
    cli.add_argument("folder", type=Path)
    cli.add_argument("--previews", action="store_true")
    args = cli.parse_args()
    if args.previews:
        args.folder.mkdir(parents=True, exist_ok=True)
        write_preview_pptx(args.folder / "slide-preview.pptx")
        write_preview_pdf(args.folder / "pdf-preview.pdf", args.folder / "originals")
        write_preview_docx(args.folder / "word-preview.docx")
    else:
        for file in make_fixtures(args.folder).values():
            print(file.name)

