# Tradraig Operator Runbook

دليل التشغيل اليومي لـ TraderAIG عبر طبل القيادة `tools/tradraig.py`. كل شيء من سطر
واحد، ويدعم العربية عبر `--lang ar`.

---

## الإقلاع الكامل (One-shot boot)

```powershell
python tools\tradraig.py start all      # backend :8000 + dashboard :8443 + ollama :11434
python tools\tradraig.py status         # كل الطبقات في شاشة واحدة
python tools\tradraig.py doctor         # فحص ذاتي + الإصلاحات المقترحة (exit 1 عند فشل حقيقي)
```

ثم افتح لوحة التحكم: http://127.0.0.1:8443 — يجب أن تُعرض أربع أدوات بشارة `● LIVE`.

## أوامر اليوم (Daily commands)

| الوصف | الأمر |
| --- | --- |
| حالة الطبقات | `python tools\tradraig.py status` / `--json` |
| فحص ذاتي + حلول | `python tools\tradraig.py doctor` / `--json` |
| تشغيل طبقة منفصلة | `python tools\tradraig.py start backend\|dash\|ollama\|all` |
| إيقاف طبقة | `python tools\tradraig.py stop backend\|dash\|ollama` |
| السجلات | `python tools\tradraig.py info` + فتح `logs\` (backend.out/err.log, dash.log, ollama.log, dspy-optimize.log, system.log.*) |
| صحة النظام المجمّعة | `curl http://127.0.0.1:8000/system/health` |
| فحص مغذّيات اللوحة | `python tools\tradraig.py board` — حيّ/فارغ/ثابت لكل واجهة يعتمدها الطبل (افتراضي: 14/14 حيّ + Paper ثابت بالتصميم) |

## التمرين التشغيلي (Exercise)

`POST /ops/exercise` يشغّل `main.run_demo` داخل عملية الواجهة (خيط خلفي لا يحجب
الطلبات، محدود 1–60 ثانية، ويرجع `409` عند التكرار). تمريره 300 شمعة M15 اصطناعية
حتمية عبر خط الأنابيب الكامل فتتكوّن مرشّحات، ورفوض من حاكم المخاطر، وتجارب
تعليمية — أي أنه **يملأ تحذيرات المخاطر وسجل التعلّم ببيانات حقيقية** بدل الفراغ
الصادق. انتهت تشغيلة حيّ واحدة بحوالي 65 رفضاً و68 تجربة خلال 25 ثانية.

```powershell
python tools\tradraig.py exercise                 # تشغيل (افتراضياً 20 ثانية)
python tools\tradraig.py exercise --seconds 5     # تشغيل محدود زمنياً
python tools\tradraig.py exercise --status        # running / last_run / duration_s / error
curl http://127.0.0.1:8000/ops/exercise           # نفس الحالة عبر الواجهة
```

من اللوحة أيضاً: بطاقة **«Market Exercise / التمرين السوقي»** في مركز القيادة تعرض
آخر تشغيل مع زر `Run 15s ▶` وتُحدَّث تلقائياً عند الاكتمال — لا حاجة للكونسول
إذا كانت اللوحة مفتوحة.

**البيانات دائمة عبر إعادة التشغيل**: الرفضات (جدول `risk_vetoes` الجديد في SQLite)
والتجارب تُكتب لحظياً من داخل خط الرفض/التعلّم وتُستعاد تلقائياً عند أول طلب بعد
إعادة تشغيل الواجهة (`hydrate` كسول، وسجلّ ممتلئ لا يُعاد ترطيبه). ومثّل التشغيل
آخر مرتبة (`last_run/duration_s/error`) محفوظة في `ops_runs` ذات الصف الواحد —
بعد التمرين وإعادة التشغيل سيُظهر مركز القيادة «آخر تشغيل 30.69s» مجدداً بدل
«never run». مُثبَت حيّاً بإعادة تشغيل كاملة بعد تمرين: `/ops/exercise`
`2026-09-23T01:56:56Z / 30.69s`، والرفضات 300 والتجارب 400 ما زالت حاضرة.
الاستمرار محمي بفحص `persistence_enabled` وtry/except فلا يعيق مسار التداول أبداً.

في **مركز المخاطر** يحمل كل رفض الآن طابع `recorded_at` زمنياً حقيقياً، ويعرض
تبويب «سجل الرفض» بطاقة **ملخص الرّفض** تستخلص من نفس نافذة `/risk/vetoes`
الحيّة (تقسيم VETOED/BLOCKED + أهم 5 أسباب بنِسبها) — إشارة المشغّل
«ما الذي أوقف التداول». **نظرة «مركز المخاطر» العامة صارت كلها حيّة** من
`/risk/state` + `/risk/vetoes`: التحذيرات (تحذير أخضر «لا خروقات» عند صفر، أو
الخروقات الفعلية)، أشرطة التعرض من `exposure_by_symbol` الحقيقي (مثل XAUUSD
6.0%)، وفي المتريكات: قواعد النافذة المميزة، الرفوضات الحيّة، والخروق/المراكز
المفتوحة — لا أرقام وهمية متبقية في النظرة العامة. تبويب **«القيود النشطة»**
لم يعد بطاقات توضيحية: يعرض من `GET /risk/policy/limits` البوابات السبع التي
يطبّقها حاكم المخاطر فعلاً بقيمها الحقيقية (`_enforceable_limits` — لا ترخّي
أبداً عن المؤسسي)، وحالة كل بوابة مشتقة من نافذة الرفض الحيّة (نظيف / فشل N /
لم يُختبر عندما تكون النافذة فارغة) — القيم والامتثال من المحرك نفسه لا من
الشاشة. **تبويب «سبب الحظر»** هو الأعدل في الصدق: مشتق من آخر سجل رفض حيّ —
خطوة لكل بوابة فاشلة بأرقامها الفعلية من حمولة السجل (`current 6.0 · max 5.0
lots` وهكذا)، والنصائح مولّدة من أسماء البوابات الفاشلة، ولا يزوّر مشياً توضيحياً
على قصة SPY/AAPL البائدة؛ وعند غياب السجلات يعرض «نفّذ تمريناً أولاً». وأشرطة
**تعرض المحفظة** تقيس الآن إلى سقف حقيقي (بوابة `symbol_exposure` = 5.0) لا
عنصراً جامداً/حيّاً: القيمة تتجاوز السقف فتصفر («سقف 5%» حيّاً مع XAUUSD 6.0%).

في **«مركز الأوامر»** (الصفحة الرئيسية) وفي **لوحة المشترك** توقف أي رقم وهمي عن
الظهور تحت شارة حيّة: بطاقة «تنفيذ الورق» كانت تعرض `14/3/11/+2.4%` دائماً —
لا يوجد `/paper/requests` على الخادم أصلاً — فصار حيّاً صفراً صادقاً مع عبارة
«لا نقطة /paper/requests بعد»، ونسبة النجاح/صافي الربح في لوحة المشترك تعرضان
`—` لا أرقاماً مختلقة عندما لا يتوفر مصدر الورق، بينما معامل الربح/الأثر من
`/validation` الحقيقي، وإشارة المحرك صارت من تراكم avgR الفعلي لآخر 10 تقارير
تحقق. عند ظهور نقطة ورق مستقبلاً سيقرأانها تلقائياً.

## دورة DSPy (اختيارية، طبقة بحث)

```powershell
python tools\tradraig.py gate on                    # تفعيل البوابة على مستوى المستخدم
python tools\tradraig.py start backend              # حقن تلقائي للبوابة + LM (أو أعد تشغيله لتطبيق ما سبق)
python tools\tradraig.py dspy status                # الحالة المحلية (لا يستورد dspy)
python tools\tradraig.py dspy optimize --model llama3.2:1b --trials 6   # تشغيل تجميع في عامل مراقَب
python tools\tradraig.py dspy proposal              # تحديث ملف الاقتراح لأحدث مرشّح
python tools\tradraig.py gate off                   # (افتراضياً: مغلقة)
```

قاعدة ذاكرة هذا الجهاز (مُقاسة): 1b يعمل، 3b هو السقف، **7b مرفوض** (تبديل-طفح،
0 tok/s). لاحظ أن الواجهة القائمة تحتفظ ببيئتها حتى تُعاد تشغيلها بعد `gate on`.

## لوحة التغيير والحوكمة (Change Governance)

أي تغيير مُسجَّل (ترقية/عزل استراتيجية، تعديل إعداد) يجب أن يُقدَّم *طلب تغيير* ثم يُقرَّر — لا يمسّ
السجل مباشرة. جميع الأوامر عبر الواجهة (سلطة موحّدة + تدقيق هوية):

```powershell
python tools\tradraig.py change submit --kind config --target risk.max_daily_loss_pct --reason "تخفيف مخاطر"
python tools\tradraig.py change submit --kind promote --target xauusd:ict_liquidity_sweep_reversal:v0 --reason "يلبي البوابات"
python tools\tradraig.py change list                      # أو --status pending|approved|denied|cancelled
python tools\tradraig.py change approve <id> --decided-by admin
python tools\tradraig.py change deny     <id> --reason "أمثلة قليلة"
python tools\tradraig.py change cancel   <id>
```

موافقة `promote`/`quarantine` تُنفَّذ عبر حارس سلامة المحرك نفسه (`/ops/review/apply`): إذا كان
المحرك يعمل تُرجع الواجهة `HTTP 409` ويبقى الطلب **معلّقًا** ثم قابلاً لإعادة المحاولة — لا يتطبّق
نصف شيء. من اللوحة: صفحة «حوكمة التغيير» بأزرار موافقة/رفض.

## الأحداث ومرآة copy-engine

كل قرار مراجعة/لوحة ينشر حدثًا في ناقل العمليات (يحقق/تذكّر عبر `after=` ويُعكس إلى Redis اختياريًا
بعنوان `traderaig:state:events` — بدون سيرفر يعمل محليًا):

```powershell
python tools\tradraig.py events --after 0                       # كل الأحداث منذ البداية
python tools\tradraig.py events --topic change                  # قرارات اللوحة فقط
python tools\tradraig.py copy --json                            # مرآة قابلة للقراءة تتضمن نزاعات الحوكمة
```

`copy --json` يظهر `overrides` عندما يعكس المتابِع قرارًا متعارضًا (ترقية تليها عزل داخل النافذة) —
إشارة المشغّل «أعد فحص هذه الاستراتيجية».

## التعافي من الكوارث (backup / verify / restore)

نسخة ZIP واحدة بقائمة SHA-256 للحالة الدائمة (`.data` + السجل + المشاهدات + البرامج + `.proofs`):

```powershell
python tools\tradraig.py backup --out D:\backups --note "قبل ترقية أسبوعية"   # توقّع عمّقًا بالبيانات
python tools\tradraig.py verify  D:\backups\tradraig-backup-2026-09-24T….zip    # يعيد حساب كل تجزئة — يكتشف العبث
python tools\tradraig.py restore D:\backups\tradraig-backup-….zip --dry-run     # اقرأ النتائج قبل أي كتابة
python tools\tradraig.py restore D:\backups\tradraig-backup-….zip --force       # فقط حين تريد استبدال الحالة
```

