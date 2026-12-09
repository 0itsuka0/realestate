import hashlib
import json
import logging
import os
import re
import tempfile
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django import forms
from django.conf import settings
from django.core import signing
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.forms.widgets import ClearableFileInput
from django.http import HttpResponseNotFound, JsonResponse
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from .image_processing import optimize_image_upload
from .validators import (
    MAX_IMAGE_UPLOAD_SIZE,
    MAX_VIDEO_UPLOAD_SIZE,
    validate_video_file,
)


logger = logging.getLogger(__name__)
UPLOAD_TOKEN_SALT = "listings.direct-media-upload"
UPLOAD_TOKEN_MAX_AGE_SECONDS = 15 * 60
UPLOAD_URL_TTL_SECONDS = 10 * 60
IMAGE_OPTIMIZATION_METADATA_VALUE = "django-webp-v1"
DEFERRED_IMAGE_KINDS = frozenset({
    "property_image",
    "video_poster",
    "site_logo",
    "site_banner",
})
STAGED_IMAGE_UPLOADS_DIRNAME = "realestate-staged-image-uploads"
STAGED_IMAGE_HASH_CHUNK_SIZE = 1024 * 1024

_IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".avi": "video/x-msvideo",
}

UPLOAD_KINDS = {
    "property_image": {
        "prefix": "properties/images",
        "max_size": MAX_IMAGE_UPLOAD_SIZE,
        "content_types": _IMAGE_TYPES,
        "media_type": "image",
        "model": "propertyimage",
    },
    "property_video": {
        "prefix": "properties/videos",
        "max_size": MAX_VIDEO_UPLOAD_SIZE,
        "content_types": _VIDEO_TYPES,
        "media_type": "video",
        "model": "propertyvideo",
    },
    "video_poster": {
        "prefix": "properties/video_posters",
        "max_size": MAX_IMAGE_UPLOAD_SIZE,
        "content_types": _IMAGE_TYPES,
        "media_type": "image",
        "model": "propertyvideo",
    },
    "site_logo": {
        "prefix": "site",
        "max_size": MAX_IMAGE_UPLOAD_SIZE,
        "content_types": _IMAGE_TYPES,
        "media_type": "image",
        "model": "sitesettings",
    },
    "site_banner": {
        "prefix": "site/banners",
        "max_size": MAX_IMAGE_UPLOAD_SIZE,
        "content_types": _IMAGE_TYPES,
        "media_type": "image",
        "model": "sitesettings",
    },
}

_UPLOAD_TO_KINDS = {
    "properties/images/": "property_image",
    "properties/videos/": "property_video",
    "properties/video_posters/": "video_poster",
    "site/": "site_logo",
    "site/banners/": "site_banner",
}


def upload_kind_for_field(model_field):
    """Resolve a model FileField's upload_to path to a restricted upload kind."""
    upload_to = model_field.upload_to
    if not isinstance(upload_to, str):
        return None
    return _UPLOAD_TO_KINDS.get(upload_to)


def get_s3_client():
    """Create an S3 client using the private server-side Arvan credentials."""
    if not settings.DIRECT_MEDIA_UPLOADS_ENABLED:
        raise ImproperlyConfigured("Direct media uploads are not enabled.")

    return boto3.client(
        "s3",
        endpoint_url=settings.AWS_S3_ENDPOINT_URL,
        region_name=settings.AWS_S3_REGION_NAME,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        config=Config(
            signature_version=settings.AWS_S3_SIGNATURE_VERSION,
            s3={"addressing_style": settings.AWS_S3_ADDRESSING_STYLE},
        ),
    )





def _staged_image_root():
    """Return a private, temporary directory for optimized images awaiting Save."""
    root = Path(tempfile.gettempdir()) / STAGED_IMAGE_UPLOADS_DIRNAME
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        logger.warning("Could not restrict permissions on staged image directory.")
    return root


def _staged_image_path(stage_id):
    """Resolve only opaque UUID filenames inside the private staging directory."""
    if not isinstance(stage_id, str) or not re.fullmatch(r"[a-f0-9]{32}", stage_id):
        raise ValidationError("شناسهٔ تصویر موقت معتبر نیست.")
    return _staged_image_root() / f"{stage_id}.webp"


