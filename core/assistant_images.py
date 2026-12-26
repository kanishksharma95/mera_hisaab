"""Validation and normalisation of photos sent to AI Sahayak.

A shopkeeper photographing a supplier bill or a page of their khata produces a
10-megapixel JPEG over a patchy 4G connection. Sending that to the model as-is
is slow and expensive for no benefit: the text is just as readable at a
fraction of the size.

Everything here is deliberately paranoid about the upload — the file is read
through Pillow rather than trusted by its declared content type, re-encoded
from the decoded pixels, and bounded in both bytes and dimensions.
"""
from __future__ import annotations

import io

from django.conf import settings

# Formats worth accepting from a phone camera or gallery.
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "HEIC"}

_OUTPUT_MIME = "image/jpeg"


class InvalidImage(ValueError):
    """The upload is missing, too large, or not a readable image."""


def _setting(name: str, default: int) -> int:
    """Read an integer setting, keeping an explicit 0 (which means 'off')."""
    value = getattr(settings, name, default)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def max_upload_bytes() -> int:
    """Upload ceiling in bytes; 0 means photo input is switched off."""
    return max(0, _setting("ASSISTANT_MAX_IMAGE_MB", 5)) * 1024 * 1024


def photos_enabled() -> bool:
    return max_upload_bytes() > 0


def prepare_image(upload):
    """Validate an uploaded photo and return ``(mime_type, jpeg_bytes)``.

    Raises :class:`InvalidImage` with a message meant for the shopkeeper.
    """
    if upload is None:
        raise InvalidImage("Koi photo nahi mili.")

    limit = max_upload_bytes()
    if limit <= 0:
        raise InvalidImage("Photo bhejne ki suvidha abhi band hai.")

    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise InvalidImage(
            f"Photo bahut badi hai. {limit // (1024 * 1024)} MB se chhoti photo bhejein."
        )

    raw = upload.read(limit + 1)
    if len(raw) > limit:
        raise InvalidImage(
            f"Photo bahut badi hai. {limit // (1024 * 1024)} MB se chhoti photo bhejein."
        )
    if not raw:
        raise InvalidImage("Photo khaali hai.")

    from PIL import Image, UnidentifiedImageError

    # Decode rather than trust the declared content type: the bytes decide.
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            image_format = (probe.format or "").upper()
            if image_format not in ALLOWED_FORMATS:
                raise InvalidImage(
                    "Sirf JPG, PNG ya WEBP photo bhej sakte hain."
                )
            probe.load()
            image = probe.convert("RGB")
    except InvalidImage:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InvalidImage("Yeh photo padhi nahi ja saki. Dobara kheenchein.") from exc

    # Shrink to something the model can still read comfortably. Bill text stays
    # legible well below phone-camera resolution, and this cuts both upload
    # time on a weak connection and the per-turn token cost.
    max_dim = max(256, _setting("ASSISTANT_IMAGE_MAX_DIMENSION", 1600))
    if max(image.size) > max_dim:
        image.thumbnail((max_dim, max_dim))

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return _OUTPUT_MIME, buffer.getvalue()
