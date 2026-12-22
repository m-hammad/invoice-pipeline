"""Turn rendered pages into phone-photo versions.

Each page is rendered to an image, put on a table-coloured background, rotated, unevenly lit,
blurred, given sensor noise and JPEG-compressed. Three strengths set how much of each.
Single pages become a JPEG (or, for some light ones, a PNG "scan"); multi-page invoices become
an image-only PDF, as phone scanner apps produce.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

RENDER_DPI = 160


@dataclass(frozen=True)
class Strength:
    max_angle: float  # degrees, either way
    blur: float  # Gaussian blur radius in pixels
    lighting: float  # how much darker the dim side is (0 = even light)
    noise: float  # standard deviation of the noise, in 0-255 grey levels
    jpeg_quality: int


STRENGTHS: dict[str, Strength] = {
    "light": Strength(max_angle=1.5, blur=0.3, lighting=0.12, noise=3.0, jpeg_quality=85),
    "medium": Strength(max_angle=4.0, blur=0.7, lighting=0.25, noise=6.0, jpeg_quality=65),
    "heavy": Strength(max_angle=7.0, blur=1.1, lighting=0.4, noise=10.0, jpeg_quality=45),
}
BACKGROUNDS = ((92, 70, 52), (60, 60, 64), (128, 118, 104), (40, 44, 52))


def render_pages(pdf_bytes: bytes, dpi: int = RENDER_DPI) -> list[Image.Image]:
    doc = pymupdf.open("pdf", pdf_bytes)
    images = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi)
        images.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return images


def photograph(page: Image.Image, strength: str, rng: np.random.Generator) -> Image.Image:
    """A phone photo of a printed page."""
    s = STRENGTHS[strength]
    # Paper is not pure white.
    paper = np.asarray(page, dtype=np.float32) * rng.uniform(0.93, 0.99, size=3)
    page = Image.fromarray(paper.clip(0, 255).astype(np.uint8))

    # The page lies on a table: add a border of background colour, then rotate.
    background = BACKGROUNDS[int(rng.integers(len(BACKGROUNDS)))]
    margin = int(page.width * rng.uniform(0.03, 0.07))
    canvas = Image.new("RGB", (page.width + 2 * margin, page.height + 2 * margin), background)
    offset = (margin + int(rng.integers(-margin // 2, margin // 2 + 1)),) * 2
    canvas.paste(page, offset)
    angle = float(rng.uniform(-s.max_angle, s.max_angle))
    image = canvas.rotate(
        angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=background
    )

    # Uneven lighting: a gradient across the page in a random direction, plus a vignette.
    pixels = np.asarray(image, dtype=np.float32)
    height, width = pixels.shape[:2]
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    theta = rng.uniform(0, 2 * np.pi)
    ramp = np.cos(theta) * xs / width + np.sin(theta) * ys / height
    ramp = (ramp - ramp.min()) / max(float(np.ptp(ramp)), 1e-6)
    light = 1.0 - s.lighting * ramp
    vignette = 1.0 - 0.5 * s.lighting * (((xs / width - 0.5) ** 2 + (ys / height - 0.5) ** 2) * 2)
    pixels *= (light * vignette)[..., None]

    # Camera blur and sensor noise.
    image = Image.fromarray(pixels.clip(0, 255).astype(np.uint8))
    image = image.filter(ImageFilter.GaussianBlur(s.blur))
    pixels = np.asarray(image, dtype=np.float32)
    pixels += rng.normal(0, s.noise, size=pixels.shape)
    return Image.fromarray(pixels.clip(0, 255).astype(np.uint8))


def scan(page: Image.Image, rng: np.random.Generator) -> Image.Image:
    """A flatbed-style grey scan: nearly straight, light noise, no background."""
    grey = page.convert("L").rotate(
        float(rng.uniform(-0.6, 0.6)),
        resample=Image.Resampling.BICUBIC,
        expand=False,
        fillcolor=255,
    )
    pixels = np.asarray(grey, dtype=np.float32) + rng.normal(0, 2.5, size=(grey.height, grey.width))
    return Image.fromarray(pixels.clip(0, 255).astype(np.uint8))


def encode(image: Image.Image, fmt: str, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    if fmt == "JPEG":
        image.convert("RGB").save(buffer, "JPEG", quality=quality, optimize=True)
    else:
        image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def images_to_pdf(jpegs: list[bytes], dpi: int = RENDER_DPI) -> bytes:
    """An image-only PDF (no text layer), one photo per page."""
    doc = pymupdf.open()
    for data in jpegs:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
        page = doc.new_page(width=width * 72 / dpi, height=height * 72 / dpi)
        page.insert_image(page.rect, stream=data)
    doc.set_metadata({"producer": "invoices synthetic generator", "creator": "", "title": ""})
    return doc.tobytes(garbage=3, deflate=True)


def photo_document(pdf_bytes: bytes, strength: str, seed: str) -> tuple[bytes, str]:
    """The photo version of a rendered invoice: (file bytes, media type)."""
    rng = np.random.default_rng(abs(hash_seed(seed)))
    pages = render_pages(pdf_bytes)
    if len(pages) == 1 and strength == "light" and rng.random() < 0.35:
        return encode(scan(pages[0], rng), "PNG"), "image/png"
    quality = STRENGTHS[strength].jpeg_quality
    photos = [encode(photograph(page, strength, rng), "JPEG", quality) for page in pages]
    if len(photos) == 1:
        return photos[0], "image/jpeg"
    return images_to_pdf(photos), "application/pdf"


def hash_seed(text: str) -> int:
    """A stable integer seed from a string (Python's hash() changes between runs)."""
    import hashlib

    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