def _cleanup_expired_staged_images():
    """Remove abandoned optimized images after their signed upload tokens expire."""
    try:
        root = _staged_image_root()
        expiration = UPLOAD_TOKEN_MAX_AGE_SECONDS + 60
        cutoff = time.time() - expiration
        for path in root.glob("*.webp"):
            try:
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and path.stat().st_mtime < cutoff
                ):
                    path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not clean an expired staged image: %s", path.name)
    except OSError:
        logger.warning("Could not inspect staged image directory for cleanup.")


def _stage_optimized_image(image_bytes, kind, user_id):
    """Keep an optimized WebP on the app server without writing it to Arvan."""
    spec = UPLOAD_KINDS[kind]
    stage_id = uuid4().hex
    path = _staged_image_path(stage_id)
    key = f"{spec['prefix']}/{uuid4().hex}.webp"
    digest = hashlib.sha256(image_bytes).hexdigest()

    with path.open("xb") as destination:
        destination.write(image_bytes)
    try:
        os.chmod(path, 0o600)
    except OSError:
        path.unlink(missing_ok=True)
        raise

    payload = {
        "storage": "staged",
        "stage_id": stage_id,
        "bucket": settings.AWS_STORAGE_BUCKET_NAME,
        "key": key,
        "size": len(image_bytes),
        "content_type": "image/webp",
        "kind": kind,
        "user_id": user_id,
        "optimized_by": IMAGE_OPTIMIZATION_METADATA_VALUE,
        "sha256": digest,
    }
    return signing.dumps(payload, salt=UPLOAD_TOKEN_SALT)


