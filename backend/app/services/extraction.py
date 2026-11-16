import io
import os
import shutil
import uuid

from PIL import Image

from app.core.config import get_settings
from app.schemas.contracts import CanonicalContent, ContentBlock, ImageRef, SourceLocation
from app.services.prose import counted
from app.services.storage import LocalStorage, StorageError, SupabaseStorage

settings = get_settings()
TESSERACT_AVAILABLE = shutil.which("tesseract") is not None
MAX_EMBEDDED_IMAGES = 20
MAX_SPREADSHEET_SHEETS = 20
MAX_SPREADSHEET_ROWS = 5000
MAX_SPREADSHEET_CELLS = 20000


def _ocr_image(data: bytes) -> tuple[str, list[str]]:
    if not TESSERACT_AVAILABLE:
        return "", ["OCR unavailable: tesseract binary not installed; image text not extracted"]
    try:
        import pytesseract

        img = Image.open(io.BytesIO(data))
        return pytesseract.image_to_string(img).strip(), []
    except Exception as exc:
        return "", [f"OCR failed: {exc}"]


def _text_blocks(text: str) -> list[ContentBlock]:
    blocks = []
    offset = 0
    for i, para in enumerate(p for p in text.split("\n\n") if p.strip()):
        start = text.find(para, offset)
        blocks.append(
            ContentBlock(
                block_id=f"p{i}",
                text=para.strip(),
                location=SourceLocation(paragraph=i, char_start=start, char_end=start + len(para)),
            )
        )
        offset = start + len(para)
    return blocks


def _extract_pdf(data: bytes, org_id: str, storage) -> CanonicalContent:
    import fitz

    warnings: list[str] = []
    blocks: list[ContentBlock] = []
    images: list[ImageRef] = []
    doc = fitz.open(stream=data, filetype="pdf")
    page_count = len(doc)
    limit = settings.MAX_DOCUMENT_PAGES
    if page_count > limit:
        warnings.append(f"Document has {page_count} pages; only first {limit} analysed (MAX_DOCUMENT_PAGES)")
    for page_idx in range(min(page_count, limit)):
        page = doc[page_idx]
        page_text = page.get_text("text").strip()
        if page_text:
            for bi, block in enumerate(page.get_text("blocks")):
                text = str(block[4]).strip()
                if text:
                    blocks.append(
                        ContentBlock(
                            block_id=f"p{page_idx}b{bi}",
                            text=text,
                            location=SourceLocation(page=page_idx + 1, section=f"block {bi}"),
                        )
                    )
        else:
            ocr_text, ocr_warnings = _ocr_image(page.get_pixmap(dpi=150).tobytes("png"))
            warnings.extend(ocr_warnings)
            if ocr_text:
                blocks.append(
                    ContentBlock(
                        block_id=f"p{page_idx}ocr",
                        kind="ocr_text",
                        text=ocr_text,
                        location=SourceLocation(page=page_idx + 1),
                    )
                )
            else:
                warnings.append(f"Page {page_idx + 1}: no extractable text (scanned page without OCR result)")
        for img_idx, img_info in enumerate(page.get_images(full=True)):
            if len(images) >= MAX_EMBEDDED_IMAGES:
                warnings.append(f"Embedded image cap ({MAX_EMBEDDED_IMAGES}) reached; remaining images skipped")
                break
            try:
                extracted = doc.extract_image(img_info[0])
                mime = f"image/{extracted['ext']}"
                key = storage.put(org_id, extracted["image"], f"pdf-p{page_idx + 1}-{img_idx}.{extracted['ext']}")
                images.append(
                    ImageRef(
                        image_id=uuid.uuid4().hex,
                        storage_key=key,
                        mime=mime,
                        location=SourceLocation(page=page_idx + 1),
                        origin="embedded",
                    )
                )
            except Exception as exc:
                warnings.append(f"Page {page_idx + 1} image {img_idx}: extraction failed ({exc})")
    metadata = {"page_count": page_count, "analysed_pages": min(page_count, limit)}
    doc.close()
    status = "COMPLETE" if not warnings else "PARTIAL"
    return CanonicalContent(
        input_type="DOCUMENT",
        blocks=blocks,
        images=images,
        full_text="\n\n".join(b.text for b in blocks),
        metadata=metadata,
        warnings=warnings,
        extraction_status=status,
        confidence=0.95 if status == "COMPLETE" else 0.7,
    )


