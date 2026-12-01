from __future__ import annotations

import io
import re
from typing import Iterable


def sanitize_figure_filename(fig_id: str, page_number: int) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", fig_id.strip()).strip("_") or f"Page_{page_number}"
    return f"{slug}_p{page_number}.png"


def extract_figure_pages_png(
    pdf_bytes: bytes,
    figure_items: Iterable[dict],
    scale: float = 2.0,
) -> dict[str, bytes]:
    """Render specified 1-based figure/table pages from in-memory PDF bytes to crisp PNGs.

    Uses pypdfium2 + Pillow so the raw PDF is never written to disk.
    Returns mapping of {filename: png_bytes} and mutates each matching figure item with
    `_pending_filename` for storage linking.
    """
    import pypdfium2 as pdfium
    from PIL import Image, ImageChops

    doc = pdfium.PdfDocument(pdf_bytes)
    page_count = len(doc)
    rendered_cache: dict[int, bytes] = {}
    outputs: dict[str, bytes] = {}

    try:
        for item in figure_items:
            page_num = item.get("page_number")
            if not isinstance(page_num, int) or page_num < 1 or page_num > page_count:
                continue

            if page_num not in rendered_cache:
                page = doc[page_num - 1]
                try:
                    bitmap = page.render(scale=scale)
                    pil_img: Image.Image = bitmap.to_pil().convert("RGB")
                finally:
                    page.close()

                # Gently crop excessive uniform white outer margins while preserving clean padding
                bg = Image.new("RGB", pil_img.size, (255, 255, 255))
                diff = ImageChops.difference(pil_img, bg)
                bbox = diff.getbbox()
                if bbox:
                    pad = 24
                    x0 = max(0, bbox[0] - pad)
                    y0 = max(0, bbox[1] - pad)
                    x1 = min(pil_img.width, bbox[2] + pad)
                    y1 = min(pil_img.height, bbox[3] + pad)
                    pil_img = pil_img.crop((x0, y0, x1, y1))

                buf = io.BytesIO()
                pil_img.save(buf, format="PNG", optimize=True)
                rendered_cache[page_num] = buf.getvalue()

            filename = sanitize_figure_filename(str(item.get("id") or f"Figure_p{page_num}"), page_num)
            outputs[filename] = rendered_cache[page_num]
            item["_pending_filename"] = filename
    finally:
        doc.close()

    return outputs
