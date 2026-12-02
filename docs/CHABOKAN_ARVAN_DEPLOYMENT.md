# استقرار سامانه روی چابکان با رسانه‌های آروان

این راهنما تنظیمات لازم برای استقرار Django روی سرویس Django چابکان، اتصال دامنه و استفاده از Object Storage آروان را توضیح می‌دهد. مقادیر واقعی دامنه، مسیر Permanent Path، نام سرویس، Bucket، Endpoint، Region و کلیدها باید از پنل‌های خودتان برداشته شوند؛ هیچ‌کدام در مخزن hardcode نشده‌اند.

## ۱. معماری نهایی

- **برنامه و پنل مدیریت:** سرویس Django در چابکان.
- **دیتابیس SQLite:** روی Permanent Path چابکان؛ دیتابیس را روی Object Storage آروان قرار ندهید.
- **Staticها (CSS، JavaScript و فونت‌ها):** با `collectstatic` در چابکان و از مسیر Static سرویس ارائه می‌شوند.
- **Mediaها (تصاویر و ویدئوهای فایل‌های ملکی، لوگو، بنر و پوستر):** در Bucket آروان ذخیره می‌شوند و URL آن‌ها از طریق دامنه/CDN رسانه ارائه می‌شود.
- **آپلود مستقیم:** مرورگر ابتدا از Django یک فرم S3 امضاشدهٔ کوتاه‌عمر می‌گیرد و سپس بایت‌های فایل را مستقیماً با `POST` به آروان می‌فرستد. کلیدهای Access و Secret فقط روی سرور چابکان می‌مانند.

در این نسخه، دریافت فایل اصلی از مرورگر از مسیر چابکان عبور نمی‌کند. برای تولید تصویر WebP، منطق فعلی برنامه تصویر اصلی را پس از آپلود از آروان می‌خواند و نسخهٔ بهینه را دوباره در آروان ذخیره می‌کند؛ بنابراین CPU و مقداری ترافیک پردازشی برای بهینه‌سازی تصویر همچنان روی چابکان مصرف می‌شود. فایل ویدئو پس از بارگذاری برای این منطق به سرور منتقل نمی‌شود.

## ۲. ساخت سرویس Django در چابکان

در پنل چابکان یک سرویس از نوع **Django** بسازید و نسخهٔ Python را مطابق پیکربندی CI پروژه روی **Python 3.12** قرار دهید.

مسیر WSGI پروژه:

```text
config.wsgi
```

چابکان معمولاً WSGI را خودکار تشخیص می‌دهد؛ در صورت نیاز، مقدار بالا را در متغیر `WSGI_PATH` سرویس قرار دهید. این مقدار نام ماژول WSGI است و نباید پسوند `.py` داشته باشد.

فایل `chabok-pre-start.sh` در ریشهٔ مخزن برای مرحلهٔ پیش از شروع سرویس قرار دارد. این فایل فقط Migrationهای موجود در مخزن را اجرا و Staticها را جمع‌آوری می‌کند:

```bash
python manage.py migrate --noinput
python manage.py collectstatic --noinput
```

در Production از `makemigrations` استفاده نمی‌کنیم؛ Migration باید در توسعه ساخته، آزمایش و همراه کد Commit شود.

### مسیرهای پایدار و Static

در پنل سرویس، یک **Permanent Path** بسازید و مسیر Mount واقعی آن را بردارید. مقدار `DJANGO_PERSISTENT_ROOT` باید دقیقاً همان مسیر Mount شده باشد؛ برای مثال فقط اگر پنل واقعاً مسیر `/app/persistent` را نشان داد، همین مقدار را تنظیم کنید.

`DJANGO_STATIC_ROOT` را با مسیر Static مورد انتظار تنظیم وب‌سرور چابکان هماهنگ کنید. تنظیم نمونهٔ رایج در پیکربندی Nginx این پروژه:

```text
DJANGO_STATIC_ROOT=/app/static
```

این مقدار را با Alias موجود در تنظیم Nginx سرویس خود تطبیق دهید؛ اگر Alias در سرویس شما مسیر دیگری است، همین متغیر باید با آن منطبق شود. فایل‌های Media در حالت S3 از مسیر Nginx چابکان ارائه نمی‌شوند.

