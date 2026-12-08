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

    function csrfTokenFor(input) {
        var csrfField = input.form && input.form.elements.namedItem("csrfmiddlewaretoken");
        return getCookie("csrftoken") || (csrfField && csrfField.value) || "";
    }

    function finishSuccess(input, message) {
        activeUploads = Math.max(0, activeUploads - 1);
        input.disabled = false;
        setStatus(input, message, false);
    }

    function finishFailure(input, message) {
        activeUploads = Math.max(0, activeUploads - 1);
        input.disabled = false;
        input.value = "";
        failedInputs.add(input);
        setStatus(input, message, true);
    }

    function uploadImageToServer(input, file, tokenField, uploadUrl) {
        setStatus(input, "در حال ارسال تصویر به چابکان برای بهینه‌سازی…", false);
        var request = new XMLHttpRequest();
        request.open("POST", uploadUrl, true);
        var csrfToken = csrfTokenFor(input);
        if (csrfToken) request.setRequestHeader("X-CSRFToken", csrfToken);

        var formData = new FormData();
        formData.append("kind", input.getAttribute("data-upload-kind"));
        formData.append("file", file, file.name);

        request.upload.addEventListener("progress", function (event) {
            if (!event.lengthComputable) return;
            var percent = Math.round((event.loaded / event.total) * 100);
            setStatus(input, "در حال ارسال تصویر به سرور… " + percent + "٪", false);
        });

        request.onload = function () {
            if (request.status < 200 || request.status >= 300) {
                var message = "بهینه‌سازی یا ذخیرهٔ تصویر در سرور ناموفق بود.";
                try {
                    var errorPayload = JSON.parse(request.responseText);
                    if (errorPayload.error) message = errorPayload.error;
                } catch (error) {
                    // Keep the generic message when the server response is not JSON.
                }
                finishFailure(input, message);
                return;
            }

            var response;
            try {
                response = JSON.parse(request.responseText);
            } catch (error) {
                finishFailure(input, "پاسخ سرور برای تصویر معتبر نیست.");
                return;
            }
            if (!response.token) {
                finishFailure(input, "شناسهٔ تصویر بهینه‌شده از سرور دریافت نشد.");
                return;
            }

            tokenField.value = response.token;
            input.value = "";
            failedInputs.delete(input);
            if (response.deferred === true) {
                tokenField.dataset.uploadState = "staged";
                tokenField.dataset.uploadCommitUrl =
                    input.getAttribute("data-upload-commit-url") || "";
                finishSuccess(
                    input,
                    "تصویر بهینه شد؛ هنگام زدن «ذخیره» به آروان منتقل می‌شود."
                );
            } else {
                delete tokenField.dataset.uploadState;
                delete tokenField.dataset.uploadCommitUrl;
                finishSuccess(input, "نسخهٔ WebP تصویر در آروان ذخیره شد.");
            }
        };

        request.onerror = function () {
            finishFailure(input, "ارتباط با چابکان برای پردازش تصویر برقرار نشد.");
        };
        request.onabort = function () {
            finishFailure(input, "بارگذاری تصویر لغو شد.");
        };
        request.send(formData);
    }

    function uploadVideoDirectly(input, file, tokenField, uploadUrl) {
        setStatus(input, "در حال دریافت مجوز بارگذاری ویدئو…", false);
        var intentRequest = new XMLHttpRequest();
        intentRequest.open("POST", uploadUrl, true);
        intentRequest.setRequestHeader("Content-Type", "application/json");
        var csrfToken = csrfTokenFor(input);
        if (csrfToken) intentRequest.setRequestHeader("X-CSRFToken", csrfToken);

        intentRequest.onload = function () {
            if (intentRequest.status < 200 || intentRequest.status >= 300) {
                finishFailure(input, "دریافت مجوز بارگذاری ویدئو از سرور ناموفق بود.");
                return;
            }

            var intent;
            try {
                intent = JSON.parse(intentRequest.responseText);
            } catch (error) {
                finishFailure(input, "پاسخ سرور برای بارگذاری ویدئو معتبر نیست.");
                return;
            }

            if (!intent.upload_url || !intent.token || !intent.upload_fields) {
                finishFailure(input, "اطلاعات لازم برای بارگذاری ویدئو دریافت نشد.");
                return;
            }

            setStatus(input, "در حال ارسال مستقیم ویدئو به آروان…", false);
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
                setStatus(input, "در حال بارگذاری مستقیم ویدئو… " + percent + "٪", false);
            });

            uploadRequest.onload = function () {
                if (uploadRequest.status < 200 || uploadRequest.status >= 300) {
                    finishFailure(input, "فضای ذخیره‌سازی آروان ویدئو را نپذیرفت.");
                    return;
                }
                tokenField.value = intent.token;
                input.value = "";
                failedInputs.delete(input);
                finishSuccess(input, "ویدئو با موفقیت در آروان بارگذاری شد.");
            };

            uploadRequest.onerror = function () {
                finishFailure(input, "ارتباط مستقیم با آروان برقرار نشد؛ اتصال و CORS را بررسی کنید.");
            };
            uploadRequest.onabort = function () {
                finishFailure(input, "بارگذاری ویدئو لغو شد.");
            };
            uploadRequest.send(formData);
        };

        intentRequest.onerror = function () {
            finishFailure(input, "ارتباط با سرور برای دریافت مجوز بارگذاری ناموفق بود.");
        };
        intentRequest.send(JSON.stringify({
            kind: input.getAttribute("data-upload-kind"),
            name: file.name,
            size: file.size
        }));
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
            setStatus(input, "تنظیمات بارگذاری این فیلد کامل نیست.", true);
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

        // A new choice invalidates any older token before processing starts.
        tokenField.value = "";
        delete tokenField.dataset.uploadState;
        delete tokenField.dataset.uploadCommitUrl;
        failedInputs.delete(input);
        activeUploads += 1;
        input.disabled = true;

        var uploadMode = input.getAttribute("data-upload-mode");
        if (
            uploadMode === "server-image" ||
            uploadMode === "server-image-deferred"
        ) {
            uploadImageToServer(input, file, tokenField, uploadUrl);
        } else {
            uploadVideoDirectly(input, file, tokenField, uploadUrl);
        }
    }

    document.addEventListener("change", function (event) {
        var input = event.target;
        if (
            !input.matches ||
            !input.matches('input[type="file"][data-direct-upload="true"]')
        ) return;
        var file = input.files && input.files[0];
        if (file) uploadFile(input, file);
    });

    function inputForTokenField(tokenField) {
        if (!tokenField.form || !tokenField.name) return null;
        var inputName = tokenField.name.replace(/__direct_upload$/, "");
        return tokenField.form.elements.namedItem(inputName);
    }

    function commitDeferredImages(form, submitter, tokenFields) {
        var endpoint = tokenFields[0].dataset.uploadCommitUrl;
        if (
            !endpoint ||
            tokenFields.some(function (field) {
                return field.dataset.uploadCommitUrl !== endpoint;
            })
        ) {
            form.dataset.directUploadCommitInProgress = "false";
            window.alert("نشانی انتقال تصاویر آماده نیست. صفحه را تازه‌سازی و دوباره تلاش کنید.");
            return;
        }

        tokenFields.forEach(function (tokenField) {
            var input = inputForTokenField(tokenField);
            if (input) setStatus(input, "در حال انتقال تصویر بهینه‌شده به آروان…", false);
        });

        var request = new XMLHttpRequest();
        request.open("POST", endpoint, true);
        request.setRequestHeader("Content-Type", "application/json");
        var csrfField = form.elements.namedItem("csrfmiddlewaretoken");
        var csrfToken = getCookie("csrftoken") || (csrfField && csrfField.value) || "";
        if (csrfToken) request.setRequestHeader("X-CSRFToken", csrfToken);

        request.onload = function () {
            var response;
            try {
                response = JSON.parse(request.responseText);
            } catch (error) {
                response = {};
            }

            if (
                request.status < 200 ||
                request.status >= 300 ||
                !Array.isArray(response.tokens) ||
                response.tokens.length !== tokenFields.length
            ) {
                var message = response.error || "انتقال تصویرهای بهینه‌شده به آروان ناموفق بود.";
                tokenFields.forEach(function (tokenField) {
                    var input = inputForTokenField(tokenField);
                    if (input) setStatus(input, message, true);
                });
                form.dataset.directUploadCommitInProgress = "false";
                window.alert(message);
                return;
            }

            tokenFields.forEach(function (tokenField, index) {
                tokenField.value = response.tokens[index];
                delete tokenField.dataset.uploadState;
                delete tokenField.dataset.uploadCommitUrl;
                var input = inputForTokenField(tokenField);
                if (input) {
                    setStatus(input, "تصویر بهینه‌شده برای ثبت آماده است.", false);
                }
            });

            form.dataset.directUploadResume = "true";
            if (submitter && typeof form.requestSubmit === "function") {
                form.requestSubmit(submitter);
            } else if (typeof form.requestSubmit === "function") {
                form.requestSubmit();
            } else {
                delete form.dataset.directUploadCommitInProgress;
                delete form.dataset.directUploadResume;
                form.submit();
            }
        };

        request.onerror = function () {
            tokenFields.forEach(function (tokenField) {
                var input = inputForTokenField(tokenField);
                if (input) {
                    setStatus(
                        input,
                        "ارتباط با سرور برای انتقال تصویر به آروان برقرار نشد.",
                        true
                    );
                }
            });
            form.dataset.directUploadCommitInProgress = "false";
            window.alert("ارتباط با سرور برای انتقال تصویر به آروان برقرار نشد.");
        };

        request.send(JSON.stringify({
            tokens: tokenFields.map(function (tokenField) {
                return tokenField.value;
            })
        }));
    }

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form || !form.querySelectorAll) return;

        var stagedTokens = Array.from(
            form.querySelectorAll(
                'input[data-direct-upload-token][data-upload-state="staged"]'
            )
        );

        if (form.dataset.directUploadResume === "true" && stagedTokens.length === 0) {
            delete form.dataset.directUploadResume;
            delete form.dataset.directUploadCommitInProgress;
            return;
        }
        delete form.dataset.directUploadResume;

        if (activeUploads > 0) {
            event.preventDefault();
            window.alert("بهینه‌سازی تصویرها هنوز کامل نشده است. پس از پایان دوباره ذخیره کنید.");
            return;
        }
        if (failedInputs.size > 0) {
            event.preventDefault();
            window.alert("حداقل یک فایل بارگذاری نشده است. خطاهای کنار فیلدها را اصلاح کنید.");
            return;
        }
        if (!stagedTokens.length) return;

        event.preventDefault();
        if (form.dataset.directUploadCommitInProgress === "true") return;
        form.dataset.directUploadCommitInProgress = "true";
        commitDeferredImages(form, event.submitter || null, stagedTokens);
    }, true);
})();
