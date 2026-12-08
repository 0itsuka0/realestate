(() => {
    "use strict";

    const card = document.getElementById("restore-card");
    const form = document.getElementById("restore-form");
    const downloadForm = document.getElementById("backup-download-form");
    const notificationRegion = document.getElementById("backup-operation-notifications");
    const downloadIdInput = document.getElementById("backup-download-id");
    const downloadButton = downloadForm
        ? downloadForm.querySelector('button[type="submit"]')
        : null;
    const DOWNLOAD_RESULT_COOKIE = "backup_download_result";
    const DOWNLOAD_RESULT_PATH = "/admin/backup-restore/";
    const DOWNLOAD_RESULT_TIMEOUT_MS = 30 * 60 * 1000;

    const showNotification = (message, level = "info") => {
        if (!notificationRegion) return;

        const notification = document.createElement("div");
        notification.className = "admin-notification admin-notification--" + level;
        notification.setAttribute("role", level === "error" ? "alert" : "status");

        const icon = document.createElement("span");
        icon.className = "admin-notification__icon";
        icon.setAttribute("aria-hidden", "true");
        icon.textContent = level === "success" ? "✓" : level === "error" ? "!" : "i";

        const content = document.createElement("div");
        content.className = "admin-notification__content";
        content.textContent = message;

        notification.append(icon, content);
        notificationRegion.replaceChildren(notification);
        notificationRegion.hidden = false;
    };

    const readCookie = (name) => {
        const prefix = name + "=";
        const entry = document.cookie.split(";").map((part) => part.trim())
            .find((part) => part.startsWith(prefix));
        return entry ? decodeURIComponent(entry.slice(prefix.length)) : null;
    };

    const clearDownloadResultCookie = () => {
        const secure = window.location.protocol === "https:" ? "; Secure" : "";
        document.cookie = DOWNLOAD_RESULT_COOKIE
            + "=; Max-Age=0; Path=" + DOWNLOAD_RESULT_PATH + "; SameSite=Lax" + secure;
    };

    const createRequestId = () => {
        if (window.crypto && typeof window.crypto.randomUUID === "function") {
            return window.crypto.randomUUID();
        }
        return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (character) => {
            const random = Math.random() * 16 | 0;
            const value = character === "x" ? random : (random & 0x3 | 0x8);
            return value.toString(16);
        });
    };

    if (downloadForm && downloadIdInput && downloadButton && notificationRegion) {
        let activeDownloadId = null;
        let downloadPollTimer = null;
        let downloadTimeoutTimer = null;

        const finishDownloadNotice = (message, level) => {
            if (downloadPollTimer !== null) {
                window.clearInterval(downloadPollTimer);
                downloadPollTimer = null;
            }
            if (downloadTimeoutTimer !== null) {
                window.clearTimeout(downloadTimeoutTimer);
                downloadTimeoutTimer = null;
            }
            activeDownloadId = null;
            downloadButton.disabled = false;
            downloadIdInput.value = "";
            showNotification(message, level);
        };

        downloadForm.addEventListener("submit", () => {
            const requestId = createRequestId();
            activeDownloadId = requestId;
            downloadIdInput.value = requestId;
            downloadForm.setAttribute("target", "backup-download-frame");
            downloadButton.disabled = true;
            clearDownloadResultCookie();
            showNotification("در حال تهیه نسخه پشتیبان؛ لطفاً این صفحه را باز نگه دارید…", "info");

            if (downloadPollTimer !== null) window.clearInterval(downloadPollTimer);
            if (downloadTimeoutTimer !== null) window.clearTimeout(downloadTimeoutTimer);

            downloadPollTimer = window.setInterval(() => {
                const value = readCookie(DOWNLOAD_RESULT_COOKIE);
                if (!value || !value.startsWith(requestId + "|")) return;

                const parts = value.split("|", 3);
                clearDownloadResultCookie();
                let message = "تهیه نسخه پشتیبان ناموفق بود.";
                try {
                    message = parts[2] ? decodeURIComponent(parts[2]) : message;
                } catch (_error) {
                    // Keep the safe fallback if the cookie message is malformed.
                }
                finishDownloadNotice(
                    message,
                    parts[1] === "success" ? "success" : "error"
                );
            }, 1000);

            downloadTimeoutTimer = window.setTimeout(() => {
                if (activeDownloadId !== requestId) return;
                clearDownloadResultCookie();
                finishDownloadNotice(
                    "سرور در زمان مورد انتظار نتیجه تهیه نسخه پشتیبان را ارسال نکرد. پیش از تلاش دوباره، وضعیت عملیات را بررسی کنید.",
                    "error"
                );
            }, DOWNLOAD_RESULT_TIMEOUT_MS);
        });
    }

    if (!card || !form) return;

    const fileInput = document.getElementById("restore-file");
    const passwordInput = document.getElementById("restore-password");
    const verifyButton = document.getElementById("restore-verify");
    const confirmButton = document.getElementById("restore-confirm");
    const progress = document.getElementById("restore-progress");
    const progressBar = document.getElementById("restore-progress-bar");
    const status = document.getElementById("restore-status");
    const report = document.getElementById("restore-report");
    const csrfInput = form.querySelector('input[name="csrfmiddlewaretoken"]');
    const csrfToken = csrfInput ? csrfInput.value : "";
    const CHUNK_SIZE = 8 * 1024 * 1024;
    let verifiedUploadId = null;
    let activeUploadId = null;
    let busy = false;
    let restoreCompleted = false;

    const formatBytes = (value) => {
        const bytes = Number(value || 0);
        if (bytes < 1024) return String(bytes) + " بایت";
        const units = ["کیلوبایت", "مگابایت", "گیگابایت", "ترابایت"];
        let amount = bytes / 1024;
        let unit = 0;
        while (amount >= 1024 && unit < units.length - 1) {
            amount /= 1024;
            unit += 1;
        }
        return amount.toLocaleString("fa-IR", { maximumFractionDigits: 2 }) + " " + units[unit];
    };

    const showStatus = (message, percent = null) => {
        progress.hidden = false;
        status.textContent = message;
        if (percent !== null) {
            progressBar.style.width = String(Math.max(0, Math.min(100, percent))) + "%";
        }
    };

    const post = async (url, data) => {
        data.append("csrfmiddlewaretoken", csrfToken);
        const response = await fetch(url, {
            method: "POST",
            body: data,
            credentials: "same-origin",
            headers: { "X-CSRFToken": csrfToken },
        });
        let result;
        try {
            result = await response.json();
        } catch (_error) {
            throw new Error("پاسخ سرور قابل‌خواندن نیست (HTTP " + response.status + ").");
        }
        if (!response.ok || !result.ok) {
            throw new Error(result.error || ("درخواست ناموفق بود (HTTP " + response.status + ")."));
        }
        return result;
    };

    const setBusy = (value) => {
        busy = value;
        verifyButton.disabled = value;
        confirmButton.disabled = value;
        fileInput.disabled = value;
        passwordInput.disabled = value;
    };

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (busy) return;

        const file = fileInput.files && fileInput.files[0];
        const password = passwordInput.value;
        if (!file) {
            const message = "ابتدا فایل پشتیبان را انتخاب کنید.";
            showStatus(message);
            showNotification(message, "error");
            return;
        }
        if (!file.name.toLowerCase().endsWith(".rebackup")) {
            const message = "فقط فایل با پسوند .rebackup پذیرفته می‌شود.";
            showStatus(message);
            showNotification(message, "error");
            return;
        }
        if (password.length < 12) {
            const message = "رمز عبور باید حداقل ۱۲ نویسه داشته باشد.";
            showStatus(message);
            showNotification(message, "error");
            return;
        }

        verifiedUploadId = null;
        restoreCompleted = false;
        report.hidden = true;
        setBusy(true);
        showStatus("در حال آماده‌سازی فضای موقت روی سرور…", 0);
        showNotification("در حال بارگذاری و بررسی فایل پشتیبان…", "info");
        try {
            const startData = new FormData();
            startData.append("filename", file.name);
            startData.append("size", String(file.size));
            const started = await post(card.dataset.startUrl, startData);
            activeUploadId = started.upload_id;
            const chunkSize = Math.min(Number(started.chunk_size) || CHUNK_SIZE, CHUNK_SIZE);
            const chunkCount = Math.ceil(file.size / chunkSize);

            for (let index = 0; index < chunkCount; index += 1) {
                const begin = index * chunkSize;
                const end = Math.min(file.size, begin + chunkSize);
                const chunkData = new FormData();
                chunkData.append("upload_id", activeUploadId);
                chunkData.append("index", String(index));
                chunkData.append("chunk", file.slice(begin, end), "chunk-" + index + ".bin");
                await post(card.dataset.chunkUrl, chunkData);
                showStatus(
                    "در حال بارگذاری قطعه " + (index + 1) + " از " + chunkCount + "…",
                    (end / file.size) * 65
                );
            }

            showStatus("بارگذاری کامل شد؛ در حال رمزگشایی و بررسی سلامت فایل…", 70);
            const verifyData = new FormData();
            verifyData.append("upload_id", activeUploadId);
            verifyData.append("password", password);
            const verified = await post(card.dataset.verifyUrl, verifyData);
            verifiedUploadId = activeUploadId;
            const summary = verified.summary;

            document.getElementById("report-date").textContent = summary.created_at || "نامشخص";
            document.getElementById("report-db-size").textContent = formatBytes(summary.database_size);
            document.getElementById("report-media-count").textContent =
                Number(summary.media_file_count || 0).toLocaleString("fa-IR");
            document.getElementById("report-media-size").textContent =
                formatBytes(summary.media_total_bytes);
            report.hidden = false;
            showStatus("فایل رمزگشایی شد و تمام کنترل‌های سلامت با موفقیت انجام شدند.", 100);
            showNotification(
                "فایل پشتیبان با موفقیت بررسی شد؛ برای اعمال اطلاعات، تأیید نهایی را انجام دهید.",
                "success"
            );
            passwordInput.value = "";
        } catch (error) {
            const message = error.message || "بررسی فایل پشتیبان ناموفق بود.";
            showStatus(message);
            showNotification(message, "error");
            if (activeUploadId && !verifiedUploadId) {
                const abortData = new FormData();
                abortData.append("upload_id", activeUploadId);
                try {
                    await post(card.dataset.abortUrl, abortData);
                } catch (_abortError) {
                    // Temporary server-side workspaces expire automatically.
                }
                activeUploadId = null;
            }
        } finally {
            setBusy(false);
        }
    });

    confirmButton.addEventListener("click", async () => {
        if (!verifiedUploadId || busy) return;
        const accepted = window.confirm(
            "هشدار: اطلاعات فعلی دیتابیس و فایل‌های محلی persistent/media با نسخه انتخاب‌شده جایگزین می‌شوند. ادامه می‌دهید؟"
        );
        if (!accepted) return;

        setBusy(true);
        showStatus("در حال ورود به حالت تعمیرات و بازیابی اطلاعات؛ این صفحه را نبندید…", 100);
        showNotification("بازیابی اطلاعات آغاز شد؛ تا دریافت نتیجه از سرور این صفحه را ترک نکنید.", "info");
        try {
            const data = new FormData();
            data.append("upload_id", verifiedUploadId);
            const result = await post(card.dataset.applyUrl, data);
            const message = result.message || "بازیابی با موفقیت انجام شد. برای ادامه، دوباره وارد پنل مدیریت شوید.";
            restoreCompleted = true;
            showStatus(message, 100);
            showNotification(message, "success");
            verifiedUploadId = null;
            activeUploadId = null;
            window.setTimeout(() => {
                window.location.assign(result.login_url || "/admin/login/");
            }, 1800);
        } catch (error) {
            const message = error.message || "بازیابی انجام نشد. وضعیت سامانه را بررسی کنید.";
            showStatus(message);
            showNotification(message, "error");
            setBusy(false);
        }
    });

    window.addEventListener("beforeunload", (event) => {
        if (busy && !restoreCompleted) {
            event.preventDefault();
            event.returnValue = "";
        }
    });
})();
