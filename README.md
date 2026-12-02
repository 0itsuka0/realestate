# سامانهٔ مدیریت و نمایش املاک

وب‌سایت فارسی برای نمایش و جست‌وجوی فایل‌های ملکی و مدیریت آن‌ها از طریق پنل مدیریت. این پروژه با Django و پایگاه دادهٔ SQLite ساخته شده است.

## امکانات

- نمایش، جست‌وجو و فیلتر فایل‌های خرید، فروش و اجاره
- صفحهٔ اختصاصی هر ملک همراه تصاویر و ویدئوها
- پنل مدیریت فایل‌ها، مدیران، اطلاعات تماس و تیکت‌ها
- فرم تماس کاربران با محدودیت ارسال درخواست
- پشتیبانی از تاریخ شمسی و رابط کاربری فارسی
- امکانات پایهٔ SEO، نقشهٔ سایت و تصاویر بهینه‌شده

## نیازمندی‌ها

- Python 3.12 یا نسخهٔ سازگار با Django 6.1
- pip

## راه‌اندازی محلی

در ترمینال، از پوشهٔ اصلی پروژه اجرا کنید:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
cp .env.example .env
```

در فایل `.env` یک `DJANGO_SECRET_KEY` مخصوص محیط خود قرار دهید. این فایل محرمانه است و نباید در Git ثبت شود.

برای تولید کلید:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

سپس دیتابیس را آماده و برنامه را اجرا کنید:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

وب‌سایت در `http://127.0.0.1:8000/` و پنل مدیریت در `http://127.0.0.1:8000/admin/` در دسترس خواهد بود.

## محدودیت آپلود

حداکثر حجم هر تصویر ۱۵ مگابایت و هر فایل ویدئویی ۵۰ مگابایت است. فرمت و محتوای واقعی فایل‌ها نیز بررسی می‌شود. در محیط Production می‌توان فایل‌های رسانه‌ای را با آپلود مستقیم مرورگر به فضای S3-compatible آروان فرستاد؛ در این حالت فایل از سرور برنامه عبور نمی‌کند.

## اجرای بررسی‌ها

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

## نکات استقرار

- در محیط واقعی، `DEBUG=False`، کلید محرمانه، دامنه‌های مجاز و مبدأهای CSRF را تنظیم کنید.
- برای فایل‌های Static دستور `python manage.py collectstatic --noinput` را اجرا کنید.
- فایل SQLite باید روی Permanent Path چابکان نگهداری شود؛ فایل‌های Media در حالت S3 روی Object Storage آروان قرار می‌گیرند و Staticها همچنان از چابکان ارائه می‌شوند.
- در حالت S3، فرم‌های پنل مدیریت از URL امضاشدهٔ کوتاه‌عمر استفاده می‌کنند تا مرورگر فایل را مستقیم به آروان PUT کند.
- HTTPS، CORS محدود به دامنه‌های واقعی سایت و پشتیبان‌گیری منظم از دیتابیس را پیش از انتشار عمومی فعال کنید.
- راهنمای کامل متغیرهای محیطی، DNS، CORS و Deploy در [راهنمای استقرار چابکان و آروان](docs/CHABOKAN_ARVAN_DEPLOYMENT.md) است.

## توسعه و نسخه‌بندی

- [راهنمای توسعه، نسخه‌بندی و انتشار](docs/DEVELOPMENT_WORKFLOW.md)
- [تاریخچهٔ تغییرات نسخه‌ها](CHANGELOG.md)
