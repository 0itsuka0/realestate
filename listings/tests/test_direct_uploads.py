import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from django.contrib.auth.models import User
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import Permission
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from listings.direct_uploads import (
    DirectUploadClearableFileInput,
    DirectUploadFileField,
    UPLOAD_TOKEN_SALT,
    _staged_image_path,
    validate_direct_upload_token,
)


class DirectUploadWidgetTests(TestCase):
    def test_widget_prefers_signed_token_to_native_file_data(self):
        widget = DirectUploadClearableFileInput()
        value = widget.value_from_datadict(
            {"image__direct_upload": "signed-token"},
            {"image": object()},
            "image",
        )
        self.assertEqual(value, "signed-token")


class DirectUploadFileFieldTests(TestCase):
    def test_regular_upload_is_rejected_when_direct_upload_is_enabled(self):
        field = DirectUploadFileField(required=False)
        field.upload_kind = "site_logo"
        with self.assertRaises(ValidationError):
            field.clean(SimpleUploadedFile("logo.jpg", b"not-uploaded-directly"))


class DirectUploadTokenTests(TestCase):
    @staticmethod
    def make_image_bytes():
        buffer = BytesIO()
        Image.new("RGB", (4, 4), (30, 90, 150)).save(buffer, format="WEBP")
        return buffer.getvalue()

    def test_signed_image_upload_is_verified_and_returns_only_its_object_key(self):
        image_bytes = self.make_image_bytes()
        payload = {
            "bucket": "property-media",
            "key": "site/logo-123.webp",
            "size": len(image_bytes),
            "content_type": "image/webp",
            "kind": "site_logo",
            "user_id": 41,
            "optimized_by": "django-webp-v1",
        }
        token = signing.dumps(payload, salt=UPLOAD_TOKEN_SALT)
        client = type(
            "FakeS3Client",
            (),
            {
                "head_object": lambda self, **kwargs: {
                    "ContentLength": len(image_bytes),
                    "ContentType": "image/webp",
                    "Metadata": {"optimized-by": "django-webp-v1"},
                },
            },
        )()

        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
        ):
            with patch("listings.direct_uploads.get_s3_client", return_value=client):
                field = DirectUploadFileField()
                field.upload_kind = "site_logo"
                field.allowed_user_id = 41
                self.assertEqual(field.clean(token), "site/logo-123.webp")

    def test_token_cannot_be_used_for_another_admin_account(self):
        token = signing.dumps(
            {
                "bucket": "property-media",
                "key": "site/logo-123.jpg",
                "size": 20,
                "content_type": "image/jpeg",
                "kind": "site_logo",
                "user_id": 41,
            },
            salt=UPLOAD_TOKEN_SALT,
        )
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
        ):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                with self.assertRaises(ValidationError):
                    validate_direct_upload_token(
                        token,
                        expected_kind="site_logo",
                        expected_user_id=42,
                    )
                get_client.assert_not_called()

    def test_token_cannot_be_reused_for_a_different_media_field(self):
        token = signing.dumps(
            {
                "bucket": "property-media",
                "key": "site/logo-123.jpg",
                "size": 20,
                "content_type": "image/jpeg",
                "kind": "site_logo",
                "user_id": 41,
            },
            salt=UPLOAD_TOKEN_SALT,
        )
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
        ):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                with self.assertRaises(ValidationError):
                    validate_direct_upload_token(
                        token,
                        expected_kind="property_image",
                        expected_user_id=41,
                    )
                get_client.assert_not_called()


class DirectUploadIntentViewTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="direct-upload-owner",
            email="direct-upload-owner@example.com",
            password="test-password-for-direct-upload-owner",
        )
        self.client.force_login(self.owner)

    def test_upload_intent_returns_a_short_lived_presigned_post_form(self):
        class FakeS3Client:
            def generate_presigned_post(self, Bucket, Key, Fields, Conditions, ExpiresIn):
                self.conditions = Conditions
                return {
                    "url": "https://s3.example.test/presigned",
                    "fields": {
                        "key": Key,
                        "Content-Type": Fields["Content-Type"],
                        "acl": Fields.get("acl", ""),
                        "policy": "signed-policy",
                        "x-amz-signature": "signed-signature",
                    },
                }

        fake_client = FakeS3Client()
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
            AWS_DEFAULT_ACL="public-read",
        ):
            with patch("listings.direct_uploads.get_s3_client", return_value=fake_client):
                response = self.client.post(
                    reverse("admin_media_upload_intent"),
                    data=json.dumps(
                        {
                            "kind": "property_video",
                            "name": "tour.mp4",
                            "size": 1024,
                        }
                    ),
                    content_type="application/json",
                )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["upload_url"], "https://s3.example.test/presigned")
        self.assertEqual(payload["upload_fields"]["Content-Type"], "video/mp4")
        self.assertEqual(payload["upload_fields"]["acl"], "public-read")
        self.assertTrue(payload["token"])
        self.assertEqual(payload["expires_in"], 600)
        self.assertIn(
            ["content-length-range", 1, 50 * 1024 * 1024 + 64 * 1024],
            fake_client.conditions,
        )
        self.assertIn({"Content-Type": "video/mp4"}, fake_client.conditions)
        self.assertIn({"acl": "public-read"}, fake_client.conditions)

    def test_staff_user_without_property_permission_cannot_get_upload_policy(self):
        manager = User.objects.create_user(
            username="no-upload-permission",
            password="test-password-for-no-upload-permission",
            is_staff=True,
        )
        self.client.force_login(manager)
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_intent"),
                    data=json.dumps(
                        {
                            "kind": "property_image",
                            "name": "photo.jpg",
                            "size": 1024,
                        }
                    ),
                    content_type="application/json",
                )
        self.assertEqual(response.status_code, 403)
        get_client.assert_not_called()

    def test_property_permission_alone_does_not_grant_property_image_upload(self):
        manager = User.objects.create_user(
            username="property-only-manager",
            password="test-password-for-property-only-manager",
            is_staff=True,
        )
        property_permission = Permission.objects.get(
            codename="change_property",
            content_type__app_label="listings",
            content_type__model="property",
        )
        manager.user_permissions.add(property_permission)
        self.client.force_login(manager)

        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_intent"),
                    data=json.dumps(
                        {
                            "kind": "property_image",
                            "name": "photo.jpg",
                            "size": 1024,
                        }
                    ),
                    content_type="application/json",
                )

        self.assertEqual(response.status_code, 403)
        get_client.assert_not_called()

    def test_upload_intent_rejects_video_over_50_mib_before_signing(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_intent"),
                    data=json.dumps(
                        {
                            "kind": "property_video",
                            "name": "too-large.mp4",
                            "size": 50 * 1024 * 1024 + 1,
                        }
                    ),
                    content_type="application/json",
                )
        self.assertEqual(response.status_code, 400)
        get_client.assert_not_called()

    def test_upload_intent_rejects_unsupported_extensions(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            response = self.client.post(
                reverse("admin_media_upload_intent"),
                data=json.dumps(
                    {
                        "kind": "property_video",
                        "name": "document.pdf",
                        "size": 1024,
                    }
                ),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400)

    def test_upload_intent_is_disabled_when_s3_direct_upload_is_off(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=False):
            response = self.client.post(
                reverse("admin_media_upload_intent"),
                data=json.dumps(
                    {
                        "kind": "property_video",
                        "name": "tour.mp4",
                        "size": 1024,
                    }
                ),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 404)


class OptimizedImageUploadTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="optimized-image-owner",
            email="optimized-image-owner@example.com",
            password="test-password-for-optimized-image-owner",
        )
        self.client.force_login(self.owner)

    @staticmethod
    def make_upload(name="house-photo.png"):
        output = BytesIO()
        Image.new("RGB", (2400, 1600), (80, 120, 160)).save(output, format="PNG")
        return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")

    def test_site_logo_and_banner_wait_for_save_before_writing_to_arvan(self):
        class FakeS3Client:
            def __init__(self):
                self.objects = {}
                self.put_calls = []

            def put_object(self, **kwargs):
                body = kwargs["Body"]
                is_stream = hasattr(body, "read")
                stored = {
                    **kwargs,
                    "Body": body.read() if is_stream else body,
                    "BodyWasStream": is_stream,
                }
                self.put_calls.append(stored)
                self.objects[(kwargs["Bucket"], kwargs["Key"])] = stored

            def head_object(self, Bucket, Key):
                stored = self.objects[(Bucket, Key)]
                return {
                    "ContentLength": len(stored["Body"]),
                    "ContentType": stored["ContentType"],
                    "Metadata": stored["Metadata"],
                }

            def delete_object(self, Bucket, Key):
                self.objects.pop((Bucket, Key), None)

        fake_client = FakeS3Client()
        staged_responses = {}
        staged_paths = []

        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
            AWS_DEFAULT_ACL="public-read",
        ):
            # Selecting either site image sends it to Chabokan for optimization,
            # but must not even construct an S3 client or write to Arvan.
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                for kind, filename in (
                    ("site_logo", "logo.png"),
                    ("site_banner", "banner.png"),
                ):
                    response = self.client.post(
                        reverse("admin_media_upload_image"),
                        data={
                            "kind": kind,
                            "file": self.make_upload(name=filename),
                        },
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.json()["deferred"])
                    staged_responses[kind] = response
                    payload = signing.loads(
                        response.json()["token"],
                        salt=UPLOAD_TOKEN_SALT,
                        max_age=15 * 60,
                    )
                    path = _staged_image_path(payload["stage_id"])
                    staged_paths.append(path)
                    self.assertTrue(path.is_file())
                    with Image.open(path) as optimized:
                        self.assertEqual(optimized.format, "WEBP")
                        self.assertLessEqual(max(optimized.size), 1920)

                get_client.assert_not_called()

            with patch(
                "listings.direct_uploads.get_s3_client",
                return_value=fake_client,
            ):
                commit_response = self.client.post(
                    reverse("admin_media_upload_commit_images"),
                    data=json.dumps({
                        "tokens": [
                            staged_responses["site_logo"].json()["token"],
                            staged_responses["site_banner"].json()["token"],
                        ]
                    }),
                    content_type="application/json",
                )

                self.assertEqual(commit_response.status_code, 200)
                self.assertEqual(len(fake_client.put_calls), 2)

                expected_prefixes = ("site/", "site/banners/")
                final_tokens = commit_response.json()["tokens"]
                self.assertEqual(len(final_tokens), 2)
                for stored_object, expected_prefix, path in zip(
                    fake_client.put_calls, expected_prefixes, staged_paths, strict=True
                ):
                    self.assertTrue(stored_object["Key"].startswith(expected_prefix))
                    self.assertTrue(stored_object["Key"].endswith(".webp"))
                    self.assertEqual(stored_object["ContentType"], "image/webp")
                    self.assertTrue(stored_object["BodyWasStream"])
                    self.assertEqual(stored_object["ACL"], "public-read")
                    self.assertEqual(
                        stored_object["Metadata"]["optimized-by"],
                        "django-webp-v1",
                    )
                    self.assertFalse(path.exists())

                for token, kind, stored_object in zip(
                    final_tokens,
                    ("site_logo", "site_banner"),
                    fake_client.put_calls,
                    strict=True,
                ):
                    field = DirectUploadFileField()
                    field.upload_kind = kind
                    field.allowed_user_id = self.owner.pk
                    self.assertEqual(
                        field.clean(token),
                        stored_object["Key"],
                    )

    def test_property_image_is_optimized_locally_without_an_early_arvan_write(self):
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
        ):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_image"),
                    data={"kind": "property_image", "file": self.make_upload()},
                )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["deferred"])
        self.assertTrue(payload["token"])
        get_client.assert_not_called()

        staged_payload = signing.loads(
            payload["token"],
            salt=UPLOAD_TOKEN_SALT,
            max_age=15 * 60,
        )
        staged_path = _staged_image_path(staged_payload["stage_id"])
        self.assertTrue(staged_path.is_file())
        with Image.open(staged_path) as optimized:
            self.assertEqual(optimized.format, "WEBP")
            self.assertLessEqual(max(optimized.size), 1920)
        staged_path.unlink(missing_ok=True)

    def test_staged_property_images_are_written_to_arvan_only_after_commit(self):
        class FakeS3Client:
            def __init__(self):
                self.objects = {}
                self.put_calls = []

            def put_object(self, **kwargs):
                body = kwargs["Body"]
                is_stream = hasattr(body, "read")
                stored = {
                    **kwargs,
                    "Body": body.read() if is_stream else body,
                    "BodyWasStream": is_stream,
                }
                self.put_calls.append(stored)
                self.objects[(kwargs["Bucket"], kwargs["Key"])] = stored

            def head_object(self, Bucket, Key):
                stored = self.objects[(Bucket, Key)]
                return {
                    "ContentLength": len(stored["Body"]),
                    "ContentType": stored["ContentType"],
                    "Metadata": stored["Metadata"],
                }

            def delete_object(self, Bucket, Key):
                self.objects.pop((Bucket, Key), None)

        fake_client = FakeS3Client()
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
            AWS_DEFAULT_ACL="public-read",
        ):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                staged_response = self.client.post(
                    reverse("admin_media_upload_image"),
                    data={"kind": "property_image", "file": self.make_upload()},
                )
                get_client.assert_not_called()

            self.assertEqual(staged_response.status_code, 200)
            staged_payload = signing.loads(
                staged_response.json()["token"],
                salt=UPLOAD_TOKEN_SALT,
                max_age=15 * 60,
            )
            staged_path = _staged_image_path(staged_payload["stage_id"])
            self.assertTrue(staged_path.is_file())

            with patch(
                "listings.direct_uploads.get_s3_client",
                return_value=fake_client,
            ):
                commit_response = self.client.post(
                    reverse("admin_media_upload_commit_images"),
                    data=json.dumps({"tokens": [staged_response.json()["token"]]}),
                    content_type="application/json",
                )

                self.assertEqual(commit_response.status_code, 200)
                self.assertEqual(len(fake_client.put_calls), 1)
                stored_object = fake_client.put_calls[0]
                self.assertTrue(stored_object["Key"].startswith("properties/images/"))
                self.assertTrue(stored_object["Key"].endswith(".webp"))
                self.assertEqual(stored_object["ContentType"], "image/webp")
                self.assertTrue(stored_object["BodyWasStream"])
                self.assertEqual(stored_object["ACL"], "public-read")
                self.assertEqual(
                    stored_object["Metadata"]["optimized-by"],
                    "django-webp-v1",
                )
                self.assertFalse(staged_path.exists())

                final_token = commit_response.json()["tokens"][0]
                field = DirectUploadFileField()
                field.upload_kind = "property_image"
                field.allowed_user_id = self.owner.pk
                self.assertEqual(field.clean(final_token), stored_object["Key"])

    def test_staged_image_commit_rejects_another_admin_user_without_s3_write(self):
        staged_payload = {
            "storage": "staged",
            "stage_id": "a" * 32,
            "bucket": "property-media",
            "key": "properties/images/" + "b" * 32 + ".webp",
            "size": 20,
            "content_type": "image/webp",
            "kind": "property_image",
            "user_id": self.owner.pk + 100,
            "optimized_by": "django-webp-v1",
            "sha256": "0" * 64,
        }
        token = signing.dumps(staged_payload, salt=UPLOAD_TOKEN_SALT)
        with override_settings(
            DIRECT_MEDIA_UPLOADS_ENABLED=True,
            AWS_STORAGE_BUCKET_NAME="property-media",
        ):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_commit_images"),
                    data=json.dumps({"tokens": [token]}),
                    content_type="application/json",
                )
        self.assertEqual(response.status_code, 400)
        get_client.assert_not_called()

    def test_deferred_image_mode_uses_server_image_processing_not_video_upload(self):
        script = (
            Path(settings.BASE_DIR)
            / "static"
            / "listings"
            / "js"
            / "direct_s3_upload.js"
        ).read_text(encoding="utf-8")

        self.assertIn('uploadMode === "server-image-deferred"', script)
        self.assertIn('tokenField.dataset.uploadState = "staged"', script)
        self.assertIn("commitDeferredImages(form, event.submitter || null, stagedTokens)", script)

    def test_user_without_image_model_permission_cannot_upload_to_arvan(self):
        manager = User.objects.create_user(
            username="image-without-permission",
            password="test-password-for-image-without-permission",
            is_staff=True,
        )
        self.client.force_login(manager)
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_image"),
                    data={"kind": "property_image", "file": self.make_upload()},
                )
        self.assertEqual(response.status_code, 403)
        get_client.assert_not_called()

    def test_presigned_browser_upload_route_rejects_images(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            with patch("listings.direct_uploads.get_s3_client") as get_client:
                response = self.client.post(
                    reverse("admin_media_upload_intent"),
                    data=json.dumps({
                        "kind": "site_logo",
                        "name": "logo.png",
                        "size": 1024,
                    }),
                    content_type="application/json",
                )
        self.assertEqual(response.status_code, 400)
        get_client.assert_not_called()
