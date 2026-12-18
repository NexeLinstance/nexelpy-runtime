# Nexelpy Runtime

ایمیج Runtime برای اجرای پروژه‌های **Nexelpy** روی هاست‌هایی که فقط Container را اجرا می‌کنند.

این ایمیج شامل این‌هاست:

- Python 3.12
- Nexelpy
- Uvicorn
- Nginx
- Node.js 22 (برای Nexcript و TypeScript)
- Supervisor برای اجرای هم‌زمان Nginx و Uvicorn

پروژهٔ کاربر در `/app` قرار می‌گیرد و داده‌های پایدار در `/data` نگه‌داری می‌شوند.

## ساختار پروژه

```text
/app
  main.py
  nexelpy.toml
  static/
    ...
```

`main.py` باید اپ ASGI را export کند:

```python
from nexelpy import Nexelpy, View

app = Nexelpy(__file__, mountStatics=False)

@app.route("/")
async def home():
    x = View(__file__, title="My App")
    x.h1("Hello")
    return x.RESPONSE()
```

## تنظیمات `nexelpy.toml`

وابستگی‌ها را می‌توان مستقیم در `nexelpy.toml` نوشت تا فایل `requirements.txt` جدا لازم نباشد:

```toml
[project]
name = "my-app"
entry = "main:app"
dependencies = [
  "piccolo",
  "pillow>=10",
]
# requirements = "requirements.txt"  # اختیاری

[nginx]
client_max_body_size = "50m"
proxy_read_timeout = "300s"
proxy_send_timeout = "300s"
proxy_connect_timeout = "60s"
gzip = true
allow = []
deny = []

[tls]
mode = "auto" # auto | mounted | external | off
cert = "/data/certs/fullchain.pem"
key = "/data/certs/privkey.pem"
redirect = false
```

اگر `dependencies` خالی باشد، فقط Nexelpy و Uvicorn داخل ایمیج استفاده می‌شوند. اگر پکیج اضافه‌ای لازم دارید، همان‌جا در `dependencies` بنویسید. اگر ترجیح می‌دهید از `requirements.txt` استفاده کنید، مسیرش را در `requirements` بدهید.

## اجرا

```bash
docker run --rm \
  -p 80:80 \
  -v "$(pwd)/examples/app:/app" \
  -v nexelpy-data:/data \
  ghcr.io/nexelinstance/nexelpy-runtime:latest
```

سپس صفحه را روی `http://127.0.0.1` باز کنید.

## ساخت ایمیج پروژه

برای دیپلوی روی هاست‌هایی که فقط Container اجرا می‌کنند (مثل چابکان)، یک `Dockerfile` در ریشهٔ ریپوی پروژه بسازید که پروژه را روی ایمیج Runtime کپی کند:

```dockerfile
FROM ghcr.io/nexelinstance/nexelpy-runtime:latest

COPY --chown=appuser:appuser app/ /app/
```

ساختار ریپو:

```text
your-project/
  Dockerfile
  app/
    main.py
    nexelpy.toml
    static/
```

اگر `main.py` مستقیم کنار `Dockerfile` است، به‌جای خط `COPY` بنویسید:

```dockerfile
COPY --chown=appuser:appuser . /app/
```

و یک `.dockerignore` بگذارید تا فایل‌های اضافی کپی نشوند:

```text
.git
Dockerfile
.dockerignore
```

ایمیج Runtime در ابتدای اجرا نسخهٔ خودش و نسخهٔ Nexelpy را در لاگ چاپ می‌کند:

```text
[nexelpy-runtime] runtime version: 1.3 (nexelpy 1.16.16)
```

## استاتیک‌ها

سرو مستقیم استاتیک‌ها در Nginx دقیقاً از قانون Nexelpy پیروی می‌کند:

- مسیرهایی که با `/static/` شروع می‌شوند از `/app/static/` سرو می‌شوند.
- فایل‌های `.css`، `.js` و `.html` در هر جای پروژه (زیر `/app`) مستقیماً سرو می‌شوند.
- بقیهٔ مسیرها به Uvicorn Proxy می‌شوند.

به همین دلیل در Production بهتر است Nexelpy با `mountStatics=False` ساخته شود تا سرو استاتیک دوباره از داخل Python انجام نشود:

```python
app = Nexelpy(__file__, mountStatics=False)
```

## TLS

گواهی و کلید را بیرون از ایمیج در `/data/certs` قرار دهید:

```text
/data/certs/fullchain.pem
/data/certs/privkey.pem
```

سپس پورت TLS را هم Map کنید:

```bash
docker run --rm \
  -p 80:80 \
  -p 8443:8443 \
  -v "$(pwd)/my-app:/app" \
  -v nexelpy-data:/data \
  ghcr.io/nexelinstance/nexelpy-runtime:latest
```

حالت‌های TLS:

- `auto`: اگر گواهی در `/data/certs` بود، Nginx TLS را فعال می‌کند.
- `mounted`: گواهی حتماً باید Mount شده باشد.
- `external`: TLS را هاست انجام می‌دهد؛ Nginx فقط HTTP را به Uvicorn Proxy می‌کند.
- `off`: بدون TLS.

برای Override کردن حالت TLS از Environment Variable هم می‌توانید استفاده کنید:

```text
NEXELPY_TLS_MODE=mounted
```

بعد از تمدید گواهی، Nginx را دستی Reload کنید.

## پورت‌ها

- `PORT` پیش‌فرض `80` است.
- `TLS_PORT` پیش‌فرض `8443` است.
- Uvicorn فقط روی `127.0.0.1:18000` گوش می‌دهد و از بیرون قابل دسترسی نیست.

## Node.js

Node.js 22 و npm داخل ایمیج نصب هستند:

```bash
node --version
npm --version
```

## ساخت ایمیج

ساخت ایمیج به‌صورت آنلاین با GitHub Actions انجام می‌شود و نیازی به Docker روی سیستم محلی نیست. Workflow در `.github/workflows/build.yml` ایمیج را برای `linux/amd64` و `linux/arm64` می‌سازد و به GHCR Push می‌کند.

در حال حاضر ایمیج همیشه آخرین نسخهٔ Nexelpy را از PyPI نصب می‌کند (`pip install nexelpy`). برای ساخت مجدد با نسخهٔ جدید، کافی است ایمیج دوباره Build شود.

## محدودیت‌های نسخهٔ اولیه

- یک اپ در هر Container
- `/app` به‌صورت پیش‌فرض writable است
- ACME خودکار وجود ندارد
- Reload خودکار گواهی وجود ندارد
- Hot Reload وجود ندارد
- تنظیمات Nginx فقط شامل موارد پایه است