def _verify_staged_image_file(path, expected_size, expected_digest):
    """Check a staged image's size and digest without loading it into memory."""
    if path.is_symlink():
        raise ValidationError("مسیر تصویر موقت معتبر نیست.")

    try:
        file_stat = path.stat()
    except FileNotFoundError:
        # A previous commit may have succeeded while its response was lost.
        # The finalization endpoint verifies the existing object in Arvan.
        return False
    except OSError as exc:
        raise ValidationError("بررسی فایل تصویر موقت ناموفق بود.") from exc

    if not path.is_file():
        raise ValidationError("فایل تصویر موقت معتبر نیست.")
    if file_stat.st_size != expected_size:
        raise ValidationError("محتوای تصویر موقت با شناسهٔ آن مطابقت ندارد.")

    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            while True:
                chunk = source.read(STAGED_IMAGE_HASH_CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise ValidationError("خواندن تصویر موقت برای بررسی ناموفق بود.") from exc

    if digest.hexdigest() != expected_digest:
        raise ValidationError("محتوای تصویر موقت با شناسهٔ آن مطابقت ندارد.")

    return True


def _load_staged_image_token(token, expected_user_id):
    """Verify a staged token and its local bytes before any remote write."""
    try:
        payload = signing.loads(
            token,
            salt=UPLOAD_TOKEN_SALT,
            max_age=UPLOAD_TOKEN_MAX_AGE_SECONDS,
        )
    except signing.SignatureExpired as exc:
        raise ValidationError(
            "مهلت نگهداری تصویر بهینه‌شده تمام شده است؛ تصویر را دوباره انتخاب کنید."
        ) from exc
    except signing.BadSignature as exc:
        raise ValidationError("شناسهٔ تصویر بهینه‌شده معتبر نیست.") from exc

    if not isinstance(payload, dict) or payload.get("storage") != "staged":
        raise ValidationError("این شناسه متعلق به تصویر آمادهٔ انتقال نیست.")

    kind = payload.get("kind")
    spec = UPLOAD_KINDS.get(kind)
    if kind not in DEFERRED_IMAGE_KINDS or not spec:
        raise ValidationError("نوع تصویر برای انتقال نهایی مجاز نیست.")
    if payload.get("user_id") != expected_user_id:
        raise ValidationError("این تصویر توسط حساب کاربری دیگری آماده شده است.")

    stage_id = payload.get("stage_id")
    path = _staged_image_path(stage_id)
    key = payload.get("key")
    expected_key = re.fullmatch(
        re.escape(spec["prefix"]) + r"/[a-f0-9]{32}\.webp",
        key if isinstance(key, str) else "",
    )
    size = payload.get("size")
    digest = payload.get("sha256")
    if (
        payload.get("bucket") != settings.AWS_STORAGE_BUCKET_NAME
        or not expected_key
        or payload.get("content_type") != "image/webp"
        or payload.get("optimized_by") != IMAGE_OPTIMIZATION_METADATA_VALUE
        or type(size) is not int
        or size < 1
        or size > spec["max_size"]
        or not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
    ):
        raise ValidationError("اطلاعات تصویر موقت معتبر نیست.")

    has_staged_file = _verify_staged_image_file(path, size, digest)
    return payload, path, has_staged_file


def _signed_stored_image_token(payload):
    """Create the normal field token after the optimized object is in Arvan."""
    return signing.dumps(
        {
            "bucket": payload["bucket"],
            "key": payload["key"],
            "size": payload["size"],
            "content_type": payload["content_type"],
            "kind": payload["kind"],
            "user_id": payload["user_id"],
            "optimized_by": payload["optimized_by"],
        },
        salt=UPLOAD_TOKEN_SALT,
    )


@require_POST
def commit_staged_image_uploads(request):
    """Upload staged, optimized admin images only when the admin saves the form."""
    if not settings.DIRECT_MEDIA_UPLOADS_ENABLED:
        return HttpResponseNotFound()

    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "درخواست انتقال تصویر معتبر نیست."}, status=400)

    tokens = data.get("tokens") if isinstance(data, dict) else None
    if (
        not isinstance(tokens, list)
        or not tokens
        or len(tokens) > 100
        or any(
            not isinstance(token, str) or not token or len(token) > 4096
            for token in tokens
        )
    ):
        return JsonResponse({"error": "فهرست تصاویر آمادهٔ انتقال معتبر نیست."}, status=400)
    if len(set(tokens)) != len(tokens):
        return JsonResponse(
            {"error": "یک تصویر بیش از یک بار در فهرست انتقال آمده است."},
            status=400,
        )

    try:
        # Keep only verified metadata and paths in memory. Image bytes are
        # streamed from disk to Arvan one file at a time below.
        staged_items = [
            _load_staged_image_token(token, request.user.pk)
            for token in tokens
        ]
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)

    for payload, _path, _has_staged_file in staged_items:
        model_name = UPLOAD_KINDS[payload["kind"]]["model"]
        allowed = any(
            request.user.has_perm(f"listings.{action}_{model_name}")
            for action in ("add", "change")
        )
        if not allowed:
            return JsonResponse(
                {"error": "اجازهٔ ذخیرهٔ یکی از تصاویر انتخاب‌شده را ندارید."},
                status=403,
            )

    try:
        client = get_s3_client()
    except ImproperlyConfigured:
        return JsonResponse(
            {"error": "تنظیمات فضای ذخیره‌سازی آروان کامل نیست."},
            status=503,
        )

    uploaded_keys = []
    try:
        for payload, path, has_staged_file in staged_items:
            key = payload["key"]
            if has_staged_file:
                put_arguments = {
                    "Bucket": payload["bucket"],
                    "Key": key,
                    "ContentLength": payload["size"],
                    "ContentType": "image/webp",
                    "CacheControl": "public, max-age=31536000, immutable",
                    "Metadata": {"optimized-by": IMAGE_OPTIMIZATION_METADATA_VALUE},
                }
                if settings.AWS_DEFAULT_ACL:
                    put_arguments["ACL"] = settings.AWS_DEFAULT_ACL
                # A seekable file object lets botocore send the body without
                # retaining the full image bytes in the request process.
                with path.open("rb") as image_source:
                    put_arguments["Body"] = image_source
                    client.put_object(**put_arguments)
                uploaded_keys.append(key)

            metadata = client.head_object(Bucket=payload["bucket"], Key=key)
            object_metadata = metadata.get("Metadata") or {}
            if (
                metadata.get("ContentLength") != payload["size"]
                or (metadata.get("ContentType") or "").lower() != "image/webp"
                or object_metadata.get("optimized-by")
                != IMAGE_OPTIMIZATION_METADATA_VALUE
            ):
                raise ValidationError(
                    "بررسی نسخهٔ بهینه‌شده در آروان ناموفق بود. دوباره ذخیره کنید."
                )
    except ValidationError as exc:
        for key in uploaded_keys:
            try:
                client.delete_object(
                    Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                    Key=key,
                )
            except (BotoCoreError, ClientError, OSError):
                logger.warning("Could not roll back a staged image upload: %s", key)
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    except (BotoCoreError, ClientError, OSError, ValueError, KeyError) as exc:
        logger.exception("Could not commit staged images to Arvan: %s", exc)
        for key in uploaded_keys:
            try:
                client.delete_object(
                    Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                    Key=key,
                )
            except (BotoCoreError, ClientError, OSError):
                logger.warning("Could not roll back a staged image upload: %s", key)
        return JsonResponse(
            {"error": "انتقال تصویرهای بهینه‌شده به آروان ناموفق بود؛ دوباره ذخیره کنید."},
            status=502,
        )

    committed_tokens = [
        _signed_stored_image_token(payload)
        for payload, _path, _has_staged_file in staged_items
    ]
    for _payload, path, _has_staged_file in staged_items:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove a committed staged image: %s", path.name)

    return JsonResponse({"tokens": committed_tokens})


