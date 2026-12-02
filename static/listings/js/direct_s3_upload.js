(function () {
    "use strict";

    if (window.__realEstateDirectS3UploadInitialized) return;
    window.__realEstateDirectS3UploadInitialized = true;

    var MAX_IMAGE_BYTES = 15 * 1024 * 1024;
    var MAX_VIDEO_BYTES = 50 * 1024 * 1024;
    var activeUploads = 0;
    var failedInputs = new Set();

    function getCookie(name) {
        var prefix = name + "=";
        var cookies = document.cookie ? document.cookie.split(";") : [];
        for (var index = 0; index < cookies.length; index += 1) {
            var cookie = cookies[index].trim();
            if (cookie.indexOf(prefix) === 0) {
                return decodeURIComponent(cookie.slice(prefix.length));
            }
        }
        return "";
    }

    function getTokenField(input) {
        if (!input.form || !input.name) return null;
        return input.form.elements.namedItem(input.name + "__direct_upload");
    }

    function getStatusElement(input) {
        var container = input.parentElement;
        if (!container) return null;

        var status = container.querySelector("[data-direct-upload-status]");
        if (!status) {
            status = document.createElement("span");
            status.className = "help";
            status.setAttribute("data-direct-upload-status", "true");
            status.setAttribute("role", "status");
            status.setAttribute("aria-live", "polite");
            container.appendChild(status);
        }
        return status;
    }

    function setStatus(input, message, isError) {
        var status = getStatusElement(input);
        if (!status) return;
        status.textContent = message;
        status.style.color = isError ? "#b42318" : "";
    }

    function uploadFile(input, file) {
        var tokenField = getTokenField(input);
        var uploadKind = input.getAttribute("data-upload-kind");
        var uploadUrl = input.getAttribute("data-upload-url");
        var isVideo = uploadKind === "property_video";
        var configuredLimit = Number(input.getAttribute("data-upload-max-bytes"));
        var limit = configuredLimit > 0
            ? configuredLimit
            : (isVideo ? MAX_VIDEO_BYTES : MAX_IMAGE_BYTES);

        if (!tokenField || !uploadUrl) {
            setStatus(input, "تنظیمات بارگذاری مستقیم این فیلد کامل نیست.", true);
            failedInputs.add(input);
            return;
        }

        if (file.size < 1 || file.size > limit) {
            tokenField.value = "";
            setStatus(
                input,
                isVideo
                    ? "حجم هر ویدئو حداکثر ۵۰ مگابایت است."
                    : "حجم هر تصویر حداکثر ۱۵ مگابایت است.",
                true
            );
            failedInputs.add(input);
            return;
        }

        // Do not allow an older token to be submitted after a replacement upload fails.
        tokenField.value = "";
        failedInputs.delete(input);
        activeUploads += 1;
        input.disabled = true;
        setStatus(input, "در حال آماده‌سازی بارگذاری مستقیم…", false);

        var intentRequest = new XMLHttpRequest();
        intentRequest.open("POST", uploadUrl, true);
        intentRequest.setRequestHeader("Content-Type", "application/json");
        var csrfField = input.form && input.form.elements.namedItem("csrfmiddlewaretoken");
        var csrfToken = getCookie("csrftoken") || (csrfField && csrfField.value) || "";
        if (csrfToken) intentRequest.setRequestHeader("X-CSRFToken", csrfToken);

        intentRequest.onload = function () {
            if (intentRequest.status < 200 || intentRequest.status >= 300) {
                finishFailure(input, "دریافت مجوز بارگذاری از سرور ناموفق بود.");
                return;
            }

            var intent;
            try {
                intent = JSON.parse(intentRequest.responseText);
            } catch (error) {
                finishFailure(input, "پاسخ سرور برای بارگذاری معتبر نیست.");
                return;
            }

            if (!intent.upload_url || !intent.token || !intent.upload_fields) {
                finishFailure(input, "اطلاعات لازم برای بارگذاری از سرور دریافت نشد.");
                return;
            }

            setStatus(input, "در حال ارسال مستقیم فایل به آروان…", false);
            var uploadRequest = new XMLHttpRequest();
            uploadRequest.open("POST", intent.upload_url, true);
            var formData = new FormData();
            Object.keys(intent.upload_fields).forEach(function (fieldName) {
                formData.append(fieldName, intent.upload_fields[fieldName]);
            });
            // S3-compatible form POST requires the file part to be last.
            formData.append("file", file, file.name);

            uploadRequest.upload.addEventListener("progress", function (event) {
                if (!event.lengthComputable) return;
                var percent = Math.round((event.loaded / event.total) * 100);
                setStatus(input, "در حال بارگذاری مستقیم… " + percent + "٪", false);
            });

            uploadRequest.onload = function () {
                if (uploadRequest.status < 200 || uploadRequest.status >= 300) {
                    finishFailure(input, "فضای ذخیره‌سازی آروان فایل را نپذیرفت.");
                    return;
                }
                tokenField.value = intent.token;
                input.value = "";
                failedInputs.delete(input);
                activeUploads = Math.max(0, activeUploads - 1);
                input.disabled = false;
                setStatus(input, "فایل با موفقیت در فضای آروان بارگذاری شد.", false);
            };

            uploadRequest.onerror = function () {
                finishFailure(input, "ارتباط مستقیم با آروان برقرار نشد؛ اتصال و CORS را بررسی کنید.");
            };
            uploadRequest.onabort = function () {
                finishFailure(input, "بارگذاری فایل لغو شد.");
            };
            uploadRequest.send(formData);
        };

        intentRequest.onerror = function () {
            finishFailure(input, "ارتباط با سرور برای دریافت مجوز بارگذاری ناموفق بود.");
        };
        intentRequest.send(JSON.stringify({
            kind: uploadKind,
            name: file.name,
            size: file.size
        }));

        function finishFailure(targetInput, message) {
            activeUploads = Math.max(0, activeUploads - 1);
            targetInput.disabled = false;
            targetInput.value = "";
            failedInputs.add(targetInput);
            setStatus(targetInput, message, true);
        }
    }

    // Delegation also supports additional inline rows created dynamically by Django admin.
    document.addEventListener("change", function (event) {
        var input = event.target;
        if (
            !input.matches ||
            !input.matches('input[type="file"][data-direct-upload="true"]')
        ) return;
        var file = input.files && input.files[0];
        if (file) uploadFile(input, file);
    });

    document.addEventListener("submit", function (event) {
        if (activeUploads > 0) {
            event.preventDefault();
            window.alert("بارگذاری فایل‌ها هنوز کامل نشده است. پس از پایان بارگذاری دوباره ذخیره کنید.");
            return;
        }
        if (failedInputs.size > 0) {
            event.preventDefault();
            window.alert("حداقل یک فایل بارگذاری نشده است. خطاهای کنار فیلدها را اصلاح کنید.");
        }
    }, true);
})();