def _extract_docx(data: bytes, org_id: str, storage) -> CanonicalContent:
    from docx import Document

    doc = Document(io.BytesIO(data))
    blocks: list[ContentBlock] = []
    images: list[ImageRef] = []
    warnings: list[str] = []
    for i, para in enumerate(doc.paragraphs):
        text = para.text.strip()
        if text:
            kind = "heading" if para.style.name.lower().startswith("heading") else "paragraph"
            blocks.append(
                ContentBlock(
                    block_id=f"p{i}",
                    kind=kind,
                    text=text,
                    location=SourceLocation(paragraph=i, section=para.style.name if kind == "heading" else None),
                )
            )
    for ti, table in enumerate(doc.tables):
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        blocks.append(
            ContentBlock(
                block_id=f"t{ti}", kind="table", text="\n".join(rows), location=SourceLocation(section=f"table {ti}")
            )
        )
    for part in doc.part.related_parts.values():
        if getattr(part, "content_type", "").startswith("image/"):
            if len(images) >= MAX_EMBEDDED_IMAGES:
                warnings.append(f"Embedded image cap ({MAX_EMBEDDED_IMAGES}) reached")
                break
            ext = part.content_type.split("/")[-1].replace("jpeg", "jpg")
            key = storage.put(org_id, part.blob, f"docx-img-{len(images)}.{ext}")
            images.append(
                ImageRef(image_id=uuid.uuid4().hex, storage_key=key, mime=part.content_type, origin="embedded")
            )
    return CanonicalContent(
        input_type="DOCUMENT",
        blocks=blocks,
        images=images,
        full_text="\n\n".join(b.text for b in blocks),
        metadata={"paragraphs": len(doc.paragraphs), "tables": len(doc.tables)},
        warnings=warnings,
        extraction_status="COMPLETE" if not warnings else "PARTIAL",
        confidence=0.95,
    )


def _extract_pptx(data: bytes, org_id: str, storage) -> CanonicalContent:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(io.BytesIO(data))
    blocks: list[ContentBlock] = []
    images: list[ImageRef] = []
    warnings: list[str] = []
    slide_count = len(prs.slides)
    limit = settings.MAX_DOCUMENT_PAGES
    if slide_count > limit:
        warnings.append(f"Presentation has {slide_count} slides; only first {limit} analysed")
    for si, slide in enumerate(prs.slides):
        if si >= limit:
            break
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text.strip())
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                if len(images) >= MAX_EMBEDDED_IMAGES:
                    warnings.append(f"Embedded image cap ({MAX_EMBEDDED_IMAGES}) reached")
                    continue
                try:
                    img = shape.image
                    key = storage.put(org_id, img.blob, f"slide{si + 1}-img.{img.ext}")
                    images.append(
                        ImageRef(
                            image_id=uuid.uuid4().hex,
                            storage_key=key,
                            mime=f"image/{img.ext}",
                            location=SourceLocation(slide=si + 1),
                            origin="embedded",
                        )
                    )
                except Exception as exc:
                    warnings.append(f"Slide {si + 1}: image extraction failed ({exc})")
        if texts:
            blocks.append(
                ContentBlock(
                    block_id=f"s{si}",
                    kind="slide_text",
                    text="\n".join(texts),
                    location=SourceLocation(slide=si + 1),
                )
            )
    return CanonicalContent(
        input_type="DOCUMENT",
        blocks=blocks,
        images=images,
        full_text="\n\n".join(b.text for b in blocks),
        metadata={"slide_count": slide_count},
        warnings=warnings,
        extraction_status="COMPLETE" if not warnings else "PARTIAL",
        confidence=0.95,
    )


