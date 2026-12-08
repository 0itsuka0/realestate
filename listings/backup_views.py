"""Owner-only views for encrypted local backups and verified restores."""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from django.contrib import messages
from django.http import FileResponse, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .admin_site import admin_site
from .backup_service import (
    BackupError,
    DEFAULT_UPLOAD_CHUNK_SIZE,
    apply_restore,
    cleanup_workspace,
    create_backup_download_package,
    create_encrypted_backup,
    decrypt_file,
    extract_and_validate_backup,
    max_backup_bytes,
    new_workspace,
    validate_password,
    workspace_for,
)

SESSION_KEY = "_realestate_backup_upload"
UPLOAD_TTL_SECONDS = 60 * 60
DOWNLOAD_RESULT_COOKIE = "backup_download_result"
logger = logging.getLogger(__name__)


def _owner_only(request):
    return bool(
        request.user.is_authenticated
        and request.user.is_active
        and request.user.is_superuser
    )


def _json_error(message: str, status: int = 400):
    return JsonResponse({"ok": False, "error": message}, status=status)


def _set_download_result_cookie(response, request, download_id, success, message):
    """Expose the result of an iframe-targeted backup download to its parent page."""
    try:
        normalized_id = str(uuid.UUID(str(download_id)))
    except (ValueError, TypeError, AttributeError):
        return response

    result = "success" if success else "error"
    response.set_cookie(
        DOWNLOAD_RESULT_COOKIE,
        f"{normalized_id}|{result}|{quote(message, safe='')}",
        max_age=1800,
        path="/admin/backup-restore/",
        secure=request.is_secure(),
        httponly=False,
        samesite="Lax",
    )
    return response


def _download_error(request, download_id, message, status=400):
    messages.error(request, message)
    context = admin_site.each_context(request)
    context["title"] = "پشتیبان‌گیری و بازیابی"
    response = render(request, "admin/backup_restore.html", context, status=status)
    return _set_download_result_cookie(
        response, request, download_id, False, message
    )


def _upload_state(request):
    state = request.session.get(SESSION_KEY)
    if not isinstance(state, dict):
        return None
    try:
        uuid.UUID(state.get("id", ""))
        if time.time() - float(state.get("created_at", 0)) > UPLOAD_TTL_SECONDS:
            cleanup_workspace(state["id"])
            request.session.pop(SESSION_KEY, None)
            request.session.modified = True
            return None
    except (ValueError, TypeError, KeyError):
        request.session.pop(SESSION_KEY, None)
        request.session.modified = True
        return None
    return state


@never_cache
def backup_center(request):
    if not _owner_only(request):
        return HttpResponseForbidden("دسترسی فقط برای مالک سامانه مجاز است.")
    context = admin_site.each_context(request)
    context["title"] = "پشتیبان‌گیری و بازیابی"
    return render(request, "admin/backup_restore.html", context)


