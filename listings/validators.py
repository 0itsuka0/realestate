from pathlib import Path
import warnings
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from PIL import Image, UnidentifiedImageError


# Per-file upload limits, independent of Django's in-memory upload threshold.
MAX_IMAGE_UPLOAD_SIZE = 15 * 1024 * 1024
MAX_VIDEO_UPLOAD_SIZE = 50 * 1024 * 1024


def _validate_file_size(value, maximum_size, media_label):
    """Reject oversized uploads before reading or decoding their contents."""
    try:
        file_size = value.size
    except (AttributeError, OSError, ValueError):
        return

    if file_size > maximum_size:
        maximum_megabytes = maximum_size // (1024 * 1024)
        raise ValidationError(
            f"حجم {media_label} نباید بیشتر از {maximum_megabytes} مگابایت باشد."
        )


IMAGE_FILE_EXTENSION_VALIDATOR = FileExtensionValidator(
    allowed_extensions=("jpg", "jpeg", "png", "webp", "gif"),
    message="فرمت تصویر باید یکی از JPG، PNG، WEBP یا GIF باشد.",
)

_IMAGE_FORMATS_BY_EXTENSION = {
    ".jpg": {"JPEG"},
    ".jpeg": {"JPEG"},
    ".png": {"PNG"},
    ".webp": {"WEBP"},
    ".gif": {"GIF"},
}

# Compressed upload size alone does not bound decoded raster memory. JPEG gets a
# larger budget because its decoder can downsample before loading the full raster.
# Other formats are kept lower because Pillow generally has to decode their source
# pixels before the final thumbnail can be produced.
MAX_STATIC_IMAGE_PIXELS_BY_FORMAT = {
    "JPEG": 64_000_000,
    "PNG": 32_000_000,
    "WEBP": 32_000_000,
    "GIF": 32_000_000,
}


def validate_image_file(value):
    """Validate the real image format as well as its filename extension."""
    if not value:
        return

    _validate_file_size(value, MAX_IMAGE_UPLOAD_SIZE, "تصویر")
    IMAGE_FILE_EXTENSION_VALIDATOR(value)
    file_object = getattr(value, "file", value)
    if not hasattr(file_object, "read"):
        return

    try:
        position = file_object.tell()
    except (AttributeError, OSError):
        position = None

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(file_object) as image:
                actual_format = image.format
                max_pixels = MAX_STATIC_IMAGE_PIXELS_BY_FORMAT.get(
                    actual_format,
                    32_000_000,
                )
                if image.width * image.height > max_pixels:
                    raise ValidationError(
                        "ابعاد تصویر بیش از حد مجاز است؛ لطفاً تصویر با وضوح "
                        "یا ابعاد کوچک‌تری انتخاب کنید."
                    )
                # Verify the complete image stream, not only its readable header.
                image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValidationError("محتوای فایل، تصویر معتبر نیست.") from exc
    finally:
        if position is not None:
            try:
                file_object.seek(position)
            except (AttributeError, OSError):
                pass

    extension = Path(value.name).suffix.lower()
    if actual_format not in _IMAGE_FORMATS_BY_EXTENSION[extension]:
        raise ValidationError("پسوند فایل با فرمت واقعی تصویر مطابقت ندارد.")

VIDEO_FILE_EXTENSION_VALIDATOR = FileExtensionValidator(
    allowed_extensions=("mp4", "m4v", "mov", "webm", "ogv", "avi"),
    message="فرمت ویدئو پشتیبانی نمی‌شود.",
)


def _read_header(uploaded_file, length=64):
    file_object = getattr(uploaded_file, "file", uploaded_file)
    if not hasattr(file_object, "read"):
        return b""

    try:
        position = file_object.tell()
    except (AttributeError, OSError):
        position = None

    header = file_object.read(length)

    if position is not None:
        try:
            file_object.seek(position)
        except (AttributeError, OSError):
            pass

    return header


def validate_video_file(value):
    """Validate both the allowed video extension and its container signature."""
    if not value:
        return

    _validate_file_size(value, MAX_VIDEO_UPLOAD_SIZE, "ویدئو")
    VIDEO_FILE_EXTENSION_VALIDATOR(value)
    extension = Path(value.name).suffix.lower()
    header = _read_header(value)

    valid_signature = False
    if extension in {".mp4", ".m4v", ".mov"}:
        valid_signature = b"ftyp" in header[:16]
    elif extension == ".webm":
        valid_signature = header.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in header.lower()
    elif extension == ".ogv":
        valid_signature = header.startswith(b"OggS")
    elif extension == ".avi":
        valid_signature = (
            header.startswith(b"RIFF")
            and len(header) >= 12
            and header[8:12] == b"AVI "
        )

    # Existing stored files may expose no readable stream through the field.
    if not header and not hasattr(getattr(value, "file", value), "read"):
        return

    if not valid_signature:
        raise ValidationError(
            "محتوای فایل با فرمت ویدئویی انتخاب‌شده مطابقت ندارد."
        )


def validate_http_url(value):
    """Allow only absolute HTTP(S) links with a real hostname."""
    if not value:
        return

    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or any(character.isspace() for character in value)
    ):
        raise ValidationError("فقط پیوند معتبر HTTP یا HTTPS مجاز است.")


def validate_contact_link(value):
    """Allow safe web, telephone and email links in contact entries."""
    if not value:
        return

    cleaned = value.strip()
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()

    if any(ord(character) < 32 for character in cleaned):
        raise ValidationError("پیوند شامل نویسهٔ نامعتبر است.")

    if scheme in {"http", "https"}:
        validate_http_url(cleaned)
        return

    if scheme in {"tel", "mailto"} and parsed.path and not parsed.netloc:
        return

    raise ValidationError(
        "پیوند باید از نوع HTTP، HTTPS، تلفن یا ایمیل باشد."
    )