الاستعادة **غير مدمرة** افتراضيًا: ملف موجود يختلف عن النسخة = تعارض يوقف الاستعادة حتى `--force`.

## الفحص الحي للأسلاك (live smoke)

تحقق لمرة واحدة أنّ الخادم الحقيقي يقلع وأنّ الكونسول يتحدث معه عبر HTTP الفعلي (غير مدمر:
`TRADERAIG_PERSIST=0` + `TRADERAIG_STATE_REDIS=0`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\smoke_live.ps1
# SMOKE: 7 steps, 7 passed, 0 failed
```

## تشغيل مستمر 24/7 على مضيف ويندوز (مراقب حيّية السوق)

### مزامنة سجل MT5 للقراءة فقط

يمكن للخادم استيراد صفقات MT5 إلى Experience Ledger تلقائيًا دون تشغيل
`/mt5/watcher` أو محرك التداول. هذه الميزة معطلة افتراضيًا. بعد التأكد من
أن جلسة الطرفية مسجلة الدخول، أضف إلى `.env`:

```dotenv
TRADERAIG_MT5_HISTORY_SYNC_ENABLED=1
TRADERAIG_MT5_HISTORY_SYNC_INTERVAL=60
TRADERAIG_MT5_HISTORY_INITIAL_DAYS=10000
```

أعد تشغيل API ليقرأ الإعدادات. أول دورة تطلب تاريخًا يصل إلى 10,000 يوم
(نحو 27 عامًا، وتشمل ما قبل عام 2000 بقليل)،
ثم تعيد قراءة آخر 7 أيام دوريًا؛ إزالة التكرار تتم عبر معرّف صفقة MT5 في
Experience Ledger. حدّ التاريخ المتاح يظل تابعًا لما يتيحه وسيط MT5 والطرفية،
لذلك لا تعني دورة ناجحة أن سجل الوسيط كامل. افحص
`GET /system/health` في الحقل `mt5_history_sync`؛ يعرض الحالة وآخر نجاح وعدد
السجلات، ولا يعرض رقم الحساب. أبقِ Algo Trading ومحرك MT5 مطفأين؛ هذه الحلقة
تستدعي `sync_history` فقط ولا ترسل أوامر.

لإيقاف الاستيراد، غيّر الإعداد إلى `0` وأعد تشغيل API.

مضيف التداول هو الطرفية + EA، ووظيفته نشر الأسعار فقط. المراقب `scripts\mt5_host_watchdog.py`
**لا يثق في أن العملية حيّة**: 종료 الوحيد المقبول هو **حداثة البيانات** (عمر أحدث إطار
`market\*.json` ≤ `MT5_WATCHDOG_MAX_AGE`، افتراضيًا 90 ثانية). هذا درسٌ مدفوع ثلاث مرات
في هذه البيئة: العملية كانت حيّة والنشر صامت في ثلاث حالات (رمز خاطئ، فشل كتابة `err 5002`،
و`tick.last = 0.0`).

```powershell
python scripts\mt5_host_watchdog.py                       # فحص واحد، بلا أي إعادة تشغيل
python scripts\mt5_host_watchdog.py --restart            # إعادة تشغيل الطرفية عند التقادم (مقيّدة: 3/ساعة + تهدئة 120s)
python scripts\mt5_host_watchdog.py --ensure-terminal     # تشغيل الطرفية إن كانت down (مهمة الإقلاع)
```

الطبقة الثانية: `scripts\ensure_backend.py` — بقاء **الخادم** حيًّا، وإعادة تأكيد كل حالة
تعيش **داخل العملية** وتموت معها. لماذا سكربت لا مجرّد مهمة `python main.py`: **ثلاث**
حالات من هذا النوع — الـpoller يعيده إقلاع الـAPI، لكن **مراقب `mt5` خيطٌ يبدأه فقط
`POST /mt5/watcher`**، و**مكتب paper يبدأه فقط `POST /paper/engine/start`**، و**حلقة CEX
تبدأه فقط `POST /cex/engine/start`**. فبعد كل إقلاع يبقى المصدر الأعلى صامتًا وتسقط
الـplane بصمت إلى `bridge:file` (رتبة 50)، أو يبقى مكتب paper مطفأً، أو تتوقف البورصة عن
النشر — والثلاثة سلوك **مصمَّم**، ولهذا هي الخطر: تبدو سليمة تمامًا.

```powershell
python scripts\ensure_backend.py                             # تأكّد أن :8000 سليم فقط
python scripts\ensure_backend.py --start-mt5-sync --interval 5   # + اربط السكك الأساسي وشغّل مراقبه
python scripts\ensure_backend.py --start-mt5-sync --start-paper-sync --start-cex-sync
```

> `--start-cex-sync` **لا يمرّر** `mode` أبدًا: بوابة `CEX_MODE`/`CEX_LIVE_ALLOWED` تبقى
> ملك `CEXEngine` وحده، وسكربت الإقلاع ليس طريقًا لتarming بورصة حقيقية. ويثبت اختبار أن
> حمولة الإقلاع = `{"interval": ...}` لا أكثر.

**إغلاق CEX ومصالحة الأوامر.** في `testnet` أو `live` يجب ضبط `CEX_ACCOUNT_ID`
على معرّف حساب CEX مسجّل، وأن يطابق venue الجاري، مع حفظ المفاتيح في مخزن
الحساب المشفّر عبر `/accounts/{account_id}/credentials`. عند ضبط هذا المعرّف
لا تُستخدم مفاتيح البيئة العامة بديلًا عن مفاتيح الحساب. قبل إرسال إغلاق،
يحفظ النظام نية account-scoped ذات client order id؛ ولا يُغلق المركز عند قبول
الطلب. تُحدّث الكمية والحالة فقط بعد استعلام Binance/OKX/Bybit عن حالة الأمر
والتعبئة التراكمية. تبقى النية قيد المصالحة بعد انقطاع الاستجابة أو إعادة تشغيل
الخادم، ويُمنع إرسال إغلاق ثانٍ لها. تحقق التشغيل المعتاد على mocks فقط؛ لا
يُعد ذلك إثباتًا لطلب حي أو testnet.

**مكتب paper داخل عملية الخادم، لا عملية مستقلة.** جرّب أوّلًا سكربت مستقل
(`scripts/paper_engine.py`) فاشتغل فعلًا ودوّر خط القرار على شموع MT5 حقيقية، ثم **حُذف**:
عملية ثانية = `MarketPlane` ثانية + `core.state` ثانية + opportunity board ثانية. سجلّها كان
يقول `Account state updated: balance=95974.73` بينما `/system/health` على `:8000` لا يعرف
شيئًا. حالتان قانونيتان متعارضتان تخللان 28.1، والفشل هنا **هادئ** لا صاخب. داخل العملية
صار كل تعبئة paper مرئية في `/opportunities` و`/learning/stats` و`/system/health`، والسلامة
بنيوية لا تصريحية: كل رمز يملك `PaperExecutor` (ويتحقّق الاختبار أنه ليس `LiveMT5Executor`
قطيعًا)، والمكتب يكتب في `position_manager_paper.json` منفصل فلا يطمس سجلّ التنفيذ الحيّ.

```powershell
curl.exe -s http://127.0.0.1:8000/paper/engine                                   # الحالة (مفتوح للقراءة)
curl.exe -s -X POST http://127.0.0.1:8000/paper/engine/start -H "Content-Type: application/json" -d "{\"interval\":30}"
curl.exe -s -X POST http://127.0.0.1:8000/paper/engine/stop
```

**اللوحة (`:8443`) خدمة مُشرَف عليها، لا خادم تطوير.** `scripts\ensure_dashboard.py` يقدّم
نسخة `dist/` **المُتحقَّق منها** عبر `vite preview` — لا `npm run dev`، لأن خادم التطوير
يُبقي HMR وmiddlewares الخاصة بـfigma/Storybook تعمل بلا مراقب، وهو سطح فشل جديد لا نريده
لـ24/7. الأمران (الكونسول والسكربت) يستخدمان **نفس متجه الوسائط ونفس اسم السجل**
(`logs\dash.*.log`) — ويؤكد اختبار أنهما لا يشغّلان خادمين مختلفين. الفحص يطلب المستند
الحقيقي لا مجرد منفذ مفتوح، و**يرفض الإقلاع فوق بناء مفقود** (رمز الخروج 3) بدل تقديم
صفحة بيضاء.

```powershell
python scripts\ensure_dashboard.py                          # تأكّد أن :8443 يقدّم فعلًا
Get-Content logs\dash.err.log -Tail 20                      # سجلّ vite preview
```

### ربط لوحة Firebase بواجهة Cloud Run

اللوحة المنشورة على Firebase Hosting تتصل بخدمة Cloud Run عبر المتصفح؛ لذلك
يجب ضبط عنوان API في **وقت بناء الواجهة**، والسماح لأصل Firebase المحدد في
CORS على الـAPI. تغيير عنوان Cloud Run وحده لا يحدّث إعدادات الواجهة ولا
يضيف CORS.

عنوان الخدمة الحالي:

```text
https://traderaig-api-i6dgrwom6a-uc.a.run.app
```

في `TAIG Dash\.env.production` عيّن `VITE_API_URL` إلى العنوان أعلاه، وأدخل
إعدادات Firebase Web العامة في `VITE_FIREBASE_*` (لا تضع أسرار الخادم هنا).
يجب أن يحتوي `operations\api.py` على الأصل الدقيق
`https://light-mountain-364518.web.app` ضمن `CORSMiddleware.allow_origins`.
لا تستخدم wildcard لـFirebase origins، ولا تغيّر مصادقة التطبيق أو IAM كحل
لمشكلة CORS.

انشر API من مصدر موثوق في `C:\TraderAIG` بعد مراجعة تغيير CORS فقط والتأكد من
أن قائمة ملفات الرفع لا تحتوي `.env`:

```powershell
Set-Location C:\TraderAIG
git --no-optional-locks status --short
gcloud meta list-files-for-upload | Select-String -Pattern '(^|[\\/])\.env($|[\\/])'
gcloud run deploy traderaig-api --source . --region us-central1 --project light-mountain-364518
```

إذا ظهر `.env` في قائمة الملفات، أوقف النشر وأصلح قواعد الاستبعاد أولًا.
بعد النشر، تحقق أن استجابة CORS تحمل الأصل نفسه:

```powershell
curl.exe -i -H "Origin: https://light-mountain-364518.web.app" `
  https://traderaig-api-i6dgrwom6a-uc.a.run.app/system/health
```

ثم من `TAIG Dash` ابنِ وانشر الواجهة إلى Firebase Hosting:

```powershell
Set-Location "F:\TraderAIG\TAIG Dash"
npm run build
firebase deploy --only hosting
```

لا تنشر الواجهة قبل نجاح تحقق CORS. `/system/health` قراءة عامة مقصودة، أما
الدخول والتغييرات فيبقيان محميين بمصادقة التطبيق. Cloud Run لا يملك جلسة
طرفية Windows/MT5؛ مزامنة صفقات MT5 يجب أن تعمل على مضيف Windows أو عبر جسر
منفصل ومصادق عليه، ولا تُشغّل `main.py --mt5` لهذا الغرض.

المهمّات المسجّلة على هذا الجهاز (تعملان بلا تدخل، ومجلد العمل `D:\TraderAIG`):

| المهمّة | التوقيت | ما تفعله |
| --- | --- | --- |
| `TAIG-MT5-Terminal-Start` | عند تسجيل الدخول | تشغّل الطرفية إن كانت down (idempotent، لا تشغيل مزدوج) |
| `TAIG-Backend-Start` | عند تسجيل الدخول | تتأكّد أن :8000 سليم + تعيد تأكيد **السكك الأساسي ومكتب paper وحلقة CEX** |
| `TAIG-MT5-Watchdog` | كل 5 دقائق | تقرير حيّية السوق إلى `logs\watchdog.log` — **تقرير فقط**، لا تعيد التشغيل |
| `TAIG-Backend-Watchdog` | كل 5 دقائق | **تعيد تشغيل خادم ساقط** وتعيد تأكيد السكك الأساسي ومكتب paper وحلقة CEX |
| `TAIG-Dashboard-Watchdog` | كل 5 دقائق | تعيد تقديم `:8443` فقط إذا توقّف عن الإجابة (idempotent؛ لا تلمس خادمًا حيًّا) |

**إقلاع اللوحة عند تسجيل الدخول**: لم يُسجَّل `TAIG-Dashboard-Start` كمهمّة لأن إنشاء مهمّة
بـ`ONLOGON` يتطلب **ترقية (elevated)**، وهذا الطرفية غير مرقّاة. البديل المُثبت هو ملف
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\TAIG-Dashboard-Start.cmd`
(إقلاع لكل مستخدم، بلا ترقية) — ومهمّة `TAIG-Dashboard-Watchdog` تبقَ مسار تعافٍ مستقل.
لمن يريد المهمّة بدل الملف، في **موجّه أوامر مرقّى**:

```powershell
schtasks /Create /TN "TAIG-Dashboard-Start" /SC ONLOGON /TR "C:\Python314\python.exe D:\TraderAIG\scripts\ensure_dashboard.py --port 8443 --wait 40 --log D:\TraderAIG\logs\dashboard_boot.log" /RL HIGHEST /F
```

**إثبات التعافي (2026-09-29)**: قُتل `:8000` **و** `:8443` معًا (محاكاة إقلاع نظيف) ثم
أُطلق المراقبان: عادتا **خلال 20 ثانية**، وأعد الإقلاع إنشاء **حلقة paper** (3 دورات بعد
القتل مقابل 47 قبله) و**حلقة CEX** (4 مقابل 66) — أي أنهما **أُعيد إنشاؤهما** لا أنهما
نجوا، وهذا هو الدليل على أن مسار الإقلاع يغطّي كل الحالات داخل العملية.

```powershell
Get-Content logs\watchdog.log -Tail 20          # آخر تقارير الطرفية
Get-Content logs\backend_boot.log -Tail 10      # آخر تقارير الخادم/السكك/paper/cex
Get-Content logs\dashboard_boot.log -Tail 10    # آخر تقارير اللوحة
Get-ScheduledTask -TaskName 'TAIG-*'            # حالة المهمّات
Unregister-ScheduledTask -TaskName 'TAIG-MT5-Watchdog' -Confirm:$false   # إزالة
```

`TRADERAIG_MARKET_BRIDGE=1` و`MT5_WATCHDOG_MAX_AGE=90` مضبوطان في `.env` على هذا المضيف،
وإلا فإن الطرفية تنشر في غرفة فارغة: الـpoller كان `active` بـ`passes: 17` و
`frames_seen: 0` لأنه يقرأ `D:\TraderAIG\bridge\market` بينما EA يكتب في
`%APPDATA%\MetaQuotes\Terminal\Common\Files\market`. أُصلح ذلك في `execution/bridge.py`
(`market_directory` يفضّل مجلد الطرفية الحقيقي، **مع الإبقاء على مسار ملف الأوامر كما هو**)،
والمراقب يقرأ الآن المرجع نفسه بدل حساب مسار خاص به.

إعدادات ثابتة (24/7 على لابتوب): `powercfg /change standby-timeout-ac 0`،
`hibernate-timeout-ac 0`، `disk-timeout-ac 0`، `monitor-timeout-ac 10`،
`powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0` (إغلاق الغطاء لا يُنم) —
و`AutoReboot=1` مفعّل مسبقًا. **قبل أي حساب حقيقي**: UPS + ترحيل إلى VPS ويندوز؛ انقطاع
الشبطة على جهاز مكتبي أثناء صفقة مفتوحة مخاطرة حقيقية.

## ذكاء المحفظة وتخصيص رأس المال (Phase A)

بوابة `portfolio_allocation` في حاكم المخاطر **تمرّ افتراضيًا** (استراتيجية بلا سقف
صريح لا تُحجب أبدًا هنا) وتصبح صلبة فقط حين يضع المشغّل سقفًا صريحًا لاستراتيجية:

```powershell
python tools\tradraig.py portfolio state          # تعرض المحفظة: إجمالي/صافي + لكل رمز/استراتيجية + تركّز
python tools\tradraig.py portfolio correlation     # ارتباط PnL بين الاستراتيجيات (تشتيت/تركّز؛ نافذة من 3 صفقات فما فوق)
python tools\tradraig.py portfolio alloc           # السقوف الصريحة الحالية + السقف المؤسسي
python tools\tradraig.py portfolio set --strategy s1 --cap 0.15    # سقف 15% — كل ما فوق 20% يُغلَّق لمستوى المؤسسة إلا بـ --allow-override
python tools\tradraig.py portfolio clear --strategy s1             # حذف سقف صريح = عودة للوضع الافتراضي (لا يُحجب)
```

السقوف دائمة في `portfolio/data/allocation.json` (حالة تشغيل، مستبعدة من git)؛
وضع سقف/إزالته يُسجَّل في سجل التدقيق (`allocation.set` / `allocation.clear`).

## الصلاحيات جهة الخادم (Entitlements، 28.17)

نقاط القرار (سياسة المخاطر، محرك/تنفيذ CEX وMT5، تخصيص رأس المال،
`research promote/quarantine/revalidate`، ونقاط RMI (`research/sources` السجل، `research/queue` قائمة البحث)، ومجاهر التغذية الخارجية (`webhooks/macro|sentiment|ssrn|news`)، `ops/review/apply`، طلبات التغيير،
ترقية/اختبار استراتيجيات المستخدم) تقفل على اشتراك **الهوية المُشغِّلة** قبل
أي تغيير دائم؛ اللوحة تعكس فقط ولا تمنح. لا هوية بعد = وضع bootstrap: البوابة تُبلَّغ `inactive`
وتمر بصدق (لا "مفتوحة مزيفة")؛ بمجرد وجود هوية تصبح صلبة.

**من هي المشغِّلة؟** تُحدَّد صريحًا بـ`IDENTITY_PRIMARY_EMAIL` (بريد المشغّل). بدونه
تُ-used أول هوية أُنشئت — وهو افتراض هشّ، لأن `rehydrate()` يعيد بناء الخريطة من
قاعدة البيانات بترتيب قاعدة البيانات لا بترتيب الإنشاء، فقد يتبدّل المشغّل بعد إعادة
تشغيل الخادم. بريد لا يطابق أي هوية = يسجّل تحذيرًا ويرجع لأول هوية.

```powershell
# بدّل المشغّل (يلزم إعادة تشغيل الخادم لتطبيقه)
$env:IDENTITY_PRIMARY_EMAIL = "founder@example.com"   # أو في .env
python tools\tradraig.py api /entitlements/status --get   # actor = المشغّل الفعلي؟
```

```powershell
python tools\tradraig.py api /entitlements/status --get   # هل البوابة فعّالة؟ من هو المشغّل؟
python tools\tradraig.py user list                        # من الهوية الحالية؟ ما خطتها وحالتها؟
```

`institutional` = **كل** الصلاحيات (`PLAN_ENTITLEMENTS[INSTITUTIONAL] = set(Entitlement)`):
`read_only, api_access, can_trade, can_copy, multi_account, can_manage_risk` — أي plans
أخرى جزئية. إنشاء هوية لا يعطي صلاحيات: الاشتراك يبقى `pending` حتى التفعيل.

**الخطر الذي أُزيل 2026-09-29 — لا تُرسل جسمًا فارغًا أبدًا.** كان
`POST /users/{id}/subscription/activate` يقرأ `payload.get("plan", "free")`، فكان
`{}` يعني «خفّض الخطة إلى free». ولأن `grant_plan_entitlements()` تستبدل مجموعة
الصلاحيات بالكامل، كانت POST واحدة بلا نية تُسقط `can_trade` عن المشغّل — وكذلك
`/mt5/connect` وكل مسارات القرارات مُقفَلة بهذه الصلاحية، تبدأ
`TAIG-Backend-Watchdog` فيتبدأف بملف 403 في очередتها التالية. **نظام يُخرج نفسه
عن الخدمة استجابةً لطلب مشوّه.** الآن: `plan` إلزامي يُذكر صراحةً (وإلا 400)، وإن
كانت الخطة تُفقد صلاحيات، يلزم `confirm_downgrade: true` (وإلا 409 يخبرك **أي**
الصلاحيات ستضيع بالاسم):

```powershell
python tools\tradraig.py user create --email founder@x.co --display "Founder" --plan institutional
python tools\tradraig.py api /users/<id>/subscription/activate --post   # أرسل {"plan": "institutional"} دائمًا
```

**سحب الصلاحيات كان يتسلّل من نفس الباب.** لم يكن revoking ممكنًا إلا كأثر
جانبي لـ«تفعيل» خطة أدنى، أي أن إعطاء السلطة وأخذها كانا عملية واحدة بلا اسم.
أُضيف مسار صريح، وهو الطريق الصحيح للسحب:

```powershell
# سحب مقصود وموثّق: يطلب تأكيدًا لأنك تسحب سلطتك أنت
python tools\tradraig.py api /users/<id>/subscription/revoke --post   # {"confirm_lockout": true, "reason": "..."}
```

`confirm_lockout` إلزامي عندما يكون الهدف هو المشغّل نفسه. ليس فحص أمان مصطنَعًا:
في نظام ذو مشغّل واحد، المشغّل هو المشغّل، فسحب صلاحياتك يزيل الصلاحية التي
تُقفل عليها سكك التداول، وستبدأ النداءات المحمية — بما فيها نداءات الإقلاع
الخاصة بالمراقب — بالـ403. وأحيانًا هذا هو المطلوب بالضبط (إيقاف النظام عن
التداول)، فالقرار يُترك لك لكن **بكلمة صريحة**، لا يقول صامت.

**حذف المستخدم كان مستحيلًا أيضًا**، فسحب الوصول كان إمّا تعديل قاعدة البيانات
يدويًا أو استعمال فخّ التخفيض. الآن:

```powershell
# الترتيب مفروض: يجب السحب أولًا، ثم الحذف
python tools\tradraig.py api /users/<id>/subscription/revoke --post   # بريدك
python tools\tradraig.py api /users/<id> --delete --params confirm=true
```

حذف مستخدم له اشتراك نشط مرفوض (409) لأن حذف سجل ما زال يحمل صلاحية هو نفس
الإزالة الصامتة التي أُغلق بابها، موصوفًا بشكل أضعف. وحذف المشغّل نفسه يحتاج
`?confirm=true`، لأنه لا يزيل مستخدمًا فحسب بل يغيّر **من** هو المشغّل — وإن لم
يبقَ أحد عادت البوابة إلى bootstrap، أي reopen لكل ما يسمح به bootstrap.

الحالة الفعلية: `active + institutional` يعطي `can_trade` + `can_manage_risk`؛
`active + pro` يعطي `can_trade` فقط؛ `pending/free` لا يعطي شيئًا. الرفض يُسجَّل
`entitlement.denied`. القنوات تكون بلا أذونات فعلية — الهدف: المشغّل الحقيقي يفعّل اشتراكه من
نفسه بعد أن يكسبه عبر `/payments/charge` أو يُفعّله مباشرة عبر `/users/{id}/subscription/activate`
(المسار ذاته الذي استخدمته لوحة الدفع). **تغيّر 2026-09-29:** لم تعد قنوات الفوترة مفتوحة بلا
قيد؛ `POST /payments/charge` صارت مقيّدة بملكية السجل نفسه (انظر «حدود العزل» أدناه). بقي
مفتوحًا بالتصميم `POST /payments/webhook` وحده — نقطة عامة يوقّعها المزوّد ولا جلسة لها.

## حدود العزل: هذا نظام ذو مشغّل واحد، وليس متعدّد المستأجرين (2026-09-29)
**اقرأ هذا قبل أن تشرح للناس ما يفعله النظام.** المشروع لا يملك طبقة مصادقة على
`FastAPI`: لا JWT ولا جلسة ولا تحقق من هوية المتصل. كل من يصل إلى المنفذ يُعامَل
كـ**المشغّل الذي يختاره الخادم** (`IDENTITY_PRIMARY_EMAIL`، أو أول هوية إن غاب).
`core.state` حالة قانونية واحدة مشتركة، ومحرك واحد، وledger واحد. في النظام
المستقبلي متعدد المستأجرين، لا شيء هنا معزول.

ما أُضيف في 2026-09-29 ليس مصادقة، بل حدّ صدق:

| المسار | قبل | بعد |
| --- | --- | --- |
| `GET /users/{id}` · `GET /users/{id}/can/{ent}` · `GET|PUT /users/{id}/risk-policy` · `GET /payments/wallet/{id}` · `POST /users/{id}/subscription/activate` | يقبل أي `user_id` من المتصل | `403` إن لم يكن سجل المشغّل |
| `POST /payments/charge` | **يقبل `user_id` من الجسم ويفعّل اشتراكًا حقيقيًا** | `403`؛ لا يقدر على الفوترة إلا لنفسه |
| `POST /payments/refund` | يقبل `user_id` من الجسم | المالك يُستنتج من `charge_id` لا من مُدخل |
| `POST /payments/webhook` | مفتوح | مفتوح **بالتصميم** (نقطة مزوّد عامة موقّعة) |

في وضع bootstrap (لا مشغّل بعد) تمر الطلبات كلها: لا مالك لتحميه، والتثبيت الجديد
يحتاج أن يشتري اشتراكه. وبمجرد وجود مشغّل يصير الحد صلبًا، والرفض يُسجَّل
`ownership.denied`. ومعرّف غير مملوك يُرجع `403` سواء وُجد أو لم يوجد، حتى لا يتحوّل
الفرق بين `404` و`403` إلى أداة لتعداد المستخدمين.

```powershell
# من يتصرّف الآن؟ وما حدود النظام؟ (يعمل بلا مصادقة — اقرأ النص أعلاه)
python tools\tradraig.py api /system/health --get      # tenancy.model = single-tenant, authenticated = false
python tools\tradraig.py api /entitlements/status --get
```

**ما لا يفيده هذا الإصلاح:** `_guard` يقيس الصلاحيات على المشغّل الذي *يختاره
الخادم*، ولا أحد يُعرَّف أبدًا — فكل متصل يملك أصلًا سلطة المشغّل. `ownership`
يمنع تحويل تلك السلطة إلى سجل مستخدم آخر، ولا يثبت *من* المتصل. العزل الحقيقي
(دولة قانونية ومصادر الخاصة المخصصة لكل مستخدم + متصل مُصادَق) بند مفتوح في
`PROJECT_MAP` Phase A.

**فجوة حوكمة مفتوحة:** لا يوجد مسار لحذف مستخدم ولا لسحب اشتراك. سحب الوصول
هنا = تعديل قاعدة البيانات يدويًا، أو استعمال `subscription/activate` بـ`plan: "free"`
— وهو نفس فخّ الترقية الصامتة. لا تستعمل هذا كوسيلة إدارة.

## خزنة الأسرار (Secrets Vault، 28.18)

مفاتيح CEX وStripe/Pi تُخزَّن مشفّرة عند الراحة (Windows DPAPI) ولا تُطبع أبدًا.
الكونسول يمر عبر API حصرًا ويُظهر **bool الحالة فقط** — لا قيمة سرية في أي رد:

```powershell
python tools\tradraig.py secrets status                          # أي خانة مضبوطة؟ (SET/env فقط، بلا قيم)
python tools\tradraig.py secrets set --slot cex.okx.demo_api_secret --value "..."   # تفعيل/تدوير (لا يُصدّر)
python tools\tradraig.py secrets delete --slot cex.okx.demo_api_secret             # إبطال → يتراجع إلى env
```

الكتابة/الإبطال خلف `_guard(API_ACCESS)` (مؤسسي فقط) ما إن توجد هوية، موثَّقة
`secrets.set/secrets.delete` في `/audit`. أي خانة لم تُضبط تتراجع إلى متغير البيئة
(bootstrap). على غير-Windows، الخزنة ترفض الحفظ بلا تشفير (لا ملفات نصابة) —
المفاتيح تبقى env.

## المصادقة (Authentication، 28.19)

**الحالة الافتراضية: `TRADERAIG_AUTH=0` — المصادقة غير مفعّلة.** ليس هذا اختصارًا:
النظام يعلن ذلك صراحةً في `/system/health` بدل أن يرتدي بابًا لا يحترمه. فعّل
enforcement فقط بعد إتمام الخطوات أدناه **كلّها**، لا جزئيًا.

### ما الذي يتغيّر عند `TRADERAIG_AUTH=1`

| | enforcement مُطفأ (افتراضي) | enforcement مُفعّل |
|---|---|---|
| طلبات القراءة `GET` | مفتوحة | **مفتوحة عمدًا** |
| `POST/PUT/PATCH/DELETE` | مفتوحة | تحتاج جلسة أو `X-Service-Token` |
| `GET /auth/session` | يعرض "لا جلسة" | يعرض الجلسة إن قُدِّمت |
| `POST /auth/logout` | يعمل فقط بتوكن صالح | يتطلب جلسة (مستثنى من القائمة المفتوحة عمدًا) |

**القراءات تبقى مفتوحة لسبب بنيوي:** _state is one shared `CanonicalState`_. قفل
القراءات على مشغّل واحد لا يُخفي أي بيانات (المستخدم يقرأ state المشغّل نفسه
بأي حال) — بل يُنتج واجهة توهم عزلًا غير موجود. من يريد عزلًا حقيقيًا هو بند
**العزل لكل مستخدم** في `PROJECT_MAP`، وهو ليس هذا الإصلاح.

### خطوات التفعيل (بالترتيب — الترتيب جزء من الإصلاح)

```powershell
# 1) أنشئ المستخدم إن لم يكن موجودًا، وفعّل اشتراكه (enforcement مُطفأ الآن)
python tools\tradraig.py users create --email "you@yourdomain.com"
python tools\tradraig.py secrets status

# 2) اضبط كلمة مرور المشغّل (12 حرفًا على الأقل، لا تُطبع ولا تُصدَّر)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/password `
  -Body (@{password="<a-long-one>"} | ConvertTo-Json) -ContentType "application/json"

# 3) اضبط رمز الآلة للمراقب والكونسول — قبل التشغيل بلاه تُقفل خطوطهما
$env:AUTH_SERVICE_TOKEN = "<generated>"   # أو: secrets set --slot auth.service_token
# vault slot `auth.service_token` يُقرأ تلقائيًا عند غياب المتغير
# عند غياب الرمز تُرجع service_headers() قيمة فارغة (لا header مزيّف)،
# فيعرف الـAPI سبب الرفض بدل أن يبدو محاولة اختراق.
# scripts/smoke_live.ps1 لا يحتاج رمزًا: يقرأ /health فقط وهي قراءة مفتوحة عمدًا.

# 4) تحقق أن الباب حقيقي قبل أن تعتمد عليه
Invoke-RestMethod http://127.0.0.1:8000/system/health | Select-Object -ExpandProperty auth
```

`/system/health.auth` يعرض `enforcement_enabled`, `reads_gated` (يجب أن يبقى
`false`), `service_token_configured`, `token_ttl_seconds`. قبل رفع `TRADERAIG_AUTH=1`
تأكّد أن `service_token_configured: true` — وإلا فقدت المراقب حيّة السوق عند أول
POST.

### مسار الاستعادة (مهم)

**تفعيل enforcement قبل ضبط كلمة المرور باب أحادي الاتجاه:** لا أحد يستطيع
الدخول، فلا أحد يستطيع ضبط كلمة مرور. الاستعادة المتعمّدة:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/password `
  -Headers @{"X-Service-Token"="<machine-token>"} `
  -Body (@{password="<a-long-one>"} | ConvertTo-Json) -ContentType "application/json"
```

هذا الإجراء مخصّص للـbootstrap عندما **لا توجد كلمة مرور بعد**؛ لا يعيد ضبط كلمة
مرور موجودة. لاستعادة كلمة مرور نشر منسية:

1. افتح اللوحة على `http://localhost:8443`؛ رابط استعادة Firebase يُحوّل
   `127.0.0.1` إلى `localhost` لتجنّب `auth/unauthorized-continue-uri`. إذا ظل
   الخطأ، أضف `localhost` إلى Firebase Authentication → Authorized domains.
2. في تبويب **كلمة مرور النشر** اختر **نسيت كلمة مرور النشر؟ استعدها عبر Firebase**.
   إن كانت كلمة مرور Firebase مجهولة، اطلب رابطها أولًا من **حساب Firebase**،
   ثم ارجع وسجّل الدخول ببريد المالك الموثّق.
3. أدخل كلمة مرور نشر جديدة لا تقل عن 12 حرفًا وأكّدها. يقبل الخادم الاستعادة
   فقط عند تطابق البريد الموثّق مع `IDENTITY_PRIMARY_EMAIL` وكون تسجيل Firebase
   حديثًا (خلال 10 دقائق). بعد النجاح ارجع إلى تبويب **كلمة مرور النشر** وسجّل
   الدخول بها.

المسار `/auth/password/recover` لا يقبل كلمة مرور أو رمز خدمة كبديل عن إثبات
Firebase؛ وتغيير كلمة المرور العادي عبر `/auth/password` ما زال يتطلب الحالية.

### مَن يتصرّف باسم المشغّل (مهم — هذا ما تفعله الجلسة فعلاً)

الجلسة **لا تختار** المشغّل، بل **تحدّده**: من قدّم توكنًا صالحًا يتصرّف بتلك
الهوية لا بهوية `IDENTITY_PRIMARY_EMAIL`. لهذا السبب:

- مستخدم ثانٍ له كلمة مرور **لا يستطيع** قراءة أو تعديل سجل المشغّل
  (403 من `_own`)، لكنه يستطيع الوصول إلى سجله هو.
- بوابة الصلاحيات `_guard` تُقيَّم على صاحب الجلسة أيضًا، فمستخدم `free` لا
  يستطيع `can_trade` لمجرد أنه يعرف كلمة مروره.
- **رمز الآلة `X-Service-Token` يتصرّف عمدًا باسم المشغّل**: المراقب يصون خطوط
  المشغّل نفسه، وليس هذا تصعيدًا لامتياز.
- **حذف مستخدم يُبطل جلسته فورًا** (يُتحقق من وجود الحساب مع كل توكن)، فـ
  `DELETE /users/{id}` إلغاءٌ حقيقي لا مجرد حذف سجل.

قبل هذا التصحيح كانت الجلسة **تثبت كلمة المرور فقط ولا تغيّر شيئًا**: كل
الفحوص كانت تقارن بهوية المشغّل التي يختارها الخادم، فكان مستخدم ثانٍ يقرأ سجل
المشغّل عبر نفس الحارس `_own` المضاف لمنع ذلك بالضبط.

### قيود صريحة

- `hash` بـscrypt (stdlib، بلا تبعية جديدة)، والتوكن HMAC بسر من
  `auth.token_secret` في الخزنة (يتنازل إلى `AUTH_TOKEN_SECRET` env).
- مدة الجلسة 12 ساعة. `logout` يُبطل التوكن **بشكل دائم**: يُكتب `jti`
  + تاريخ الانتهاء في `TRADERAIG_REVOCATION_FILE` (افتراضيًا
  `.data/session_revocations.json`) بكتابة ذرّية (`tmp` ثم `os.replace`)،
  وتُحمَّل عند الإقلاع ويُقلَّم ما انتهت صلاحيته. **إعادة تشغيل Backend لا
  تُحيي الجلسة المُبطلة.** الملف يحمل `jti` وتاريخ انتهاء فقط — لا سر ولا
  رمز كامل. إن كان الملف تالفًا أو غير قابل للكتابة، يقلع النظام ويسجّل
  `revocation_durable: false` في `/system/health` بدل أن يسقط.
- بريد خاطئ وكلمة مرور خاطئة يعطيان **نفس** 401 ونفس الرسالة (لا فحص تعداد
  مستخدمين)، والفشل يُسجَّل في `/audit` بدون كلمة المرور.
- المصادقة **ليست** multi-tenancy ولا تجعل `user_id` في URL سلطة — انظر
  «حدود العزل» أعلاه.

## محرك الفرص (Opportunity Engine، 27.10/28.11)

الفرصة ليست صفقة: كل إعداد يمرّ الفحص المؤسسي ويُسجَّل بدليله الكامل قبل أي تنفيذ.
الافتراضي `TRADERAIG_OPPORTUNITY_GATE=0` يُبقي التنفيذ المحكوم الآلي (مع تسجيل كل فرصة)،
ووضع التأكيد `=1` يوقف التنفيذ التلقائي حتى قرار المشغّل الصريح:

```powershell
python tools\tradraig.py opportunity status                 # gate +counts
python tools\tradraig.py opportunity list                   # كل الفرص (الأحدث أولًا)
python tools\tradraig.py opportunity list --status qualified
python tools\tradraig.py opportunity show --id OPP-XXXX      # الدليل الكامل + سجل الحالة
python tools\tradraig.py opportunity approve --id OPP-XXXX   # CAN_TRADE (mode=confirm فقط)
python tools\tradraig.py opportunity reject --id OPP-XXXX --reason "جلسة ملغاة"
```

الموافقة **لا تنفّذ الصفقة**: تضع `approved` + `execute_pending`، ثم ينفّذها خط الأنابيب على
الشمعة التالية بفحص Risk Governor جديد وقت التنفيذ (رفض متأخر = رفض صريح). الرفض يتطلّب
`CAN_MANAGE_RISK`. كلا القرارين موثّق في `/audit` (`opportunity.approve/reject`).
لوحة `decision/data/opportunities.json` محدودة (250) ومكتوبة بتأخير، والانتقالات المحكومة
تُكتب فورًا.

يحمل الدليل `evidence.episode` ملخصًا رصديًا للحلقة الحالية (`setup_window.mode=per_bar`):
يتغيّر المعرّف مع المصدر/الاستراتيجية/الرمز/الاتجاه/الإطار/الشمعة أو نطاق الحساب؛ لا تُحفظ
قيمة الحساب الخام. `attempt_count` يزيد قبل استدعاء المنفّذ فقط، وتعرض الحلقة أحدث نتيجة
وفئة/رمز رفض. عدد الحلقات الدائمة محدود بـ1000 وتُحفظ مع اللوحة؛ هذا السجل لا يدمج الفرص
ولا يفرض cooldown أو يمنع التنفيذ. راجع `tradraig opportunity show --id OPP-XXXX`.

## خدمة إدارة حسابات التحديات (Challenge Management، 34)

الخدمة تُشترى كمنتج مستقل بـ **$9.99** (`challenge_basic`)، وهي **ليست** خطة اشتراك ولا
تمنح صلاحية التداول (`grants_trade_permission=false`). الخطة المؤسسية لا تشمل
`challenge_management` عمدًا: مصدر واحد للحقيقة، وإلا صار لدى العميل المؤسسي جوابان لسؤال
«هل الخدمة مُفعّلة؟» (34.18).

الدفع وحده **لا يكفي** لبدء أي تنفيذ: التفعيل يأتي من نظام الفوترة فقط — sandbox يسجّل
`SUCCEEDED` مباشرة، والمزوّد الحي يترك الشحن `PENDING` حتى يصل **webhook موثّق التوقيع**
(34.2). لا تفعّل الخدمة يدويًا بعد أن يقول لك متصفحك أن الدفع نجح.

```powershell
python tools\tradraig.py products                              # الكتالوج + ما هو مملوك
python tools\tradraig.py challenge status                      # الحالة التجارية + headroom
python tools\tradraig.py challenge policy                      # ملخص السجل + الحسابات
python tools\tradraig.py challenge policy --provider-name DemoProp --program "Classic 2-Step"
python tools\tradraig.py challenge buy --user <user_id>        # شراء 34.19 بالسعر من الخادم
```

### تسجيل حساب مباشرة دون تحقق

في صفحة **الحسابات**، اختر المصدر والنوع ثم **Direct · unverified**. لا تُدخل
بيانات اعتماد في هذا المسار؛ يرسل فقط هوية المنصة ونوع الحساب المعلن. لا يُجرى
فحص ولا يُنشأ خط أساس أو تفويض تداول، ويُسجّل مصدر الحساب
`direct:unverified_assertion`. المالك الأساسي المهيّأ مستثنى من شرط الاشتراك،
لكن `CAN_TRADE` يظل مطلوباً؛ بقية الهويات تحتاج اشتراكاً نشطاً غير منتهٍ مع
`CAN_TRADE`. يفرض الخادم ذلك على `POST /accounts` واعتماد onboarding،
بصرف النظر عن حالة زر الواجهة.

حسابات التحدي لا تتجاوز السياسة: يجب أن يكون للحساب/الخادم ربط مسجل وسياسة
نافذة سارية، وإلا يُرفض التسجيل. بيانات الاعتماد خطوة مستقلة
وتبقى بوابات الخزنة وحاكم المخاطر منفصلة.

### تجهيز سياسة بطولة MT5 شهرية

في صفحة **الحسابات**، اختر MT5 ثم نوع الحساب `challenge`. أدخل المزوّد والخادم
والدخول، ثم بيانات الفعالية ومراجع الشروط ومصادر الساعة. نافذة الفعالية لها
إزاحة UTC مستقلة عن إزاحة ساعة خادم MT5؛ السياسة ذات الأوقات الدقيقة تحتاج
إزاحة نافذة موثّقة. قيمة «November Clash» المعبأة مسبقًا تخص نوفمبر فقط؛ لا
تستخدمها لفعالية شهر لاحق. لكل فعالية شهرية إصدار جديد وشروطها ومصادرها؛ لا
تستنتج قواعد الشهر الجديد من الشهر السابق.

تُقرأ السياسة والروابط الموجودة أولًا؛ الإصدار الموجود بشروط مختلفة أو ربط
الحساب ببرنامج آخر يُرفض ولا يُستبدل. بعد الإقرار بأن الحساب مسجل في البرنامج،
يحفظ المسار السياسة والربط ثم يبدأ فحص MT5 للقراءة فقط. مصدر الربط وصفٌ لإقرار
المشغّل وليس تحققًا مستقلًا من الموقع. فشل الفحص لا يتراجع عن السياسة/الربط
المسجلين، ولا يعني اعتماد الحساب. الفحص لا ينشئ سجل الحساب أو خط أساس، ولا
يخزن بيانات اعتماد أو يشغّل التداول؛ مراجعة التقرير ثم اعتماد الحساب والتداول
خطوات منفصلة. يمكن بدلاً من الفحص اختيار التسجيل المباشر، لكن تظل متطلبات
`CAN_TRADE` والربط والسياسة كما هي؛ ويلزم غير المالك باشتراك نشط غير منتهٍ.
يظل الحساب معلّماً غير متحقق.

- السعر والمدة والصلاحية تُقرأ من `governance/products.py` على الخادم؛ لا يمكن للعميل أن
  يشتري بسعر يختاره أو صلاحية يختارها.
- `challenge buy` يطلب `user_id` صراحةً. على هذا المضيف (single-tenant) الشراء لهوية غير
  الهية الفاعلة يرجع **403 ownership denied** — وهذا هو السلوك الصحيح.
- **لا تحذّر من `bootstrap=True`**: يعني أنه لا توجد هوية فاعلة بعد، فليس هناك من ندفع له.
  يمرّ التهيئة الأولى، ويبقى `Risk Governor` رافضًا حتى الدفع.
- `challenge status` يعرض أيضًا `trade permission: no` — هذا مقصود: الخدمة تحمي حسابًا ولا
  تمنح تفويضًا بالتداول.

### البوابة عند الصفقة، لا عند اللوحة

الحكم الحقيقي يقع في `RiskGovernor` قبل كل صفقة على حسابChallenge مُسجَّل
(`TRADERAIG_CHALLENGE_PROGRAM`). سلّم الأذونات (§34.7) يُطبَّق الإقلاع الأكثر تقييدًا:

| الإذن | على الصفقة | المعنى |
| --- | --- | --- |
| `allow` | تمر | الطلب داخل كل الحدود |
| `allow_reduced_risk` | تمر **مُصغَّرة** | الطلب يتجاوز الغرفة الآمنة لكنه يبقى داخل الغرفة المتبقية، فيُعاد التحجيم (34.9/34.23) |
| `allow_only_high_quality` / `restrict` / `protect` / `halt` | تُرفض | راجع `risk_vetoes` |
| — | ترفض | لم تُشترَ الخدمة، أو لا سياسة، أو أساس خط أساس غير موثوق |

مثال 34.23 بالحروف: استراتيجية تريد **$700** والحساب يسمح بـ **$420** ← يُعاد التحجيم إلى
≤ $420 ثم تحكم الحوكمة. والمقاس النهائي ملتزم **أضيق** قيد (34.9).

> **إن كان خط الأساس مفترضًا (غير موثوق)** أو كانت السياسة غير موثّقة، فالغرفة **لا تُقدَّر كـ 0**؛ تُعرض
> `unknown` ويُرفض التداول. رقم مبني على خط أساس مفترض «دقيق» هو أخطر رقم في هذه الشاشة.

## التحقق اليدوي من إحالات العروض

1. يفتح المستخدم المسجّل صفحة **العروض** وينشئ رابط المزوّد، ثم يشتري التحدي
   المؤهل خارج TraderAIG ويرسل طلب التحقق من سجل الإحالات.
2. يراجع المشغّل الطلب في صفحة العروض؛ يطابق بريد/هوية مستخدم TraderAIG مع سجل
   الإحالة وحساب المستخدم في الموقع الرسمي للمزوّد قبل اتخاذ القرار.
3. يعتمد الطلب فقط عند ظهور شراء التحدي المؤهل في سجل المزوّد؛ الاعتماد يمنح
   المنتج المرتبط بالعرض من الكتالوج. رفض الطلب لا يمنح استحقاقاً.

الرابط أو النقرة أو التسجيل أو webhook موقّع **ليست وحدها إثبات شراء**. لا
تعتمد بناءً على قول المستخدم. حالياً يمر ForTraders عبر هذه المراجعة اليدوية؛
يمكن إضافة مزوّد آخر بتسجيله نشطاً مع رابط تتبع موثوق وقالب `{affiliate_code}`
إن كان يستخدم رمز إحالة، ثم إنشاء عرض يربطه به. لا تغيّر المزوّد من الواجهة
ولا تفترض أن لديه API للتحقق.

عرض `challenge_basic` صالح **30 يوماً بالضبط**، بلا مهلة سماح أو تجديد تلقائي؛
يُقرأ السعر والمدة من كتالوج الخادم. الاستحقاق لا يمنح إذن التداول، وتظل
بوابات الحساب والمخاطر مستقلة. قائمة المراجعة والاعتماد/الرفض تتطلبان
`API_ACCESS` (المشغّل المؤسسي)، وتُسجل القرارات في التدقيق.

## عرَض → إجراء (Symptom → Action)

| العرَض | التفسير | الإجراء |
| --- | --- | --- |
| `POST /accounts` أو اعتماد onboarding يرجع 403 | المستخدم العادي لا يملك اشتراكاً نشطاً غير منتهٍ أو لا يملك `CAN_TRADE`؛ المالك الأساسي المهيّأ مستثنى من شرط الاشتراك فقط | راجع `subscription_status` و`owner_override` و`CAN_TRADE` في `/entitlements/status`؛ لا ترسل هوية مالك في الطلب |
| `market_data` في `/system/health` يعرض `feeds: []` وبطاقات السوق فارغة | لا يوجد مصدر مسجَّل: المستهلكة (engine/live) لم تبدأ أو لم يتصل الطرفية | `GET /market/feeds` لرؤية المصادر المسجَّلة، ثم شغّل `python main.py --mt5` (أو `--cex`)؛ صفر بطاقات يعني بيانات غير موجودة، لا بيانات مخترعة |
| فحص حساب `challenge` يقول `challenge_requires_binding` أو `challenge_requires_policy` | لا يوجد ربط MT5 موثّق أو سياسة سارية لهذا البرنامج | من **الحسابات** راجع شروط الفعالية الحالية ومصادرها، وسجّل إصدارًا وربطًا مستقلين؛ لا تنسخ سياسة شهر سابق ولا تعتمد الحساب من رسالة الفحص وحدها |
| `GET /market/quote` يعرض `freshness: stale` | التكة الأخيرة أقدم من `stale_quote_seconds` — السوق واقف أو الطرفية مقطوعة | راجع `age_seconds` في نفس الرد؛ إن كان الطرفية متصلًا فانظر `/bridge/status` (جلسات الجسر) و`GET /bridge/market` |
| `GET /bridge/market` يعرض `rejected` غير صفر | إطار طرفية مرفوض بسببه (رمز مفقود/إطار غير معروف/قيمة مبتورة/عرض أحادي الجانب/بلا وقت تكة) | الحقل `reason` في آخر الرفضات يذكر السبب بالضبط — لا تُصلح بإدخال قيمة تقديرية، بل أصلح مُنتِج الإطار في الطرفية |
| proxy يعيد `accepted: false` مع `trade forwarding disabled` | إطار تداول قديم لم يعد مقبولًا عبر الجسر | هذا متوقع؛ استخدم مسار `LiveMT5Executor` المحكوم. أعد ترجمة EA الحالي وانشره قبل أي ربط، ولا تعتبر ملف `.ex5` قديمًا معطّلًا |
| الطرفية لا تنشر أي إطار والـExperts log نظيف | ثلاثة أسباب صامتة تعلّمها ربط حقيقي: (1) المسار المطلق تحت Common خارج صندوق MQL5 فيعيد `err 5002` — يجب أن يكون المسار **نسبيًا** مع `FILE_COMMON`، والنتيجة على القرص `<TERMINAL_COMMONDATA_PATH>\Files\market\<SYMBOL>.json`؛ (2) الرمز يجب أن يكون رمز الـchart لا `InpSymbolFilter`؛ (3) الرمز الذي يملأ bid/ask فقط (BTCUSD) يُنشر بعد إصلاح شرط `last > 0` | تحقق من `Experts` log: TraderAIG يطبع `cannot write ... (err N)` مرة واحدة لكل جلسة مع `commonRootWritable`. واضبط `MT5_COMMON_DATA` على `<TERMINAL_COMMONDATA_PATH>\Files` |
| لا تصل إطارات السوق من الطرفية رغم أن التداول يعمل | قناة السوق مغلقة افتراضيًا، أو الرمز غائب | اضبط `TRADERAIG_BRIDGE_TOKEN` على الطرفين (وإلا فالقناة مفتوحة محليًا) وشغّل `python scripts\mt5_bridge_proxy.py --market`، وللاستطلاع المنفصل شغّل الخادم بـ `TRADERAIG_MARKET_BRIDGE=1` |
| ردّم `Risk governor` يقول `challenge management not entitled` | الحساب على حساب تحدي والخدمة لم تُشترى | `python tools\tradraig.py products` → `challenge buy --user <id>` — الدفع عبر المحافظة إلا الخارجًا (؛ 34.15) |
| `shadowed` يظهر مصدرًا مثل `bridge:file` تحت نافذة `mt5` | هذا هو السلوك الصحيح: مصدر أدنى رتبة لا يزيح مالك النافذة | لا إجراء — الوصول إلى `GET /market/data` يعرض `single_source` و`source` الحقيقيين |
| `start backend` لا يستجيب | فشل في الإقلاع | اقرأ `logs\backend.err.log` ثم `stop backend` + `start backend` |
| شارة `MOCK PREVIEW` باللوحة | الواجهة متوقفة | `start backend` ثم حدّث الصفحة |
| `/system/health` overall=Degraded فقط في `reconciliation` | لا سوق حي — متوقع | لا إجراء |
| `/mt5/engine` يعرض خطأ `MT5 account sync failed` | قراءة الحساب لم تنجح؛ الدورة توقفت قبل المصالحة وقرارات السوق بدل استخدام بيانات حساب قديمة | افحص اتصال الطرفية و`last_error` في `/mt5/status`؛ المحرك يعيد المحاولة في الدورة التالية. لا تكرر تمكين التداول لتجاوز فشل القراءة |
| أول تشغيل حي بعد إعادة تشغيل API يرفض مع `mt5_reconciliation_fresh` والحساب لديه مواضع مفتوحة | canonical state بدأ فارغًا؛ المقارنة الأولى ترى مواضع المنصة `missing_local` ثم تستوردها، فيفشل فحص البدء الأول | راجع `/execution/reconciliation` وحالة المنصة؛ بعد التحقق من الحساب والمواضع الفعلية، أعد طلب البدء مرة واحدة. لا تعتبر إعادة المحاولة إثباتًا لاستعادة سجل المصالحة التاريخي؛ هذا الحد موثق ضمن S1-B4 |
| بطاقة Paper ثابتة | لا فرص مسجّلة بعد (المصدر الآن حقيقي) | `tradraig opportunity list` — المنفذ الحي `/paper/requests` يعرض سجل الفرص الحقيقي بلا أي `pnl` مُختلق |
| بطاقة الاشتراك ثابتة 404 | لا هوية بعد — بدون تزوير | `python tools\tradraig.py user create --email exec@institution.com --display "Omar Haddad" --plan institutional` ثم حدّث اللوحة |
| عرض الهويات | تعرف من يملك ماذا | `python tools\tradraig.py user list` |
| تحذيرات المخاطر / سجل التعلّم فارغان | لا تمرين سوقي بعد — لا تزوير | `python tools\tradraig.py exercise` (ملء حقيقي داخل العملية) ثم حدّث اللوحة |
| متابعة حالة التمرين | جارٍ / آخر تشغيل / مدته | `python tools\tradraig.py exercise --status` |
| `doctor` يخرج 1 | فشل حقيقي (API/Ollama/… متوقف) | نفّذ ما يعرضه العمود "fix" |
| استراتيجية مرفوضة بسبب "capital budget consumed" | يُوجد سقف تخصيص صريح لها وقد استُنفد | `python tools\tradraig.py portfolio alloc --json` لرؤية السقف، ثم زِد `--allow-override` أو clear |
| نقطة قرار رجعت `403 entitlement '...' required` | الهوية الأساسية لا تملك الصلاحية (اشتراك pending/ناقص) | افحص `user list` — فعّل الاشتراك (`/users/{id}/subscription/activate`) أو قم بترقية الخطة؛ الرفض موثّق في `/audit` |
| `secrets set` رجع 403 | الخزنة تتطلب API_ACCESS (مؤسسي) لدى وجود هوية | `tradraig user list` ثم تفعيل الخطة المؤسسية من الهوية الأساسية |
| `secrets status` لا يعرض قيمًا | هذا التصميم (لا تسريب عبر أي سطح) | القيم الحقيقية في الخزنة؛ للتحقق الأعمى جرّب `api /secrets/status --get` واطلع على التوقيت/backend فقط |
| فرصة `qualified` لا تُنفَّذ | `TRADERAIG_OPPORTUNITY_GATE=1` — الموافقة مطلوبة | `tradraig opportunity approve --id OPP-XXXX` (سطر `approved` + `execute_pending=true`)؛ التنفيذ يbart عند الشمعة التالية |
| `opportunity approve` رجع 403 | الموافقة تتطلّب `CAN_TRADE` لدى وجود هوية | `tradraig user list` ثم تفعيل الاشتراك (Pro فأعلى) من الهوية الأساسية |
| `opportunity reject` رجع 403 | الرفض يتطلّب `CAN_MANAGE_RISK` (مؤسسي فقط) | فعّل الخطة المؤسسية؛ الرفض موثّق في `/audit` |
| `opportunity approve` رجع 409 | الفرصة ليست `qualified` (مرفوضة/منتهية/نفّذت) | `tradraig opportunity show --id OPP-XXXX` لراجعتها؛ قرار جديد = فرصة جديدة |
| RAM حرة < 1GB | حد التحميل | حرّر الذاكرة؛ استخدم 1b فقط |
| البوابة «OFF» | افتراض التصميم | `gate on` + أعد تشغيل backend إن أردت تفعيلها |
| موافقة تغيير ترجع 409 | المحرك قيد التشغيل (حارس السلامة) | الطلب يبقى معلّقًا — أعد المحاولة لاحقًا، لا نصف تطبيق |
| «overrides» في `copy --json` | ترقية تلتها عزل داخل نافذة المرآة | أعد فحص الاستراتيجية يدويًا قبل أي إجراء |
| `/execution/reconciliation` يذكر mismatch | اختلاف مواضع بين خط الأساس المحلي وقراءة MT5 (إغلاق خارجي، موضع غير معروف، أو اختلاف حجم/سعر دخول)؛ وقد تبقى صفوف تاريخية بعد نجاح فحص أحدث | افحص `attempted` و`last_ok` و`mismatches` مع حالة MT5 قبل أي إجراء؛ `last_ok=true` يصف آخر فحص فقط ولا يمحو التاريخ. لا تستعد نسخة احتياطية لمجرد وجود mismatch |
| `watchdog: STALE` في `logs\watchdog.log` والطرفية `terminal=up` | العملية حيّة لكن البيانات ميتة — هذا بالضبط ما لا تكشفه معاينة العملية | `python scripts\mt5_host_watchdog.py` لفحص يدوي، ثم راجع `Experts` log في الطرفية (رمز الـchart / مسار `FILE_COMMON`) — لا تُعِد التشغيل قبل معرفة السبب |
| `watchdog: MISSING no frames yet` | لا إطار في `market\` إطلاقًا: EA غير مرفق، أو `MT5_COMMON_DATA` يشير إلى مجلد غير `%APPDATA%\...\Terminal\Common\Files` | تحقق من المسار الفعلي للإطار؛ المراقب يقرأ `MT5_COMMON_DATA` أولًا ثم المسار الحقيقي للطرفية، ولا يكتب ولا يفتح حسابًا |
| `restart suppressed by rate limit` | الطرفية لا تبقى مسجَّلة الدخول، فأُوقف تجنّبًا لحلقة إعادة تشغيل | عالج تسجيل دخول الطرفية يدويًا؛ الحد 3 مرات/ساعة وتهدئة 120 ثانية **مقصودة** |
| `GET /paper/engine` يعرض `running: false` | مكتب paper داخل العملية؛ لا يبدأ إلا بـ`POST /paper/engine/start`، ويموت مع الخادم | `python scripts\ensure_backend.py --start-mt5-sync --start-paper-sync` — أو شغّل `TAIG-Backend-Watchdog` (كل 5 دقائق يعيد التأكيد) |
| `/paper/engine/start` رجع 403 | يبدأه `CAN_TRADE` فقط | `python tools\tradraig.py user list` ثم فعّل الاشتراك من الهوية الأساسية؛ الرفض موثّق في `/audit` |
| تعبئات paper لا تظهر في `/opportunities` | هذا بالضبط ما يستبعده التصميم: مكتب paper **عملية ثانية** تعطي حالة قانونية ثانية صامتة | لا تُشغّل `scripts\paper_engine.py` — حُذف لسببه؛ كل دورة paper يجب أن تمرّ عبر `/paper/engine/start` داخل العملية |
| `:8443` لا يستجيب | اللوحة خدمة مُشرَف عليها | `python scripts\ensure_dashboard.py`، ثم اقرأ `logs\dash.err.log` |
| `ensure_dashboard` يخرج 3 | لا بناء `dist\index.html` — يرفض تقديم صفحة بيضاء عمدًا | شغّل بوابة `tsc` + `vite build` (أو `scripts\verify_all.ps1`) ثم أعد التشغيل |
| `TAIG-Dashboard-Watchdog` يعرض `already serving` | السلوك الصحيح: خادم حيّ لا يُلمس | لا إجراء |
| `/system/health` يعرض `database: SQLite persistence active` | هذا هو الافتراضي المقصود على هذا المضيف؛ PostgreSQL مُثبَت على خادم حقيقي لكنه غير مفعّل هنا | `POSTGRES_HOST` فارغ = SQLite؛ لا تُبلّغ عن PostgreSQL كأنه يعمل على هذا المضيف |
| أي تقرير يذكر RabbitMQ كطبقة عاملة | **غير منفَّذ**: لا تبعية `pika`/`amqp` ولا مسار كود؛ ناقل الأحداث هو الحلقة داخل العملية + مرآة Redis | لا إجراء — التصحيح موثَّق في `PROJECT_MAP.md` [TECH_STACK]؛ إضافة RabbitMQ قرار بنية مستقبل، لا وصف قائم |
| الطرفية لا تعمل بعد إقلاع الجهاز | `TAIG-MT5-Terminal-Start` تعمل **عند تسجيل الدخول** لا قبله | `Start-ScheduledTask -TaskName 'TAIG-MT5-Terminal-Start'` — وتحقّق من بدء تسجيل الدخول التلقائي إن أردت إقلاعًا بلا حضور |
| `Log directory not writable` في سجلات الخادم عند تشغيل مهمة مجدولة | مجلد عمل المهمة `System32` فتعذّر logging | أعد تسجيل المهمة بـ `-WorkingDirectory 'D:\TraderAIG'` |
| `ensure_backend` يخرج 2 | الخادم لم يصبح سليمًا خلال `--wait` | `logs\backend.err.log`؛ لا تُعِد التشغيل يدويًا قبل قراءة الخطأ |
| `ensure_backend` يقول «listener that is not answering» بينما `/system/health` يردّ فعلًا | `/system/health` يعيد حساب كل المكوّنات، فقد يتأخّر خادم سليم تحت الحِمل فتُفهم إجابة غير 2xx أو مهلة قصيرة كموت | الخادم حيّ: تحقّق بنفسك بـ`Invoke-RestMethod localhost:8000/system/health`. المسبار الآن يقبل **أي** إجابة HTTP بمهلة 20 ثانية (أُصلح 2026-09-29)؛ فإن عاد التنبيه فراجع `logs\backend_boot.log` بساعة الحدوث |
| `smoke_live.ps1` يكتب `note: :8000 is owned by the live 24/7 backend` | الخادم الدائم يحتل المنفذ | سلوك صحيح: الـsmoke ينتقل لمنفذ حر. لا تهمله |
| `verify_all` يقول «6 passed» وسطر بوابة `[!!]` | بوابة فاشلة كانت تُحسب كنجاح (ثغرة أُصلحت 2026-09-29) | حدّث النسخة: `scripts\verify_all.ps1` يقارن الوسم بـ`StartsWith` لا بـ`-like "[!!]*"` (الأقواس character class فلا تطابق أبدًا). تحقّق بالتخريب: اجعل ruff يفشل، يجب أن يقول «1 failed» |
| المشغّل تغيّر بعد إعادة التشغيل | كان `IDENTITY_PRIMARY_EMAIL` غير مضبوط، فسقط على «أول هوية أُنشئت» وترتيب `rehydrate()` من قاعدة البيانات | اضبط البريد في `.env` وأعد تشغيل الخادم؛ تحقّق بـ`/entitlements/status` أن `actor` هو بريدك |
| `/market/data` يرجع شموعًا قليلة و`owner=bridge:file` بينما `health` يقول `Healthy` | نافذة امتلكها **ناشر** (يضم شموعًا) ليس *مصدر قراءة* مسجَّل، فصارت طازجة فلا تُقرأ أبدًا (عطل حقيقي أُصلح 2026-09-29) | أعد تشغيل الخادم ليأخذ الإصلاح؛ يجب أن ترجع 300 شمعة و`owner=mt5`. إن عادت قليلة، فالناشر ما زال يسبقه: افحص `pulls` في counters |
| `freshness=fresh` لكن `single_source=false` | نافذة مملوكة لناشر + تكة من مصدر أعلى — مصدران في قراءة واحدة | راجع `quote_source` مقابل `source`؛ بعد الإصلاح يجب أن يتطابقا على `mt5` |
| `ensure_backend` يخرج 3 ورسالة `entitlement 'can_trade' required` | البوابة تعمل كما يجب (§28.17): لا هوية تملك الاشتراك النشط | **لا تتجاوز البوابة** — فعّل الاشتراك مع خطة صريحة: `POST /users/{id}/subscription/activate` بجسم `{"plan":"institutional"}` |
| `POST /users/{id}/subscription/activate` بخ_plan_ فارغ | الافتراضي `plan="free"` في **يخفض** خطة مؤسسية نشطة إلى free ويلغي `can_trade` | أرسل الخطة دائمًا: `{"plan":"institutional"}` — هذا ما ضاع بعد أول محاولة |
| نافذة الشموع مملوكة لـ`bridge:file` بينما التكة مملوكة لـ`mt5` | التصميم صحيح للسوق (الأعلى رتبة يفوز) لكن الـplane سحب-عند-القراءة: النافذة المملوكة أصلًا لا تُجَرّب السكك الأعلى، فتبقى 2 شموع من الإطار المشكَّل بدل 300 شموع تاريخية | فضاء Canonical للنافذة M15 عند القراءة يظل `bridge:file` مع `pulls: 0` — قرار **مفتوح**: إما تسخين النوافذ من `mt5`، أو جعل النافذة المملوكة تُراجَع بالسحب عند القراءة |

## الاختبارات

```powershell
python -m pytest -q                        # المجموعة الكاملة (924)
python -m pytest tests/test_ai_dspy/       # طبقة DSPy فقط
python tests\test_operations\test_operator_console.py   # عبر pytest
python scripts\mt5_live_session.py --no-trade   # إثبات التغذية الحية قراءةً فقط (بدون أمر)
```

## ملفات مرجعية

- هذا الدليل + `README.md` (بدء سريع) + `PROJECT_MAP.md` (خريطة/سجل قرارات)
- `ai/dspy/README.md` — تفاصيل طبقة الذكاء
- `UPDATE.md` §50 — مواصفة المقاطع التشغيلية IIOS
- `ENGINEERING MAST.md` §27 (قواعد ذكاء واستثمار TrederAIG) و§28 (قواعد المنتج/الموقع) و§3.1 (تسلسل مصدر الحقيقة الاستثماري) — العقد المؤسسي الحاكم

## Live MT5 execution (production entry)

**Current launch contract (2026-11-03; supersedes the older readiness bullets
below):** `GET /system/launch-readiness` is the authoritative read-only evidence
report. MT5 is armed only when terminal path/login/server are configured and
`MT5_LIVE_TRADING` is explicitly affirmative. With that flag on, the gate also
requires authentication, an active owned account matching the configured
`(login, server)`, its owner's `CAN_TRADE` entitlement, a valid risk policy
with mandatory stop loss, and a paper- or production-stage strategy. A
challenge-classified account additionally needs the exact sourced
`(login, server)` binding, a fully resolved provider/program/server policy, and
a gradeable declared baseline. The terminal must be connected to the matching
canonical account, permit trading, and have a successful reconciliation from
the last 120 seconds. Reconciliation must actually run even when the account is
flat.

The start route and `LiveEngine.start()` repeat the checks. The engine performs
an account read and fresh reconciliation before starting its background loop;
any missing proof refuses startup. `GET /mt5/engine` remains useful for engine
status and arming details, but it does not replace the launch-readiness report.
For a paper-only rehearsal, leave `MT5_LIVE_TRADING` off and do not call the
live start endpoint.

### EA trade-command policy (2026-11-12)

The current `mt5/TraderAIG.mq5` source is a market/session publisher. It rejects
legacy `signal: trade` frames, and the Python file/WebSocket bridge no longer
forwards those frames. Live MT5 orders go through the governed Python
`LiveMT5Executor` path.

Before attaching the EA, compile and deploy this updated source. An older
compiled `.ex5` may still execute trade frames and is not changed by updating
the Python files. Do not treat source-level tests or a successful market-data
publish as proof that the updated EA is installed on a live terminal.

Local verification on 2026-11-12 found matching EA source and compiled-file
hashes in the portable install and the supplied terminal data directory, and
no `TraderAIG_bridge.json` in the inspected shared Common Files or terminal
file directories. Saved `Default` chart profiles in both data roots reference
`Experts\TraderAIG.ex5` (one chart in the supplied data directory and two in
the portable install). This is a saved-profile reference, not proof that the
EA is currently attached, that automated trading is enabled, or that a live
deployment has the same state. Keep the terminal stopped until the operator
reviews the intended profile and account. A scratch-only bridge rejection
proof and the five bridge-path tests passed.

The following legacy details are supplementary; the current full preconditions
are the launch contract above:

- Environment flag: MT5_LIVE_TRADING must be set to an affirmative value (1, 	rue, yes, on) in the API process environment. Default is off.
- Promotion-cleared strategies: at least one strategy must be at stage paper or production (promotion-cleared). Read-only check: GET /mt5/engine.
- Strategy linkage: candidates must carry strategy_id (resolved live-stage prior). Unlinked candidates are vetoed at the adapter gate before order_send.
- Mutual exclusion: one desk at a time. Starting live stops any running paper desk; starting paper stops any running live desk.
- Identity/entitlements: caller must hold can_trade (user active, account linked, challenge binding active).

Endpoints:
- GET /mt5/engine (read-only): returns {armed, arm_flag, promotion_cleared, promotion_cleared_count, eligible_stages, would_start, refusals[], status{...}} — no PII/credentials. Use to verify arming/status only; use `/system/launch-readiness` for full preconditions.
- POST /mt5/engine/start (requires CAN_TRADE): starts live loop. Refuses (403) if not armed or nothing promotion-cleared; returns 409 if engine refuses internally.
- POST /mt5/engine/stop (requires CAN_TRADE): stops live loop.

Verification:
- GET /mt5/engine → would_start=true, rmed=true, promotion_cleared_count>=1, status.running reflects thread state.
- GET /mt5/status shows MT5 connection/trade_allowed; last_error may appear transiently but is not a hard gate by itself.
- One desk: after starting live, GET /paper/engine should show unning=false (and vice versa).

Safe shutdown:
- Stop live via POST /mt5/engine/stop before starting paper, or rely on mutual exclusion. Never run both simultaneously.

Notes: The engine re-checks gates internally; the route is convenience. The adapter enforces
`require_strategy_linkage=True` at execution time (fail-closed before `order_send`).

## Account strategy bindings and decision desk

One research strategy may be selected for multiple accounts without forking,
keyed by `(account_id, strategy_id, variant_hash)`. A binding is not
authorisation; the running account desk rechecks that it is enabled and still
matches the current research-registry variant. The Risk Governor remains the
only trade authority.

For an owned account:

1. Read its bindings: `GET /accounts/{account_id}/bindings`.
2. Enable a registry-known strategy version:
   `PUT /accounts/{account_id}/bindings/{strategy_id}` with
   `{"variant_hash":"<current registry digest>"}`. Omitting the digest stores
   the registry's current digest. Writes require account ownership,
   `MULTI_ACCOUNT`, and `CAN_TRADE`; every write is audited.
3. Remove a binding with
   `DELETE /accounts/{account_id}/bindings/{strategy_id}?variant_hash=<digest>`.
4. Inspect the in-process desk with
   `GET /accounts/{account_id}/decision-desk`; inspect its positions and
   opportunities with `GET /accounts/{account_id}/positions` and
   `GET /accounts/{account_id}/opportunities`.
5. Explicitly start it with
   `POST /accounts/{account_id}/decision-desk/start`, for example
   `{"symbols":["EURUSD"],"timeframe":"M15","interval":30}`. Start requires
   `MULTI_ACCOUNT` and `CAN_TRADE`, plus all internal arming, worker, binding,
   account-policy, challenge and risk launch checks. If every gate passes and
   live trading is armed, the loop can reach governed execution; do not use
   this route as a preview or test it against a real account without approval.
6. In operator-confirmation mode (`TRADERAIG_OPPORTUNITY_GATE=1`), approve a
   qualified opportunity through its account-scoped `/approve` route or reject
   it through `/reject`. Approval queues the pipeline for its next-bar,
   fresh-governor check; it does not send an order directly. Stop the desk with
   `POST /accounts/{account_id}/decision-desk/stop`.
7. Read that account's own learning records from
   `GET /accounts/{account_id}/learning`; the Accounts page exposes the same
   feed through each account's **Learning history** control. The API requests
   history from that account's worker, imports it under the registered account
   and owner, and returns `history_sync_error` explicitly if the worker cannot
   provide a fresh read. `count` and `storage_enabled` distinguish available
   records from durable storage; the route never combines another account's
   records. An initial sync uses `TRADERAIG_MT5_HISTORY_INITIAL_DAYS` (default
   10000); the in-process desk then refreshes the last 7 days at
   `TRADERAIG_MT5_HISTORY_SYNC_INTERVAL` (default 60 seconds) when
   `TRADERAIG_MT5_HISTORY_SYNC_ENABLED=1`. MT5 history remains bounded by what
   the broker and terminal expose.

`/accounts/{account_id}/runtime/start` is a separate machine rail: it starts
the account worker, not the in-process decision loop. Worker startup alone does
not mean a desk is running. The Accounts page exposes a confirmed **Start
account worker** action only when the live desk status shows no recorded
process (including a disconnected row with no PID) or a dead worker process.
The owner-scoped route still enforces
`MULTI_ACCOUNT`, account ownership, and complete server-stored MT5 credentials;
never enter broker secrets in the browser. After launch, verify the worker is
connected before starting the decision desk: a live process alone does not prove
terminal attachment. A refusal such as HTTP 409 must be shown and resolved
(credentials, an existing worker, or launcher configuration), not bypassed.

There is deliberately no **Stop account worker** button: the current
`/accounts/{account_id}/runtime/stop` route only forgets the recorded PID and
does not terminate the OS process. Do not use it as a process stop or start a
replacement worker while the old process may still be alive. Starting a worker
does not start the decision loop or submit an order; the decision desk remains
a separate confirmed action behind the server's entitlement, binding, policy,
challenge, and Risk Governor gates.

## Per-account risk profile

Each registered account inherits its owner's risk policy unless an account
override is stored. Read it with `GET /accounts/{account_id}/risk-policy`, set
one or more tighter execution limits with `PUT` (for example
`{"max_risk_per_trade": 0.004}` means a 0.4% per-trade ceiling), and use
`DELETE` to return to owner-policy inheritance. The write and reset routes require
account ownership plus `CAN_MANAGE_RISK`; every mutation is audit-recorded.
Overrides cannot loosen owner or institutional caps, and challenge-specific
limits remain independently enforced by the Risk Governor.

These settings do not arm trading. The live MT5 singleton and each account desk
resolve the account's registered effective policy before starting and again at
each risk decision.

The Accounts page's **Strategy & desk** panel reads the owner's decision-desk
status and the live strategy registry. It offers only `validated`, `paper`, and
`production` registry entries; binding/removal uses the owner-scoped API and is
not trade authorisation. Before starting a desk, confirm the account worker is
alive through the separate runtime rail, bind the current strategy version, and
enter the account's symbols, timeframe, and cycle interval. Starting is an
operational action: the UI requires confirmation, and the server still checks
entitlements, worker, strategy, account policy, challenge terms, and Risk
Governor gates. If every gate passes and the live rail is armed, execution may
follow. Stopping the decision desk stops its loop; it does **not** close open
positions or stop the separate worker process.

If the panel reports HTTP 404, the API process serving the dashboard has not
loaded the account decision-desk route from this workspace. Do not start a
second API process; coordinate a safe restart of the existing API from the
intended workspace, then recheck the owner-scoped route. The dashboard controls
were source/build tested, but an operator-approved live readiness check remains
separate and has not been performed.

The 2026-11-13 approved restart used `scripts\ensure_backend.py` from this
workspace; `/system/health` returned 200 with `Degraded` status (no market feed,
optional DSPy dependency absent, and no venue reconciliation pass), while the
OpenAPI catalogue registered the decision-desk routes. After login, the
authenticated panel read for one account showed the desk stopped, no worker
runtime recorded, zero cycles, and no positions displayed; bind/start were
disabled. This is not a fleet-wide check, and live runtime readiness has not
been verified.

## معاينة OKX X-stock في منشئ الاستراتيجيات

من **Strategy Lab أو Strategy Builder → OKX data** يمكن قراءة قائمة أدوات X-stock النشطة
والشموع اليومية المغلقة من API العام لـOKX. المساران
`GET /research/equities/okx/instruments` و
`GET /research/equities/okx/candles?inst_id=XAAPL-USDT&timeframe=D1&limit=60`
للقراءة فقط ويتطلبان هوية تشغيل، ويعيدان `502 provider_unavailable` عند تعذّر
المصدر بدل إظهار بيانات بديلة.

هذه معاينة بحثية فقط: لا تُنشر إلى `MarketPlane` ولا تدخل `load_candles` أو
محرك التحقق الحالي، ولا تتيح أوامر أو تثبت الملكية القانونية/التوافر الإقليمي.
إذا ظهرت `409 no_principal` فأنشئ/فعّل هوية مشغّل؛ وإذا ظهرت `502` افحص اتصال
خادم API بـOKX ووجود `curl` على الخادم. لا تستخدم الرمز كأصل قابل للتداول أو
كمصدر اختبار قبل إضافة مسار تحقق مستقل موثّق له.
