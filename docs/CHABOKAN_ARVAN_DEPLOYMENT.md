# استقرار سامانه روی چابکان با رسانه‌های آروان

این راهنما تنظیمات لازم برای استقرار Django روی سرویس Django چابکان، اتصال دامنه و استفاده از Object Storage آروان را توضیح می‌دهد. مقادیر واقعی دامنه، مسیر Permanent Path، نام سرویس، Bucket، Endpoint، Region و کلیدها باید از پنل‌های خودتان برداشته شوند؛ هیچ‌کدام در مخزن hardcode نشده‌اند.

## ۱. معماری نهایی

- **برنامه و پنل مدیریت:** سرویس Django در چابکان.
- **دیتابیس SQLite:** روی Permanent Path چابکان؛ دیتابیس را روی Object Storage آروان قرار ندهید.
- **Staticها (CSS، JavaScript و فونت‌ها):** با `collectstatic` در چابکان و از مسیر Static سرویس ارائه می‌شوند.
- **Mediaها:** تصاویر، پوسترها، لوگو و بنر به‌صورت WebP بهینه‌شده و ویدئوها در Bucket آروان ذخیره می‌شوند؛ URL رسانه از دامنه/CDN آروان ارائه می‌شود.
- **تصاویر:** مرورگر فایل اصلی را به Endpoint امن Django در چابکان می‌فرستد. چابکان تصویر را اعتبارسنجی و به WebP با حداکثر ضلع ۱۹۲۰ پیکسل تبدیل می‌کند و فقط خروجی WebP را با یک درخواست `PutObject` به آروان می‌فرستد. فایل اصلی هرگز به آروان ارسال نمی‌شود و برای بهینه‌سازی نیز از آروان دریافت نمی‌شود.
- **ویدئوها:** مرورگر پس از دریافت فرم S3 امضاشدهٔ کوتاه‌عمر از Django، فایل ویدئویی را مستقیماً با `POST` به آروان می‌فرستد. کلیدهای Access و Secret فقط روی سرور چابکان می‌مانند.

در نتیجه، برای مسیر تصویر هیچ `GET` از آروان به سمت چابکان جهت تولید WebP انجام نمی‌شود. ترافیک عادی بازدیدکنندگان برای دیدن تصاویر از CDN آروان همچنان برقرار است؛ همچنین فایل WebP بهینه‌شده یک بار از چابکان به آروان بارگذاری می‌شود.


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

قابلیت **Permanent Path** در پنل چابکان به‌صورت پیش‌فرض پنهان است و طبق مستندات چابکان پس از اولین استقرار از طریق CLI در منوی سرویس ظاهر می‌شود. در نتیجه، ترتیب این بخش چنین است: ابتدا پس از آماده‌شدن نسخهٔ قابل انتشار و متغیرهای حداقلی Production، اولین Deploy را از شاخهٔ `main` انجام می‌دهیم؛ سپس منوی مسیرهای دائمی فعال می‌شود و یک مسیر دائمی می‌سازیم.

مسیر Mount واقعی را از پنل بردارید. مقدار `DJANGO_PERSISTENT_ROOT` باید دقیقاً همان مسیر Mount شده باشد؛ برای مثال فقط اگر پنل واقعاً مسیر `/app/persistent` را نشان داد، همین مقدار را تنظیم کنید. چون در اولین Deploy هنوز مسیر دائمی متصل نشده است، دیتابیس اولیه‌ای که در مسیر عادی ساخته می‌شود آزمایشی و موقت خواهد بود؛ پس از اتصال Permanent Path، اجرای مجدد Migrationها دیتابیس خالی Production را در مسیر دائمی ایجاد می‌کند. هیچ دیتابیس یا فایل آزمایشی فعلی را منتقل نمی‌کنیم.

مسیر فایل‌های منبع Static در این پروژه `/app/static` است؛ بنابراین خروجی `collectstatic` نباید در همان مسیر نوشته شود. مقدار Production را جداگانه تنظیم کنید:

