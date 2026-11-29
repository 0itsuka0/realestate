import logging

from django.apps import apps
from django.db import transaction
from django.db.models.fields.files import FileField
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver


logger = logging.getLogger(__name__)


def _file_fields(model):
    return [
        field
        for field in model._meta.concrete_fields
        if isinstance(field, FileField)
    ]


def _schedule_file_cleanup(storage, name):
    if not name:
        return

    transaction.on_commit(
        lambda storage=storage, name=name: _delete_if_unreferenced(storage, name)
    )


def _delete_if_unreferenced(storage, name):
    """Delete a stored file only after no listings model references it."""
    try:
        for model in apps.get_models():
            if model._meta.app_label != "listings":
                continue

            for field in _file_fields(model):
                if field.storage != storage:
                    continue
                if model._base_manager.filter(**{field.name: name}).exists():
                    return

        storage.delete(name)
    except Exception:
        # Cleanup must not turn a successful database change into a failed
        # request. Log the failure so an operator can investigate the orphan.
        logger.exception("Could not clean up unreferenced media file %s", name)


@receiver(pre_save)
def remember_replaced_media_files(sender, instance, raw=False, update_fields=None, **kwargs):
    if raw or sender._meta.app_label != "listings" or not instance.pk:
        return

    fields = [
        field
        for field in _file_fields(sender)
        if update_fields is None or field.name in update_fields
    ]
    if not fields:
        return

    old_values = (
        sender._base_manager
        .filter(pk=instance.pk)
        .values(*(field.name for field in fields))
        .first()
    )
    if old_values is None:
        return

    replaced = []
    for field in fields:
        old_name = old_values.get(field.name)
        current_file = getattr(instance, field.name, None)
        current_name = getattr(current_file, "name", None)
        if old_name and old_name != current_name:
            replaced.append((field.storage, old_name))

    instance._replaced_media_files = replaced


@receiver(post_save)
def clean_replaced_media_files(sender, instance, raw=False, **kwargs):
    if raw or sender._meta.app_label != "listings":
        return

    for storage, name in getattr(instance, "_replaced_media_files", ()):
        _schedule_file_cleanup(storage, name)

    instance._replaced_media_files = []


@receiver(post_delete)
def clean_deleted_media_files(sender, instance, **kwargs):
    if sender._meta.app_label != "listings":
        return

    for field in _file_fields(sender):
        file_value = getattr(instance, field.name, None)
        if file_value and file_value.name:
            _schedule_file_cleanup(file_value.storage, file_value.name)