## ۳. آماده‌سازی Bucket در آروان

در پنل آروان:

1. یک Bucket در Object Storage ایجاد کنید و نام آن را یادداشت کنید.
2. از بخش دسترسی‌ها یک Access Key و Secret Key اختصاصی برای برنامه بسازید. این کلیدها را فقط در متغیرهای محرمانهٔ چابکان قرار دهید.
3. Endpoint و Region مربوط به همان Bucket را عیناً از پنل آروان بردارید. مقادیر Endpoint و Region را حدس نزنید. مقدار `AWS_S3_ENDPOINT_URL` باید API endpoint مربوط به S3 باشد، نه دامنهٔ عمومی فایل/CDN که برای نمایش مدیا استفاده می‌شود. همچنین پیش از نهایی‌کردن Endpoint، مطمئن شوید درخواست POST مرورگر به همان میزبان بدون Redirect (مانند 301/302) پذیرفته می‌شود؛ در برخی ناحیه‌ها ممکن است hostname عمومی API به hostname دیگری مانند `hot` هدایت شود و آپلود مرورگری در این حالت شکست بخورد. Endpoint مستقیمِ پذیرفته‌شده را از پنل/پشتیبانی آروان بگیرید.
4. Bucket listing را عمومی نکنید. محتوای فایل‌های رسانه‌ای این سایت برای بازدیدکنندهٔ عمومی است؛ در صورت پشتیبانی ACL، فقط خود Objectها با `public-read` خواندنی باشند.
5. اگر آروان ACL شیء را برای این Bucket نپذیرفت، مقدار `AWS_DEFAULT_ACL` را خالی بگذارید و به‌جای آن فقط مجوز `GetObject` عمومی برای مسیر Objectهای همین Bucket را از طریق Bucket Policy تنظیم کنید؛ مجوز فهرست‌کردن Bucket (`ListBucket`) را عمومی نکنید.

### تنظیم CORS برای آپلود مستقیم

در تنظیم CORS Bucket، مبدأها را دقیقاً مطابق دامنه‌های واقعی سایت وارد کنید؛ از `*` استفاده نکنید. نمونهٔ ساختار تنظیمات:

```json
[
  {
    "AllowedOrigins": [
      "https://example.ir",
      "https://www.example.ir"
    ],
    "AllowedMethods": ["GET", "HEAD", "POST"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

در نمونه، `example.ir` را با دامنهٔ خودتان جایگزین کنید. در این روش ACL در فیلدهای فرم امضاشده قرار می‌گیرد و مرورگر هدرهای اختصاصی احراز هویت نمی‌فرستد؛ با این حال `AllowedHeaders` را `*` می‌گذاریم تا تفاوت هدرهای ارسالی مرورگر یا Provider باعث شکست Preflight نشود. مبدأها همچنان فقط دامنه‌های واقعی سایت هستند. CORS باید روی خود Bucket اعمال شود، چون مرورگر مستقیماً به Endpoint آروان درخواست می‌فرستد.

## ۴. دامنهٔ رسانه و CDN آروان

دامنهٔ اصلی سایت و دامنهٔ رسانه را از هم جدا نگه دارید:

- دامنهٔ اصلی و در صورت استفاده `www` به سرویس Django چابکان متصل می‌شوند.
- یک زیردامنه مانند `media.example.ir` برای CDN آروان در نظر بگیرید.

در CDN آروان، دامنهٔ رسانه را اضافه کنید، آن را به Bucket متصل کنید و گواهی HTTPS را فعال کنید. سپس فقط رکورد DNS زیردامنهٔ رسانه را طبق CNAME/مقصدی که خود پنل آروان نمایش می‌دهد ثبت کنید. رکوردهای دامنهٔ اصلی که به چابکان اشاره می‌کنند را تغییر ندهید. مقدار مقصد CNAME بین سرویس‌ها/حساب‌ها ممکن است متفاوت باشد؛ از مقدار نمایش‌داده‌شده در پنل استفاده کنید.

در متغیر `AWS_S3_CUSTOM_DOMAIN` فقط نام میزبان را قرار دهید، بدون `https://` و بدون اسلش پایانی؛ مثلاً `media.example.ir`.

## ۵. متغیرهای محیطی Production در چابکان

