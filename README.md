# ROCKS ELECTRIC

## السلة والمفضلة داخل فيسبوك

طلبات السلة والمفضلة تستخدم رمز الحماية الموجود في الصفحة عندما يتعذر على
JavaScript قراءة الكوكيز. عند رفض رمز قديم أو فقد كوكيز صفحة محمّلة مسبقًا، يجدد
الموقع الرمز والجلسة عبر `/cart/session/` ثم يعيد الطلب مرة واحدة فقط. لا يعيد
طلبات الإضافة عند انقطاع الشبكة، لتجنب تكرار الكمية.

لنشر هذا الإصلاح، ارفع ملفات Python والقوالب وJavaScript معًا، وشغّل
`python manage.py collectstatic --noinput` ثم أعد تحميل تطبيق PythonAnywhere.
لا يحتاج الإصلاح إلى migration جديدة. استثنِ `/cart/*` و`/wishlist/*` من أي
قاعدة كاش إجبارية في Cloudflare، وكذلك `/ar/wishlist/*`.

اختبارات هذا المسار: `python manage.py test cart` و
`node --test cart/storefront_requests.test.cjs`.

## Mobile API

The versioned REST API is available at `/api/v1/`, with Swagger UI at `/api/docs/` and the live OpenAPI schema at `/api/schema/`. See [the mobile integration handoff](docs/MOBILE_API_HANDOFF.md) and [the exportable OpenAPI file](api/openapi.yaml). Run `python manage.py migrate` after deploying API changes.

## PythonAnywhere uploaded images

Uploaded product, category and banner images are stored in `MEDIA_ROOT`. New uploads keep their original pixel dimensions, are stripped of metadata, compressed as WebP, and saved without retaining the original file. Replaced and deleted database images are also removed from storage.

For the `rocksev` PythonAnywhere account, set this in `.env`:

```dotenv
MEDIA_ROOT=/home/rocksev/rocks-store/media
IMAGE_WEBP_QUALITY=82
```

Then create the directory and convert any existing JPG/PNG uploads:

```bash
cd /home/rocksev/rocks-store
source /home/rocksev/venv/bin/activate
mkdir -p /home/rocksev/rocks-store/media
pip install -r requirements.txt
python manage.py optimize_media_images
```

In the PythonAnywhere **Web** tab, add this exact Static files mapping and reload the web app:

| URL | Directory |
| --- | --- |
| `/media/` | `/home/rocksev/rocks-store/media` |

Do not point `/media/` at `staticfiles`; user uploads and collected static assets are separate directories.

متجر عربي RTL مبني بـDjango ويستخدم SQLite مع حماية ذرّية للمخزون والكوبونات ومنع تكرار الطلب.

## التشغيل المحلي

### المواصفات والضمان من الداشبورد

- من إضافة أو تعديل المنتج، استخدم قسم **المواصفات والضمان** لإدخال النص الخاص بالمنتج بالعربية والإنجليزية.
- لتوحيد النص بين عدة منتجات، افتح **المواصفات المشتركة** أو **الضمانات المشتركة**، وأضف اسمًا للقالب والنص باللغتين، ثم حدد المنتجات. يمكن البحث باسم المنتج أو رمز المخزون.
- يمكن أيضًا اختيار القالب من نموذج المنتج. لكل منتج قالب مواصفات واحد وقالب ضمان واحد، ويظهر نص القالب بدل النص الخاص بذلك القسم. تبقى المواصفات القديمة ذات الاسم والقيمة ظاهرة أسفل نص المواصفات.
- تعديل القالب يحدّث جميع المنتجات المرتبطة به. إلغاء ربط المنتج أو حذف القالب يعيد عرض النص الخاص بالمنتج، أو المحتوى الافتراضي إذا كان النص فارغًا.
- يتغير المحتوى تلقائيًا عند تبديل لغة المتجر. يتطلب حفظ النصوص الخاصة أو المشتركة إدخال النسختين.
- يحتاج الموظف إلى صلاحيات القالب وصلاحية تعديل المنتجات لإدارة القوالب وإسنادها. المدير الكامل يملك هذه الصلاحيات تلقائيًا.
- عند نشر التحديث على الخادم شغّل `python manage.py migrate --noinput` و`python manage.py collectstatic --noinput`، ثم أعد تحميل التطبيق.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

غيّر `.env` إلى `DEBUG=True` وعيّن مفتاحًا محليًا، ثم:

```powershell
python manage.py migrate
python manage.py seed_store
python manage.py createsuperuser
python manage.py runserver
```

## قائمة نشر الإنتاج

1. أنشئ `.env` خارج Git بقيم حقيقية لـ`SECRET_KEY` و`ALLOWED_HOSTS` و`CSRF_TRUSTED_ORIGINS` والبريد ومجلدي cache والنسخ الاحتياطي.
2. ضع `SQLITE_PATH` على قرص دائم، ولا تضع قاعدة البيانات داخل مجلد مؤقت.
3. استخدم عملية تطبيق واحدة عند تشغيل Gunicorn مع SQLite:

   ```bash
   gunicorn config.wsgi:application --workers 1 --threads 4 --timeout 60
   ```

