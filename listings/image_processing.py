from io import BytesIO
from pathlib import Path
import warnings

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

try:
    # Gunicorn's gevent worker needs a cooperative lock so waiting uploads do
    # not block the worker's event loop while another image is being decoded.
    from gevent.lock import Semaphore as _Semaphore
except ImportError:
    from threading import Semaphore as _Semaphore

from .validators import validate_image_file


MAX_IMAGE_DIMENSION = 1920
MAX_ANIMATED_IMAGE_FRAMES = 200
MAX_ANIMATED_IMAGE_TOTAL_PIXELS = 16_000_000
WEBP_QUALITY = 82
_IMAGE_OPTIMIZATION_SEMAPHORE = _Semaphore(1)


def _prepare_frame(frame, frame_info):
    """Resize and normalize one frame while preserving transparency."""
    frame = ImageOps.exif_transpose(frame)
    frame.thumbnail(
        (MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    has_alpha = "A" in frame.getbands() or frame_info.get("transparency") is not None
    return frame.convert("RGBA" if has_alpha else "RGB")


def optimize_image_upload(uploaded_file):
    """
    Validate and convert an incoming image to WebP before it reaches storage.

    Expensive image decoding is serialized per application process to prevent
    simultaneous uploads from multiplying peak raster memory. The caller must
    pass the original uploaded file, not a stored remote FileField.
    """
    if not uploaded_file:
        return None

    with _IMAGE_OPTIMIZATION_SEMAPHORE:
        return _optimize_image_upload_locked(uploaded_file)


def _optimize_image_upload_locked(uploaded_file):
    """Decode and encode one image while holding the process-wide semaphore."""
    validate_image_file(uploaded_file)
    file_object = getattr(uploaded_file, "file", uploaded_file)
    original_name = Path(getattr(uploaded_file, "name", "image")).name

    try:
        file_object.seek(0)
        with warnings.catch_warnings():
            # Pillow otherwise emits a warning and continues decoding very
            # large images; treat its safety threshold as a hard rejection.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(file_object) as original:
                frame_count = getattr(original, "n_frames", 1)
                if frame_count > MAX_ANIMATED_IMAGE_FRAMES:
                    raise ValidationError(
                        "تصویر متحرک بیش از ۲۰۰ فریم دارد و قابل بارگذاری نیست."
                    )

                output = BytesIO()
                if frame_count > 1:
                    total_source_pixels = (
                        original.width * original.height * frame_count
                    )
                    if total_source_pixels > MAX_ANIMATED_IMAGE_TOTAL_PIXELS:
                        raise ValidationError(
                            "مجموع پیکسل‌های تصویر متحرک از سقف پردازش مجاز بیشتر است؛ "
                            "لطفاً تصویر با ابعاد کوچک‌تر یا فریم‌های کمتر انتخاب کنید."
                        )

                    loop = original.info.get("loop", 0)
                    default_duration = original.info.get("duration", 100)
                    frames = []
                    durations = []

                    try:
                        for frame_index in range(frame_count):
                            original.seek(frame_index)
                            frame_info = dict(original.info)
                            frame = _prepare_frame(original.copy(), frame_info)
                            frames.append(frame)
                            try:
                                duration = int(frame_info.get("duration", default_duration))
                            except (TypeError, ValueError):
                                duration = 100
                            durations.append(max(20, duration))

                        frames[0].save(
                            output,
                            format="WEBP",
                            save_all=True,
                            append_images=frames[1:],
                            duration=durations,
                            loop=loop,
                            quality=WEBP_QUALITY,
                            method=6,
                        )
                    finally:
                        # Release decoded frame buffers before materializing
                        # the encoded output bytes.
                        for frame in frames:
                            frame.close()
                        frames.clear()
                else:
                    # JPEG supports decoder-side downsampling. Configure it
                    # before copy/load so large camera images do not first
                    # materialize their full-resolution raster in memory.
                    if original.format in {"JPEG", "MPO"}:
                        original.draft(
                            "RGB",
                            (MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION),
                        )

                    # This source is consumed only once in the static branch;
                    # thumbnail it in place instead of making another full-size copy.
                    frame = _prepare_frame(original, dict(original.info))
                    try:
                        frame.save(
                            output,
                            format="WEBP",
                            quality=WEBP_QUALITY,
                            method=6,
                        )
                    finally:
                        frame.close()

                image_bytes = output.getvalue()
    except ValidationError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        TypeError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValidationError("بهینه‌سازی تصویر انجام نشد؛ فایل تصویر معتبر نیست.") from exc
    finally:
        try:
            file_object.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    return ContentFile(image_bytes, name=f"{Path(original_name).stem}.webp")


def optimize_model_image(instance, field_name, update_fields=None):
    """Optimize a new, not-yet-stored model image without reading stored objects."""
    if update_fields is not None and field_name not in update_fields:
        return False

    image_field = getattr(instance, field_name)
    if not image_field or getattr(image_field, "_committed", True):
        return False

    optimized_file = optimize_image_upload(image_field)
    setattr(instance, field_name, optimized_file)
    return True