def _extract_image(data: bytes, mime: str, org_id: str, storage, filename: str) -> CanonicalContent:
    warnings: list[str] = []
    img = Image.open(io.BytesIO(data))
    key = storage.put(org_id, data, filename)
    image = ImageRef(
        image_id=uuid.uuid4().hex,
        storage_key=key,
        mime=mime,
        location=SourceLocation(region={"x": 0, "y": 0, "w": img.width, "h": img.height}),
        origin="upload",
    )
    ocr_text, ocr_warnings = _ocr_image(data)
    warnings.extend(ocr_warnings)
    blocks = (
        [ContentBlock(block_id="img0", kind="image_text", text=ocr_text, location=SourceLocation())]
        if ocr_text
        else []
    )
    return CanonicalContent(
        input_type="IMAGE",
        blocks=blocks,
        images=[image],
        full_text=ocr_text,
        metadata={"width": img.width, "height": img.height, "mode": img.mode, "ocr_available": TESSERACT_AVAILABLE},
        warnings=warnings,
        extraction_status="COMPLETE" if not warnings else "PARTIAL",
        confidence=0.9 if ocr_text else 0.6,
    )


def _col_letter(idx: int) -> str:
    """1-based column index to A1-style letter (A, B, ... Z, AA, AB...)."""
    letters = ""
    while idx:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _sheet_blocks(
    sheet_name: str, rows: list[list[str]], warnings: list[str]
) -> tuple[list[ContentBlock], int]:
    """One block per non-empty cell, located at sheet!cell, with char offsets assigned later."""
    blocks: list[ContentBlock] = []
    header = [str(c).strip() for c in (rows[0] if rows else [])]
    cell_count = 0
    for r, row in enumerate(rows[1:], start=2):
        for c, value in enumerate(row, start=1):
            text = str(value).strip()
            if not text:
                continue
            if cell_count >= MAX_SPREADSHEET_CELLS:
                warnings.append(f"Cell cap ({MAX_SPREADSHEET_CELLS}) reached in sheet '{sheet_name}'; remaining cells skipped")
                return blocks, cell_count
            cell_ref = f"{_col_letter(c)}{r}"
            head = header[c - 1] if c - 1 < len(header) else ""
            display = f"{head}: {text}" if head and head.lower() != text.lower() else text
            blocks.append(
                ContentBlock(
                    block_id=f"{sheet_name}-{cell_ref}",
                    kind="cell",
                    text=display,
                    location=SourceLocation(sheet=sheet_name, cell=cell_ref, section=f"row {r}"),
                )
            )
            cell_count += 1
    return blocks, cell_count


def _assemble_sheet_text(blocks: list[ContentBlock], base: int = 0) -> str:
    """Row-grouped ' | ' text; assigns full-text-relative char_start/char_end offsets."""
    by_row: dict[tuple[str, int], list[ContentBlock]] = {}
    order: list[tuple[str, int]] = []
    for b in blocks:
        key = (b.location.sheet or "", int((b.location.section or "row 1").split()[-1]))
        if key not in by_row:
            by_row[key] = []
            order.append(key)
        by_row[key].append(b)
    parts, offset = [], base
    for key in order:
        row_blocks = by_row[key]
        row_text = " | ".join(b.text for b in row_blocks)
        cursor = 0
        for b in row_blocks:
            start = row_text.find(b.text, cursor)
            b.location.char_start = offset + start
            b.location.char_end = offset + start + len(b.text)
            cursor = start + len(b.text)
        parts.append(row_text)
        offset += len(row_text) + 1  # +1 for "\n"
    return "\n".join(parts)


def _extract_html(data: bytes, filename: str) -> CanonicalContent:
    from app.services.web_ingest import html_to_text

    text = html_to_text(data.decode("utf-8", errors="replace"))
    return CanonicalContent(
        input_type="DOCUMENT",
        blocks=_text_blocks(text),
        full_text=text,
        metadata={"characters": len(text), "filename": filename, "format": "html"},
        extraction_status="COMPLETE",
    )