```text
DJANGO_STATIC_ROOT=/app/staticfiles
```

فایل `nginx.conf` موجود در ریشهٔ مخزن نیز مسیر `/static/` را به `/app/staticfiles/` متصل می‌کند و سقف درخواست را برای دریافت تصویر ۱۵ مگابایتی روی ۲۰ مگابایت می‌گذارد. این فایل باید همراه پروژه Deploy شود. مسیر `/app/static` فقط منبع فایل‌های CSS، JavaScript و فونت‌ها باقی می‌ماند؛ مسیر `/app/staticfiles` مقصد تولیدشدهٔ `collectstatic` است. این جداسازی برای جلوگیری از خطای Django با شناسهٔ `staticfiles.E002` ضروری است. فایل‌های Media در حالت S3 از مسیر Nginx چابکان ارائه نمی‌شوند.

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

# Chabokan edge already redirects HTTP to HTTPS; keep Django redirect off
# until X-Forwarded-Proto behavior has been verified for this service.
DJANGO_SECURE_SSL_REDIRECT=False
DJANGO_SECURE_HSTS_SECONDS=0
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=False
DJANGO_SECURE_HSTS_PRELOAD=False
```

نکات:

- اگر دامنهٔ اصلی فقط یکی است، همان را در `DJANGO_ALLOWED_HOSTS` و `DJANGO_CSRF_TRUSTED_ORIGINS` وارد کنید. مقدار `ALLOWED_HOSTS` نام میزبان بدون scheme است؛ مقدار CSRF origin باید با `https://` باشد.
- چون انتقال HTTP به HTTPS در لایهٔ دامنهٔ چابکان فعال شده است، در شروع `DJANGO_SECURE_SSL_REDIRECT=False` می‌ماند تا در صورت نامشخص بودن هدر Proxy حلقهٔ Redirect ایجاد نشود. `DJANGO_TRUST_X_FORWARDED_PROTO` را فقط پس از تأیید رفتار واقعی `X-Forwarded-Proto` در سرویس چابکان فعال کنید؛ این هدر بر تشخیص HTTPS توسط Django و تولید URLهای canonical و Sitemap اثر دارد. این موضوع باید پس از اولین Deploy با بررسی خروجی واقعی سایت تأیید شود.
- HSTS فعلاً صفر است. پس از اطمینان از HTTPS کامل و پایدار روی همهٔ دامنه‌های لازم، می‌توان HSTS را جداگانه فعال کرد.
- مقادیر Access Key، Secret Key و `DJANGO_SECRET_KEY` را در Git، فایل `.env.example` یا کد منبع ثبت نکنید.
- حالت محلی همچنان `filesystem` است و برای راه‌اندازی محلی نیاز به کلید آروان ندارد.

## ۶. رفتار آپلود در پنل مدیریت

وقتی `DJANGO_MEDIA_STORAGE_BACKEND=s3` و `DJANGO_DIRECT_MEDIA_UPLOADS=True` باشند، دو مسیر جداگانه داریم:

### تصاویر، پوستر، لوگو و بنر

1. مرورگر فایل اصلی را با درخواست جداگانه و همراه CSRF به Endpoint تصویر در Django چابکان ارسال می‌کند؛ هر درخواست فقط شامل یک تصویر است.
2. Django مجوز مدیر، پسوند، محتوای واقعی و سقف ۱۵ MiB را بررسی می‌کند.
3. تصویر در همان سرور با Pillow به WebP تبدیل می‌شود؛ حداکثر ضلع تصویر ۱۹۲۰ پیکسل و کیفیت خروجی ۸۲ است. تصاویر متحرک نیز در صورت داشتن حداکثر ۲۰۰ فریم به WebP متحرک تبدیل می‌شوند.
4. چابکان فقط بایت‌های WebP نهایی را با `PutObject` به آروان ارسال می‌کند. سپس یک توکن امضاشدهٔ کوتاه‌عمر به فرم مدیریت برمی‌گردد تا کلید Object ذخیره شود.
5. زمان ذخیرهٔ فرم، Django فقط با `HeadObject` اندازه، نوع محتوا و Metadata پردازش سرور را بررسی می‌کند؛ فایل تصویری از آروان دانلود نمی‌شود.