def _validate_uploaded_object(payload, expected_kind, expected_user_id=None):
    """Verify a server-optimized image or a completed direct video upload."""
    if not isinstance(payload, dict) or payload.get("kind") != expected_kind:
        raise ValidationError("نشانی بارگذاری با نوع این فایل مطابقت ندارد.")

    if expected_user_id is not None and payload.get("user_id") != expected_user_id:
        raise ValidationError("این فایل توسط حساب کاربری دیگری بارگذاری شده است.")

    spec = UPLOAD_KINDS.get(expected_kind)
    if not spec:
        raise ValidationError("نوع فایل بارگذاری‌شده معتبر نیست.")

    bucket = settings.AWS_STORAGE_BUCKET_NAME
    key = payload.get("key")
    extension = Path(str(key or "")).suffix.lower()
    expected_content_type = spec["content_types"].get(extension)
    expected_size = payload.get("size")

    if (
        payload.get("bucket") != bucket
        or not isinstance(key, str)
        or not key.startswith(spec["prefix"] + "/")
        or not expected_content_type
        or payload.get("content_type") != expected_content_type
        or type(expected_size) is not int
        or expected_size < 1
        or expected_size > spec["max_size"]
    ):
        raise ValidationError("اطلاعات فایل بارگذاری‌شده معتبر نیست.")

    client = get_s3_client()
    try:
        metadata = client.head_object(Bucket=bucket, Key=key)
        actual_size = metadata.get("ContentLength")
        actual_content_type = (metadata.get("ContentType") or "").lower()
        if actual_size != expected_size or actual_content_type != expected_content_type:
            raise ValidationError("اندازه یا نوع فایل با اطلاعات بارگذاری مطابقت ندارد.")

        if spec["media_type"] == "image":
            object_metadata = metadata.get("Metadata") or {}
            if (
                payload.get("optimized_by") != IMAGE_OPTIMIZATION_METADATA_VALUE
                or object_metadata.get("optimized-by")
                != IMAGE_OPTIMIZATION_METADATA_VALUE
            ):
                raise ValidationError(
                    "تصویر باید ابتدا روی سرور به WebP بهینه شده باشد."
                )
        else:
            response = client.get_object(
                Bucket=bucket,
                Key=key,
                Range="bytes=0-63",
            )
            try:
                header = response["Body"].read(64)
            finally:
                response["Body"].close()
            from types import SimpleNamespace

            validate_video_file(
                SimpleNamespace(
                    name=f"direct-upload{extension}",
                    size=actual_size,
                    file=BytesIO(header),
                )
            )
    except ValidationError:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except (BotoCoreError, ClientError):
            logger.warning("Could not remove a rejected direct upload: %s", key)
        raise
    except (BotoCoreError, ClientError, OSError, KeyError) as exc:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except (BotoCoreError, ClientError):
            logger.warning("Could not remove an unverified direct upload: %s", key)
        logger.warning("Could not verify a direct media upload: %s", exc)
        raise ValidationError(
            "بررسی فایل در فضای ذخیره‌سازی آروان ناموفق بود. دوباره بارگذاری کنید."
        ) from exc

    return key


def validate_direct_upload_token(token, expected_kind, expected_user_id=None):
    """Verify the short-lived Django signature and the object stored in Arvan."""
    try:
        payload = signing.loads(
            token,
            salt=UPLOAD_TOKEN_SALT,
            max_age=UPLOAD_TOKEN_MAX_AGE_SECONDS,
        )
    except signing.SignatureExpired as exc:
        raise ValidationError(
            "مهلت بارگذاری این فایل تمام شده است. فایل را دوباره انتخاب کنید."
        ) from exc
    except signing.BadSignature as exc:
        raise ValidationError("شناسهٔ بارگذاری فایل معتبر نیست.") from exc

    if isinstance(payload, dict) and payload.get("storage") == "staged":
        raise ValidationError(
            "برای ذخیرهٔ تصویر، ابتدا دکمهٔ «ذخیره» را بزنید تا انتقال آن کامل شود."
        )

    return _validate_uploaded_object(
        payload,
        expected_kind=expected_kind,
        expected_user_id=expected_user_id,
    )


