import json
import logging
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


def _validate_uploaded_object(payload, expected_kind, expected_user_id=None):
    """Verify a completed direct upload before storing its object key in a FileField."""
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

    return _validate_uploaded_object(
        payload,
        expected_kind=expected_kind,
        expected_user_id=expected_user_id,
    )


class DirectUploadClearableFileInput(ClearableFileInput):
    """Keep normal Django upload fallback while adding a signed-upload token."""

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
    """Accept only a verified S3 object key when direct uploads are enabled."""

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
                "برای جلوگیری از عبور فایل از هاست، باید بارگذاری مستقیم به آروان کامل شود."
            )
        return super().clean(data, initial)


@require_POST
def create_optimized_image_upload(request):
    """
    Receive the original image on Chabokan, optimize it there, and store only
    the resulting WebP object in Arvan. The original is never sent to Arvan.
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
    """Issue a short-lived, size-limited S3 POST form to an authorized admin."""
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
