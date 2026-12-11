"""Shared candidate photo and party-symbol loading for DBVS.

The Admin, Voter and Monitoring panels all read candidates through
``database.py``; this module gives them one common way to turn the ``photo``
and ``symbol`` values stored in candidates.json into images, so an edited photo
or symbol shows up the same way everywhere.

* Photos are always scaled to FIT the requested box with their original aspect
  ratio kept (they are never stretched).
* A ``symbol`` that points to an image file (png/jpg/webp/...) is loaded as an
  image.  A symbol that is just a character or emoji (the format currently used
  in candidates.json) is not an image, so callers draw it as text.
* Files must live inside the DBVS project folder, as before.
* A missing or unreadable file returns ``None`` (the caller shows a fallback)
  and the reason is printed once, never silently swallowed.
"""

from __future__ import annotations

from pathlib import Path

try:
    from PIL import Image
except ImportError:  # Pillow is optional; callers show a text fallback.
    Image = None

import customtkinter as ctk

BASE_DIR = Path(__file__).resolve().parent
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

_cache: dict = {}
_reported: set = set()


def _report(message: str) -> None:
    if message not in _reported:
        _reported.add(message)
        print(message)


def resolve_media_path(value) -> Path | None:
    """Return the absolute path for ``value`` if it stays inside the project."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        path = Path(text)
        if not path.is_absolute():
            path = BASE_DIR / path
        path = path.resolve()
        path.relative_to(BASE_DIR.resolve())
    except (ValueError, OSError):
        _report(f"Image path is outside the DBVS folder and was ignored: {text}")
        return None
    return path


def is_image_reference(value) -> bool:
    """True when ``value`` looks like a path to an image file (not an emoji)."""
    text = str(value or "").strip()
    return bool(text) and Path(text).suffix.lower() in IMAGE_EXTENSIONS


def load_image(value, box, mode: str = "RGB"):
    """Load ``value`` as a CTkImage that fits inside ``box`` (width, height).

    Returns ``None`` if the path is empty, missing, outside the project or not
    a readable image.  The cache key includes the file's modification time, so
    replacing a photo through the Edit form is picked up immediately.
    """
    if Image is None:
        _report("Pillow is not installed, so candidate images cannot be shown.")
        return None

    path = resolve_media_path(value)
    if path is None:
        return None

    try:
        if not path.is_file():
            _report(f"Image not found: {path}")
            return None
        stamp = path.stat().st_mtime_ns
    except OSError as error:
        _report(f"Image could not be accessed ({path}): {error}")
        return None

    key = (str(path), stamp, int(box[0]), int(box[1]), mode)
    cached = _cache.get(key)
    if cached is not None:
        return cached

    try:
        with Image.open(path) as source:
            image = source.convert(mode)
    except Exception as error:
        _report(f"Image could not be loaded ({path}): {error}")
        return None

    width, height = image.size
    if width <= 0 or height <= 0:
        return None

    scale = min(box[0] / width, box[1] / height)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))

    # Keep up to 2x detail for sharp rendering on high-DPI screens.
    image.thumbnail((size[0] * 2, size[1] * 2))
    picture = ctk.CTkImage(light_image=image, dark_image=image, size=size)

    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = picture
    return picture


def load_photo(value, box):
    """Candidate photograph, fitted into ``box`` without distortion."""
    return load_image(value, box, "RGB")


def load_symbol_image(value, box):
    """Party symbol as an image, or ``None`` when the symbol is just text/emoji."""
    if not is_image_reference(value):
        return None
    return load_image(value, box, "RGBA")
