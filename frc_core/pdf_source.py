"""Prepare selected physical PDF pages without sending them off this computer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

MAX_PDF_BYTES = 512 * 1024 * 1024
MAX_PAGES = 32
MAX_RENDER_PIXELS = 40_000_000


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _page_text(page):
    reader = page.get_textpage()
    try:
        return reader.get_text_bounded()
    finally:
        reader.close()


def extract_text(path: Path, number: int, expected_sha: str) -> str:
    """Recheck a physical page without rendering it or using a saved transcript."""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(str(path))
        try:
            if not 1 <= number <= len(document):
                raise ValueError("Page number outside the bound PDF")
            page = document[number - 1]
            try:
                text = _page_text(page)
            finally:
                page.close()
        finally:
            document.close()
    except (pdfium.PdfiumError, OSError) as error:
        raise ValueError("Cannot extract text from the bound PDF") from error
    if _sha(path) != expected_sha:
        raise ValueError("PDF changed during source verification")
    return text


def prepare_pdf(pdf_path, out_dir, pages: list[int]):
    """Render 1-based selected physical pages to PNG and extract page text.

    ``out_dir`` must be new. Returned ``pages`` can be passed directly to
    ``provider.read_pages``. Preparation does not imply source-reading approval
    or permission to upload; the separate reader requires explicit consent.
    """
    path = Path(pdf_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PDF_BYTES:
        raise ValueError("PDF is missing, symlinked, or exceeds 512 MiB")
    path = path.resolve()
    if (
        not isinstance(pages, list)
        or not 1 <= len(pages) <= MAX_PAGES
        or any(type(page) is not int or page <= 0 for page in pages)
        or len(set(pages)) != len(pages)
    ):
        raise ValueError("Select 1 to 32 unique positive physical page numbers")
    out = Path(out_dir).absolute()
    if out.exists() or out.is_symlink():
        raise ValueError("PDF preparation requires a new output directory")
    try:
        import pypdfium2 as pdfium
    except ImportError as error:
        raise RuntimeError("PDF preparation requires pypdfium2 and Pillow") from error
    initial_sha = _sha(path)
    document = pdfium.PdfDocument(str(path))
    try:
        page_count = len(document)
        if max(pages) > page_count:
            raise ValueError("Selected physical page is outside this PDF")
        for number in pages:
            page = document[number - 1]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0 or width * height * 4 > MAX_RENDER_PIXELS:
                    raise ValueError("Source page exceeds bounded rendering dimensions")
            finally:
                page.close()
        out.mkdir(parents=True, exist_ok=False)
        prepared, evidence = [], []
        for number in pages:
            page = document[number - 1]
            try:
                text = _page_text(page)
                bitmap = page.render(scale=2.0)
                try:
                    image = bitmap.to_pil()
                    try:
                        image_path = out / ("page-" + str(number).zfill(4) + ".png")
                        image.save(str(image_path), format="PNG")
                    finally:
                        image.close()
                finally:
                    bitmap.close()
                text_path = out / ("page-" + str(number).zfill(4) + ".txt")
                text_path.write_text(text, encoding="utf-8")
                prepared.append(
                    {"page": number, "image_path": str(image_path.resolve()), "text": text}
                )
                evidence.append(
                    {
                        "page": number,
                        "image_path": str(image_path.resolve()),
                        "image_sha256": _sha(image_path),
                        "text_path": str(text_path.resolve()),
                        "text_sha256": _sha(text_path),
                        "text_characters": len(text),
                    }
                )
            finally:
                page.close()
        if _sha(path) != initial_sha:
            raise ValueError("Source PDF changed during page preparation")
        result = {
            "schema": "frc.core.prepared_pdf.v1",
            "status": "selected_pages_prepared",
            "pdf": {"path": str(path), "sha256": initial_sha, "physical_pages": page_count},
            "selected_physical_pages": list(pages),
            "pages": prepared,
            "page_assets": evidence,
            "render_scale": 2.0,
            "renderer": "pypdfium2",
            "allow_external_source_upload": False,
            "source_semantics_approved": False,
            "whole_design_signoff": False,
        }
        (out / "source-pages.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        return result
    finally:
        document.close()