این متغیرها را در تنظیمات محیطی سرویس چابکان ثبت کنید. موارد داخل زاویه‌قلاب placeholder هستند و باید با مقادیر واقعی جایگزین شوند.

```dotenv
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=<random-long-secret>
DJANGO_ALLOWED_HOSTS=<example.ir,www.example.ir>
DJANGO_CSRF_TRUSTED_ORIGINS=https://<example.ir>,https://<www.example.ir>

DJANGO_PERSISTENT_ROOT=<exact-permanent-path-from-chabokan>
DJANGO_STATIC_ROOT=/app/static

DJANGO_MEDIA_STORAGE_BACKEND=s3
DJANGO_DIRECT_MEDIA_UPLOADS=True
DJANGO_MEDIA_URL=https://<media.example.ir>/

AWS_STORAGE_BUCKET_NAME=<bucket-name>
AWS_S3_ENDPOINT_URL=<endpoint-url-from-arvan>
AWS_S3_REGION_NAME=<region-from-arvan>
AWS_ACCESS_KEY_ID=<access-key>
AWS_SECRET_ACCESS_KEY=<secret-key>
AWS_S3_ADDRESSING_STYLE=path
AWS_DEFAULT_ACL=public-read
AWS_QUERYSTRING_AUTH=False
AWS_S3_CUSTOM_DOMAIN=<media.example.ir>

DJANGO_SECURE_SSL_REDIRECT=True
DJANGO_SECURE_HSTS_SECONDS=0
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=False
DJANGO_SECURE_HSTS_PRELOAD=False
```

نکات:

- اگر دامنهٔ اصلی فقط یکی است، همان را در `DJANGO_ALLOWED_HOSTS` و `DJANGO_CSRF_TRUSTED_ORIGINS` وارد کنید. مقدار `ALLOWED_HOSTS` نام میزبان بدون scheme است؛ مقدار CSRF origin باید با `https://` باشد.
- `DJANGO_TRUST_X_FORWARDED_PROTO` را فقط وقتی `True` کنید که مستندات/پشتیبانی چابکان تأیید کند Proxy مورد اعتماد مقدار `X-Forwarded-Proto` را بازنویسی می‌کند.
- HSTS فعلاً صفر است. پس از اطمینان از HTTPS کامل و پایدار روی همهٔ دامنه‌های لازم، می‌توان HSTS را جداگانه فعال کرد.
- مقادیر Access Key، Secret Key و `DJANGO_SECRET_KEY` را در Git، فایل `.env.example` یا کد منبع ثبت نکنید.
- حالت محلی همچنان `filesystem` است و برای راه‌اندازی محلی نیاز به کلید آروان ندارد.

## ۶. رفتار آپلود در پنل مدیریت

وقتی `DJANGO_MEDIA_STORAGE_BACKEND=s3` و `DJANGO_DIRECT_MEDIA_UPLOADS=True` باشند:

1. مدیر فایل را از فرم پنل انتخاب می‌کند.
2. مرورگر نام، پسوند و اندازه را برای دریافت مجوز به Django می‌فرستد.
3. Django دسترسی مدیر، پسوند و سقف حجم را بررسی و یک فرم S3 Presigned POST کوتاه‌عمر تولید می‌کند که سیاست آن بازهٔ اندازهٔ مجاز فایل را نیز در خود فضای ذخیره‌سازی محدود می‌کند.
4. مرورگر بایت‌های فایل را مستقیماً با درخواست POST چندبخشی به آروان می‌فرستد؛ فرم و توکن امضاشده، کوتاه‌عمر و محدود به نوع فایل و همان حساب مدیر هستند.
5. هنگام ذخیرهٔ فرم، Django وجود Object، اندازه، Content-Type و محتوای واقعی آن را بررسی می‌کند و کلید Object را در FileField ذخیره می‌کند.
6. هنگام نمایش صفحات عمومی، URL رسانه از دامنهٔ CDN آروان تولید می‌شود.

سقف‌های سمت سرور و فرم‌ها:

- تصویر و پوستر: ۱۵ MiB.
- ویدئو: ۵۰ MiB.