def _extract_email(data: bytes, filename: str) -> CanonicalContent:
    """Read a marketing email export (RFC 822 / .eml) with the standard library only.

    This is the multimodal source that works on every host the product is deployed to: no
    transcoding, no speech weights, no OCR binary. A campaign's actual sent email is text, so
    reviewing the exported original beats reviewing a paste of it — and the headers (subject,
    sender, audience) are evidence the paste loses.

    Attachment bodies are never opened. Their names and types are recorded as blocks, because a
    brand review legitimately flags "the one-pager attached is the old template" while having no way
    to read inside the attachment — and saying so is better than pretending it was checked.
    """
    import email
    from email import policy

    from app.services.web_ingest import html_to_text

    message = email.message_from_bytes(data, policy=policy.default)
    warnings: list[str] = []

    headers = []
    for header in ("From", "To", "Cc", "Subject", "Date"):
        value = str(message.get(header) or "").strip()
        if value:
            headers.append(f"{header}: {value}")
    header_text = "\n".join(headers)

    body_part = message.get_body(preferencelist=("plain", "html"))
    if body_part is None:
        body_text = ""
        warnings.append("Email export has no text or HTML body part; only its headers were read.")
    elif body_part.get_content_type() == "text/html":
        body_text = html_to_text(body_part.get_content())
    else:
        body_text = body_part.get_content()

    attachments = []
    try:
        attachments = list(message.iter_attachments())
    except Exception as exc:  # a hand-edited export can break the MIME tree without losing the body
        warnings.append(f"Email attachment list could not be read ({str(exc)[:120]}).")

    cursor = 0
    blocks = []
    if header_text:
        blocks.append(ContentBlock(block_id="h0", kind="email_headers", text=header_text,
                                   location=SourceLocation(section="headers")))
    if body_text:
        for block in _text_blocks(body_text):
            block.location.section = "body"
            blocks.append(block)
    for i, part in enumerate(attachments[:50]):
        name = str(part.get_filename() or f"attachment-{i + 1}")[:200]
        blocks.append(ContentBlock(block_id=f"att{i}", kind="attachment",
                                   text=f"Attached file: {name} ({part.get_content_type()})",
                                   location=SourceLocation(section="attachment")))

    full_text = "\n\n".join(b.text for b in blocks)
    # Offsets are recomputed against the text the rest of the product actually sees, so a quoted
    # finding still maps back to the header, body paragraph or attachment line it came from.
    for block in blocks:
        block.location.char_start, block.location.char_end = cursor, cursor + len(block.text)
        cursor += len(block.text) + 2

    if attachments:
        warnings.append(f"{counted(len(attachments), 'attachment')} recorded by name only; attachment contents "
                        "are not opened or analysed.")
    if len(attachments) > 50:
        warnings.append(f"Only the first 50 of {len(attachments)} attachments were recorded.")
    return CanonicalContent(
        input_type="EMAIL",
        blocks=blocks,
        full_text=full_text,
        metadata={
            "characters": len(full_text), "filename": filename, "format": "eml",
            "subject": str(message.get("Subject") or "")[:400],
            "from": str(message.get("From") or "")[:400],
            "to": str(message.get("To") or "")[:400],
            "date": str(message.get("Date") or "")[:120],
            "attachment_count": len(attachments),
        },
        warnings=warnings,
        extraction_status="COMPLETE" if body_text else "PARTIAL",
    )


def _extract_csv(data: bytes, filename: str) -> CanonicalContent:
    import csv

    warnings: list[str] = []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
        warnings.append("CSV not valid UTF-8; decoded as latin-1")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(row) for row in csv.reader(io.StringIO(text), dialect)]
    return _spreadsheet_result("csv", [("", rows)], warnings, filename)


def _extract_xlsx(data: bytes, filename: str) -> CanonicalContent:
    from openpyxl import load_workbook

    warnings: list[str] = []
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets: list[tuple[str, list[list[str]]]] = []
    try:
        for ws in wb.worksheets[:MAX_SPREADSHEET_SHEETS]:
            rows: list[list[str]] = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= MAX_SPREADSHEET_ROWS:
                    warnings.append(f"Sheet '{ws.title}' exceeds {MAX_SPREADSHEET_ROWS} rows; remaining rows skipped")
                    break
                rows.append(["" if v is None else str(v) for v in row])
            sheets.append((ws.title, rows))
        if len(wb.worksheets) > MAX_SPREADSHEET_SHEETS:
            warnings.append(f"Workbook has {len(wb.worksheets)} sheets; only first {MAX_SPREADSHEET_SHEETS} analysed")
    finally:
        wb.close()
    return _spreadsheet_result("xlsx", sheets, warnings, filename)


