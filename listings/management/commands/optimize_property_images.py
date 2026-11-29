from django.core.management.base import BaseCommand
from django.db.models import Q

from listings.models import PropertyImage


class Command(BaseCommand):
    help = "Generate WebP derivatives for existing property images without replacing originals."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Optionally process no more than this many images.",
        )

    def handle(self, *args, **options):
        queryset = (
            PropertyImage.objects.filter(
                Q(optimized_image__isnull=True) | Q(optimized_image="")
            )
            .exclude(image__isnull=True)
            .exclude(image="")
            .order_by("pk")
        )
        limit = options.get("limit")
        if limit is not None:
            queryset = queryset[:max(0, limit)]

        optimized = 0
        checked = 0
        for image in queryset.iterator():
            checked += 1
            if image.generate_optimized_image():
                optimized += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Optimized {optimized} of {checked} checked property images. "
                "Original uploads were preserved."
            )
        )