این محدودیت‌ها علاوه بر محدودیت مرورگر هستند و در سرور هم بررسی می‌شوند. در حالت آپلود مستقیم، فایل حجیم از Nginx/آپلود Django چابکان عبور نمی‌کند؛ بنابراین محدودیت Body وب‌سرور برای این مسیر نقشی ندارد. اگر موقتاً آپلود مستقیم را خاموش کردید و به آپلود معمولی Django برگشتید، سقف وب‌سرور چابکان نیز باید کمی بالاتر از ۵۰ مگابایت تنظیم شود.

اگر مدیر بعد از بارگذاری مستقیم فرم را لغو کند، ممکن است یک Object بدون رکورد دیتابیس باقی بماند. پیش از فعال‌سازی سیاست حذف خودکار، باید مطمئن شویم هیچ فایل تازه‌ای هنوز در فرم/فرآیند ثبت استفاده نمی‌شود؛ در شروع کار، مصرف Bucket را پایش کنید و حذف دستی Objectهای رهاشده را با احتیاط انجام دهید.

## ۷. انتقال رسانه‌های قدیمی

دستور موجود `migrate_persistent_data.py` فقط داده‌های قدیمی محلی را به Permanent Path منتقل می‌کند و رسانه‌ها را به آروان آپلود نمی‌کند. اگر قبل از Deploy فایل ملکی، لوگو، بنر یا پوستر در دیتابیس/Media محلی دارید، پیش از فعال کردن S3 باید یک انتقال یک‌بارهٔ کنترل‌شده انجام شود. تا پایان انتقال، نسخهٔ محلی فایل‌ها را حذف نکنید و نمایش فایل‌های قدیمی را با Objectهای موجود در Bucket تطبیق دهید.

## ۸. استقرار خودکار از GitHub

Workflow استقرار در `.github/workflows/chabokan-deploy.yml` فقط پس از موفقیت Workflow با نام `Django CI` برای یک Push به `main` اجازهٔ اجرا می‌گیرد. Push به `development` هیچ‌وقت به Production Deploy نمی‌شود.

برای فعال‌کردن آن، بعد از ساخت سرویس و آماده‌شدن تنظیمات Production:

- در GitHub repository **Settings → Secrets and variables → Actions → Variables** مقدار `CHABOKAN_AUTO_DEPLOY=true` و `CHABOKAN_SERVICE=<service-name>` را ثبت کنید.
- در همان بخش، یک Repository Secret با نام `CHABOKAN_TOKEN` بسازید و API Token چابکان را در آن قرار دهید.
- پس از آن فقط Merge/Push تأییدشده به `main` که CI آن موفق شده باشد Deploy را آغاز می‌کند.

تا زمانی که دامنه، متغیرهای Production، Permanent Path، Bucket و CORS تنظیم و با Deploy دستی آزمایش نشده‌اند، مقدار `CHABOKAN_AUTO_DEPLOY` را تنظیم نکنید یا آن را `false` نگه دارید.

## ۹. چک‌لیست پیش از عمومی‌کردن سایت

- [ ] سرویس Django روی Python 3.12 و WSGI برابر `config.wsgi` اجرا می‌شود.
- [ ] Permanent Path به‌درستی به `DJANGO_PERSISTENT_ROOT` متصل شده است.
- [ ] فایل SQLite بعد از Restart سرویس باقی می‌ماند.
- [ ] دامنهٔ اصلی و `www` (در صورت استفاده) به چابکان می‌رسند و HTTPS دارند.
- [ ] Staticها بعد از `collectstatic` بدون خطای 404 لود می‌شوند.
- [ ] Bucket خصوصی از نظر Listing است و خواندن Objectهای عمومی طبق سیاست انتخابی کار می‌کند.
- [ ] CORS برای Originهای واقعی سایت و POST فعال است.
- [ ] `media.<domain>` از طریق CDN آروان و HTTPS باز می‌شود.
- [ ] یک تصویر، یک پوستر و یک ویدئوی زیر ۵۰ مگابایت از پنل مدیریت بارگذاری و نمایش داده می‌شوند.
- [ ] بارگذاری فایل بیش از سقف در فرم و Endpoint رد می‌شود.
- [ ] دسترسی به صفحات عمومی و پنل مدیریت با HTTPS و CSRF بررسی شده است.
- [ ] از دیتابیس SQLite نسخهٔ پشتیبان گرفته شده است.