def _spreadsheet_result(
    fmt: str, sheets: list[tuple[str, list[list[str]]]], warnings: list[str], filename: str
) -> CanonicalContent:
    blocks: list[ContentBlock] = []
    sheet_texts: list[str] = []
    total_rows = 0
    base = 0
    for name, rows in sheets:
        total_rows += max(len(rows) - 1, 0)
        sheet_name = name or "Sheet1"
        sheet_blocks, _ = _sheet_blocks(sheet_name, rows, warnings)
        blocks.extend(sheet_blocks)
        sheet_text = _assemble_sheet_text(sheet_blocks, base)
        sheet_texts.append(sheet_text)
        base += len(sheet_text) + 2  # +2 for "\n\n"
    full_text = "\n\n".join(t for t in sheet_texts if t)
    status = "COMPLETE" if not warnings else "PARTIAL"
    return CanonicalContent(
        input_type="DOCUMENT",
        blocks=blocks,
        full_text=full_text,
        metadata={
            "format": fmt,
            "filename": filename,
            "sheets": [n for n, _ in sheets],
            "rows": total_rows,
            "cells": len(blocks),
        },
        warnings=warnings,
        extraction_status=status,
        confidence=0.97 if status == "COMPLETE" else 0.7,
    )


def _extract_media(input_kind: str, data: bytes, filename: str, org_id: str, storage) -> CanonicalContent:
    from app.services import media

    warnings: list[str] = []
    blocks: list[ContentBlock] = []
    images: list[ImageRef] = []
    is_video = input_kind == "VIDEO"
    metadata = {"filename": filename, "media_kind": "video" if is_video else "audio"}

    if not media.ffmpeg_available():
        return CanonicalContent(
            input_type=input_kind,
            metadata=metadata,
            warnings=["ffmpeg/ffprobe unavailable on this host; media could not be analysed (nothing was invented)"],
            extraction_status="FAILED",
            confidence=0.0,
        )

    workdir = media.media_tempdir()
    try:
        ext = os.path.splitext(filename)[1] or (".mp4" if is_video else ".mp3")
        src = workdir / f"source{ext}"
        src.write_bytes(data)

        duration = media.probe_duration(src)
        metadata["duration_seconds"] = duration
        if duration and duration > settings.MAX_MEDIA_SECONDS:
            trimmed = workdir / f"trimmed{ext}"
            if media.trim_media(src, trimmed, settings.MAX_MEDIA_SECONDS):
                src = trimmed
            warnings.append(
                f"Media is {duration:.0f}s; only first {settings.MAX_MEDIA_SECONDS}s analysed (MAX_MEDIA_SECONDS)"
            )

        segments: list[dict] = []
        wav = workdir / "audio.wav"
        if media.extract_audio(src, wav):
            segments, err = media.transcribe(wav)
            if err:
                warnings.append(err)
        else:
            warnings.append("Audio track extraction failed; media may contain no audio")

        for i, seg in enumerate(segments):
            blocks.append(
                ContentBlock(
                    block_id=f"asr{i}",
                    kind="transcript",
                    text=seg["text"],
                    location=SourceLocation(region={"t_start": seg["start"], "t_end": seg["end"]}),
                )
            )

        if is_video:
            frames = media.sample_frames(src, workdir, settings.VIDEO_FRAME_FPS, settings.MAX_VIDEO_FRAMES)
            metadata["frames_analysed"] = len(frames)
            if not frames:
                warnings.append("No video frames could be sampled")
            for t, frame_path in frames:
                key = storage.put(org_id, frame_path.read_bytes(), f"frame-{int(t * 10):05d}.jpg")
                images.append(
                    ImageRef(
                        image_id=uuid.uuid4().hex,
                        storage_key=key,
                        mime="image/jpeg",
                        location=SourceLocation(region={"t": round(t, 1)}),
                        origin="video_frame",
                    )
                )
                ocr_text, ocr_warnings = media.ocr_jpeg(frame_path)
                warnings.extend(f"Frame at {t:.1f}s: {w}" for w in ocr_warnings)
                if ocr_text:
                    blocks.append(
                        ContentBlock(
                            block_id=f"ocr{int(t * 10)}",
                            kind="frame_ocr",
                            text=ocr_text,
                            location=SourceLocation(region={"t": round(t, 1)}),
                        )
                    )

        # char offsets into full_text for finding->timestamp mapping
        full_parts: list[str] = []
        offset = 0
        for b in blocks:
            b.location.char_start = offset
            b.location.char_end = offset + len(b.text)
            full_parts.append(b.text)
            offset += len(b.text) + 2

        metadata["transcript_segments"] = len(segments)
        metadata["asr_model"] = settings.WHISPER_MODEL_SIZE if segments else None
        status = "COMPLETE" if blocks and not warnings else ("PARTIAL" if blocks else "FAILED")
        if not blocks and not warnings:
            warnings.append("Media contained no speech, readable frames or extractable text")
            status = "PARTIAL"
        return CanonicalContent(
            input_type=input_kind,
            blocks=blocks,
            images=images,
            full_text="\n\n".join(full_parts),
            metadata=metadata,
            warnings=warnings,
            extraction_status=status,
            confidence=0.85 if status == "COMPLETE" else 0.6,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def block_location_at(blocks: list[dict], char_start: int | None) -> dict | None:
    """Return the source location of the extraction block covering char_start, if any."""
    if char_start is None:
        return None
    for block in blocks:
        loc = block.get("location") or {}
        start, end = loc.get("char_start"), loc.get("char_end")
        if start is not None and end is not None and start <= char_start < end:
            return loc
    return None


def extract_content(
    input_type: str,
    org_id: str,
    storage: LocalStorage | SupabaseStorage,
    raw_text: str = "",
    file_data: bytes | None = None,
    mime: str = "",
    filename: str = "",
) -> CanonicalContent:
    try:
        if input_type == "TEXT":
            blocks = _text_blocks(raw_text)
            return CanonicalContent(
                input_type="TEXT",
                blocks=blocks,
                full_text=raw_text,
                metadata={"characters": len(raw_text)},
                extraction_status="COMPLETE",
            )
        if file_data is None:
            raise StorageError("No file data provided")
        if input_type == "IMAGE":
            return _extract_image(file_data, mime, org_id, storage, filename)
        if input_type in ("VIDEO", "AUDIO") or mime.startswith("video/") or mime.startswith("audio/"):
            return _extract_media("VIDEO" if (input_type == "VIDEO" or mime.startswith("video/")) else "AUDIO",
                                  file_data, filename, org_id, storage)
        fn_lower = filename.lower()
        # Checked before the text branches: an email export is sometimes labelled text/plain by the
        # client that saved it, and its headers and attachments are worth parsing rather than flattening.
        if mime == "message/rfc822" or fn_lower.endswith(".eml"):
            return _extract_email(file_data, filename)
        if mime == "application/pdf" or fn_lower.endswith(".pdf"):
            return _extract_pdf(file_data, org_id, storage)
        if mime.endswith("wordprocessingml.document") or fn_lower.endswith(".docx"):
            return _extract_docx(file_data, org_id, storage)
        if mime.endswith("presentationml.presentation") or fn_lower.endswith(".pptx"):
            return _extract_pptx(file_data, org_id, storage)
        if mime in ("text/html", "application/xhtml+xml") or fn_lower.endswith((".html", ".htm")):
            return _extract_html(file_data, filename)
        if mime in ("text/csv", "text/tab-separated-values") or fn_lower.endswith((".csv", ".tsv")):
            return _extract_csv(file_data, filename)
        if mime.endswith("spreadsheetml.sheet") or fn_lower.endswith(".xlsx"):
            return _extract_xlsx(file_data, filename)
        if mime in ("text/plain", "text/markdown", "text/x-markdown") or fn_lower.endswith((".txt", ".md", ".markdown")):
            try:
                text = file_data.decode("utf-8")
            except UnicodeDecodeError:
                text = file_data.decode("latin-1", errors="replace")
            result = CanonicalContent(
                input_type="DOCUMENT",
                blocks=_text_blocks(text),
                full_text=text,
                metadata={"characters": len(text), "filename": filename},
                extraction_status="COMPLETE",
            )
            return result
        raise StorageError(f"Unsupported file type: {mime}")
    except StorageError:
        raise
    except Exception as exc:
        return CanonicalContent(
            input_type=input_type,
            full_text=raw_text,
            warnings=[f"Extraction failed: {exc}"],
            extraction_status="FAILED",
            confidence=0.0,
        )