4. نفّذ قبل تحويل الزيارات إلى الإصدار الجديد، وبالترتيب التالي:

   ```bash
   python manage.py migrate --noinput
   python manage.py collectstatic --noinput --clear
   python manage.py check --deploy
   python manage.py test
   python manage.py check_production_readiness
   ```

5. في PythonAnywhere اربط `/media/` بمجلد `MEDIA_ROOT` الدائم. اترك `/static/` يمر عبر WhiteNoise للاستفادة من الضغط والتخزين المؤقت، أو اضبط Cache-Control لمدة طويلة إذا استخدمت static mapping مباشرًا.
6. اضبط بريد الطلبات في `ORDER_NOTIFICATION_EMAIL` وبيانات SMTP. بدونها تُحفظ الطلبات لكن لن تصل إشعارات بريدية.
7. أدخل الهاتف وواتساب والبريد والعنوان وروابط السوشيال من لوحة الإدارة، واضبط تكلفة الشحن وحد الشحن المجاني لكل محافظة من `Shipping zones`. الدفع عند الاستلام هو الطريقة الوحيدة المدعومة.
8. راجع نصوص الخصوصية والشروط والشحن والاسترجاع مع مستشار قانوني حسب السوق الفعلي.
9. اختبر تنزيل النسخة الكاملة واستعادتها دوريًا على خادم منفصل. تشمل النسخة قاعدة البيانات وملفات الوسائط.

### إعداد PythonAnywhere

ملف WSGI يقرأ إعدادات الإنتاج من `/home/rocksev/rocks-store/.env`. متغيرات
`export` التي تُكتب داخل Bash console لا تنتقل تلقائيًا إلى Web worker. أنشئ
مفتاحًا آمنًا مرة واحدة:

```bash
cd /home/rocksev/rocks-store
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

ثم أنشئ ملف `.env` بصلاحيات خاصة وضع فيه الناتج بدل القيمة التوضيحية:

```dotenv
SECRET_KEY=ضع-هنا-المفتاح-الذي-تم-توليده
DEBUG=False
ALLOWED_HOSTS=rocksev.pythonanywhere.com
CSRF_TRUSTED_ORIGINS=https://rocksev.pythonanywhere.com
SQLITE_PATH=/home/rocksev/rocks-store/db.sqlite3
CACHE_LOCATION=/home/rocksev/rocks-store/.cache
BACKUP_DIRECTORY=/home/rocksev/backups
LEGAL_CONTENT_APPROVED=False
```

نفّذ `chmod 600 .env`، ثم من تبويب Web أعد تحميل التطبيق. لا تضف `.env` إلى Git
ولا تغيّر المفتاح بعد بدء استخدام الموقع، لأن تغييره يبطل الجلسات الحالية.

إذا ظهر خطأ `Missing staticfiles manifest entry` بعد رفع نسخة جديدة، فتأكد أن
الملف موجود في المصدر ثم أعد بناء الـmanifest بعد `git pull` وليس قبله:

```bash
cd /home/rocksev/rocks-store
source /home/rocksev/venv/bin/activate
python manage.py findstatic images/rocks-logo-official.png
python manage.py collectstatic --noinput --clear
```

يجب أن يعرض `findstatic` مسار الملف داخل مجلد `static`. بعد نجاح الأمرين أعد
تحميل التطبيق من تبويب Web.

## نقل المتجر إلى سيرفر جديد

من حساب **مدير النظام** افتح **لوحة التحكم ← النسخ الاحتياطي والاستعادة** على `/dashboard/backups/`.

1. عند النقل النهائي أوقف استقبال الطلبات وتعديل المنتجات والملفات وتشغيل مهام الخلفية على الخادمين. أدخل كلمة مرور المدير الحالي على الخادم القديم واضغط **تنزيل النسخة الاحتياطية**. انقل ملف ZIP كما هو دون فكّه.
2. ثبّت نفس إصدار المشروع ومتطلباته على الخادم الجديد. اضبط ملف `.env` الخاص به، بما فيه النطاق والبريد ومفتاح `SECRET_KEY` جديد حتى لا تبقى رموز API القديمة سارية. حدّد قاعدة بيانات مخصصة للمتجر ومجلد `MEDIA_ROOT` مستقلًا للصور والفيديوهات، واربطه بعنوان `/media/`. يحتاج التطبيق صلاحية الكتابة وإعادة التسمية في المجلد الأب.
3. نفّذ `python manage.py migrate --noinput` و`python manage.py collectstatic --noinput`. للدخول من المتصفح على قاعدة جديدة أنشئ مديرًا مؤقتًا بأمر `python manage.py createsuperuser`. يمكنك الاستعادة من سطر الأوامر أدناه دون إنشاء أي حساب مؤقت.
4. افتح صفحة النسخ على الخادم الجديد، واحفظ نسخة من بياناته أولًا إن كانت مهمة. اختر ملف ZIP وأدخل كلمة مرور المدير **على الخادم الجديد** وأكّد الاستبدال. **الاستعادة تستبدل البيانات والوسائط بالكامل، بما فيها حسابات المديرين وأي طلبات أحدث من النسخة.**
5. سجّل الدخول بحساب المدير **الموجود في النسخة القديمة**. راجع أعداد المنتجات والطلبات وآخر طلب وافتح صور المنتجات قبل تحويل الزيارات واستئناف مهام البريد.

تحتوي النسخة على المنتجات والخيارات والمخزون والعلاقات، والطلبات وبنودها وحالات الإشعارات، والشحن والكوبونات، والحسابات والعناوين والمفضلة والصلاحيات، والإعدادات والمحتوى والتسويق والرسائل وسجلات الإدارة والزيارات والوسائط. لا تُنقل جلسات الدخول أو سلال الجلسات المؤقتة أو نصوص رموز API أو الكاش أو كود المشروع أو أسرار `.env`. يعيد `migrate` إنشاء بنية الجداول على الخادم الجديد.

ملف ZIP غير مشفّر ويحتوي على بيانات العملاء وبصمات كلمات المرور. احفظه خارج المسارات العامة وانقله عبر قناة خاصة. استخدم نسخة موثوقة فقط. يتحقق التطبيق من بنية البيانات وأعداد السجلات وبصمات SHA-256 للبيانات والملفات، ويرفض المسارات غير الآمنة والملفات المفقودة. وفّر مساحة للملف ومحتوياته المفكوكة بجانب البيانات الحالية. الحد الافتراضي بعد فك الضغط 8 GiB ويمكن ضبطه بالبايت عبر `STORE_BACKUP_MAX_BYTES`.

### اختيار قاعدة البيانات

الإعداد الافتراضي SQLite. يمكن أن يختلف مسار `SQLITE_PATH` بين الخادمين. لا تنسخ ملف قاعدة البيانات يدويًا. لاستخدام PostgreSQL ثبّت أيضًا `pip install "psycopg[binary]>=3.2,<4"` واضبط المتغيرات التالية في بيئة الخادم قبل تنفيذ `migrate` مع تعيين كلمة المرور في `POSTGRES_PASSWORD` بشكل خاص.

```dotenv
STORE_DB_ENGINE=postgresql
POSTGRES_DB=rocks
POSTGRES_USER=rocks
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
```

### النسخ المجدول والاستعادة للملفات الكبيرة

استخدم هذه الأوامر عند تجاوز حد رفع الملفات أو مهلة الطلبات في الاستضافة. اختر مجلدًا خاصًا موجودًا خارج `media` و`static`. يستخدم أمر النسخ `BACKUP_DIRECTORY` إذا لم تحدد `--directory`.

```bash
# على الخادم القديم
python manage.py backup_store --directory /absolute/persistent/backups