@require_POST
@never_cache
def download_backup(request):
    download_id = request.POST.get("download_id", "")
    if not _owner_only(request):
        response = HttpResponseForbidden("دسترسی فقط برای مالک سامانه مجاز است.")
        return _set_download_result_cookie(
            response, request, download_id, False, "دسترسی فقط برای مالک سامانه مجاز است."
        )

    password = request.POST.get("password", "")
    confirmation = request.POST.get("password_confirm", "")
    if password != confirmation:
        return _download_error(
            request,
            download_id,
            "تکرار رمز عبور با مقدار اصلی یکسان نیست.",
        )
    try:
        encrypted_path, workspace, summary = create_encrypted_backup(password)
    except BackupError as exc:
        return _download_error(request, download_id, str(exc))
    except Exception:
        logger.exception("Unexpected error while creating an encrypted backup.")
        return _download_error(
            request,
            download_id,
            "تهیه نسخه پشتیبان به دلیل خطای داخلی ناموفق بود.",
            status=500,
        )

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup_filename = f"realestate-backup-{timestamp}.rebackup"
    inventory_filename = f"realestate-backup-{timestamp}-arvan-files.txt"
    package_path = workspace / "realestate-backup-package.zip"
    try:
        create_backup_download_package(
            encrypted_path,
            workspace / "arvan-object-inventory.txt",
            package_path,
            backup_filename,
            inventory_filename,
        )
    except BackupError as exc:
        shutil.rmtree(workspace, ignore_errors=True)
        return _download_error(request, download_id, str(exc), status=500)
    except Exception:
        shutil.rmtree(workspace, ignore_errors=True)
        logger.exception("Unexpected error while packaging an encrypted backup.")
        return _download_error(
            request,
            download_id,
            "ساخت بسته دانلود نسخه پشتیبان ناموفق بود.",
            status=500,
        )

    response = FileResponse(
        package_path.open("rb"),
        as_attachment=True,
        filename=f"realestate-backup-package-{timestamp}.zip",
        content_type="application/zip",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Backup-Database-Bytes"] = str(summary["database_size"])
    response["X-Backup-Arvan-Object-References"] = str(
        summary["arvan_inventory_references"]
    )
    response._resource_closers.append(
        lambda: shutil.rmtree(workspace, ignore_errors=True)
    )
    return _set_download_result_cookie(
        response,
        request,
        download_id,
        True,
        "بسته پشتیبان آماده شد و دانلود آن آغاز شده است.",
    )

@require_POST
@never_cache
def upload_start(request):
    if not _owner_only(request):
        return _json_error("دسترسی فقط برای مالک سامانه مجاز است.", 403)
    filename = request.POST.get("filename", "")
    try:
        size = int(request.POST.get("size", "0"))
    except (TypeError, ValueError):
        return _json_error("اندازه فایل معتبر نیست.")
    if not filename.lower().endswith(".rebackup"):
        return _json_error("فقط فایل پشتیبان با پسوند .rebackup پذیرفته می‌شود.")
    if size <= 0 or size > max_backup_bytes():
        return _json_error("اندازه فایل پشتیبان خالی یا بیش از حد مجاز است.")

    previous = _upload_state(request)
    if previous:
        cleanup_workspace(previous["id"])
    upload_id = uuid.uuid4().hex
    try:
        workspace = new_workspace(upload_id)
        upload_path = workspace / "upload.rebackup.part"
        upload_path.touch(mode=0o600, exist_ok=False)
    except OSError:
        cleanup_workspace(upload_id)
        return _json_error("ساخت فضای موقت آپلود روی سرور ناموفق بود.", 500)

    request.session[SESSION_KEY] = {
        "id": upload_id,
        "filename": Path(filename).name[:180],
        "size": size,
        "received": 0,
        "next_index": 0,
        "created_at": time.time(),
        "status": "uploading",
    }
    request.session.modified = True
    return JsonResponse(
        {"ok": True, "upload_id": upload_id, "chunk_size": DEFAULT_UPLOAD_CHUNK_SIZE}
    )


@require_POST
@never_cache
def upload_chunk(request):
    if not _owner_only(request):
        return _json_error("دسترسی فقط برای مالک سامانه مجاز است.", 403)
    state = _upload_state(request)
    upload_id = request.POST.get("upload_id", "")
    if not state or state.get("id") != upload_id or state.get("status") != "uploading":
        return _json_error("نشست آپلود معتبر یا فعال نیست.", 409)
    try:
        index = int(request.POST.get("index", "-1"))
        chunk = request.FILES["chunk"]
        workspace = workspace_for(upload_id)
        upload_path = workspace / "upload.rebackup.part"
    except (ValueError, KeyError, BackupError):
        return _json_error("قطعه ارسالی معتبر نیست.")
    if index != state["next_index"]:
        return _json_error("ترتیب قطعات آپلود معتبر نیست.", 409)
    expected_size = min(
        DEFAULT_UPLOAD_CHUNK_SIZE,
        state["size"] - state["received"],
    )
    if expected_size <= 0 or chunk.size != expected_size:
        return _json_error("اندازه قطعه با اندازه مورد انتظار مطابقت ندارد.")
    previous_size = state["received"]
    try:
        with upload_path.open("ab") as destination:
            for part in chunk.chunks(DEFAULT_UPLOAD_CHUNK_SIZE):
                destination.write(part)
            destination.flush()
        if upload_path.stat().st_size != previous_size + expected_size:
            raise OSError("chunk size mismatch")
    except OSError:
        with upload_path.open("r+b") as destination:
            destination.truncate(previous_size)
        return _json_error("ذخیره قطعه روی سرور ناموفق بود.", 500)

    state["received"] += expected_size
    state["next_index"] += 1
    request.session[SESSION_KEY] = state
    request.session.modified = True
    return JsonResponse(
        {"ok": True, "received": state["received"], "total": state["size"]}
    )


@require_POST
@never_cache
def upload_verify(request):
    if not _owner_only(request):
        return _json_error("دسترسی فقط برای مالک سامانه مجاز است.", 403)
    state = _upload_state(request)
    upload_id = request.POST.get("upload_id", "")
    if not state or state.get("id") != upload_id or state.get("status") != "uploading":
        return _json_error("نشست آپلود معتبر یا فعال نیست.", 409)
    if state["received"] != state["size"]:
        return _json_error("آپلود فایل کامل نشده است.")
    password = request.POST.get("password", "")
    workspace = None
    zip_path = None
    try:
        validate_password(password)
        workspace = workspace_for(upload_id)
        encrypted_path = workspace / "upload.rebackup.part"
        zip_path = workspace / "decrypted.zip"
        verified_path = workspace / "verified"
        if not encrypted_path.is_file() or encrypted_path.stat().st_size != state["size"]:
            return _json_error("فایل آپلودشده ناقص است.")
        decrypt_file(encrypted_path, zip_path, password)
        summary = extract_and_validate_backup(zip_path, verified_path)
        zip_path.unlink(missing_ok=True)
        encrypted_path.unlink(missing_ok=True)
    except BackupError as exc:
        if zip_path is not None:
            zip_path.unlink(missing_ok=True)
        return _json_error(str(exc), 400)
    except OSError:
        if zip_path is not None:
            zip_path.unlink(missing_ok=True)
        return _json_error("خواندن یا اعتبارسنجی فایل پشتیبان ناموفق بود.", 500)

    state["status"] = "verified"
    request.session[SESSION_KEY] = state
    request.session.modified = True
    return JsonResponse({"ok": True, "summary": summary})


@require_POST
@never_cache
def restore_apply(request):
    if not _owner_only(request):
        return _json_error("دسترسی فقط برای مالک سامانه مجاز است.", 403)
    state = _upload_state(request)
    upload_id = request.POST.get("upload_id", "")
    if not state or state.get("id") != upload_id or state.get("status") != "verified":
        return _json_error("ابتدا باید فایل پشتیبان با موفقیت اعتبارسنجی شود.", 409)
    try:
        workspace = workspace_for(upload_id)
        apply_restore(workspace / "verified")
    except BackupError as exc:
        return _json_error(str(exc), 500)
    except OSError:
        return _json_error("عملیات بازیابی به دلیل خطای فایل‌سیستم کامل نشد.", 500)

    cleanup_workspace(upload_id)
    request.session.flush()
    return JsonResponse(
        {
            "ok": True,
            "message": "بازیابی اطلاعات با موفقیت انجام شد. برای ادامه، دوباره وارد پنل مدیریت شوید.",
            "login_url": "/admin/login/",
        }
    )


@require_POST
@never_cache
def upload_abort(request):
    if not _owner_only(request):
        return _json_error("دسترسی فقط برای مالک سامانه مجاز است.", 403)
    state = _upload_state(request)
    upload_id = request.POST.get("upload_id", "")
    if state and state.get("id") == upload_id:
        cleanup_workspace(upload_id)
        request.session.pop(SESSION_KEY, None)
        request.session.modified = True
    return JsonResponse({"ok": True})
