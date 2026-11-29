from django.contrib import messages


ADMIN_MESSAGE_TAG = "admin-message"


class AdminMessageMixin:
    """Mark Django admin feedback so public templates never expose it."""

    def message_user(
        self,
        request,
        message,
        level=messages.INFO,
        extra_tags="",
        fail_silently=False,
    ):
        tags = [tag for tag in (extra_tags or "").split() if tag]
        if ADMIN_MESSAGE_TAG not in tags:
            tags.append(ADMIN_MESSAGE_TAG)
        return super().message_user(
            request,
            message,
            level=level,
            extra_tags=" ".join(tags),
            fail_silently=fail_silently,
        )