### ویدئوها

1. مرورگر نام، پسوند و اندازهٔ فایل ویدئویی را برای دریافت مجوز به Django می‌فرستد.
2. Django مجوز مدیر و سقف ۵۰ MiB را بررسی و فرم S3 Presigned POST کوتاه‌عمر می‌سازد.
3. مرورگر بایت‌های ویدئو را مستقیماً به آروان ارسال می‌کند؛ چابکان فقط وجود Object، اندازه، نوع محتوا و ۶۴ بایت ابتدایی فایل را برای اعتبارسنجی بررسی می‌کند.

سقف‌های سمت سرور و فرم‌ها:

- هر تصویر، پوستر، لوگو یا بنر: ۱۵ MiB برای فایل ورودی.
- هر ویدئو: ۵۰ MiB.

چون تصویر از مسیر Django/Nginx چابکان عبور می‌کند، مقدار `client_max_body_size` وب‌سرور باید حداقل `20m` باشد. Endpoint تصویر هر بار فقط یک فایل می‌گیرد؛ فایل ویدئو همچنان مستقیم به آروان می‌رود و از محدودیت Body وب‌سرور چابکان عبور نمی‌کند.

اگر مدیر بعد از بارگذاری فایل فرم را لغو کند، ممکن است یک Object بدون رکورد دیتابیس باقی بماند. این رفتار در مسیر تصویر و ویدئو ممکن است رخ دهد؛ مصرف Bucket را پایش کنید و حذف دستی Objectهای رهاشده را با احتیاط انجام دهید.


## ۷. شروع با دیتابیس و رسانه‌های خالی

داده‌ها و فایل‌های فعلی محیط توسعه، آزمایشی هستند و در استقرار اولیه به چابکان منتقل نمی‌شوند. دیتابیس SQLite روی Permanent Path جدید از ابتدا با اجرای Migrationهای پروژه ساخته می‌شود و Bucket آروان نیز فقط فایل‌هایی را دریافت می‌کند که پس از استقرار بارگذاری می‌شوند. در فرآیند انتشار اولیه، نیازی به Export/Import دیتابیس یا انتقال فایل‌های Media محلی نیست.


## ۸. استقرار خودکار از GitHub

Workflow استقرار در `.github/workflows/chabokan-deploy.yml` فقط پس از موفقیت Workflow با نام `Django CI` برای یک Push به `main` اجازهٔ اجرا می‌گیرد. Push به `development` هیچ‌وقت به Production Deploy نمی‌شود.

برای فعال‌کردن آن، بعد از ساخت سرویس و آماده‌شدن تنظیمات Production:

- در GitHub repository **Settings → Secrets and variables → Actions → Variables** مقدار `CHABOKAN_AUTO_DEPLOY=true` و `CHABOKAN_SERVICE=<service-name>` را ثبت کنید.
- در همان بخش، یک Repository Secret با نام `CHABOKAN_TOKEN` بسازید و API Token چابکان را در آن قرار دهید.
- پس از آن فقط Merge/Push تأییدشده به `main` که CI آن موفق شده باشد Deploy را آغاز می‌کند.

تا زمانی که دامنه، متغیرهای Production، Permanent Path، Bucket، CORS و اولین Deploy دستی آزمایش نشده‌اند، مقدار `CHABOKAN_AUTO_DEPLOY` را تنظیم نکنید یا آن را `false` نگه دارید. اولین فایل Workflow استقرار پس از Merge شدن به شاخهٔ پیش‌فرض `main` قابلیت اجرا از طریق `workflow_run` را خواهد داشت؛ این Workflow فقط پس از CI موفق برای Push به `main`، آخرین SHA آزمایش‌شده را Deploy می‌کند. Push به `development` هیچ‌گاه به Production Deploy نمی‌شود.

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
