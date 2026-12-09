from io import BytesIO
from unittest.mock import patch

from PIL import Image, JpegImagePlugin
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from listings.image_processing import optimize_image_upload
from listings.validators import validate_image_file


class ImageProcessingSafetyTests(SimpleTestCase):
    @staticmethod
    def make_animated_upload(size=(8, 8), frame_count=2):
        output = BytesIO()
        frames = [
            Image.new("RGB", size, (index * 30, 80, 140))
            for index in range(frame_count)
        ]
        frames[0].save(
            output,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=[80] * frame_count,
            loop=0,
        )
        return SimpleUploadedFile(
            "animated.gif",
            output.getvalue(),
            content_type="image/gif",
        )

    @staticmethod
    def make_static_upload(size=(8, 8)):
        output = BytesIO()
        Image.new("RGB", size, (40, 100, 160)).save(output, format="PNG")
        return SimpleUploadedFile(
            "static.png",
            output.getvalue(),
            content_type="image/png",
        )

    @staticmethod
    def make_static_jpeg_upload(size=(2400, 1600)):
        output = BytesIO()
        Image.new("RGB", size, (40, 100, 160)).save(output, format="JPEG")
        return SimpleUploadedFile(
            "static.jpg",
            output.getvalue(),
            content_type="image/jpeg",
        )

    def test_animation_remains_animated_webp_with_frame_count_preserved(self):
        optimized = optimize_image_upload(self.make_animated_upload(frame_count=3))

        with Image.open(optimized) as result:
            self.assertEqual(result.format, "WEBP")
            self.assertEqual(result.n_frames, 3)

    def test_animation_over_total_pixel_budget_is_rejected_before_frame_decode(self):
        upload = self.make_animated_upload(size=(8, 8), frame_count=2)

        with (
            patch("listings.image_processing.MAX_ANIMATED_IMAGE_TOTAL_PIXELS", 100),
            patch("listings.image_processing._prepare_frame") as prepare_frame,
        ):
            with self.assertRaises(ValidationError):
                optimize_image_upload(upload)

        prepare_frame.assert_not_called()

    def test_static_image_pixel_budget_is_enforced_before_verification(self):
        upload = self.make_static_upload(size=(4, 4))

        with patch.dict(
            "listings.validators.MAX_STATIC_IMAGE_PIXELS_BY_FORMAT",
            {"PNG": 15},
        ):
            with self.assertRaises(ValidationError):
                validate_image_file(upload)

    def test_static_jpeg_uses_decoder_draft_before_thumbnailing(self):
        original_draft = JpegImagePlugin.JpegImageFile.draft
        draft_calls = []

        def track_draft(image, mode, size):
            draft_calls.append((image.format, mode, size))
            return original_draft(image, mode, size)

        with patch.object(
            JpegImagePlugin.JpegImageFile,
            "draft",
            autospec=True,
            side_effect=track_draft,
        ):
            optimized = optimize_image_upload(self.make_static_jpeg_upload())

        self.assertIn(
            ("JPEG", "RGB", (1920, 1920)),
            draft_calls,
        )
        with Image.open(optimized) as result:
            self.assertEqual(result.format, "WEBP")
            self.assertLessEqual(max(result.size), 1920)

    def test_pillow_decompression_bomb_warning_is_rejected_during_validation(self):
        upload = self.make_static_upload(size=(4, 4))

        with patch.object(Image, "MAX_IMAGE_PIXELS", 10):
            with self.assertRaises(ValidationError):
                validate_image_file(upload)