class DirectUploadClearableFileInput(ClearableFileInput):
    """Add a signed token field for server-processed images and direct video uploads."""

    def __init__(self, attrs=None, **kwargs):
        attrs = dict(attrs or {})
        attrs["data-direct-upload"] = "true"
        super().__init__(attrs=attrs, **kwargs)

    def render(self, name, value, attrs=None, renderer=None):
        rendered = super().render(name, value, attrs=attrs, renderer=renderer)
        token_input = format_html(
            '<input type="hidden" name="{}__direct_upload" value="" '
            'data-direct-upload-token>',
            name,
        )
        return format_html("{}{}", rendered, token_input)

    def value_from_datadict(self, data, files, name):
        token = data.get(f"{name}__direct_upload")
        if token:
            return token
        return super().value_from_datadict(data, files, name)


class DirectUploadModelForm(forms.ModelForm):
    """Avoid re-running S3-backed FileField validators during model clean."""

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        exclude.update(
            name
            for name, field in self.fields.items()
            if isinstance(field, DirectUploadFileField)
        )
        return exclude


class DirectUploadFileField(forms.FileField):
    """Accept only a server-verified object key when media uploads use Arvan."""

    upload_kind = None
    allowed_user_id = None

    def clean(self, data, initial=None):
        if isinstance(data, str) and data:
            if not self.upload_kind:
                raise ValidationError("نوع بارگذاری مستقیم برای این فیلد تعریف نشده است.")
            return validate_direct_upload_token(
                data,
                expected_kind=self.upload_kind,
                expected_user_id=self.allowed_user_id,
            )
        if data is False:
            return super().clean(data, initial)
        if not data and initial:
            # Keep existing media without downloading it just to revalidate it.
            return initial
        if data:
            raise ValidationError(
                "برای ثبت این فایل، بارگذاری امن آن از مسیر پنل مدیریت را کامل کنید."
            )
        return super().clean(data, initial)


@require_POST
def create_optimized_image_upload(request):
    """
    Receive the original image on Chabokan and optimize it there.
    Property and site images stay staged locally; other image types retain
    their existing immediate-storage behavior.
    """
    if not settings.DIRECT_MEDIA_UPLOADS_ENABLED:
        return HttpResponseNotFound()

    kind = request.POST.get("kind", "")
    spec = UPLOAD_KINDS.get(kind)
    if not spec or spec["media_type"] != "image":
        return JsonResponse({"error": "نوع تصویر پشتیبانی نمی‌شود."}, status=400)

    model_name = spec["model"]
    allowed = any(
        request.user.has_perm(f"listings.{action}_{model_name}")
        for action in ("add", "change")
    )
    if not allowed:
        return JsonResponse({"error": "اجازهٔ بارگذاری این تصویر را ندارید."}, status=403)

    uploaded_file = request.FILES.get("file")
    if not uploaded_file:
        return JsonResponse({"error": "فایل تصویر دریافت نشد."}, status=400)

    try:
        optimized_file = optimize_image_upload(uploaded_file)
        image_bytes = optimized_file.read()
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)

    if not image_bytes or len(image_bytes) > spec["max_size"]:
        return JsonResponse(
            {"error": "حجم تصویر بهینه‌شده از سقف ۱۵ مگابایت بیشتر است."},
            status=400,
        )

    if kind in DEFERRED_IMAGE_KINDS:
        _cleanup_expired_staged_images()
        try:
            token = _stage_optimized_image(
                image_bytes,
                kind=kind,
                user_id=request.user.pk,
            )
        except OSError as exc:
            logger.exception("Could not stage an optimized image: %s", exc)
            return JsonResponse(
                {"error": "نگهداری موقت تصویر بهینه‌شده روی سرور ناموفق بود."},
                status=500,
            )
        return JsonResponse(
            {"token": token, "size": len(image_bytes), "deferred": True}
        )

    bucket = settings.AWS_STORAGE_BUCKET_NAME
    key = f"{spec['prefix']}/{uuid4().hex}.webp"
    put_arguments = {
        "Bucket": bucket,
        "Key": key,
        "Body": image_bytes,
        "ContentType": "image/webp",
        "CacheControl": "public, max-age=31536000, immutable",
        "Metadata": {"optimized-by": IMAGE_OPTIMIZATION_METADATA_VALUE},
    }
    if settings.AWS_DEFAULT_ACL:
        put_arguments["ACL"] = settings.AWS_DEFAULT_ACL

    try:
        get_s3_client().put_object(**put_arguments)
    except (BotoCoreError, ClientError, OSError, ValueError) as exc:
        logger.exception("Could not store optimized image in Arvan: %s", exc)
        return JsonResponse(
            {"error": "ذخیرهٔ تصویر بهینه‌شده در آروان ناموفق بود."},
            status=502,
        )

    token = signing.dumps(
        {
            "bucket": bucket,
            "key": key,
            "size": len(image_bytes),
            "content_type": "image/webp",
            "kind": kind,
            "user_id": request.user.pk,
            "optimized_by": IMAGE_OPTIMIZATION_METADATA_VALUE,
        },
        salt=UPLOAD_TOKEN_SALT,
    )
    return JsonResponse({"token": token, "size": len(image_bytes)})


