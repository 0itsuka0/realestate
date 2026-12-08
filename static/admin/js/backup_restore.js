(() => {
    "use strict";

    const card = document.getElementById("restore-card");
    const form = document.getElementById("restore-form");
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
            showStatus("ابتدا فایل پشتیبان را انتخاب کنید.");
            return;
        }
        if (!file.name.toLowerCase().endsWith(".rebackup")) {
            showStatus("فقط فایل با پسوند .rebackup پذیرفته می‌شود.");
            return;
        }
        if (password.length < 12) {
            showStatus("رمز عبور باید حداقل ۱۲ نویسه داشته باشد.");
            return;
        }

        verifiedUploadId = null;
        report.hidden = true;
        setBusy(true);
        try {
            showStatus("در حال آماده‌سازی فضای موقت روی سرور…", 0);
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
            passwordInput.value = "";
        } catch (error) {
            showStatus(error.message || "بررسی فایل پشتیبان ناموفق بود.");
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
        try {
            const data = new FormData();
            data.append("upload_id", verifiedUploadId);
            const result = await post(card.dataset.applyUrl, data);
            showStatus(result.message || "بازیابی با موفقیت انجام شد.", 100);
            verifiedUploadId = null;
            activeUploadId = null;
            window.setTimeout(() => {
                window.location.assign(result.login_url || "/admin/login/");
            }, 1800);
        } catch (error) {
            showStatus(error.message || "بازیابی انجام نشد. وضعیت سامانه را بررسی کنید.");
            setBusy(false);
        }
    });

    window.addEventListener("beforeunload", (event) => {
        if (busy) {
            event.preventDefault();
            event.returnValue = "";
        }
    });
})();