# على الخادم الجديد بعد نقل الملف وتهيئة القاعدة، ضع اسم الملف الفعلي
python manage.py restore_store /absolute/persistent/backups/rocks-store-YYYYMMDD-HHMMSS.zip --replace
```

## نسخ قاعدة SQLite وحدها

الأمر يستخدم SQLite Online Backup API ويصلح أثناء عمل الموقع:

```bash
python manage.py backup_database --directory /absolute/persistent/backups
```

جدوله يوميًا، واحتفظ بنسخة خارج الخادم. اختبر الاستعادة على بيئة منفصلة كل شهر.

## إشعارات الطلبات

كل طلب يحتفظ بحالة إرسال البريد وعدد المحاولات داخل SQLite. شغّل الأمر التالي كل خمس دقائق من scheduled task لإعادة المحاولة عند تعطل SMTP:

```bash
python manage.py retry_order_notifications --max-attempts 10
```

راجع حالات الإرسال والأخطاء من `Order notifications` داخل لوحة الإدارة.

## التحقق والمراقبة

- فحص الخدمة: `/health/`
- لوحة ROCKS المستقلة: `/dashboard/`
- لوحة Django الاحتياطية: `/admin/`
- sitemap: `/sitemap.xml`
- robots: `/robots.txt`

GitHub Actions يشغّل migrations والفحوصات الأمنية للـ dependencies و`check --deploy` والاختبارات و`collectstatic` آليًا. السجلات تخرج إلى stdout لتلتقطها منصة الاستضافة.

## ملاحظات SQLite

SQLite مناسب لحجم صغير إلى متوسط مع كتابة محدودة. تحديثات المخزون والكوبون في هذا المشروع ذرّية، ومدة انتظار القفل 30 ثانية. أبقِ المعاملات قصيرة وعملية التطبيق واحدة، وراقب أخطاء `database is locked`. إذا زاد ضغط الكتابة بوضوح ستكون ترقية قاعدة البيانات قرارًا تشغيليًا لاحقًا، وليست مطلوبة لتشغيل النسخة الحالية.