@require_POST
def create_direct_upload_intent(request):
    """Issue a short-lived, size-limited S3 POST form for an authorized video upload."""
    if not settings.DIRECT_MEDIA_UPLOADS_ENABLED:
        return HttpResponseNotFound()

    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "درخواست بارگذاری معتبر نیست."}, status=400)

    kind = data.get("kind") if isinstance(data, dict) else None
    if not isinstance(kind, str):
        return JsonResponse({"error": "نوع فایل پشتیبانی نمی‌شود."}, status=400)
    spec = UPLOAD_KINDS.get(kind)
    if not spec:
        return JsonResponse({"error": "نوع فایل پشتیبانی نمی‌شود."}, status=400)

    model_name = spec["model"]
    allowed = any(
        request.user.has_perm(f"listings.{action}_{model_name}")
        for action in ("add", "change")
    )

    if not allowed:
        return JsonResponse({"error": "اجازهٔ بارگذاری این فایل را ندارید."}, status=403)
    if spec["media_type"] != "video":
        return JsonResponse(
            {"error": "تصاویر باید از مسیر بهینه‌سازی روی سرور بارگذاری شوند."},
            status=400,
        )

    raw_name = data.get("name", "")
    name = str(raw_name).replace("\\", "/").rsplit("/", 1)[-1]
    extension = Path(name).suffix.lower()
    content_type = spec["content_types"].get(extension)

    try:
        raw_size = data.get("size")
        if isinstance(raw_size, bool):
            raise ValueError
        size = int(raw_size)
    except (TypeError, ValueError):
        size = 0

    if not content_type or size < 1 or size > spec["max_size"]:
        max_mib = spec["max_size"] // (1024 * 1024)
        return JsonResponse(
            {"error": f"فرمت فایل نامعتبر است یا حجم آن از {max_mib} مگابایت بیشتر است."},
            status=400,
        )

    key = f"{spec['prefix']}/{uuid4().hex}{extension}"
    # A presigned POST policy can enforce a content-length range at the
    # storage endpoint, before an oversized object is accepted. The small
    # allowance covers multipart/form-data framing; the exact file length is
    # checked again against the signed token and HeadObject after upload.
    upload_fields = {"Content-Type": content_type}
    upload_conditions = [
        {"Content-Type": content_type},
        ["content-length-range", 1, spec["max_size"] + 64 * 1024],
    ]
    if settings.AWS_DEFAULT_ACL:
        upload_fields["acl"] = settings.AWS_DEFAULT_ACL
        upload_conditions.append({"acl": settings.AWS_DEFAULT_ACL})

    try:
        presigned_post = get_s3_client().generate_presigned_post(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=key,
            Fields=upload_fields,
            Conditions=upload_conditions,
            ExpiresIn=UPLOAD_URL_TTL_SECONDS,
        )
    except (BotoCoreError, ClientError, ValueError) as exc:
        logger.exception("Could not create an Arvan direct-upload policy: %s", exc)
        return JsonResponse(
            {"error": "ارتباط با فضای ذخیره‌سازی آروان برقرار نشد."},
            status=502,
        )

    token = signing.dumps(
        {
            "bucket": settings.AWS_STORAGE_BUCKET_NAME,
            "key": key,
            "size": size,
            "content_type": content_type,
            "kind": kind,
            "user_id": request.user.pk,
        },
        salt=UPLOAD_TOKEN_SALT,
    )
    return JsonResponse(
        {
            "upload_url": presigned_post["url"],
            "upload_fields": presigned_post["fields"],
            "token": token,
            "expires_in": UPLOAD_URL_TTL_SECONDS,
        }
    )
