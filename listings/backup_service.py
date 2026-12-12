"""Encrypted, integrity-checked backup and transactional restore for local persistent data."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.core.exceptions import FieldDoesNotExist
from django.apps import apps
from django.conf import settings
from django.db import connections
from django.db.models.fields.files import FileField

MAGIC = b"REALBK1\n"
FORMAT_NAME = "realestate-local-backup"
FORMAT_VERSION = 1
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1
CHUNK_SIZE = 1024 * 1024
DEFAULT_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024
MAX_HEADER_BYTES = 4096
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 50000
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_PASSWORD_BYTES = 1024


class BackupError(Exception):
    """A safe, user-presentable backup or restore error."""


def max_backup_bytes() -> int:
    return int(getattr(settings, "BACKUP_MAX_UPLOAD_BYTES", 2 * 1024**3))


def max_uncompressed_bytes() -> int:
    return int(getattr(settings, "BACKUP_MAX_UNCOMPRESSED_BYTES", 4 * 1024**3))


def validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 12:
        raise BackupError("رمز عبور نسخه پشتیبان باید حداقل ۱۲ نویسه داشته باشد.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise BackupError("رمز عبور بیش از حد طولانی است.")


def _work_root() -> Path:
    root = Path(tempfile.gettempdir()) / "realestate-backup-transfers"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def new_workspace(upload_id: str | None = None) -> Path:
    identifier = upload_id or uuid.uuid4().hex
    try:
        identifier = uuid.UUID(identifier).hex
    except (ValueError, AttributeError) as exc:
        raise BackupError("شناسه عملیات پشتیبان معتبر نیست.") from exc
    workspace = _work_root() / identifier
    workspace.mkdir(mode=0o700, exist_ok=False)
    return workspace


def workspace_for(upload_id: str) -> Path:
    try:
        identifier = uuid.UUID(upload_id).hex
    except (ValueError, AttributeError) as exc:
        raise BackupError("شناسه عملیات پشتیبان معتبر نیست.") from exc
    root = _work_root().resolve()
    path = (root / identifier).resolve()
    if path.parent != root:
        raise BackupError("مسیر موقت عملیات معتبر نیست.")
    return path


def cleanup_workspace(upload_id: str) -> None:
    try:
        path = workspace_for(upload_id)
    except BackupError:
        return
    shutil.rmtree(path, ignore_errors=True)


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size



def _quote_sqlite_identifier(value: str) -> str:
    """Quote a trusted Django-generated SQLite identifier."""
    return '"' + value.replace('"', '""') + '"'


def build_arvan_inventory_text(snapshot_path: Path) -> tuple[str, int, int]:
    """Describe S3 object keys referenced by the exact SQLite backup snapshot.

    This reads FileField values from the snapshot only. It deliberately makes no
    S3 GET, HEAD, or ListObjects requests and does not claim that each object
    currently exists in the bucket.
    """
    generated_at = datetime.now(timezone.utc).isoformat()
    backend = getattr(settings, "MEDIA_STORAGE_BACKEND", "filesystem")
    bucket = getattr(settings, "AWS_STORAGE_BUCKET_NAME", "") or "(not configured)"
    records = []

    if backend == "s3":
        connection = sqlite3.connect(str(snapshot_path), timeout=30)
        try:
            available_tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            listings_config = apps.get_app_config("listings")
            for model in listings_config.get_models():
                if model._meta.abstract or model._meta.proxy:
                    continue
                file_fields = [
                    field
                    for field in model._meta.concrete_fields
                    if isinstance(field, FileField)
                ]
                table_name = model._meta.db_table
                if not file_fields or table_name not in available_tables:
                    continue

                property_column = None
                try:
                    property_field = model._meta.get_field("property")
                    if property_field.concrete and property_field.is_relation:
                        property_column = property_field.column
                except FieldDoesNotExist:
                    pass

                columns = [model._meta.pk.column]
                if property_column and property_column not in columns:
                    columns.append(property_column)
                for field in file_fields:
                    if field.column not in columns:
                        columns.append(field.column)

                query = (
                    "SELECT "
                    + ", ".join(_quote_sqlite_identifier(column) for column in columns)
                    + " FROM "
                    + _quote_sqlite_identifier(table_name)
                )
                indexes = {column: index for index, column in enumerate(columns)}
                for row in connection.execute(query):
                    record_id = row[indexes[model._meta.pk.column]]
                    property_id = (
                        row[indexes[property_column]] if property_column else None
                    )
                    for field in file_fields:
                        object_key = row[indexes[field.column]]
                        if object_key:
                            records.append(
                                {
                                    "object_key": str(object_key),
                                    "model": model._meta.label,
                                    "field": field.name,
                                    "record_id": record_id,
                                    "property_id": property_id,
                                }
                            )
        finally:
            connection.close()

    records.sort(
        key=lambda item: (
            item["object_key"],
            item["model"],
            item["field"],
            str(item["record_id"]),
        )
    )
    unique_keys = {item["object_key"] for item in records}
    lines = [
        "فهرست ارجاعات فایل‌های Object Storage در نسخه پشتیبان املاک",
        f"زمان تولید (UTC): {generated_at}",
        f"نوع ذخیره‌سازی: {backend}",
        f"نام Bucket: {bucket}",
        "",
        "این فهرست از مقادیر FileField در همان snapshot دیتابیسِ داخل نسخه پشتیبان استخراج شده است.",
        "محتوای Objectها دانلود نشده و وجود فیزیکی هر کلید در Bucket با درخواست HEAD یا List بررسی نشده است.",
        "بنابراین این فایل، مرجع دقیق کلیدهای ثبت‌شده در دیتابیس است؛ نه گزارش تأیید وجود فیزیکی Objectها.",
        "",
        f"تعداد ارجاعات دیتابیس: {len(records)}",
        f"تعداد کلیدهای یکتا: {len(unique_keys)}",
        "",
        "جزئیات (هر خط یک ارجاع مستقل از دیتابیس، با قالب JSON):",
    ]
    if backend != "s3":
        lines.append("ذخیره‌سازی S3 آروان فعال نیست؛ در این snapshot ارجاعی به Object Storage آروان ثبت نشده است.")
    elif not records:
        lines.append("هیچ کلید فایل رسانه‌ای در فیلدهای FileField مدل‌های listings پیدا نشد.")
    else:
        lines.extend(
            json.dumps(item, ensure_ascii=False, sort_keys=True) for item in records
        )
    return "\n".join(lines) + "\n", len(records), len(unique_keys)


def create_backup_download_package(
    encrypted_path: Path,
    inventory_path: Path,
    package_path: Path,
    backup_filename: str,
    inventory_filename: str,
) -> Path:
    """Package the encrypted backup and its plaintext sidecar as sibling files."""
    if (
        not encrypted_path.is_file()
        or not inventory_path.is_file()
        or Path(backup_filename).name != backup_filename
        or Path(inventory_filename).name != inventory_filename
        or not backup_filename.endswith(".rebackup")
        or not inventory_filename.endswith(".txt")
        or backup_filename == inventory_filename
    ):
        raise BackupError("فایل‌های بسته پشتیبان یا نام آن‌ها معتبر نیستند.")

    try:
        with zipfile.ZipFile(
            package_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as package:
            package.write(encrypted_path, arcname=backup_filename)
            package.write(inventory_path, arcname=inventory_filename)
        with zipfile.ZipFile(package_path, "r") as package:
            if package.testzip():
                raise BackupError("بسته دانلودی پشتیبان در بررسی سلامت خطا دارد.")
    except (OSError, zipfile.BadZipFile) as exc:
        package_path.unlink(missing_ok=True)
        raise BackupError("ساخت بسته دانلودی پشتیبان ناموفق بود.") from exc
    return package_path


def _check_sqlite(path: Path) -> None:
    try:
        connection = sqlite3.connect(str(path), timeout=30)
        try:
            result = connection.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise BackupError("بررسی سلامت دیتابیس SQLite ناموفق بود.")
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"django_migrations", "auth_user"}.issubset(tables):
                raise BackupError("فایل انتخاب‌شده دیتابیس معتبر همین پروژه نیست.")
        finally:
            connection.close()
    except sqlite3.DatabaseError as exc:
        raise BackupError("فایل دیتابیس خراب یا غیرقابل‌خواندن است.") from exc


def _create_sqlite_snapshot(source_path: Path, destination_path: Path) -> None:
    if not source_path.is_file() or source_path.is_symlink():
        raise BackupError("دیتابیس فعال در مسیر مورد انتظار پیدا نشد.")
    source = None
    destination = None
    try:
        source = sqlite3.connect(str(source_path), timeout=30)
        destination = sqlite3.connect(str(destination_path), timeout=30)
        source.backup(destination, pages=256, sleep=0.1)
        destination.commit()
    except sqlite3.DatabaseError as exc:
        raise BackupError("تهیه نسخه مستقل از دیتابیس ناموفق بود.") from exc
    finally:
        if destination is not None:
            destination.close()
        if source is not None:
            source.close()
    _check_sqlite(destination_path)


def _iter_media_files(media_root: Path):
    media_root.mkdir(mode=0o750, parents=True, exist_ok=True)
    if media_root.is_symlink():
        raise BackupError("مسیر رسانه محلی نباید پیوند نمادین باشد.")
    for current, directories, filenames in os.walk(media_root, topdown=True, followlinks=False):
        current_path = Path(current)
        directories.sort()
        filenames.sort()
        for directory in directories:
            if (current_path / directory).is_symlink():
                raise BackupError("پوشه رسانه شامل پیوند نمادین غیرمجاز است.")
        for filename in filenames:
            path = current_path / filename
            if path.is_symlink() or not path.is_file():
                raise BackupError("پوشه رسانه شامل فایل غیرعادی یا پیوند نمادین است.")
            yield path


def _write_archive_member(archive: zipfile.ZipFile, source: Path, member_name: str):
    digest = hashlib.sha256()
    byte_count = 0
    before = source.stat()
    descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise BackupError("یکی از فایل‌های رسانه، فایل عادی نیست.")
        with os.fdopen(descriptor, "rb", closefd=False) as input_stream:
            with archive.open(member_name, "w") as output_stream:
                while chunk := input_stream.read(CHUNK_SIZE):
                    output_stream.write(chunk)
                    digest.update(chunk)
                    byte_count += len(chunk)
        after = source.stat()
        if (
            byte_count != before.st_size
            or after.st_size != before.st_size
            or after.st_mtime_ns != before.st_mtime_ns
            or opened.st_ino != before.st_ino
        ):
            raise BackupError("یکی از فایل‌ها حین تهیه پشتیبان تغییر کرده است؛ دوباره تلاش کنید.")
    finally:
        os.close(descriptor)
    return {"path": member_name, "size": byte_count, "sha256": digest.hexdigest()}


def _build_zip(snapshot_path: Path, zip_path: Path) -> dict:
    _, database_size = _sha256_file(snapshot_path)
    if database_size > MAX_FILE_BYTES:
        raise BackupError("حجم فایل دیتابیس از سقف مجاز هر فایل بیشتر است.")
    if database_size > max_uncompressed_bytes():
        raise BackupError("حجم بازشده دیتابیس از سقف مجاز نسخه پشتیبان بیشتر است.")

    media_root = Path(settings.MEDIA_ROOT).resolve()
    media_records = []
    media_total = 0
    total_uncompressed = database_size

    try:
        with zipfile.ZipFile(
            zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            database_record = _write_archive_member(
                archive, snapshot_path, "database/db.sqlite3"
            )
            for media_file in _iter_media_files(media_root):
                if len(media_records) >= MAX_ARCHIVE_MEMBERS - 2:
                    raise BackupError("تعداد فایل‌های رسانه از حد مجاز بیشتر است.")
                source_size = media_file.stat().st_size
                if source_size > MAX_FILE_BYTES:
                    raise BackupError("حجم یکی از فایل‌های رسانه از سقف مجاز هر فایل بیشتر است.")
                if total_uncompressed + source_size > max_uncompressed_bytes():
                    raise BackupError("حجم بازشده دیتابیس و رسانه‌ها از سقف مجاز بیشتر است.")

                relative = media_file.relative_to(media_root).as_posix()
                record = _write_archive_member(archive, media_file, "media/" + relative)
                if record["size"] != source_size:
                    raise BackupError("اندازه یکی از فایل‌های رسانه حین تهیه پشتیبان تغییر کرده است.")
                media_records.append(record)
                media_total += record["size"]
                total_uncompressed += record["size"]

            manifest = {
                "format": FORMAT_NAME,
                "version": FORMAT_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "database": database_record,
                "media": {
                    "file_count": len(media_records),
                    "total_bytes": media_total,
                    "files": media_records,
                },
            }
            manifest_bytes = json.dumps(
                manifest, ensure_ascii=False, sort_keys=True
            ).encode("utf-8")
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                raise BackupError("فهرست داخلی فایل‌های پشتیبان از سقف مجاز بیشتر است.")
            if total_uncompressed + len(manifest_bytes) > max_uncompressed_bytes():
                raise BackupError("حجم نهایی بازشده نسخه پشتیبان از سقف مجاز بیشتر است.")
            archive.writestr("manifest.json", manifest_bytes)
    except (OSError, zipfile.BadZipFile) as exc:
        raise BackupError("ساخت آرشیو پشتیبان ناموفق بود.") from exc

    if zip_path.stat().st_size > max_backup_bytes():
        raise BackupError("حجم فایل فشرده پشتیبان از سقف مجاز دانلود/آپلود بیشتر است.")
    with zipfile.ZipFile(zip_path, "r") as archive:
        corrupt_member = archive.testzip()
        if corrupt_member:
            raise BackupError("آرشیو تولیدشده در بررسی سلامت خطا دارد.")
    return {
        "created_at": manifest["created_at"],
        "database_size": database_size,
        "media_file_count": len(media_records),
        "media_total_bytes": media_total,
        "archive_size": zip_path.stat().st_size,
        "uncompressed_size": total_uncompressed + len(manifest_bytes),
    }


def _derive_key(password: str, salt: bytes) -> bytes:
    validate_password(password)
    try:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=32,
            maxmem=64 * 1024 * 1024,
        )
    except (ValueError, MemoryError) as exc:
        raise BackupError("امکان ایجاد کلید رمزگذاری در این سرویس وجود ندارد.") from exc


def encrypt_file(source_path: Path, destination_path: Path, password: str) -> None:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    header = {
        "version": FORMAT_VERSION,
        "cipher": "AES-256-GCM",
        "kdf": "scrypt",
        "scrypt_n": SCRYPT_N,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    length_bytes = len(header_bytes).to_bytes(4, "big")
    associated_data = MAGIC + length_bytes + header_bytes
    encryptor = Cipher(
        algorithms.AES(_derive_key(password, salt)), modes.GCM(nonce)
    ).encryptor()
    encryptor.authenticate_additional_data(associated_data)

    with source_path.open("rb") as source, destination_path.open("xb") as destination:
        destination.write(associated_data)
        while chunk := source.read(CHUNK_SIZE):
            destination.write(encryptor.update(chunk))
        destination.write(encryptor.finalize())
        destination.write(encryptor.tag)
        destination.flush()
        os.fsync(destination.fileno())
    try:
        destination_path.chmod(0o600)
    except OSError:
        pass


def decrypt_file(source_path: Path, destination_path: Path, password: str) -> None:
    validate_password(password)
    total_size = source_path.stat().st_size
    if total_size > max_backup_bytes() or total_size < len(MAGIC) + 4 + 16:
        raise BackupError("اندازه فایل پشتیبان معتبر نیست.")

    try:
        with source_path.open("rb") as source:
            if source.read(len(MAGIC)) != MAGIC:
                raise BackupError("این فایل، نسخه پشتیبان معتبر پروژه نیست.")
            length_bytes = source.read(4)
            if len(length_bytes) != 4:
                raise BackupError("سرآیند فایل پشتیبان ناقص است.")
            header_length = int.from_bytes(length_bytes, "big")
            if not 1 <= header_length <= MAX_HEADER_BYTES:
                raise BackupError("ساختار رمزگذاری فایل پشتیبان معتبر نیست.")
            header_bytes = source.read(header_length)
            if len(header_bytes) != header_length:
                raise BackupError("سرآیند فایل پشتیبان ناقص است.")
            header = json.loads(header_bytes.decode("utf-8"))
            if not isinstance(header, dict) or (
                header.get("version") != FORMAT_VERSION
                or header.get("cipher") != "AES-256-GCM"
                or header.get("kdf") != "scrypt"
                or header.get("scrypt_n") != SCRYPT_N
                or header.get("scrypt_r") != SCRYPT_R
                or header.get("scrypt_p") != SCRYPT_P
            ):
                raise BackupError("نسخه یا الگوریتم رمزگذاری این فایل پشتیبانی نمی‌شود.")
            salt = base64.b64decode(header["salt"], validate=True)
            nonce = base64.b64decode(header["nonce"], validate=True)
            if len(salt) != 16 or len(nonce) != 12:
                raise BackupError("پارامترهای رمزگذاری فایل معتبر نیستند.")

            prefix = MAGIC + length_bytes + header_bytes
            ciphertext_length = total_size - len(prefix) - 16
            if ciphertext_length <= 0:
                raise BackupError("محتوای فایل پشتیبان خالی یا ناقص است.")
            source.seek(-16, os.SEEK_END)
            tag = source.read(16)
            source.seek(len(prefix))
            if len(tag) != 16:
                raise BackupError("برچسب اصالت فایل پشتیبان ناقص است.")

            decryptor = Cipher(
                algorithms.AES(_derive_key(password, salt)),
                modes.GCM(nonce, tag),
            ).decryptor()
            decryptor.authenticate_additional_data(prefix)

            with destination_path.open("xb") as destination:
                remaining = ciphertext_length
                while remaining:
                    chunk = source.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        raise BackupError("داده رمزگذاری‌شده ناقص است.")
                    remaining -= len(chunk)
                    destination.write(decryptor.update(chunk))
                destination.write(decryptor.finalize())
                destination.flush()
                os.fsync(destination.fileno())
    except InvalidTag as exc:
        destination_path.unlink(missing_ok=True)
        raise BackupError("رمز عبور اشتباه است یا فایل پشتیبان دستکاری شده است.") from exc
    except BackupError:
        destination_path.unlink(missing_ok=True)
        raise
    except (KeyError, ValueError, UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        destination_path.unlink(missing_ok=True)
        raise BackupError("خواندن فایل رمزگذاری‌شده ناموفق بود.") from exc

    try:
        destination_path.chmod(0o600)
    except OSError:
        pass


def create_encrypted_backup(password: str) -> tuple[Path, Path, dict]:
    validate_password(password)
    workspace = Path(tempfile.mkdtemp(prefix="realestate-backup-", dir=_work_root()))
    try:
        workspace.chmod(0o700)
    except OSError:
        pass
    database_path = Path(settings.DATABASES["default"]["NAME"]).resolve()
    snapshot_path = workspace / "snapshot.sqlite3"
    zip_path = workspace / "backup.zip"
    encrypted_path = workspace / "realestate-backup.rebackup"
    inventory_path = workspace / "arvan-object-inventory.txt"
    try:
        _create_sqlite_snapshot(database_path, snapshot_path)
        summary = _build_zip(snapshot_path, zip_path)
        inventory_text, inventory_references, inventory_unique_keys = (
            build_arvan_inventory_text(snapshot_path)
        )
        inventory_path.write_text(inventory_text, encoding="utf-8")
        try:
            inventory_path.chmod(0o600)
        except OSError:
            pass
        encrypt_file(zip_path, encrypted_path, password)
        encrypted_size = encrypted_path.stat().st_size
        if encrypted_size > max_backup_bytes():
            raise BackupError("حجم فایل رمزگذاری‌شده از سقف مجاز آپلود/بازیابی بیشتر است.")
        summary["encrypted_size"] = encrypted_size
        summary["arvan_inventory_references"] = inventory_references
        summary["arvan_inventory_unique_keys"] = inventory_unique_keys
        return encrypted_path, workspace, summary
    except Exception:
        shutil.rmtree(workspace, ignore_errors=True)
        raise
    finally:
        snapshot_path.unlink(missing_ok=True)
        zip_path.unlink(missing_ok=True)


def _validate_member_name(name: str) -> PurePosixPath:
    if not name or "\\" in name:
        raise BackupError("مسیر یکی از فایل‌های داخل پشتیبان معتبر نیست.")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BackupError("مسیر غیرمجاز داخل فایل پشتیبان شناسایی شد.")
    if path.as_posix() != name:
        raise BackupError("قالب مسیر یکی از فایل‌های پشتیبان معتبر نیست.")
    return path


def _validate_manifest(manifest: dict, infos: list[zipfile.ZipInfo]) -> dict:
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT_NAME
        or manifest.get("version") != FORMAT_VERSION
    ):
        raise BackupError("این فایل پشتیبان متعلق به قالب معتبر همین پروژه نیست.")

    database = manifest.get("database")
    media = manifest.get("media")
    if not isinstance(database, dict) or not isinstance(media, dict):
        raise BackupError("فهرست اطلاعات پشتیبان ناقص است.")
    media_records = media.get("files")
    if not isinstance(media_records, list):
        raise BackupError("فهرست رسانه‌های پشتیبان معتبر نیست.")
    if media.get("file_count") != len(media_records):
        raise BackupError("تعداد فایل‌های رسانه با فهرست پشتیبان مطابقت ندارد.")
    records = [database, *media_records]

    expected_names = {"manifest.json"}
    seen = set()
    total_size = 0
    for record in records:
        if not isinstance(record, dict):
            raise BackupError("یکی از رکوردهای فایل پشتیبان معتبر نیست.")
        name = record.get("path")
        path = _validate_member_name(name)
        if name in seen:
            raise BackupError("نام تکراری در فایل پشتیبان وجود دارد.")
        seen.add(name)
        if name == "database/db.sqlite3":
            pass
        elif name.startswith("media/") and len(path.parts) >= 2:
            pass
        else:
            raise BackupError("فایل خارج از محدوده دیتابیس و رسانه در پشتیبان وجود دارد.")
        size = record.get("size")
        digest = record.get("sha256")
        if not isinstance(size, int) or size < 0 or size > MAX_FILE_BYTES:
            raise BackupError("اندازه یکی از فایل‌های پشتیبان معتبر نیست.")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest.lower())
        ):
            raise BackupError("هش یکی از فایل‌های پشتیبان معتبر نیست.")
        total_size += size
        if total_size > max_uncompressed_bytes():
            raise BackupError("حجم بازشده پشتیبان از حد مجاز بیشتر است.")
        expected_names.add(name)

    if database.get("path") != "database/db.sqlite3":
        raise BackupError("مسیر دیتابیس در پشتیبان معتبر نیست.")
    if media.get("total_bytes") != sum(item["size"] for item in media_records):
        raise BackupError("حجم فایل‌های رسانه با فهرست پشتیبان مطابقت ندارد.")

    info_by_name = {}
    for info in infos:
        if info.is_dir():
            raise BackupError("پوشه‌های مستقل در آرشیو پشتیبان مجاز نیستند.")
        name = info.filename
        _validate_member_name(name)
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode) or info.flag_bits & 0x1:
            raise BackupError("پیوند نمادین یا فایل رمزگذاری‌شده داخل ZIP مجاز نیست.")
        if name in info_by_name:
            raise BackupError("فایل تکراری در آرشیو پشتیبان وجود دارد.")
        if info.file_size > MAX_FILE_BYTES or info.file_size > max_uncompressed_bytes():
            raise BackupError("یکی از فایل‌های آرشیو بیش از حد مجاز است.")
        if info.file_size and not info.compress_size:
            raise BackupError("ساختار فشرده‌سازی آرشیو معتبر نیست.")
        if info.compress_size and info.file_size / info.compress_size > 1000:
            raise BackupError("نسبت فشرده‌سازی غیرعادی در آرشیو شناسایی شد.")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise BackupError("روش فشرده‌سازی آرشیو پشتیبانی نمی‌شود.")
        info_by_name[name] = info

    if set(info_by_name) != expected_names:
        raise BackupError("محتوای آرشیو با فهرست manifest مطابقت ندارد.")

    manifest_info = info_by_name["manifest.json"]
    if manifest_info.file_size > MAX_MANIFEST_BYTES:
        raise BackupError("فهرست manifest از سقف مجاز بیشتر است.")
    if total_size + manifest_info.file_size > max_uncompressed_bytes():
        raise BackupError("حجم کل بازشده فایل‌ها و manifest از سقف مجاز بیشتر است.")

    manifest_records = {item["path"]: item["size"] for item in records}
    for name, expected_size in manifest_records.items():
        if info_by_name[name].file_size != expected_size:
            raise BackupError("اندازه ثبت‌شده فایل با ساختار ZIP مطابقت ندارد.")

    return {
        "database": database,
        "media_files": media_records,
        "media_total_bytes": media["total_bytes"],
        "info_by_name": info_by_name,
    }


def extract_and_validate_backup(zip_path: Path, destination: Path) -> dict:
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(mode=0o700, parents=True)
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_MEMBERS:
                raise BackupError("تعداد فایل‌های آرشیو از حد مجاز بیشتر است.")
            manifest_info = next(
                (item for item in infos if item.filename == "manifest.json"), None
            )
            if manifest_info is None or manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise BackupError("فهرست manifest معتبر یا قابل‌خواندن نیست.")
            manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
            validated = _validate_manifest(manifest, infos)

            records = [validated["database"], *validated["media_files"]]
            for record in records:
                name = record["path"]
                target_parts = _validate_member_name(name)
                target_path = destination.joinpath(*target_parts.parts)
                if not target_path.resolve().is_relative_to(destination.resolve()):
                    raise BackupError("مسیر استخراج فایل از محدوده مجاز خارج می‌شود.")
                target_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                digest = hashlib.sha256()
                byte_count = 0
                with archive.open(validated["info_by_name"][name], "r") as source:
                    with target_path.open("xb") as output:
                        while chunk := source.read(CHUNK_SIZE):
                            byte_count += len(chunk)
                            if byte_count > record["size"]:
                                raise BackupError("اندازه فایل استخراج‌شده با manifest مطابقت ندارد.")
                            digest.update(chunk)
                            output.write(chunk)
                if byte_count != record["size"] or digest.hexdigest() != record["sha256"]:
                    raise BackupError("هش یا اندازه یکی از فایل‌های پشتیبان صحیح نیست.")
                try:
                    target_path.chmod(0o600)
                except OSError:
                    pass

        database_path = destination / "database" / "db.sqlite3"
        _check_sqlite(database_path)
        media_path = destination / "media"
        media_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return {
            "created_at": manifest.get("created_at", ""),
            "database_size": validated["database"]["size"],
            "media_file_count": len(validated["media_files"]),
            "media_total_bytes": validated["media_total_bytes"],
        }
    except (zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError, KeyError) as exc:
        shutil.rmtree(destination, ignore_errors=True)
        raise BackupError("آرشیو پشتیبان خراب یا ناقص است.") from exc
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise



def _migrate_staged_database(database_path: Path) -> None:
    """Upgrade a verified backup copy to the schema supported by this code release.

    Existing historical data migrations do not all specify a database alias. Run
    them with the default alias temporarily pointed at the staged copy. The caller
    must keep the site in maintenance mode for this operation.
    """
    from django.core.management import call_command
    from django.db.migrations.exceptions import InconsistentMigrationHistory
    from django.db.migrations.loader import MigrationLoader

    connection = connections["default"]
    original_settings = connection.settings_dict.copy()
    staged_settings = original_settings.copy()
    staged_settings["NAME"] = str(database_path)

    def unknown_applied_migrations(loader: MigrationLoader) -> list[tuple[str, str]]:
        known_migrations = set(loader.disk_migrations)
        known_migrations.update(
            replaced
            for migration in loader.disk_migrations.values()
            for replaced in migration.replaces
        )
        return sorted(set(loader.applied_migrations) - known_migrations)

    def check_history(loader: MigrationLoader, db_connection) -> None:
        unknown = unknown_applied_migrations(loader)
        if unknown:
            raise BackupError(
                "این نسخه پشتیبان با نسخه‌ای جدیدتر از کد فعلی تهیه شده است؛ "
                "برای جلوگیری از تنزل ساختار دیتابیس، بازیابی متوقف شد."
            )
        try:
            loader.check_consistent_history(db_connection)
        except InconsistentMigrationHistory as exc:
            raise BackupError(
                "تاریخچه مایگریشن‌های دیتابیس پشتیبان ناسازگار است؛ "
                "بازیابی بدون تغییر اطلاعات فعلی متوقف شد."
            ) from exc

    try:
        # The site is already in maintenance mode, so no request can use the
        # default connection while it is temporarily directed to this copy.
        connections.close_all()
        connection.settings_dict.clear()
        connection.settings_dict.update(staged_settings)

        loader = MigrationLoader(connection)
        check_history(loader, connection)

        # The command also emits post_migrate signals (for example, permission
        # and content-type synchronization), matching a normal Django deploy.
        call_command(
            "migrate",
            database="default",
            interactive=False,
            verbosity=0,
        )

        connections.close_all()
        loader = MigrationLoader(connection)
        check_history(loader, connection)
        pending = set(loader.graph.leaf_nodes()) - set(loader.applied_migrations)
        if pending:
            raise BackupError(
                "تمام مایگریشن‌های نسخه فعلی روی دیتابیس پشتیبان اجرا نشدند؛ "
                "دیتابیس زنده جایگزین نشده است."
            )
        _check_sqlite(database_path)
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(
            "ارتقای ساختار دیتابیس نسخه پشتیبان ناموفق بود؛ "
            "دیتابیس و فایل‌های فعلی سایت تغییر نکرده‌اند."
        ) from exc
    finally:
        try:
            connections.close_all()
        finally:
            connection.settings_dict.clear()
            connection.settings_dict.update(original_settings)



def _safe_root_paths():
    root = Path(settings.PERSISTENT_ROOT).resolve()
    raw_database_path = Path(settings.DATABASES["default"]["NAME"])
    raw_media_path = Path(settings.MEDIA_ROOT)
    if raw_database_path.is_symlink() or raw_media_path.is_symlink():
        raise BackupError("مسیر دیتابیس یا رسانه نباید پیوند نمادین باشد.")
    database_path = raw_database_path.resolve()
    media_path = raw_media_path.resolve()
    if not database_path.is_relative_to(root) or not media_path.is_relative_to(root):
        raise BackupError("مسیر دیتابیس یا رسانه خارج از Permanent Root است؛ بازیابی متوقف شد.")
    root.mkdir(mode=0o750, parents=True, exist_ok=True)
    return root, database_path, media_path


def _journal_path(root: Path) -> Path:
    return root / ".realestate-restore-journal.json"


def _write_journal(path: Path, payload: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(0o600)
    os.replace(temporary, path)


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def recover_interrupted_restore() -> None:
    root, database_path, media_path = _safe_root_paths()
    journal_path = _journal_path(root)
    if not journal_path.is_file():
        return
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        rollback_name = journal["rollback_dir"]
        stage_name = journal["stage_dir"]
        if not rollback_name.startswith(".realestate-restore-rollback-"):
            raise BackupError("شناسه پوشه بازگشت از پشتیبان معتبر نیست.")
        if not stage_name.startswith(".realestate-restore-stage-"):
            raise BackupError("شناسه پوشه موقت بازیابی معتبر نیست.")
        rollback = (root / rollback_name).resolve()
        stage = (root / stage_name).resolve()
        if rollback.parent != root or stage.parent != root:
            raise BackupError("مسیر بازیابی خارج از محدوده مجاز است.")

        if journal.get("status") != "committed":
            connections.close_all()
            old_database = rollback / "database.sqlite3"
            if old_database.exists():
                database_path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
                database_path.unlink(missing_ok=True)
                os.replace(old_database, database_path)

            for sidecar in ("db.sqlite3-wal", "db.sqlite3-shm"):
                old_sidecar = rollback / sidecar
                live_sidecar = database_path.with_name(sidecar)
                if old_sidecar.exists():
                    live_sidecar.unlink(missing_ok=True)
                    os.replace(old_sidecar, live_sidecar)

            if journal.get("old_media_exists"):
                old_media = rollback / "media"
                if old_media.exists():
                    _remove_path(media_path)
                    media_path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
                    os.replace(old_media, media_path)
            else:
                _remove_path(media_path)

            if not database_path.is_file():
                raise BackupError("بازگردانی دیتابیس قبلی کامل نشد.")
            _check_sqlite(database_path)

        shutil.rmtree(rollback, ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)
        journal_path.unlink(missing_ok=True)
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(
            "بازیابی اضطراری نسخه قبلی کامل نشد؛ سایت در حالت تعمیرات باقی می‌ماند."
        ) from exc


@contextmanager
def restore_file_lock():
    import fcntl

    lock_path = Path(tempfile.gettempdir()) / "realestate-restore.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    stream = os.fdopen(descriptor, "a+")
    try:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError("عملیات بازیابی دیگری در حال اجرا است.") from exc
        yield
    finally:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()


def apply_restore(verified_directory: Path) -> None:
    root, database_path, media_path = _safe_root_paths()
    source_database = verified_directory / "database" / "db.sqlite3"
    source_media = verified_directory / "media"
    if not source_database.is_file() or not source_media.is_dir():
        raise BackupError("نسخه پشتیبان تأییدشده ناقص است.")
    _check_sqlite(source_database)

    identifier = uuid.uuid4().hex
    stage = root / f".realestate-restore-stage-{identifier}"
    rollback = root / f".realestate-restore-rollback-{identifier}"
    journal_path = _journal_path(root)
    if journal_path.exists():
        raise BackupError("یک عملیات بازیابی ناتمام وجود دارد؛ ابتدا باید بازیابی اضطراری انجام شود.")

    stage_database = stage / "database" / "db.sqlite3"
    stage_media = stage / "media"
    rollback_database = rollback / "database.sqlite3"
    stage.mkdir(mode=0o700)
    rollback.mkdir(mode=0o700)
    try:
        stage_database.parent.mkdir(mode=0o700, parents=True)
        shutil.copy2(source_database, stage_database)
        shutil.copytree(source_media, stage_media, symlinks=False)
        _check_sqlite(stage_database)

    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(rollback, ignore_errors=True)
        raise

    from .backup_middleware import start_maintenance, stop_maintenance

    maintenance_started = False
    journal_written = False
    try:
        with restore_file_lock():
            start_maintenance(timeout=30)
            maintenance_started = True

            # Upgrade the staged copy while all site requests are blocked. This
            # is required because some historical RunPython migrations use the
            # default database alias rather than schema_editor.connection.alias.
            _migrate_staged_database(stage_database)
            _check_sqlite(stage_database)

            connections.close_all()
            try:
                current = sqlite3.connect(str(database_path), timeout=30)
                try:
                    current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    current.execute("PRAGMA journal_mode=DELETE")
                finally:
                    current.close()
            except sqlite3.DatabaseError:
                pass
            connections.close_all()

            journal = {
                "version": 1,
                "status": "in_progress",
                "rollback_dir": rollback.name,
                "stage_dir": stage.name,
                "old_media_exists": media_path.exists(),
            }
            _write_journal(journal_path, journal)
            journal_written = True

            database_path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
            if database_path.exists():
                os.replace(database_path, rollback_database)
            for sidecar in ("db.sqlite3-wal", "db.sqlite3-shm"):
                live_sidecar = database_path.with_name(sidecar)
                if live_sidecar.exists():
                    os.replace(live_sidecar, rollback / sidecar)
            _write_journal(journal_path, journal)

            if media_path.exists():
                os.replace(media_path, rollback / "media")
            _write_journal(journal_path, journal)

            os.replace(stage_database, database_path)
            _write_journal(journal_path, journal)
            os.replace(stage_media, media_path)
            _write_journal(journal_path, journal)

            connections.close_all()
            _check_sqlite(database_path)
            if not media_path.is_dir():
                raise BackupError("پوشه رسانه پس از بازیابی در دسترس نیست.")

            journal["status"] = "committed"
            _write_journal(journal_path, journal)
            shutil.rmtree(rollback, ignore_errors=True)
            shutil.rmtree(stage, ignore_errors=True)
            journal_path.unlink(missing_ok=True)
            connections.close_all()
            stop_maintenance()
            maintenance_started = False
    except Exception as exc:
        if journal_written:
            try:
                connections.close_all()
                recover_interrupted_restore()
                connections.close_all()
                if maintenance_started:
                    stop_maintenance()
                    maintenance_started = False
            except Exception as rollback_exc:
                raise BackupError(
                    "بازیابی با خطا متوقف شد و بازگشت خودکار کامل نشد؛ سایت در حالت تعمیرات باقی می‌ماند."
                ) from rollback_exc
        else:
            shutil.rmtree(stage, ignore_errors=True)
            shutil.rmtree(rollback, ignore_errors=True)
            if maintenance_started:
                stop_maintenance()
                maintenance_started = False
        if isinstance(exc, BackupError):
            raise
        raise BackupError(
            "عملیات بازیابی ناموفق بود؛ نسخه قبلی بررسی و در صورت نیاز بازگردانی شد."
        ) from exc
