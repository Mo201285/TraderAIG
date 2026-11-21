# خطة المواءمة والتنفيذ الشاملة مع `MASTER_ARCHITECTURE.md`

> **الهدف:** مواءمة المشروع الحالي مع الرؤية المعرّفة في `MASTER_ARCHITECTURE.md` عبر تنفيذ تدريجي فوق النواة الحالية (Kernel / Single Source of Truth) **بلا أنظمة موازية وبلا تعارض**.
> **القواعد الحاكمة (غير قابلة للتفاوض):** لا قرار بلا دليل، ولا تنفيذ بلا حوكمة، ولا نمو بلا قياس. التنفيذ فقط للقرارات `APPROVED` عبر جميع البوابات. `Governance + Risk Governor + Policy/Entitlements` هي سلطة التداول/التنفيذ الوحيدة؛ **XTAIG/التوكنات/السوق/الإحالات/الوكلاء/DSPy لا تمنح صلاحية تداول ولا تتجاوز البوابات**. المجهول/غير الموثّق يُعامل fail-closed، واختيارات المشغّل ليست حقائق مزوّد.

- **مصدر الرؤية:** `MASTER_ARCHITECTURE.md`
- **مراجع حالة حالية:** `CURRENT_STATE_SUMMARY.md`, `PROJECT_MAP.md`, `INTEGRATION_STATUS.md`, `INTEGRATION_GAPS_REPORT.txt`, `OPERATOR_RUNBOOK.md`
- **تاريخ إعداد الوثيقة:** 2026-11-19 (لقطة متابعة؛ يُحدَّث هذا الملف مع التقدم)
- **نطاق التتبع:** مواءمة المعمارية + سد الفجوات + خارطة تنفيذ متكاملة (نواة، بحث/تعلم/AI، تنفيذ/إسناد، وكلاء، اقتصاد/منصة)

---

## 1) الملخص التنفيذي

- **أين نحن:** نمتلك **نواة تشغيل محكومة متقدمة وقابلة للعمل** (حوكمة/هوية/جلسات/صلاحيات/تعدد مستأجرين، سياسات تحدي وربط وحالة وheadroom، Risk Governor، مسار تنفيذ MT5 مع عامل حساب وDecision Desk وتغذية حية، ذكاء سوق، أسس Evidence/Research/Queue/Missions/REA وStrategy Lab، دفتر خبرة وتعلّم جزئي، نظام DSPy بحثي، وواجهة/واجهات API وتشغيل). هذه النواة تعمل اليوم لحساب حقيقي محكوم (انظر اللقطة أدناه).
- **ما الناقص جوهريًا عن الرؤية الكاملة:** إدخال ذكاء خارجي مؤتمت شامل (n8n→API→Evidence)، حقيقة تنفيذ/إسناد قابلة لإعادة البناء (Decision ID + سجلات orders/deals/positions/round-trips/cycles)، حلقة تعلّم مغلقة محكومة حتى الإنتاج، بوابة إجراءات/حوكمة وكلاء (Paperclip/CrewAI/Coding Workforce) كمنظومة، اكتمال مختبر→اعتماد→أصل (NFT/سوق)، وطبقات الاقتصاد/النمو (XTAIG، سوق/منشئين، نمو) — مع إبقائها منفصلة تمامًا عن سلطة التداول.
- **ما هو زائد/تفصيلي (متوافق إن ضُبط):** تعميق تشغيلي للتحدي/الحسابات/الملكية/التشغيل وسباكة تجارية، واختيارات مشغّل يدوية لكل نوع حساب (غير موثّقة من المزوّد). يجب تمييزها دائمًا عن حقائق المزوّد وعن صلاحيات التداول.
- **مسار التكامل:** طبقات فوق النواة عبر **عقود Canonical موحدة وواجهات API فقط**، بحدود سلطة صارمة، إسناد/مصدر/زمن/ثقة، سلوك fail-closed وidempotent، تنفيذ بشرائح عمودية تدريجية، مع **أولوية إصلاحات الصحة/الصواب (P0/P1)** قبل توسيع الوكلاء/الاقتصاد.

---

## 2) مبادئ التكامل (Constraints & Invariants)

1. **النواة مصدر الحقيقة الوحيد:** الحالة القانونية (canonical) تُملك وتُكتب عبر نماذج/مخزن/واجهات TrederAIG فقط. لا كتابة مباشرة للقاعدة من n8n/وكلاء/خدمات خارجية.
2. **حدود السلطة:** التداول/التنفيذ قرار حاكم (Risk/Governance/Policy/Entitlement). الوكلاء وDSPy (بحث/مرشح) وXTAIG/الاقتصاد **خدمات/منفعة** بلا صلاحية تداول.
3. **الدليل والإسناد:** كل إدخال/قرار/تنفيذ يحمل مصدرًا، إصدارًا/طابعًا زمنيًا، حداثة/ثقة، و`Decision ID`/معرّفات أدلة قابلة للتتبع.
4. **fail-closed وidempotent:** المجهول/غير الموثّق/تعارض الزمن-الوسيط لا يفتح صلاحيات؛ التكاملات والعمليات قابلة لإعادة المحاولة دون آثار مكررة.
5. **فصل الحقيقة عن التفضيل:** سياسات المزود (`ChallengePolicy`) موثّقة المصدر وصارمة؛ اختيارات المشغّل (بروفايلات/افتراضات تشغيلية) موسومة `operator`, `provider_verified:false` ولا تُنشئ قواعد مزوّد غائبة.
6. **الأمن والملكية:** عزل متعدد المستأجرين، حراسة صلاحيات على كل مسار تحويري/حساس، تدقيق، وعدم تسريب أسرار.
7. **الصدق التشغيلي:** الوثائق/الواجهات تعكس “منفّذ/جزئي/مخطط/غير متاح” بدقة (لا ادعاء حي لربط/دفع/قدرة غير مثبتة).

---

## 3) لقطة الحالة الحالية (Baseline)

### 3.1 الحالة الحية المحكومة (مؤكدة 2026-11-19، جلسة مخوّلة)
- **الخلفية/العامل/الواجهة:** `python main.py --mt5` (مع `TRADERAIG_MARKET_EXERCISE_AUTO=0`) + عامل `scripts.account_worker` على `:8100` + لوحة `:8443` تعمل؛ `/system/health` Healthy.
- **الحساب المستهدف:** `2d66b964819943988a249bb9efa5e85e` (1394844@FTTrading-Server · For Traders · November Clash، المالك `0f90e696-ab13-4506-8e49-83d2c3fd242b`).
- **السياسة/التحدي:** `For Traders:November Clash:100000:2026-11-v3:FTTrading-Server`، `policy_verified:true`, baseline قابل للتدرّج، حالة `active`، قرار `allow` و`can_open_new_position:true`. **مفقود رسميًا (fail-closed):** `drawdown_type` (أساس 10%) و`instruments.default` — لا يُخمن ولا يُضبط دون مصدر رسمي خاص بالبطولة.
- **التشغيل:** `runtime` عامل حي متصل، **Decision Desk `running`** (BTCUSD, M15)، تغذية MT5 حية، 5 استراتيجيات إنتاج مفعّلة، `execution_readiness: LIVE`، `positions_open:0`, `orders:0`.
- **تنبيهات:** سجل منتج `challenge_management` التجاري يُظهر `expired`/`grants_trade_permission:false` بينما الصلاحيات الفعّالة للفاعل تظهر تمكينًا/تجاوز مالك — يلزم توحيد الفهم/التسوية التجارية عبر القناة المخوّلة. التشغيل/التحقق المحمي يتطلب جلسة مصادق عليها.

### 3.2 ما تم إنجازه مؤخرًا (هذا المسار)
- اختيارات المشغّل **لكل نوع حساب** عبر المسار: `challenge/operator_defaults.py` (بروفايلات/تطبيع/توافق قديم)، `operations/api.py` (GET/POST `/challenge/operator-defaults`، حمل `account_type` في تسجيل السياسة)، `challenge/policy.py` (حقل/تسلسل `account_type`)، وواجهة `TAIG Dash` (اختيار نوع، حفظ/تحميل، تطبيق/تعبئة مع تحذير “غير موثّق من المزوّد”). تحققات: py_compile، اختبارات وحدة/مسار مخصصة، tsc/build، وتحقق داخل-العملية مصادق عليه للـ API.

### 3.3 قدرات نواة موجودة (أدلة)
- حوكمة/هوية/صلاحيات/جلسات/تدقيق وتعدد مستأجرين: `governance/*`, `operations/api.py`.
- تحدي/سياسات/ربط/نوافذ/أساس/headroom/حالة: `challenge/*`.
- تنفيذ/عُمال/سطح قرار وحقيقة تنفيذ/سكة CEX: `execution/*`, `scripts/account_worker.py`.
- ذكاء سوق: `intelligence/*`.
- بحث/أدلة/مصادر/طابور/مهام/REA ومختبر استراتيجيات: `research/*` (evidence_plane, knowledge, sources, queue, missions, rea, strategy_lab, equities…).
- تعلّم/خبرة: `learning/*`.
- AI/DSPy (بحثي/مقيّد): `ai/dspy/*`, `ai/gateway/omniroute.py`.
- واجهة ولوحة وتحكم: `TAIG Dash/*`, `operations/api.py`.

---

## 4) تحليل الفجوات

### 4.1 نواقص حرجة/عالية (P0–P1) — أولوية تأسيس
| الفجوة | الأثر | الحالة | اتجاه المعالجة |
|---|---|---|---|
| **سجلات تداول دائمة مطبوعة** (orders/deals/positions/round-trips/cycles) + `Decision ID` وخط intent→…→PnL | لا إعادة بناء/إسناد/تحليلات موثوقة بعد إعادة التشغيل | **ناقص** (مُسجّل في فجوات التكامل) | تصميم مخطط + هجرة + ربط مسار التنفيذ/القرار/المحاسبة |
| **زمن/نافذة التحدي وسلوك fail-closed** (ساعة وسيط، إغلاق نافذة ≠ تعطيل ضوابط) | خطر صلاحية خاطئة أو تجاوز حاكم | **معالَج جزئيًا/يحتاج تثبيتًا شاملًا** | توحيد مصدر الزمن/القرار لكل المسارات والاختبارات الحية |
| **حراسة/مصادقة المسارات التحويرية وتكافؤ الواجهة** (challenge/MT5، رؤوس، سلوك “نجاح زائف” دون إرسال) | تحكم/أمان/صدق تشغيلي | **ناقص جزئيًا** (بعضه مُصلح، تدقيق مسارات مطلوب) | تدقيق صلاحيات لكل مسار + أسطح UI + عقود أخطاء صادقة |
| **سجل حسابات/حالة تشغيل دائمة متعددة الحسابات** وربط حساب↔استراتيجية | هوية/عزل/إسناد وتشغيل مستقر | **جزئي/ناقص** | نموذج حساب/اتصال/ربط دائم ومتسق مع العزل |
| **تحليلات دورات وإسناد** (win-rate/expectancy/per-strategy) وإغلاق التغذية الراجعة | تعلّم/تحسين غير مكتمل | **ناقص** | البناء فوق سجلات التداول الدائمة |

### 4.2 نواقص قدرات الرؤية (P2+، طبقات فوق النواة)
| المحور | الفجوة | ملاحظة |
|---|---|---|
| **ذكاء خارجي/n8n** | خطوط إدخال إنتاجية arXiv/SSRN/GitHub/ماكرو/مشاعر + تطبيع/إزالة تكرار/دمج | عبر `/evidence/intake` وwebhooks والعقود القائمة فقط |
| **سلسلة قرار مؤسسية** | Evidence Fusion→Thesis→Candidate→Portfolio→Risk متكاملة بالإسناد | توحيد فوق الوحدات الحالية |
| **موجّه ذكاء** | توجيه محلي (Ollama) / قوي / سحابي احتياطي كطبقة صريحة | DSPy يبقى بحثيًا |
| **Paperclip/CrewAI/Coding Workforce** | شركة/قوى عاملة AI، مهام، ميزانيات، ومسار هندسي محكوم (PR/اختبارات/حوكمة) | يتطلب AI Action Gateway |
| **Strategy Lab→اعتماد→أصل** | سلم تحقق/شهادة كامل ثم Strategy NFT/ترخيص | الأصل/السوق لاحق للاعتماد |
| **XTAIG واقتصاد** | توزيع/تعدين بشري موثّق/منفعة/خزينة/عجلة | **خدمة بلا صلاحية تداول**؛ يعتمد هوية/امتثال |
| **سوق/منشئين ونمو ومدفوعات حية** | Marketplace، Creator Economy، Growth محكوم، مزودو دفع حيّون (Pi بصدق الحالة) | طبقات لاحقة فوق العقود |
| **Portfolio Intelligence** | ارتباط/تعرض/ميزانية مخاطر/تخصيص رأسمال مؤسسي | فوق حقيقة التنفيذ والبيانات |

### 4.3 زائد/مغاير (يُدار ولا يُزال إلا بتخطيط)
- تعميق challenge/تشغيل/ملكية وسباكة تجارية وإحالات/استحقاقات: **متوافق** كتنفيذ نواة/تحكم إذا بقي ضمن الحدود والسلطة.
- **اختيارات مشغّل لكل نوع حساب:** طبقة مساعدة مشروطة بالوسم `operator/non-provider-verified`؛ **لا** تستبدل `ChallengePolicy` ولا تُحل المجهول المزوّدي.
- ادعاءات/صفوف مخططة غير منفذة (مثل وسيط رسائل كـ RabbitMQ في خرائط قديمة): تُحدَّث لتطابق الواقع.

---

## 5) المعمارية المستهدفة للتكامل (طبقات بلا تعارض)

| الطبقة | الملكية/المصدر | التكامل المسموح | محظور |
|---|---|---|---|
| **Kernel/Canonical (حوكمة، هوية، سياسة، مخاطر، حسابات، حالة قانونية)** | TrederAIG API + مخزن/نماذج | كل الطبقات تقرأ/تكتب عبر عقود API | كتابة DB مباشرة، مصادر حقيقة موازية |
| **Market/Execution Truth** | مسارات السوق والتنفيذ والعُمال | تغذية القرار والتعلّم بإسناد/Decision ID | تنفيذ خارج الحاكم/البوابات |
| **Evidence/Research/Knowledge/Strategy Lab** | `research/*` والعقود | intake موحّد، queue/missions، ترقيات عبر حوكمة | ترقية/تداول تلقائي بلا بوابات |
| **AI/Agents (DSPy, Router, Paperclip/CrewAI, Coding)** | خدمات فوق العقود | AI Action Gateway (سياسة/موافقة/تدقيق/ميزانية) | صلاحية تداول/تجاوز حاكم، كتابة حالة مباشرة |
| **External Intelligence (n8n/مزودون)** | مواءمات إدخال | تطبيع→API فقط، idempotent، مصدر/زمن/ثقة | حقن غير موثّق، كتابة DB، تأثير تداول مباشر |
| **Economy/Platform (XTAIG, سوق, نمو, مدفوعات)** | مستوى خدمة/منفعة منفصل | استهلاك شهادات/استحقاقات/تدقيق، فصل تام عن التنفيذ | أي صلاحية تداول أو التفاف على الحاكم |

**قاعدة ذهبية:** “طبقات فوق النواة” = تكامل عبر عقود وأحداث وواجهات؛ **لا** تفرّع حالة، **لا** مسارات تنفيذ بديلة.

---

## 6) خارطة التنفيذ المرحلية (Execution Roadmap)

> تُنفّذ كبوابات: كل مرحلة ذات **مخرجات، معايير قبول، وتحقق**، ولا تبدأ مرحلة توسع قبل تثبيت أساسات الصواب عند الحاجة.

### المرحلة 0 — تثبيت الأساس التشغيلي والحوكمة (Foundation & Control) [P0/P1]
**الهدف:** تشغيل موثوق، صادق، وقابل للتحقق للحالة الحالية.

- **0.1 حقيقة التنفيذ والإسناد الدائم**
  - تصميم/هجرة جداول: orders, deals/ack/fills, positions, round_trips, cycles + `decision_id`/ربط حساب↔استراتيجية/طوابع زمن ومصدر.
  - ربط مسار التنفيذ/المصالحة/المحاسبة؛ اختبارات إعادة بناء بعد إعادة تشغيل.
  - *قبول:* إمكانية إعادة بناء سلسلة قرار→تنفيذ→نتيجة لحساب/فترة من السجلات الدائمة.
- **0.2 زمن التحدي والسلوك fail-closed**
  - توحيد مصدر الزمن (وسيط/UTC) وتقييم النوافذ/السياسات؛ الإغلاق يوقف الإدخالات دون تعطيل الضوابط؛ المجهول = رفض.
  - *قبول:* اختبارات وحدة/تكامل + تحقق حي لمسارات الحالة/headroom/القرار.
- **0.3 الحراسة، المصادقة، وصدق الواجهة**
  - تدقيق كل مسار تحويري (صلاحيات/ملكية/جلسة)، توحيد عقود الأخطاء، إزالة أي نجاح زائف دون إرسال، واستكمال أسطح Dashboard (challenge/MT5) عبر API المحمي.
  - *قبول:* لا مسار تحويري بلا حراسة مناسبة؛ الواجهة تعكس الحقيقة/الرفض بوضوح.
- **0.4 سجل حسابات/تشغيل متعدد دائم**
  - نموذج (حساب/اتصال/ربط/حالة) دائم ومتسق مع العزل والتشغيل/الإيقاف المحكوم.
  - *قبول:* إعادة تشغيل لا تفقد الهوية/الربط؛ التحكم عبر مسارات محكومة ومصادق عليها.

### المرحلة 1 — توحيد طبقة الأدلة والبحث (Evidence & Research Plane) [P1/P2]
**الهدف:** خط معرفة موحّد، مُسند، وقابل للتوسع.

- **1.1 عقود Evidence/Knowledge/Provenance صلبة**
  - توحيد مخطط evidence (مصدر، نوع، digest، ثقة/سلم، حداثة، ربط) وواجهات intake/idempotency.
- **1.2 إدخال خارجي محكوم (n8n/مزودون)**
  - مواءمات تطبيع/إزالة تكرار لمصادر (أبحاث/تقنية/ماكرو/مشاعر) تكتب عبر API فقط؛ تصنيف ووسم ثقة/مصدر.
  - *قبول:* إدخال قابل للتتبع، idempotent، بلا كتابة DB مباشرة، بلا أثر تداول.
- **1.3 Queue/Missions/REA متكاملة**
  - تعزيز مسار REA (ثقة 0، مراجعة بشرية→Queue بأبعاد صريحة) → Missions → Research Package إلى knowledge مع نسب كامل.
  - *قبول:* كل معرفة قابلة للإسناد ولا تُرقّي/تُنفّذ ذاتيًا.

### المرحلة 2 — قرار واستراتيجية وتعلّم مغلق (Decision, Strategy Lab, Learning) [P2]
**الهدف:** من دليل/فرضية إلى مرشح/ترقية محكومة، ومن خبرة إلى تحسن مسند.

- **2.1 سلسلة Thesis→Candidate→Portfolio فوق Risk Governor**
  - توحيد العقود والدرجات والتعارضات وربطها بـ Decision ID والأدلة.
- **2.2 Strategy Lab وسلّم الترقية/الاعتماد**
  - فرض تحقق (backtest/OOS/WF/MC/stress/paper) وبوابات ترقية/عزل/تقاعد؛ ربط المخرجات بالحاكم.
- **2.3 حلقة التعلّم المغلقة**
  - Ledger→Dataset→Replay→بحث/مختبر→مرشح→تحقق→حوكمة (دون تجاوز الإنتاج)، مع فصل تعلّم بحث/تنفيذ.
  - *قبول:* أي تحسين مُسند، قابل للإلغاء/المقارنة، ولا يصل الإنتاج بلا بوابة.

### المرحلة 3 — ذكاء موجه وحوكمة الوكلاء (AI Router & Agent Governance) [P2/P3]
**الهدف:** قدرات AI/وكلاء منتجة تحت سيطرة صارمة.

- **3.1 AI Intelligence Router**
  - توجيه مهام (محلي/قوي/سحابي) بسياسات تكلفة/قدرة/حساسية؛ DSPy تحسين بحثي فقط.
- **3.2 AI Action Gateway + حوكمة الوكلاء**
  - هوية/دور/نطاق/أدوات/ميزانية/وصول/موافقة/تدقيق لكل وكيل وإجراء.
- **3.3 Paperclip/CrewAI/Coding Workforce (تكامل تدريجي)**
  - مهام بحث/هندسة عبر missions/queue والعقود؛ مسار كود محكوم (worktree→اختبارات→PR→حوكمة→دمج) بلا نشر/تداول مباشر.
  - *قبول:* لا إجراء وكيل دون سياسة/تدقيق؛ لا تأثير تنفيذي/إنتاجي غير مبوّب.

### المرحلة 4 — المنصة، المحفظة، والاقتصاد المحكوم (Platform & Governed Economy) [P3]
**الهدف:** توسيع القيمة والخدمات مع فصل تام عن سلطة التداول.

- **4.1 Portfolio Intelligence** (ارتباط/تعرض/ميزانية/تخصيص) فوق حقيقة تنفيذ مُسندة.
- **4.2 مدفوعات/استحقاقات/إحالات متكاملة** (مزودون بصدق الحالة، لا صلاحية تداول).
- **4.3 اعتماد→أصول→سوق/منشئين** (شهادات، ترخيص، Strategy NFT/Marketplace) باستهلاك سجلات أداء معتمدة.
- **4.4 XTAIG ومحرك منفعة/خزينة** (توزيع/تعدين بشري موثّق/امتثال/خصوصية) — **منفعة فقط**.
- **4.5 نمو/تسويق محكوم وتجربة مستخدم موحدة** مع حوكمة محتوى استثماري.
  - *قبول:* كل مكوّن اقتصادي/خدمي مُدقّق ومفصول سلطويًا عن التنفيذ.

---

## 7) مسار العمل الفوري (Immediate Next Actions)

> مرتبة بالأولوية، قابلة للتنفيذ، ومتوافقة مع البوابات الحالية.

1. **[تشغيل/حوكمة — الآن]** تسوية وضع `challenge_management` التجاري للحساب المستهدف عبر القناة المخوّلة وتوحيد دلالة السجل التجاري مقابل الصلاحية الفعّلة (بدون تجاوز).
2. **[سياسة/مصدر — عند توفر المصدر]** إن وُجد مصدر رسمي لبطولة November Clash يحدد `drawdown_type` و/أو نطاق الأدوات: تسجيل نسخة سياسة موثّقة المصدر وإعادة فحص `/challenge/status|headroom` والحلّ.
3. **[P0]** إطلاق مسار “حقيقة التنفيذ الدائمة”: تصميم مخطط (orders/deals/positions/round_trips/cycles + `decision_id`/ربط) وخطة هجرة وربط بالمصالحة.
4. **[P0/P1]** تدقيق موحد لحراسة/مصادقة المسارات التحويرية وإغلاق فجوات الواجهة (نجاح زائف، أسطح challenge/MT5) بعقود أخطاء صادقة.
5. **[P0]** تثبيت شامل لمنطق الزمن/النافذة fail-closed عبر كل مسارات القرار/الحالة (اختبارات + تحقق حي).
6. **[P1]** تثبيت نموذج حساب/ربط/تشغيل دائم متعدد الحسابات وإسناد حساب↔استراتيجية كأساس للتحليلات.
7. **[P2]** توحيد عقود Evidence/intake (idempotent، مصدر/ثقة/حداثة) تمهيدًا لمواءمات n8n المحكومة.

---

## 8) معايير القبول والتحقق (Definition of Done & Gates)

- **صواب وسلامة:** سلوك fail-closed للمجهول/تعارض الزمن؛ لا فتح صلاحية عرضي؛ سجلات قابلة لإعادة البناء.
- **سلطة وحدود:** كل تنفيذ/ترقية/إجراء وكيل يمر بالحاكم/السياسة/الموافقة المناسبة؛ لا مسار موازٍ.
- **إسناد وصدق:** مصدر/زمن/ثقة/Decision ID متاحة؛ الواجهة والوثائق تعكس الواقع.
- **أمن وملكية:** حراسة صلاحيات/جلسات، عزل مستأجرين، تدقيق، وعدم تسريب أسرار.
- **جودة هندسية:** هجرات/عقود مُصدّرة، توافق خلفي أو تكييف، واختبارات (وحدة/تكامل/تحقق حي حيث يلزم) لكل شريحة.

**بوابة كل شريحة:** تصميم موثق → تنفيذ → اختبارات آلية → تحقق مسار حي/محكوم (عند الانطباق) → تحديث هذا الملف وحالة التكامل.

---

## 9) المخاطر والاعتمادات والضوابط

| المخاطر/الاعتماد | الضبط |
|---|---|
| قواعد مزوّد ناقصة/متغيرة | fail-closed، تسجيل مصدر/نسخة سياسة، وعدم تخمين القيم |
| انحراف سلطة (وكيل/رمز/خدمة تمنح تداولًا) | فصل الطبقات، AI Action Gateway، حظر صريح لصلاحية التداول خارج الحاكم |
| تشتت حالة/مصادر حقيقة موازية | كتابة عبر API/عقود Canonical فقط، idempotency، ملكية واضحة |
| زمن/نافذة/اتصال وسيط | مصدر زمن موحّد، قرارات حتمية، رفض عند عدم اليقين |
| اتساع نطاق اقتصادي/هوية بشرية | امتثال/خصوصية/تحقق، طرح تدريجي، فصل عن التنفيذ |
| ديون واجهة/تشغيل | تكافؤ API↔UI، تدقيق حراسة، رسائل/حالات صادقة |

---

## 10) سجل التتبع (Tracking Log)

> حدّث هذا القسم عند كل إنجاز/قرار/تغيير نطاق. اربط بالالتزامات/PRs/الاختبارات حيثما أمكن.

| التاريخ | البند/المرحلة | الحالة | المخرجات/الأدلة | المالك | ملاحظات |
|---|---|---|---|---|---|
| 2026-11-19 | Baseline حي | **منجز** | Decision Desk يعمل (BTCUSD,M15) لحساب `2d66b964819943988a249bb9efa5e85e`، جاهزية/تحدي موثّقين، تغذية حية | — | تنفيذ مقصور على `APPROVED`; ثغرات سياسة مزوّد باقية (drawdown_type/instruments) |
| 2026-11-19 | اختيارات مشغّل لكل نوع حساب | **منجز (محلي/متحقق)** | `operator_defaults.py`, `operations/api.py`, `challenge/policy.py`, `TAIG Dash/*`، اختبارات + تحقق API داخل-العملية؛ وسم `operator/non-provider-verified` | — | تحقق E2E حي كامل يتطلب جلسة مخوّلة (و`challenge_management` عند اللزوم) |
| 2026-11-19 | مواءمة/خطة تنفيذ شاملة | **منجز** | هذا الملف (`ARCHITECTURE_ALIGNMENT_AND_EXECUTION_PLAN.md`) | — | خط أساس للتنفيذ المرحلي |
| — | 0.1 سجلات تداول دائمة + Decision ID | **مخطط** | — | يُعيّن | P0 |
| — | 0.2 زمن/نافذة fail-closed شامل | **مخطط** | — | يُعيّن | P0 |
| — | 0.3 حراسة المسارات + تكافؤ UI | **مخطط** | — | يُعيّن | P0/P1 |
| — | 1.x Evidence/intake/n8n محكوم | **مخطط** | — | يُعيّن | P1/P2 |
| — | 2.x قرار/مختبر/تعلّم مغلق | **مخطط** | — | يُعيّن | P2 |
| — | 3.x Router + AI Action Gateway + وكلاء | **مخطط** | — | يُعيّن | P2/P3 |
| — | 4.x محفظة/اقتصاد/منصة محكومة | **مخطط** | — | يُعيّن | P3 |

---

## 11) ملاحظات حوكمة خاصة بهذا المسار

- **November Clash (بطولة) ≠ حسابات تحدي:** قواعد `fortraders.com/our-rules` (سحب 6%/يومي 3% إلخ) لا تنطبق على البطولات؛ وأي `drawdown_type`/نطاق أدوات للبطولة يتطلب **مصدرًا رسميًا خاصًا** بالبطولة.
- **اختيارات المشغّل:** أداة تنظيم تشغيلية فقط (موسومة غير موثّقة من المزوّد)؛ لا تُستخدم لادّعاء تحقق مزوّد ولا لسد مجهول السياسة كحقيقة.
- **التشغيل الحي:** أي بدء/إيقاف/تنفيذ عبر مسارات محكومة ومصادق عليها، وتنفيذ الصفقات فقط عند قرارات `APPROVED` وعبر جميع البوابات.


---

## 12) تحديث تنفيذ المسار المتسلسل (2026-11-19)

> تم تنفيذ المسار الحالي ثم الذي يليه بالتسلسل قدر الإمكان ضمن القيود (نظام حي/محكوم، تغييرات عالية المخاطر، واعتمادات خارجية/مخوّلة). تم إنتاج مواصفات/مخططات/مراجعات وخطة هجرة قابلة للتنفيذ، مع توثيق الفجوات المتبقية والاعتمادات.

### 12.1 حالة الإجراءات الفورية (Immediate Next Actions)

| # | الإجراء | الحالة | المخرجات/الملاحظات |
|---:|---|---|---|
| 1 | تسوية/توحيد دلالة `challenge_management` التجاري مقابل الصلاحية الفعّلة | **محظور (قناة مخوّلة/تجاري)** | يتطلب إجراءً تجاريًا/إداريًا مخوّلًا؛ لا يمكن تجاوزه تقنيًا. يُبقي التشغيل مقيدًا بالحقيقة الفعّلة المصرّح بها. |
| 2 | تسجيل سياسة November Clash الموثّقة عند توفر مصدر رسمي لـ `drawdown_type`/الأدوات | **محظور (مصدر رسمي خارجي)** | لا مصدر رسمي خاص بالبطولة متاح؛ القيم تبقى `unknown` (fail-closed) ولا تُخمن. |
| 3 | [P0.1] حقيقة التنفيذ الدائمة: مخطط orders/deals/positions/round_trips/cycles + `decision_id`/ربط وخطة هجرة/تكامل | **منجز (مواصفة + هجرة)** | `docs/architecture/EXECUTION_TRUTH_AND_TRADE_SCHEMA.md` (السلالة intent→قرار→أمر→صفقة/تعبئة→مركز→جولة→دورة، ثوابت، نقاط تكامل، فجوات الربط الحي)؛ هجرة PostgreSQL idempotent: `migrations/postgresql/2026_11_19_trade_execution_truth.sql`. **متبقٍ:** ربط الكتابة/المصالحة الدائمة في مسار التنفيذ الحي والتحقق. |
| 4 | [P0/P1] تدقيق حراسة/مصادقة المسارات التحويرية وتكافؤ الواجهة (challenge/MT5، لا نجاح زائف) | **منجز (تدقيق وخطة)** | `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` (مسح إرشادي 330 مسارًا، 67 تحويري بلا نمط حراسة واضح مع تصنيف/أولوية وخطة معالجة واختبارات)؛ `docs/architecture/CHALLENGE_MT5_SURFACE_PARITY_PLAN.md` (تكافؤ سطح التحدي/MT5 والصدق التشغيلي). **متبقٍ:** تنفيذ إصلاحات الحراسة/التكافؤ المرمّزة واختبارات إنكار/سماح لكل مسار تحويري. |
| 5 | [P0] تثبيت شامل لزمن/نافذة fail-closed | **منجز (مراجعة وتصلّب مخطط)** | `docs/architecture/TIME_WINDOW_FAIL_CLOSED_HARDENING.md` (سلوك `clock_unknown`/نافذة مغلقة، فصل القرار/الإنفاذ عن فتح الإدخالات، قائمة تحقق مسارات/اختبارات). **متبقٍ:** تدقيق استدعاءات شامل، اختبارات حدود/إزاحة/إعادة تشغيل، وتأكيد الحقول المعروضة في API/UI. |
| 6 | [P1] نموذج حساب/ربط/تشغيل دائم متعدد الحسابات وإسناد حساب↔استراتيجية | **منجز (نموذج/مواصفة)** | `docs/architecture/ACCOUNT_REGISTRY_AND_STRATEGY_BINDING_MODEL.md` (هوية `account_id`، اتصالات/تشغيل، ربط استراتيجية كإذن اعتبار لا سلطة تنفيذ، فجوات الربط/المصالحة). **متبقٍ:** توحيد الربط بـ`account_id` عبر كل المسارات، تصلّب الإشراف/إعادة التوفيق، وتكافؤ العرض. |
| 7 | [P2] توحيد عقود Evidence/intake (idempotent، مصدر/ثقة/حداثة/إسناد) لتمكين n8n محكوم | **منجز (عقد موحّد)** | `docs/architecture/EVIDENCE_INTAKE_CONTRACTS.md` (غلاف intake موحّد، idempotency، provenance، تحقق قنوات/webhooks، حوكمة سلم الثقة/التصنيف، متطلبات n8n). **متبقٍ:** مخططات/محققين رسميين لكل مسار، تدقيق تحقق/إعادة إرسال webhooks، ومحوّلات n8n الموقعة. |

### 12.2 تغطية مسار الخارطة المرحلية (ما أُنجز في هذا المرور)

| المرحلة | البنود المغطاة (تصميم/تدقيق/خطة/مخرجات) | الحالة في هذا المرور | المتبقي للتنفيذ الكامل |
|---|---|---|---|
| **0 (P0/P1) الأساس** | 0.1 مخطط السجلات الدائمة/السلالة/الهجرة ونقاط التكامل؛ 0.2 مراجعة fail-closed للزمن/النافذة؛ 0.3 تدقيق الحراسة/تكافؤ UI؛ 0.4 نموذج الحساب/الاتصال/التشغيل/الربط | **مواصفات وخطط ومخرجات تأسيسية منجزة** | ربط كتابة/مصالحة التنفيذ الدائم، إصلاحات حراسة/مسارات/واجهة مرمّزة، اختبارات شاملة وتحقق حي، وتوحيد `account_id`/الإشراف |
| **1 (P1/P2) الأدلة/البحث** | 1.1/1.2 عقود Evidence/intake موحّدة واشتراطات n8n المحكوم؛ مسارات Queue/Missions/REA قائمة وتوثيق تكاملها | **عقد موحّد وخطة تكامل منجزة** | مخططات/تحقق منفذ، محوّلات n8n، تطبيع/إزالة تكرار إنتاجي، تدقيق webhooks |
| **2 (P2) القرار/المختبر/التعلّم** | متطلبات السلالة (Decision ID)، الربط حساب↔استراتيجية، والاعتماد على سجلات دائمة/مشتقات قابلة لإعادة البناء | **متطلبات وتصميم مسند موثق** | تنفيذ السلسلة المؤسسية المتكاملة، بوابات ترقية/اعتماد كاملة، وحلقة تعلّم مغلقة محكومة |
| **3 (P2/P3) الموجّه والبوابة والوكلاء** | مبادئ فصل السلطة وضرورة AI Action Gateway/حوكمة إجراءات (ضمن تدقيق الحراسة والعقود) | **قيود ومبادئ موثقة** | موجّه ذكاء، بوابة إجراءات/سياسات/موافقات/تدقيق، وتكامل Paperclip/CrewAI/Coding Workforce المحكوم |
| **4 (P3) المنصة/الاقتصاد المحكوم** | فصل تام عن سلطة التداول واعتماد على شهادات/سجلات معتمدة (ضمن الرؤية/الخطة) | **حدود وخطة مرحلية موثقة** | Portfolio Intelligence الكامل، مدفوعات/استحقاقات حية بصدق الحالة، اعتماد→NFT/سوق، XTAIG/منفعة/خزينة، ونمو محكوم |

### 12.3 قيود واعتمادات تحول دون اكتمال تنفيذي نهائي شامل
- **اعتمادات خارجية:** مصدر رسمي لبطولة November Clash (`drawdown_type`/الأدوات) غير متوفر (fail-closed قائم). تسوية الحالة التجارية `challenge_management` تتطلب قناة مخوّلة.
- **نطاق هندسي ومخاطر حيّة:** الربط الدائم لمسار التنفيذ/المصالحة، إصلاحات حراسة شاملة، وبناء طبقات الوكلاء/الاقتصاد/السوق تتطلب شرائح تنفيذ واختبارات وتحققًا حيًا متدرجًا (وبعضها يغيّر مسارات حساسة). تم إنجاز **التصميم/التدقيق/الخطة والمخرجات التأسيسية** لكل خطوة في المسار، لكن **الإكمال البرمجي والإنتاجي الكامل لجميع المراحل** يمتد عبر دورات تنفيذ متعددة ولا يُدّعى اكتماله في هذا المرور.

### 12.4 فهرس المخرجات المنتجة في هذا المرور
- `docs/architecture/EXECUTION_TRUTH_AND_TRADE_SCHEMA.md`
- `migrations/postgresql/2026_11_19_trade_execution_truth.sql`
- `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md`
- `docs/architecture/CHALLENGE_MT5_SURFACE_PARITY_PLAN.md`
- `docs/architecture/TIME_WINDOW_FAIL_CLOSED_HARDENING.md`
- `docs/architecture/ACCOUNT_REGISTRY_AND_STRATEGY_BINDING_MODEL.md`
- `docs/architecture/EVIDENCE_INTAKE_CONTRACTS.md`
- تحديث هذا الملف: `ARCHITECTURE_ALIGNMENT_AND_EXECUTION_PLAN.md` (قسم 12 وسجل التقدم)

### 12.5 ملحق سجل التتبع

| التاريخ | البند/المرحلة | الحالة | المخرجات/الأدلة | ملاحظات |
|---|---|---|---|---|
| 2026-11-19 | 0.1 حقيقة تنفيذ دائمة (مواصفة/هجرة) | **منجز (تصميم/مخرجات)** | `docs/architecture/EXECUTION_TRUTH_AND_TRADE_SCHEMA.md`, `migrations/postgresql/2026_11_19_trade_execution_truth.sql` | الربط/المصالحة الحية والتنفيذ البرمجي المتكامل متبقٍ |
| 2026-11-19 | 0.2 زمن/نافذة fail-closed (تصلّب مخطط) | **منجز (تدقيق/خطة)** | `docs/architecture/TIME_WINDOW_FAIL_CLOSED_HARDENING.md` | تحقق شامل واختبارات حدود مطلوب |
| 2026-11-19 | 0.3 حراسة المسارات + تكافؤ UI | **منجز (تدقيق/خطة)** | `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md`, `docs/architecture/CHALLENGE_MT5_SURFACE_PARITY_PLAN.md` | إصلاحات مرمّزة واختبارات مسارات مطلوبة |
| 2026-11-19 | 0.4/1.x سجل حساب/ربط + عقود Evidence/intake | **منجز (مواصفات)** | `docs/architecture/ACCOUNT_REGISTRY_AND_STRATEGY_BINDING_MODEL.md`, `docs/architecture/EVIDENCE_INTAKE_CONTRACTS.md` | تنفيذ/توحيد وربط قنوات محكومة متبقٍ |
| 2026-11-19 | 2.x–4.x (خارطة عليا) | **منجز (تخطيط/قيود/مخرجات مرجعية)** | تحديث هذا الملف والوثائق أعلاه | التنفيذ الكامل يتطلب شرائح لاحقة واعتمادات/حوكمة |
### 12.6 تحديث تنفيذ لاحق (مرور استكمالي تدريجي)

> تنفيذ جزئي/تدريجي إضافي فوق مخرجات 12.1–12.5، مع الحفاظ على القيود (fail-closed، لا صلاحية تداول خارج الحاكم، ولا ادعاء اكتمال شامل).

| البند | ما أُنجز في هذا المرور | الحالة | أدلة/ملاحظات | المتبقي |
|---|---|---|---|---|
| P0.1 حقيقة التنفيذ الدائمة (ربط حي جزئي) | تعزيز `execution/trade_persistence.py`: حفظ أوامر/مراكز الحالة الدائمة للحساب (`persist_account_state`)، إثراء نسب الصفقة/الصفقات من مراجع الأوامر/المراكز قدر الإمكان، ومُشتق عملي لإعادة بناء/ترقية `round_trips` من الصفقات الدائمة وإعادة احتساب/حفظ `trade_cycles` (`rebuild_round_trips_and_cycles`, قابل للتكرار/محافظ على القيم غير المعلومة كـ NULL). ربط `execution/mt5_adapter.py` في مسار المزامنة الحية: حفظ أوامر/مراكز الحالة بشكل best-effort، وإعادة بناء دورية (مُقيدة زمنيًا) للجولات/الدورات بعد مزامنة التاريخ/الصفقات. استمرارية حفظ الصفقات/الأوامر/المراكز في المسارات المربوطة سابقًا. | **منجز جزئيًا (تنفيذ مرمّز تدريجي)** | `execution/trade_persistence.py`, `execution/mt5_adapter.py`؛ `python -m py_compile` ناجح للملفات المعدّلة؛ `tests/test_trade_schema.py` ناجح (57). | تغطية استيعاب/مصالحة تاريخ المنصة لكل المسارات (بما فيها مسارات العامل/العزل)، ربط/اشتقاق أدق للجولات الجزئية، إعادة بناء كاملة بعد إعادة التشغيل والتحقق الحي، إكمال السلالة `risk_decision_id/candidate_id/strategy_id/account_id` لكل حالة (يدوي/منشأ المنصة)، واختبارات سلالة/idempotency/إعادة بناء شاملة وفق الوثيقة. |
| P0/P1 تدقيق/تصلّب حراسة المسارات التحويرية (تكملة) | إضافة `CAN_MANAGE_RISK` لمسارات تحوير بحث/مهام حساسة إضافية: `POST /research/queue`، و`POST /research/missions`، و`POST /research/missions/{id}/run|start|deliver|fail` (مع إبقاء فحص الفاعل `guard_factory`). إصلاح تكرار حراسة في مسار `fail` للمهمة. | **منجز جزئيًا (تكملة مسارات محددة؛ انظر §12.21 لـ `queue-from-*`/`rea/auto/cycle`، و§12.22 لـ market-data/sources/partners، و§12.23 لـ OKX capture)** | `operations/api.py`؛ `python -m py_compile` ناجح. | استكمال بقية المسارات المصنفة في `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` (هوية/ملكية/استحقاق/تحقق توقيع webhooks وإعادة إرسال/idempotency، مسارات أموال/هوية/حوكمة/إجراءات حساسة، تكافؤ challenge/MT5 وصدق الواجهة)، مع اختبارات إنكار/سماح لكل مسار تحويري. |

**ملاحظات:** لم تُنفَّذ تغييرات على قاعدة البيانات الحية، ولم تُعدَّل سياسات مزوّد/بطولات منتهية أو مجهولة المصدر، ولم يُزال السلوك fail-closed. الاعتمادات المحظورة سابقًا (تسوية تجارية مخوّلة، ومصدر رسمي لقواعد November Clash الناقصة) لا تزال قائمة.

### 12.7 تحديث تكميلي (استكمال المسار - P0.1 جزئي)

| البند | ما أُنجز | الحالة | أدلة/تحقق | المتبقي |
|---|---|---|---|---|
| P0.1 اشتقاق round-trips/evidence من الصفقات الدائمة | تحسين xecution/trade_persistence.py: إعادة بناء أكثر واقعية لإغلاقات MT5 الجزئية (اقتران تسلسلي واعٍ بالكميات، تخصيص نسبي محافظ لـ fee/swap/pnl على أجزاء الخروج، معرّفات round-trip حتمية قابلة للتكرار، ومعالجة محافظة لحالات الكمية المجهولة/البقايا دون اختراع قيم). | **منجز جزئيًا** | xecution/trade_persistence.py؛ python -m py_compile ناجح؛ pytest tests/test_trade_schema.py -q → 57 passed. | تغطية أشكال inout/out_by المعقدة، تحقق حي/إعادة تشغيل، واشتقاق أدق عند نقص القياسات/السلالة. |
| P0.1 حفظ durable لمسار العامل (worker-routed execution) | إضافة حفظ best-effort لسجل أمر/مركز بعد تنفيذ ناجح في scripts/account_worker.py باستخدام سلالة الإطار المعتمد مسبقًا (candidate_id/thesis_id/strategy_id/account_id و
isk_decision_id إن وُجد في الحمولة) دون اختراع قرار حاكم محلي؛ ربط order_id/strategy_id بالمركز عند اللزوم. | **منجز جزئيًا** | scripts/account_worker.py؛ python -m py_compile ناجح. | توحيد/إثراء السلالة الكاملة عبر كل مسارات التنفيذ (adapter/engine/CEX حيث ينطبق)، مصالحة تاريخ/صفقات شاملة بعد إعادة التشغيل، واختبارات lineage/idempotency مخصصة. |

**ملاحظة تشغيلية:** لا تغييرات على سياسات مزوّد، ولا ادعاء بإغلاق P0.1 بالكامل؛ الأولويات التالية تبقى وفق "Next Move" (إكمال حقيقة التنفيذ الدائمة، تدقيق/حراسة المسارات التحويرية والتكافؤ، تصلّب fail-closed للزمن/النافذة، ثم الأسس والعقود).

### 12.8 تحديث تكميلي (استكمال إضافي - P0.1 lineage + P0/P1 حراسة مسارات)

| البند | ما أُنجز | الحالة | أدلة/تحقق | المتبقي |
|---|---|---|---|---|
| P0.1 إسناد قرار CEX (durable lineage) | تمرير
isk_decision_id من قرار الحاكم إلى OrderState في xecution/cex/gateway.py (xecute) لضمان حفظه في السجلات الدائمة للأوامر غير الورقية عبر المسار الحالي (_save_durable_order). | **منجز جزئيًا** | xecution/cex/gateway.py؛ python -m py_compile ناجح. | اكتمال تغطية lineage/الحفظ/المصالحة لمسارات CEX والصفقات/المراكز/الجولات بكل الحالات (إعادة تشغيل، نتائج جزئية/معلّقة)، وربط ccount_id/strategy_id/candidate_id حيث يلزم، واختبارات مخصصة. |
| P0/P1 حراسة مسارات استراتيجية (intake) | تشديد POST /strategies/intake وPOST /strategies/intake/{entry_id}/vet في operations/api.py بإضافة _guard(Entitlement.CAN_TRADE) وربط الفاعل المدقّق (_acting_actor) بالتدقيق/الملكية المنطقية بدل الاعتماد على قيم الحمولة. | **منجز جزئيًا** | operations/api.py؛ python -m py_compile ناجح. | مراجعة ملكية/نطاق أعمق لمسارات intake/strategy lifecycle والقراءة الحساسة حسب نموذج المستأجر/الملكية، واستكمال اختبارات إنكار/سماح للمسارات التحويرية المتبقية. |

**ملاحظة:** مسارات webhooks المصنفة خارجيًا (مثل macro/news) لا تزال تتطلب تحقق توقيع/سر وإعادة إرسال/idempotency حسب عقد كل مزوّد/قناة قبل اعتبارها محصّنة حدوديًا بالكامل؛ لم تُخترع آليات تحقق غير موثقة.

### 12.9 تحديث إضافي (استمرار - P0.1 lineage لمسار التنفيذ عبر worker)

| المحور | ما أُنجز | الحالة | ملفات/أدلة | المتبقي |
|---|---|---|---|---|
| P0.1 ربط lineage في التنفيذ الموجّه عبر worker (MT5) | تمرير `risk_decision_id` و`order_id` القانوني (canonical) من `LiveMT5Executor` في إطار الطلب إلى worker (`_order_frame/_execute_via_worker`) عند وجود قرار/أمر معتمد، مع عدم اختراع decision id. حفظ الأمر/المركز في العملية الرئيسية بعد تعبئة worker باستخدام القرار/الربط القانوني (`account_id`, `order_id`, `strategy_id`, `risk_decision_id`, `venue_position_ref`) بدل ربط جزئي. تحديث `scripts/account_worker.py` ليحفظ durable order/position بنفس `order_id`/`risk_decision_id` الواردين في الإطار (مع fallback آمن `wk:{account}:{candidate_id}` عند غيابهما) للحفاظ على التتبع وإعادة البناء بعد إعادة التشغيل. | **منجز جزئيًا (تحسين lineage لمسار worker-routed)** | `execution/mt5_adapter.py`, `scripts/account_worker.py`؛ `python -m py_compile execution/mt5_adapter.py scripts/account_worker.py execution/trade_persistence.py execution/cex/gateway.py operations/api.py` ناجح؛ `python -m pytest tests/test_trade_schema.py -q` → 57 passed. | إكمال تغطية lineage/idempotency/rebuild لكل مسارات التنفيذ (history/deals/positions، engine/CEX حسب الحاجة)، تحسين `inout/out_by` والإغلاقات الجزئية وإعادة البناء بعد restart، إضافة اختبارات lineage/idempotency/rebuild صريحة لمسار worker، واستكمال P0/P1 المتبقية (حراسة المسارات المتحولة/webhooks، fail-closed للوقت/النوافذ، وتكافؤ challenge/MT5 API↔UI). |

### 12.10 Follow-up progress (execution-truth rebuild/ingest hardening)

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| P0.1 round-trip rebuild (`inout`/partial closes) | Improved `execution/trade_persistence.py` rebuild logic to treat MT5 `inout` deals as closing legs for the affected `venue_position_ref` (instead of skipping them), enabling deterministic round-trip derivation in reversal-close contexts. Existing pragmatic partial-close allocation/rebuild path remains idempotent in effect (stable `round_trip_id` per entry/exit/part). | **Partially complete (code + tests)** | `execution/trade_persistence.py`; `python -m py_compile execution/trade_persistence.py tests/test_trade_schema.py`; `python -m pytest tests/test_trade_schema.py -q` (62 passed). Added tests: `test_rebuild_round_trips_handles_partial_closes_and_is_deterministic`, `test_rebuild_round_trips_treats_inout_as_closing_leg`. | Full venue-history reconciliation across all execution paths, comprehensive `out_by`/complex reversal semantics, restart reconstruction/end-to-end lineage verification, and broader cross-path (engine/CEX/worker-routed) lineage/idempotency tests remain pending. |
| P0.1 deal lineage enrichment (best-effort) | `persist_mt5_deal` now attempts strategy linkage from durable positions when order-ref lineage is unavailable (conservative best-effort), and backfills missing position `strategy_id` on newly created deals when resolved. | **Partially complete (best-effort)** | `execution/trade_persistence.py` | Deal records still lack a first-class `strategy_id` field in schema; complete decision/order/deal/position lineage and ingestion coverage across all paths require further integration and schema/workflow decisions. |

### 12.11 Follow-up progress (operator acknowledgment path + rebuild coverage)

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| November Clash / tournament operator defaults (user-acknowledged, non-provider-verified) | Updated `tournament` account-type operator defaults via `challenge.operator_defaults`: `drawdown_type="trailing"` and `allowed_instruments` set to a broad forex+crypto representative list per user acknowledgment ("forex and crypto pairs available currently"), with explicit non-provider-verified source. | **Applied (operator path only)** | `challenge/operator_defaults.py` store update (`operator_mt5_defaults.update(..., account_type='tournament')`); `origin=operator`, `provider_verified=false`. | This does **not** make the official/sourced November Clash ChallengePolicy record (`2026-11-v3`) fully specified; policy-level `drawdown_type`/`instruments.default` remain `unknown` unless registered via a sourced policy version. The instruments list is an operator-acknowledged representative set, not a live-queried exhaustive MT5 snapshot. |
| P0.1 rebuild coverage (`out_by`) | Added deterministic rebuild test treating MT5 `out_by` as a closing leg. | **Partially complete (test coverage)** | `tests/test_trade_schema.py::test_rebuild_round_trips_treats_out_by_as_closing_leg`; `python -m pytest tests/test_trade_schema.py -q` (63 passed). | Complex reversal/`inout` open-leg semantics, full venue-history reconciliation, restart reconstruction, and cross-path (engine/CEX/worker-routed/end-to-end) lineage/idempotency tests remain pending. |

### 12.12 P0.1 continuation: cross-path durability and rebuild window

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Cycle rebuild window | `rebuild_round_trips_and_cycles` now derives the default `period_end` from the maximum durable deal `executed_at` (instead of a wall-clock captured before derivation), so forward-dated/replayed venue history is included in cycle rollups. Explicit caller windows remain authoritative. | **Fixed + tested** | `execution/trade_persistence.py`; `tests/test_trade_schema.py::test_worker_routed_lineage_persists_and_rebuilds_round_trip`. | End-to-end live verification remains pending. |
| Restart reconstruction | Added a fresh-session rebuild test proving the same round trip/cycle is derived idempotently with no in-memory state carried over. | **Tested** | `tests/test_trade_schema.py::test_rebuild_is_reproducible_after_restart`. | Full process restart against the live service and real venue history replay remain pending. |
| Paper/engine execution durability | `ExecutionEngine.execute` accepts optional `account_id`; approved paper orders/positions now persist with `risk_decision_id`, `candidate_id`, `strategy_id`, `venue="paper"` and no fabricated venue ticket or deal. | **Partially complete** | `execution/engine.py`; `tests/test_trade_schema.py::test_paper_execution_persists_governed_lineage_when_account_supplied`. | Production call sites still need to pass the resolved canonical `account_id`; paper closes persist position status only (no synthetic deals, by design). |
| Venue-neutral deal writer | Added `persist_venue_deal` in `execution/trade_persistence.py`: requires a stable `venue_deal_ref` (real venue id or a deterministic derived observation key explicitly labelled via `source`), keeps unobserved measurements NULL, and deduplicates through `TradeDealRepository.append_deal`. | **Implemented + tested** | `tests/test_trade_schema.py::test_persist_venue_deal_requires_stable_identity_and_keeps_nulls`. | Deal schema still has no first-class lineage columns; linkage continues through order/position refs. |
| CEX fill ingestion | `CexGateway` now persists canonical deal rows only for venue-confirmed open fills and incremental close fills. Keys are deterministic derived observation keys (`venue_order_ref:kind:cumulative_qty`), explicitly labelled `cex:<venue>:derived-observation`; no venue trade id, fee, P&L, swap or fill time is invented. | **Partially complete** | `execution/cex/gateway.py`; `tests/test_trade_schema.py::test_cex_observed_fill_persists_only_measured_increments`. | Adapters do not expose per-fill ids or a venue `venue_position_ref`; CEX deals therefore cannot yet be grouped into round trips by `rebuild_round_trips_and_cycles`. Exposing a real venue position id and mirroring the MT5 post-sync rebuild in `operations/cex_engine.py` remains pending. |

**Verification:** `python -m py_compile execution/engine.py execution/trade_persistence.py execution/cex/gateway.py tests/test_trade_schema.py` and `python -m pytest tests/test_trade_schema.py -q` -> **68 passed**; targeted neighbouring suites (operator defaults, worker bridge, persistence, challenge) -> **287 passed** across the two runs.

**Caution found during this increment:** `tests/test_trade_schema.py::_clean_live_trade_tables` calls `make_live_session()`, but `tests/conftest.py` sets `TRADERAIG_DB_PATH` to a temp file before any test module imports `persistence.db`, so the *test suite* is correctly isolated from `.data/traderaig.db` (confirmed by the autouse live-database guard). The real hazard is running `make_live_session()` from an ad-hoc Python script outside pytest: an exploratory diagnostic during this increment did exactly that and wrote rows into the live trade tables. Those rows were removed with an account-scoped delete (`acct-worker-diag`); no governance/policy/account rows were touched. Ad-hoc scripts must set `TRADERAIG_DB_PATH` to a scratch file (or use `bind_test_session()`) before importing `persistence.db`.

### 12.13 P0/P1 continuation: parity, time fail-closed, guard attribution

Three audits were completed and their P0 findings applied (`docs/architecture/CHALLENGE_MT5_SURFACE_PARITY_PLAN.md`, `MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md`, `TIME_WINDOW_FAIL_CLOSED_HARDENING.md`).

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| TAIG Dash refusal truth | `sendJson` now normalizes structured `{code,message,detail,fields}` refusal bodies instead of rendering `[object Object]`; offline `getChallengeStatus`/`getChallengeWindow` return `ok:false`. | **Fixed + typechecked** | `TAIG Dash/src/lib/api.ts`; `npx tsc --noEmit`. | UI audit-trail `code`/`fields` expander — closed in §12.30. |
| Window/clock parity | Added `getChallengeWindow()`, extended `ChallengeStatusView`/`adaptChallengeStatus` with `clock_known`, `opens_at`, `closes_at`, offsets and reason/detail, and rendered a prominent read-only window/clock/status card in `ChallengeManager`. | **Fixed + typechecked** | `api.ts`, `types/index.ts`, `lib/adapters.ts`, `ChallengeManager.tsx`. | Risk Center's distinct "clock unknown" state — closed in §12.29. |
| Operator prefill truth | Operator-prefilled rules carry a `[operator:unverified]` marker; registration forces any still-marked drawdown basis, instruments, and numeric rules back to `unknown` before POST. `renderPolicy` never shows `RESOLVED` when an operator source or unresolved rule is present. | **Fixed + typechecked; backend parity in §12.33** | `ChallengeManager.tsx`; `operations/api.py`. | The backend now refuses that marker as a source. Other source strings remain free-form by design — requiring a particular document shape would invent a provider rule; a real provider-document source must still be entered by the operator. |
| Baseline messaging | An unverified/asserted baseline now shows an amber "not gradeable" warning instead of a plain success. | **Fixed + typechecked** | `ChallengeManager.tsx` (`actionWarning`). | — |
| Parity helper coverage | Added typed helpers for challenge baseline read/withdraw/state/recover, MT5 status/connect/sync/watcher/engine, account runtime read/stop/positions, and effective-entitlements display. | **Audited; wired paths fixed in §12.32** | `api.ts`, `ChallengeManager.tsx`; §12.32 guard. | All 19 helper routes confirmed registered server-side; only `startAccountRuntime` and `getEntitlementsStatus` are wired to UI, both already live-gated and re-reading after mutation. The one concrete local-truth gap (ChartPage) was fixed in §12.32. Remaining helpers are intentionally unwired — no local authority to harden. |
| Time fail-closed | `ambiguous` and `binding_without_program` program resolution now returns an applies/no-terms/no-clock status (refuses entries) instead of reading as unmanaged. `missing_rules()` includes `server_utc_offset_hours` when a daily-loss limit is known, and `service.evaluate` downgrades `ALLOW` -> `PROTECT` whenever any rule is unresolved. `TournamentStatus.as_dict()` surfaces offsets/sources/drift. | **Fixed + tested** | `challenge/live.py`, `challenge/policy.py`, `challenge/service.py`, `tests/test_challenge_fail_closed_hardening.py` (4 passed); 308 existing challenge tests passed. | Unknown-offset day-boundary persistence — closed in §12.31. Date-only window registration still needs an explicit provider-day convention (no invented rule). |
| Governance actor truth | Approve/deny/cancel and ops review apply now attribute the acting principal instead of caller-supplied body fields or a hard-coded `review_loop`. | **Fixed + tested** | `operations/api.py`, `tests/test_governance_actor_attribution.py` (3 passed); 67 neighbouring route tests passed. | — |

**Guard-audit gaps deliberately NOT changed in this increment** (they need dedicated design/tests, not a one-line guard): payment webhook sandbox signature + timestamp skew + event-ID dedupe; request-level idempotency for charge/refund/product money mutations; ownership checks on `/challenge/accounts/{id}/baseline|state|recover` and `/challenge/programs/bind`; principal-only research/factory mutation seams; open unsigned `/webhooks/{macro,sentiment,ssrn,news}` evidence seams; auth rate limiting. Since then: payment webhook authenticity + durable replay (§§12.14/12.25), evidence webhook authenticity + durable replay (§§12.15/12.26), and a shared/durable auth failure budget (§§12.17/12.27) have all been closed; request-level money idempotency keys remain client-rollout gated. The referral self-reward gap is now closed in §12.18. The official/sourced November Clash policy fields remain `unknown` and `TRADERAIG_MARKET_EXERCISE_AUTO=0` was not changed.

### 12.14 P0 money-mutation hardening: webhook authenticity + idempotency

The first two P0 guard-audit gaps from §12.13 are now closed in the billing core (`governance/payments.py`) and the payment routes (`operations/api.py`).

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Webhook authenticity | `SandboxPaymentProvider.verify_webhook()` no longer accepts an unsigned event when no secret is enrolled (it used to return `True`); a sandbox webhook now requires the same signature as a live provider. | **Fixed + tested** | `governance/payments.py`; `tests/test_payments/test_payment_hardening.py`. | Operators wanting sandbox webhooks must enrol a signing secret explicitly. |
| Replay window | `_verify_hs256()` now parses `t=` and refuses a signature whose timestamp is more than `WEBHOOK_MAX_SKEW_SECONDS` (300s) from the server clock, before comparing the MAC. `now` is injectable for tests. | **Fixed + tested** | `governance/payments.py`. | — |
| Event-ID dedupe | `handle_webhook()` records each provider event `id` and returns `{duplicate:true}` on re-delivery **before** any side effect, so a replayed signed event cannot re-grant an entitlement or re-apply a refund. Events without an id keep the idempotent-by-status behaviour. | **Fixed + tested** | `governance/payments.py`; replay test asserts a single `succeeded` entry. | Was process-lifetime; the production singleton now uses a durable cross-worker claim (§12.25). Directly-constructed services still use the in-memory fallback. |
| Route idempotency | `/payments/charge`, `/payments/product`, `/payments/refund` accept an `Idempotency-Key` header or `idempotency_key` body field. `PaymentService` claims `(principal,key)` before invoking the provider, returns the stored result with `idempotent_replay:true` on retry, and returns `409` for a concurrent in-flight duplicate. A refusal that moved no money frees the key so a corrected retry succeeds. | **Fixed + tested** | `governance/payments.py` (`claim_mutation`/`mutation_result`/`release_mutation`), `operations/api.py` (`_payment_idempotency_key`, `_payment_idem_replay`). | Key remains optional for backward compatibility; making it mandatory is a client-rollout follow-up. |

**Verification:** `python -m pytest tests/test_payments tests/test_operations/test_auth.py tests/test_operations/test_ownership_isolation.py tests/test_operations/test_economy_routes.py tests/test_operations/test_nft_routes.py tests/test_operations/test_challenge_routes.py tests/test_governance_actor_attribution.py tests/test_challenge_fail_closed_hardening.py -q` passed (191 tests, 1 warning); `python -m ruff check` clean on the changed files. No governance approvals, account bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed.

### 12.15 P0 challenge/MT5 control-plane ownership: no cross-tenant binding or baseline control

The third P0 guard-audit gap from §12.13 is closed. Account-scoped challenge mutations now resolve the MT5 account from the registry and enforce ownership before any state change; the binding route derives venue identity from that owned record instead of trusting caller text.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Bind ownership | `POST /challenge/programs/bind` now requires `account_id`, resolves it through `_owned_mt5_challenge_account`, and derives `login`/`server` from the owned registry row. Caller-supplied `account_login`/`server` are ignored. Bind/unbind are audited with principal and account id. | **Fixed + tested** | `operations/api.py`; `tests/test_operations/test_challenge_routes.py` (3 new tests). | The old `account_login` shape is intentionally refused with 400; TAIG Dash was migrated in the same increment. |
| Baseline/state/recover ownership | `GET/POST /challenge/accounts/{id}/baseline`, `/baseline/withdraw`, `/state`, and `/recover` now resolve the account through the ownership helper before mutating/reading, and use the resolved id for audit and service calls. Entitlement guards still run first, so an unentitled caller gets 403 without learning whether an account exists. | **Fixed + tested** | `operations/api.py`. | Routines that reach challenge state directly through the service (scripts, sync loops) must enforce their own tenancy; the HTTP surface is now closed. |
| TAIG Dash parity | `bindChallengeProgram` now sends `account_id`; the onboarding wizard validates policy/binding preconditions before scan but defers the binding POST until after registration/approval. A refused binding produces an explicit partial-success notice instead of a false connected/running state. | **Fixed + migrated + typechecked in §12.24** | `TAIG Dash/src/lib/api.ts`, `TAIG Dash/src/components/pages/AccountsPage.tsx`; `npx tsc --noEmit` and `npm run build` clean. | — |
| Test isolation | Challenge HTTP tests seed owned MT5 records with unique logins derived from the owner uid, so persisted account-registry rows from earlier tests cannot cause re-homing `PermissionError`. | **Fixed + tested** | `tests/test_operations/test_challenge_routes.py` (`_owned_mt5_account`). | `tests/conftest.py` still does not wipe account-registry rows globally; unique identities are the local contract. |

**Verification:** `pytest tests/test_operations/test_challenge_routes.py -q` → **54 passed**; consolidated targeted suite → **194 passed, 1 warning** (payments, auth, ownership isolation, economy, NFT, challenge routes, governance actor, challenge fail-closed). With evidence-bus tests added the same consolidated run is **221 passed, 1 warning**. `ruff check` and `py_compile` clean on changed Python files. No governance approvals, policy fields, live bindings, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash `drawdown_type`/`instruments.default` remain `unknown`.

### 12.16 P0 external-evidence webhooks: signed, fresh, fail-closed intake

The fourth P0 guard-audit gap from §12.13 is closed. The four raw-shaped evidence seams (`/webhooks/macro`, `/webhooks/sentiment`, `/webhooks/ssrn`, `/webhooks/news`) previously accepted any body from any caller; they now authenticate the raw bytes before anything reaches the `EvidenceIntakeBus`.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Signature + freshness | Each route verifies `X-TAIG-Signature` (`sha256=HMAC_SHA256(secret, unix_timestamp + '.' + raw_body)`) and `X-TAIG-Timestamp` via the shared `providers.webhooks.verify_signature` (300s skew, `compare_digest`). A missing header/stale timestamp/forged MAC returns a structured 401 and writes no evidence. | **Fixed + tested** | `operations/api.py` (`_verify_evidence_webhook`); `tests/test_operations/test_evidence_bus.py` (unsigned/stale/forged tests). | Signed deliveries are not yet replay-deduped beyond the bus's content hash; a provider event-id replay store is a follow-up. |
| Fail-closed setup | Each seam uses a reserved signing slot `webhook.evidence-<kind>.signing_secret`. No enrolled secret → 503 `webhook_secret_missing`, never an anonymous accept. Reserved slots are writable via `/secrets/{slot}` without a partner-provider row and are gated by `API_ACCESS`. | **Fixed + tested** | `operations/api.py` (`_evidence_webhook_slot`, `_is_evidence_webhook_secret_slot`); evidence-bus `no-enrolled-secret` test. | Secrets must be enrolled explicitly per environment; there is no env fallback by design. |
| Onboarding contract | `GET /webhooks` now advertises `evidence_webhook_paths`, the two signature/timestamp headers, the HMAC scheme, the reserved slots, and boolean `evidence_webhook_secrets_set` flags — never the secret values. | **Fixed + tested** | `operations/api.py` (`webhook_policy`); `test_webhook_policy_advertises_the_evidence_signing_contract`. | — |
| Test parity | Existing bus tests keep their focus: a `_SignedWebhookClient` auto-signs the four paths, with `raw_post`/`signed_post(..., secret/timestamp=...)` as deliberate refusal escape hatches. | **Fixed + tested** | `tests/test_operations/test_evidence_bus.py` (27 passed). | — |

**Verification:** `python -m pytest tests/test_operations/test_evidence_bus.py -q` → **27 passed, 1 warning**; consolidated targeted suite (now including evidence bus) → **221 passed, 1 warning**. `ruff check` and `py_compile` clean. No evidence rows, governance approvals, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed.

### 12.17 P0 public auth endpoints: brute-force/credential-stuffing backstop

The auth-flow gap from §12.13/MUTATING_ROUTE_GUARD_AUDIT row for `/auth/login|firebase|password/recover` is closed. Those three routes are the only doors into the control plane that need no session; none had any attempt limit. A repeated-failure budget now makes grinding expensive and observable.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Limiter | `governance/auth_rate_limit.py` adds a thread-safe sliding-window counter (default 10 failures / 300s). Config is fail-closed: bad env values fall back to protective defaults; non-positive/non-finite limits raise. | **Fixed + tested** | `governance/auth_rate_limit.py`; 5 standalone tests (window slide, per-key budgets, longest retry hint, config validation, secret-free policy). | Initially in-memory/process-local; the production singleton is now backed by a durable shared ledger (§12.27), with the in-process counter retained as a fail-open backstop. |
| Login | `POST /auth/login` checks a per-IP + per-email (case-insensitive) budget **before** `verify_password`. Failure spends it; success clears the email key but keeps the IP key (no spray-with-valid-credentials). Refusal is a structured 429 with retry hint, no token, no email-existence signal. | **Fixed + tested** | `operations/api.py` (`login`, `_auth_rate_keys`, `_auth_rate_refuse`); `tests/test_operations/test_auth_rate_limit.py`. | — |
| Firebase | `POST /auth/firebase` checks a per-IP budget before the cert lookup; bad tokens and rejected logins each spend it. Keyed by IP only because a uid cannot be trusted before verification. | **Fixed + tested** | `operations/api.py` (`firebase_session`); bad-token throttle test. | — |
| Recovery | `POST /auth/password/recover` adds a deployment-wide budget on top of per-IP — every refusal (short password, bad/stale Firebase proof, owner mismatch) spends exactly one attempt. | **Fixed + tested** | `operations/api.py` (`recover_primary_owner_password`); throttle test. | — |
| Observability | `GET /auth/rate-limit` (open, read-only, no secrets) states the enforcement in force, so a 429 caller can tell it is a real budget and operators know whether it is shared. | **Fixed + tested** | `operations/api.py`, `governance/auth.py` (`OPEN_PATHS`); 2 policy tests including the enforced/no-session case. | Now reports `shared_db_with_in_process_backstop`, `durable`/`distributed` truth and a loud `degraded` flag (§12.27). |
| Suite isolation | `tests/conftest.py` resets the process-wide limiter around every test so 429 assertions are not order-dependent; production routes never call `reset()`. | **Fixed + tested** | `tests/conftest.py` (`_isolate_auth_attempt_limiter`). | — |

**Verification:** `python -m pytest tests/test_operations/test_auth_rate_limit.py -q` → **13 passed**; auth suites → **108 passed**; full consolidated targeted suite → **271 passed, 1 warning**. `ruff check` and `py_compile` clean. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed.

### 12.18 P0 commercial-loop fraud control: no self-rewarded referrals

The referral-attribution row of the guard audit had a concrete fraud vector beyond route authorization: an authenticated user could issue their own code, key in an "external registration" event against it, attribute an account they own, and sponsor-verify the code. The domain reward writer trusted the event plus verification, so the console loop paid the sponsor for "referring" themselves. The reward itself now refuses that loop even when both records exist.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Domain invariant | `RewardsService.issue_reward()` compares the bound `referred_user_id` with the referral's `owner_user_id` and refuses equality. The refusal is a durable `REWARD_FAILED` event row with a reason, not a silent no-op or an exception. | **Fixed + tested** | `accounts/referral_rewards.py` (`own sponsor` guard); `tests/test_referral_rewards.py::test_reward_refuses_to_reward_its_own_sponsor`. | — |
| No entitlement leak | The refusal happens before `products.grant`, so a self-referral cannot receive `Entitlement.CHALLENGE_MANAGEMENT`. Verification still succeeds as a provenance fact; the commercial consequence is reported as failed. | **Fixed + tested** | Domain assertion on `products.has(...)`; HTTP assertion on the additive `reward` block. | — |
| HTTP parity | A full self-referral loop (sponsor == referred user) now returns `200` with `reward.granted is False`, `reward_status == "failed"`, and the structured self-referral reason. A genuine two-person loop still grants exactly once. | **Fixed + tested** | `operations/api.py` (`verify_referral`); `tests/test_operations/test_referral_events_routes.py::test_verify_refuses_to_pay_a_self_referral`. | Console event intake remains an operator convenience, not provider proof of a real signup; signed provider webhooks remain the intended external trust boundary. |
| Guard-audit follow-through | User/principal/admin routes were reviewed separately. With session enforcement on, sensitive mutations are covered by middleware authentication plus `_own`/`_guard`; there is no admin-role helper by design. Bootstrap/empty-store and `TRADERAIG_AUTH=0` modes intentionally pass those gates, so they remain deployment-level trust decisions rather than changes in this increment. | **Reviewed; no code change** | `operations/api.py` (`_enforce_session`, `_guard`, `_own`, `owner_scope`); `governance/identity.py` (`principal_user_id`, `is_primary_owner`, `effective_entitlements`); existing auth, ownership-isolation, subscription-lifecycle, entitlements and dashboard-honesty tests. | A dedicated admin/privileged-role model and stricter plan-grant policy need explicit product/governance approval before changing behavior. |

**Verification:** `python -m pytest tests/test_referral_rewards.py tests/test_operations/test_referral_events_routes.py tests/test_operations/test_referral_routes.py -q` → **71 passed, 1 warning**; consolidated targeted suite at that point → **342 passed, 1 warning in 26.00s**. `ruff check` and `py_compile` clean on `accounts/referral_rewards.py` and the two changed test files. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed. The expanded suite after §§12.19–12.20 was **560 passed, 1 warning**; after §12.23 it was **655 passed, 1 warning**; after §12.25 it was **659 passed, 1 warning**; after §12.26 it was **663 passed, 1 warning**; after §12.27 it was **668 passed, 1 warning**; the complete `python -m pytest -q` after §12.28 is **3200 passed, 1 warning**.

### 12.19 P1 time truth and durability: no phantom clock, no phantom restart

Two residual time/window issues from `TIME_WINDOW_FAIL_CLOSED_HARDENING.md` were closed without loosening any gate.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| `ignore_window=True` clock symmetry | `PolicyRegistry.resolve_ex(..., ignore_window=True)` used to return binding terms with the dataclass default `clock_known=True` even for a bounded window with no registered offset. It now propagates `_window_open`'s `known` result into `clock_known`, so "we are not asking the clock for enforcement" no longer means "the clock was proved". Open-ended and explicitly-offset windows still report `clock_known=True`. | **Fixed + tested** | `challenge/registry.py`; `tests/test_challenge_tournament_window.py` (unknowable ignored window + answerable ignored window). | Callers must still use the normal resolution (as `live.tournament_status` does) for entry permission; the ignored-window result is only for governing terms. |
| Durability harness truth | The real-process durability suite booted bare `uvicorn operations.api:app`, which skips `main.py`'s `identity.rehydrate()`. After ownership hardening, the hard-kill test failed with `no_principal` after restart — it had only proved baseline bytes survived, not that an operator could still read them. The harness now boots the production entrypoint (`python -m main`), configures `IDENTITY_PRIMARY_EMAIL`, and seeds a principal plus an owned MT5 registry row over HTTP before declaring a baseline. No ownership or entitlement guard was weakened. | **Fixed + tested** | `tests/test_operations/test_challenge_durability.py` (`Backend.env`, `Backend.start`, `seed_owned_account`, structured GET errors). | Production still requires `main.py` (not bare uvicorn) on every restart for identity rehydration; this is now explicitly exercised rather than assumed. |

**Verification:** `python -m pytest tests/test_challenge_tournament_window.py tests/test_challenge_fail_closed_hardening.py tests/test_challenge_live_resolution.py -q` → **36 passed, 1 warning**; full durability file → **43 passed**. `ruff check` and `py_compile` clean.

### 12.20 P0 agent-action parity: workforce propose is governed

The research/factory guard audit found one bounded back door: `POST /workforce/{seat_id}/propose` wrote a durable seat proposal with only `_guard_factory` (principal exists), while its sibling `POST /workforce/{seat_id}/action` already required `CAN_MANAGE_RISK`. A free-plan principal could therefore drive an agentic journal through the cheaper seam.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Entitlement parity | `workforce_propose` now calls `_guard(Entitlement.CAN_MANAGE_RISK)` immediately after the principal check, mirroring the gateway route. Refusal is the standard structured 403; the no-principal 409 contract is unchanged. | **Fixed + tested** | `operations/api.py` (`workforce_propose`); `tests/test_operations/test_workforce_routes.py::test_propose_requires_the_risk_capability`. | — |
| No execution authority | Proposals remain non-executing, carry `is_authorisation: False`, route to the Risk Governor, and are audited; only the gateway decides allowed/forbidden actions. | **Verified** | Existing workforce route tests (`10 passed`) still pin proposal shape, forbidden-four refusals, and gateway routing. | OKX capture, market-data intake/capture, queue-from-*, and `rea/auto/cycle` were subsequently given `CAN_MANAGE_RISK` in §§12.21–12.23. Compile dry-runs remain intentionally principal-only and read-only (§12.23). |

**Verification:** `python -m pytest tests/test_operations/test_workforce_routes.py -q` → **10 passed, 1 warning**. Expanded consolidated targeted suite across payments, auth, ownership, economy/NFT, challenge routes/window/live/policy/durability, evidence, governance actor, fail-closed time/policy, referral rewards/events/routes, and workforce routes → **560 passed, 1 warning in 138.34s**. `ruff check` and `py_compile` clean on every changed Python file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.21 P1 research/factory parity: grounded queue admissions and the automatic REA cycle

The same audit found three more durable mutation seams that still relied only on `_guard_factory` (principal exists) while their siblings required `CAN_MANAGE_RISK`:

- `POST /research/queue/from-market-evidence/{evidence_id}` (writes the same durable research queue as `/research/queue`);
- `POST /research/queue/from-rea-observation/{job_id}/{observation_id}` (admits a reviewed REA finding into that queue);
- `POST /rea/auto/cycle` (runs and records an automatic analysis cycle).

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Entitlement parity | Each route now calls `_guard(Entitlement.CAN_MANAGE_RISK)` immediately after `_guard_factory`. The no-principal 409 contract is unchanged; an entitled principal still reaches payload validation and domain refusals, while a free principal gets the standard 403 before any queue write, review lookup, or scanner call. | **Fixed + tested** | `operations/api.py` (`research_enqueue_from_market_evidence`, `research_enqueue_from_rea_observation`, `rea_auto_cycle`); free-principal tests in `tests/test_operations/test_research_queue_routes.py` and `tests/test_operations/test_rea_routes.py`. | — |
| Route-test truth | Three suites had monkeypatched the principal to a bare string with no identity row, so guarded calls failed with 404 `user not found` before reaching the behaviour under test. Their fixtures now create a real ACTIVE institutional operator in the isolated identity service and restore identity state afterward: the two autouse route fixtures plus the `client` fixture in `tests/test_market_data.py`, which also exercises the grounded queue route. The free-principal tests downgrade that sole operator instead of adding a second identity, because a second user flips the deployment into multi-tenant mode and would produce a 401 before the entitlement gate. | **Fixed + tested** | `tests/test_operations/test_research_queue_routes.py::_principal`; `tests/test_operations/test_rea_routes.py::_principal`; `tests/test_market_data.py::client`; `_act_as_free_principal` helpers. | — |
| No execution authority | Admissions remain research inputs, carry `is_authorisation: False` and the Risk Governor authority marker; an automatic cycle remains recorded analysis. No policy binding, approval, or live trade was created. | **Verified** | Existing REA/queue route assertions plus the scanner-poisoning free-principal test (a refused caller never runs a cycle). | OKX daily capture, market-data intake/capture, source sync, and partner status were subsequently given `CAN_MANAGE_RISK` in §§12.22–12.23. Compile dry-runs remain intentionally principal-only and read-only (§12.23). |

**Verification:** `python -m pytest tests/test_operations/test_research_queue_routes.py tests/test_operations/test_rea_routes.py -q` → **45 passed, 1 warning**; `python -m pytest tests/test_market_data.py -q` → **25 passed, 1 warning**. Expanded consolidated targeted suite (payments, auth, ownership, economy/NFT, challenge, evidence, governance actor, fail-closed time/policy, referral, workforce, research queue, REA, and market data) → **630 passed, 1 warning in 139.22s**. `ruff check` and `py_compile` clean on `operations/api.py` and all three changed test files. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.22 P1 data-ingestion parity: market data, source sync, and partner control

The audit's data-ingestion/config row still covered five durable mutations that required only a principal while the neighbouring `/research/sources` registration already required `CAN_MANAGE_RISK`:

- `POST /research/market-data/intake` (writes a registered-source bar window to the Evidence Plane);
- `POST /research/market-data/capture` (writes existing MarketPlane bars to the Evidence Plane);
- `POST /research/sources/{source_id}/sync` (stamps the durable source registry);
- `POST /research/partners` (onboards an accountable external knowledge provider);
- `POST /research/partners/{partner_id}/status` (suspends/retires a partner, changing evidence attribution eligibility).

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Entitlement parity | Each route now calls `_guard(Entitlement.CAN_MANAGE_RISK)` after `_guard_factory`. The no-principal 409 contract is unchanged; source coverage checks, normalisation, provenance checks, and invalid-reference refusals still run only after entitlement passes. | **Fixed + tested** | `operations/api.py` (five route handlers); free-principal tests in `tests/test_operations/test_research_queue_routes.py`, `tests/test_market_data.py`, and `tests/test_operations/test_partner_routes.py`. | — |
| Route-test truth | `tests/test_operations/test_partner_routes.py` also patched the principal to a bare string, so every guarded partner call failed with 404 `user not found` before domain logic. Its autouse fixture now creates a real ACTIVE institutional operator in the isolated identity service and restores state afterward, matching the research/REA/market-data fixtures. | **Fixed + tested** | `tests/test_operations/test_partner_routes.py::_principal`; `_act_as_free_principal` helpers downgrade the sole identity rather than adding a second user (which would re-enable multi-tenant session enforcement). | — |
| No hidden authority | These routes remain knowledge/config mutations: `is_authorisation: False`, Risk Governor authority marker, and no permission grant. Partner status is the only attribution gate changed here, and it is now restricted to an entitled operator. | **Verified** | Existing market-data, source-registry, and partner-route assertions still pin provenance, idempotency of evidence, 400/404/503 refusals, and read-only partner surfaces. | Signed external ingestion contracts remain the intended trust boundary for provider-initiated webhooks; these operator routes are not that boundary. |

**Verification:** targeted research queue / REA / market data / partner routes → **85 passed, 1 warning**. Expanded consolidated targeted suite (now including partner routes) → **645 passed, 1 warning in 142.29s**. `ruff check` and `py_compile` clean on `operations/api.py` and all four changed test files. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.23 P1 last research seams: OKX evidence capture, compile review

The remaining audit items were one durable ingestion seam and the compile endpoints.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| OKX daily capture | `POST /research/equities/okx/daily-capture` now calls `_guard(Entitlement.CAN_MANAGE_RISK)` after `_guard_factory`. The no-principal 409 contract is unchanged; source registration/activity, market coverage, provider validation, and evidence ingest still run only after entitlement passes. A free principal gets 403 without an OKX fetch or evidence write. | **Fixed + tested** | `operations/api.py` (`research_okx_equity_daily_capture`); `tests/test_operations/test_okx_equity_routes.py` (real institutional fixture + free-principal refusal with a poisoned provider). | — |
| Compile endpoints | Reviewed `POST /research/strategies/compile` and `POST /strategy-factory/compile`: both are explicitly `read_only: True`, write no registry/build row, and already require an acting principal plus middleware authentication when enforcement is on. Their durable siblings (`/research/strategies/register`, `/strategy-factory/build`) remain `CAN_MANAGE_RISK`-gated. Decision: keep dry-run compile principal-only; adding a plan entitlement would change a read-only inspection surface without closing a state-change gap. | **Reviewed; no code change** | `operations/api.py` (four compile/register/build handlers); existing strategy-lab domain tests pin deterministic, non-promoting compile behaviour. | If compile becomes expensive or stateful, revisit with an explicit rate/cost budget rather than silently reclassifying it as a trade-permission surface. |
| Route-test truth | `tests/test_operations/test_okx_equity_routes.py` had also patched the principal to a bare string. Its fixture now creates a real ACTIVE institutional operator in the isolated identity service and restores identity state; the free-principal helper downgrades that sole identity rather than adding a second one. | **Fixed + tested** | `tests/test_operations/test_okx_equity_routes.py::client`; `_act_as_free_principal`. | — |

**Verification:** `python -m pytest tests/test_operations/test_okx_equity_routes.py -q` → **10 passed, 1 warning**. Expanded consolidated targeted suite (now including OKX equity routes) → **655 passed, 1 warning in 144.76s**. `ruff check` and `py_compile` clean on `operations/api.py` and the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.24 TAIG Dash compile verification closes the deferred typecheck

The UI migration for owned challenge binding had been marked "typecheck not rerun in this increment". That deferral is now closed without further UI behavior changes:

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| TypeScript | Ran `npx tsc --noEmit` from `TAIG Dash/`. No type errors, including the migrated `bindChallengeProgram(account_id)` helper and the challenge window/clock/status fields. | **Verified; no code change** | Clean command output. | — |
| Production bundle | Ran `npm run build` (`vite build`). 1062 modules transformed and the production bundle completed successfully. | **Verified; no code change** | `dist/index.html`, hashed CSS/JS chunks; build finished in 1.47s. | Vite reports an existing non-blocking chunk-size warning for the large `index` bundle; code-splitting is a performance item, not an authority/fail-closed issue. |

No UI source files were changed in this increment; this closes the documentation deferral rather than claiming a new control.

### 12.25 Durable, cross-worker payment webhook replay dedupe

The payment replay guard was a process-local `set` (`PaymentService._webhook_events`). A signed event re-delivered to a different worker -- or to the same worker after a restart -- was no longer recognised as a duplicate, so a redelivery could in principle re-apply a grant or refund. This increment makes the production seam durable and fail-closed.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Durable claim store | New `PaymentWebhookEventRecord` (`payment_webhook_events`, `event_id` as primary key) and `PaymentWebhookEventRepository.claim(event_id, kind)`. The claim is an atomic primary-key insert: one worker wins (`True`), every later/concurrent worker gets a definite `False` via the unique constraint. A store error propagates; it is never guessed as "probably new". | **Fixed + tested** | `persistence/models_accounts.py`, `persistence/repositories_accounts.py`; new test asserts one winner and one duplicate across two repository instances. | — |
| Service seam + fail closed | `PaymentService` accepts an optional `event_store` (`PaymentWebhookEventStore` protocol). When present, `handle_webhook` claims the id through it before any side effect; a store failure raises `PaymentLockedError` (HTTP 409) so no signed event is processed when its replay cannot be deduplicated. With no store, the original in-memory set behaviour is preserved for directly-constructed services (tests/factories). | **Fixed + tested** | `governance/payments.py` (`__init__`, `handle_webhook`, protocol); fail-closed test asserts the charge stays pending and no grant is issued. | — |
| Production wiring | The `payments_service` singleton behind `/payments/webhook` is constructed with a DB-backed `PaymentWebhookEventRepository`, imported lazily. If that construction fails, the singleton gets a store whose `claim` raises, so webhooks fail closed instead of silently reverting to in-memory only. | **Fixed + tested** | `governance/payments.py` (`_production_webhook_event_store`); test asserts the production singleton has a non-`None` store. | — |
| Honest scope | The durable guarantee applies to the real `/payments/webhook` route. Request-level idempotency keys and the in-memory wallet ledger remain process-local; the auth limiter and evidence-webhook replay dedupe are separate seams and are not claimed durable here. | **Documented** | This section; no API/health response was changed to overstate guarantees. | At this point evidence replay and the shared auth limiter were open P2 items; both are now closed in §§12.26–12.27. |

**Verification:** `python -m pytest tests/test_payments/test_payment_hardening.py -q` → **13 passed, 1 warning**; full `tests/test_payments` → **54 passed, 1 warning**; expanded consolidated targeted suite → **659 passed, 1 warning in 142.45s**. `ruff check` and `py_compile` clean on `governance/payments.py`, `persistence/models_accounts.py`, `persistence/repositories_accounts.py`, and the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.26 Durable replay dedupe for evidence webhook deliveries

The four evidence webhooks (`/webhooks/{macro,sentiment,ssrn,news}`) already verified a signed body and the intake bus deduped *items* by content hash. What was missing was the delivery-level guard in the guard audit: a provider re-sending the same logical event with a benign body change could hash differently and land a second evidence row.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Delivery event id | New `EVIDENCE_WEBHOOK_EVENT_HEADER = "X-TAIG-Event"`, optional on a signed delivery. The id is not independently trusted — it travels on a body already verified with the seam's per-kind secret — but it lets the provider name one logical delivery across body revisions. | **Fixed + tested** | `operations/api.py` (constant, `_deliver_webhook`); test revises a macro forecast under the same id and still gets one row. | Mandating the header is a client-rollout follow-up; without it the bus content-hash dedupe remains the guarantee (§12.26 scope note). |
| Durable claim | New `EvidenceWebhookEventRecord` (`evidence_webhook_events`, `event_id` primary key) and `EvidenceWebhookEventRepository.claim()`. The atomic insert runs after signature/shape validation and before the bus; a duplicate returns a truthful delivery-level receipt (`duplicate:true`, `accepted:0`) with no evidence write, and a store error is 503 `replay_store_unavailable` with nothing written (fail closed). Kept in a separate table from payment claims so the two trust boundaries stay independent. | **Fixed + tested** | `persistence/models_accounts.py`, `persistence/repositories_accounts.py`; tests for one-winner atomicity, benign-body replay, and fail-closed store. | — |
| Compatible receipts | The existing per-item bus receipt shape is unchanged when no event id is supplied, so current n8n deliveries and the two established redelivery tests still see `duplicates:1` per item. The policy contract now advertises the optional header and the durable guard honestly. | **Verified** | `GET /webhooks` (`evidence_webhook_event_header`, `evidence_webhook_event_header_contract`, `evidence_webhook_replay_guard`); all prior evidence-bus tests pass. | — |

**Verification:** `python -m pytest tests/test_operations/test_evidence_bus.py -q` → **31 passed, 1 warning**. Expanded consolidated targeted suite → **663 passed, 1 warning in 144.83s**. `ruff check` and `py_compile` clean on `operations/api.py`, `persistence/models_accounts.py`, `persistence/repositories_accounts.py`, and the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.27 Shared, durable auth failure budget across workers

The §12.17 limiter was process-local: a multi-worker control plane could be ground down by spreading failures across workers, each holding a fresh budget. This increment makes the production failure ledger shared and durable while keeping the original in-process counter as a fail-open backstop.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Durable failure ledger | New `AuthRateAttemptRecord` (`auth_rate_attempts`, auto-increment `id` plus indexed `key`/`at`) and `AuthRateAttemptRepository` (`add`, `count_since`, `clear`, `reset`). Each method opens its own live session, so separate limiter instances in separate workers share one ledger through the configured DB. The table stores only a limiter key and a timestamp — no credential, token or identity — and a read grants nothing. | **Fixed + tested** | `persistence/models_auth.py`, `persistence/repositories_auth.py`; tests for cutoff arithmetic (`count_since`) and per-key cleanup. | — |
| Limiter composition | `AuthAttemptLimiter` accepts an optional `shared_store` (`AuthAttemptStore` protocol). When healthy, the shared count is authoritative: a worker that saw no failures honours a budget spent elsewhere, and a success clearing the target on one worker is honoured by all. Every failure is mirrored to the store; local state is retained as the fallback. | **Fixed + tested** | `governance/auth_rate_limit.py`; two-instance test (failures via one visible to the other) and cross-instance success-forgiveness test. | — |
| Fail-open, loudly | A shared-store read/write/clear error degrades to the in-process counter, so a DB hiccup does **not** lock legitimate users out of login. `policy()` exposes `shared_store`, `degraded`, and a `WARNING` note when the last shared op failed — no silent claim of distributed protection. Directly constructed limiters (route-test injection) stay purely in-process and deterministic. | **Fixed + tested** | `governance/auth_rate_limit.py` (`is_limited`, `record_failure`, `clear`, `reset`, `policy`); broken-store test asserts local enforcement still works and `degraded` is reported. | Edge/WAF rate limiting is still a separate deployment concern; this is an abuse backstop, never an authority decision. |
| Production wiring + truth | The `auth_attempt_limiter` singleton is built with a lazily imported `AuthRateAttemptRepository`; construction failure falls back to in-process mode rather than advertising a guarantee it cannot keep. `GET /auth/rate-limit` now reports `enforcement: shared_db_with_in_process_backstop`, `durable: true`, `distributed: true`, and the degradation fields. The autouse test fixture's `reset()` clears both the local counter and the durable ledger. | **Fixed + tested** | `governance/auth_rate_limit.py` (`_production_auth_attempt_store`), `operations/api.py`, `tests/conftest.py`; a route-level test proves a real `/auth/login` failure lands in the shared ledger. | — |

**Verification:** `python -m pytest tests/test_operations/test_auth_rate_limit.py -q` → **18 passed, 1 warning**; auth-adjacent suites → **167 passed, 1 warning**; expanded consolidated targeted suite → **668 passed, 1 warning in 152.48s**. `ruff check` and `py_compile` clean on `governance/auth_rate_limit.py`, `persistence/models_auth.py`, `persistence/repositories_auth.py`, `operations/api.py`, `tests/conftest.py`, and the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.28 Full-suite run: stale principal fixtures behind the guard additions

The first complete `python -m pytest -q` run (508.63s) reached **3176 passed, 24 failed**. All 24 failures were in three route test files and reproduced in isolation, so they were not caused by §12.27. Root cause: an earlier increment added `_guard(Entitlement.CAN_MANAGE_RISK)` to evidence classify/trust and research mission/package mutation routes. `_guard` resolves the acting principal through the identity service, but these files' `_principal` fixtures only monkeypatched a bare principal *string* without creating a matching identity user — so the guard returned 404 `user not found` before any route domain logic ran.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Fixture repair | The three stale `_principal` fixtures now create one real `ACTIVE` `INSTITUTIONAL` user (with plan entitlements) for their operator, matching the pattern already used by the passing `test_research_queue_routes.py`; identity maps are snapshotted and restored around each test. No production guard was loosened or bypassed — the fixtures simply supply the identity the guards are designed to require. | **Fixed + tested** | `tests/test_operations/test_evidence_routes.py`, `test_mission_routes.py`, `test_research_routes.py`; the three files in isolation went from 24 failing to **51 passed, 1 warning**. | — |
| Scope | This is test-harness hygiene only: no route, entitlement, policy or production behaviour was changed by this repair. The guards remain authoritative. | **Verified** | `ruff check` and `py_compile` clean on all three files. | — |

**Verification:** the confirmation complete run `python -m pytest -q` → **3200 passed, 1 warning in 504.89s (0:08:24)** (first run was 3176 passed / 24 failed; the 24 repaired tests are the difference). The only warning is the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.29 Risk Center: distinct "clock unknown" state, no false governor attribution

The §12.13 row left one honesty gap open. `/challenge/status` reports `clock_known`, `window_open`, `refusal_reason` (`policy_unknown` / `window_clock_unknown` / `tournament_window_closed`), `reason` and `detail` from `TournamentStatus`. The Risk Center collapsed every `can_open_new_position === false` into one red "TRADE BLOCKED" tile whose **Source** was always `Risk Governor` and whose **Action** was always `No override available`. When the real cause was an unregistered broker clock/window or missing policy terms, no rule had been evaluated at all — so claiming a governor veto that "cannot be overridden" was a false attribution.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Distinct fail-closed state | Added `challengeClockUnknown` (`clock_known === false` or `refusal_reason === "window_clock_unknown"`) and `challengePolicyUnknown` (`refusal_reason === "policy_unknown"`), combined as `challengeUnverifiable`. These render an amber "ENTRY NOT GRADEABLE" tile that sources the block to `Challenge window / broker clock`, shows the machine refusal reason plus the backend reason/detail, and instructs the operator to register the clock or policy source — it never claims a governor veto or "no override". The challenge status-band tile now shows a distinct `CLOCK ?` value in amber rather than a plain `BLOCKED`. | **Fixed + tested** | `TAIG Dash/src/components/pages/RiskCenterPage.tsx`; keys added in both EN and AR catalogues. | — |
| Truthful generic block | The red spec-7 "TRADE BLOCKED" tile is now gated with `!challengeUnverifiable`, so an unverifiable clock/window can never be shown as a governor veto. Its Source/Action are attributed to the authority that actually refused: a live governor veto → `Risk Governor` / `No override available`; a knowable, closed tournament window → `Challenge window / broker clock` / `Governed by the tournament window; no override here`. | **Fixed + tested** | `RiskCenterPage.tsx` (`blockedByGovernor ? … : …`); `tests/test_operations/test_dashboard_honesty.py::test_risk_center_clock_unknown_is_not_attributed_to_the_governor`. | — |
| No client-side authority | The new state is derived only from the authoritative challenge payload; it still posts nothing, grants no permission and mutates no cap. The amber tile is a truthful presentation of a fail-closed backend refusal, not a new decision. | **Verified** | Existing `postJson`-absence and live-loader guards in `test_dashboard_honesty.py` still pass. | — |

**Verification:** `python -m pytest tests/test_operations/test_dashboard_honesty.py -q` → **98 passed**; full `python -m pytest -q` → **3201 passed, 1 warning in 548.33s (0:09:08)** (the +1 over §12.28 is the new clock-unknown regression test; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `npx tsc --noEmit` clean; `npm run build` successful (1062 modules, existing non-blocking chunk-size warning). `ruff check` and `py_compile` clean on the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.30 Audit trail renders structured refusals verbatim

The §12.13 "TAIG Dash refusal truth" row left one UI gap. `/audit` rows carry a `details` object that often holds a governed refusal (`{code, message, detail, reason, fields}`), but `adaptAudit` dropped it and built only `object_type object_id · FAILED`; the Governance Center therefore showed a refused action indistinguishable from a successful one, risking `[object Object]` if a structured value were interpolated.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| View type + adapter | Added `AuditEntryRefusal` (`code`/`reason`/`detail`/`message`/`fields`, all optional) and `AuditEntry.refusal?`. `adaptAudit` now copies the recognised keys out of the backend `details` object into that view, and populates it only when at least one is present — an empty `details` yields no refusal, and no code or field name is invented by the browser. The flat `detail` summary is unchanged. | **Fixed + tested** | `TAIG Dash/src/types/index.ts`, `TAIG Dash/src/lib/adapters.ts` (`auditRefusal`). | — |
| Rendered expander | The Governance Center's audit tab now shows a native `<details>` expander only for rows with a structured refusal, listing the verbatim code, reason, message/detail and each `fields` entry (EN + AR labels). Rows without one render nothing; no `[object Object]` fallback remains. | **Fixed + tested** | `TAIG Dash/src/components/pages/GovernancePage.tsx`; `tests/test_operations/test_dashboard_honesty.py::test_governance_audit_renders_structured_refusals_without_inventing_them`. | — |
| No authority change | The expander is a read-only presentation of an already-recorded backend refusal. No approve/deny, audit append or policy mutation was added; the audit trail remains the server's record. | **Verified** | Existing governance route/loader/absent-state/bilingual guards in `test_dashboard_honesty.py` still pass. | — |

**Verification:** `python -m pytest tests/test_operations/test_dashboard_honesty.py -q` → **99 passed**; full `python -m pytest -q` → **3202 passed, 1 warning in 513.87s (0:08:33)** (the +1 over §12.29 is the new audit-refusal regression test; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `npx tsc --noEmit` clean; `npm run build` successful (1062 modules, existing non-blocking chunk-size warning). `ruff check` and `py_compile` clean on the changed test file. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`.

### 12.31 A daily-loss day boundary is a fact, never a UTC default

The §12.13 time row left the write side of the day boundary open. `server_utc_offset_hours(policy)` falls back to `0.0` when a managed policy has no registered offset and no live broker measurement. `live.verdict()` passed that display fallback into `service.observe()`, which persisted a `day_epoch` computed from UTC midnight. The decision side already refused the daily-loss dimension as UNKNOWN, but the durable baseline now carried a `day_epoch`/`day_start_equity`/`day_low_equity` that claimed a broker day nobody had established — and that claim survived a restart looking authoritative.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Unknowable offset stays unknown at the write | New `live.day_boundary_offset(policy)` returns the registered offset, else the live measurement, else `None`. `verdict()` passes that Optional value to `observe()`; `server_utc_offset_hours()` keeps its `0.0` return only as a display/legacy float for callers that require one. A managed account with no established day can no longer have UTC invented as its broker day. | **Fixed + tested** | `challenge/live.py`; `tests/test_challenge_day_boundary_persistence.py` (offset-source precedence and legacy-float separation). | — |
| Baseline keeps known days, drops phantom ones | `_Baseline.observe()` rolls a new day only from an injected epoch or a known offset. With `None` it retains a previously established epoch (so a temporary loss of broker measurement does not roll at UTC) and leaves a never-established one unset; `day_low_equity` is only attributed when a day exists. Equity lows/peaks and `last_seen` are still folded in, and the daily-loss headroom stays UNKNOWN upstream, so no allowance is granted. | **Fixed + tested** | `challenge/service.py`; new tests pin no-phantom-epoch, retained-epoch, injected-epoch and still-working real rollover. | — |
| Honest observability | `verdict()` now reports `day_boundary_known` and `day_boundary_source` (`registered` / `measured` / `unknown`). False is distinct from the window `clock_known`: a known tournament window can still have an unknown daily-loss day boundary. | **Fixed + tested** | `challenge/live.py`; verdict test asserts `None` reaches `observe()` and both fields read `False`/`unknown`. | UI surfacing of the two new fields is optional; the existing headroom UNKNOWN state already blocks a false allowance. |

**Verification:** targeted time/challenge set → **59 passed, 1 warning**; all `pytest -k challenge` → **338 passed, 1 warning in 132.07s**; full `python -m pytest -q` → **3209 passed, 1 warning in 526.58s (0:08:46)** (the +7 are the new day-boundary tests; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `ruff check` and `py_compile` clean on `challenge/live.py`, `challenge/service.py`, and the new test file. `docs/architecture/TIME_WINDOW_FAIL_CLOSED_HARDENING.md` updated. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; official/sourced November Clash fields remain `unknown`. Date-only window registration remains open: choosing a provider-day convention would be an invented rule without a source.

### 12.32 §12.13 parity-helper coverage audit: no local truth from offline responses

The §12.13 "Parity helper coverage" row left the UI paths for the new helpers unaudited. The audit covered every listed helper, its backend route, and every component that consumes it.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Helper-to-route coverage | All 19 helpers in `api.ts` (`getAccountRuntime`, `stopAccountRuntime`, `getAccountPositions`, `getChallengeBaseline`, `withdrawChallengeBaseline`, `transitionChallengeState`, `recoverChallengeAccount`, `getMt5Status`, `getMt5Engine`, `getMt5Positions`, `mt5Connect`, `mt5Sync`, `mt5Watcher`, `mt5EngineStart`, `mt5EngineStop`, `startAccountRuntime`, `getEntitlementsStatus`, plus read-side chart helpers) point to registered FastAPI routes; none invents a client-side authority. | **Audited; no code change** | `TAIG Dash/src/lib/api.ts` lines 1162–1200, 2263–2274, 2603–2702; 19 `@app.get/post` declarations in `operations/api.py` (runtime 2158/2192/2238, positions 2400, entitlements 6750, MT5 7714/7764/7833/8316/8321/8328/8339/8349, challenge 11722/11741/11794/11830/11864). | The remaining helpers are deliberately unwired UI controls; wiring them is a product/UI decision, not a hardening gap. Backend guards stay the only authority. |
| Wired mutating paths | The only wired mutating helper is `startAccountRuntime`, used in the onboarding wizard and `startWorker`. Both refuse to claim success on a failed response; `startWorker` additionally verifies `account_id`, `started`, `process_alive`, `is_authorisation:false` and `trade_authority:"risk/governor.py"` before any note is kept. `mutate()` re-reads authoritative state via `refreshVersion` after a successful mutation. Desk start/stop re-read via the same path and only warn when the response contradicts the observed state. | **Audited; no code change** | `TAIG Dash/src/components/pages/AccountsPage.tsx` lines 902–934, 2190–2220, 2241–2305; `getEntitlementsStatus` guarded by `res.ok && res.source === "live"` in both `AccountsPage` (line 289) and `ChallengeManager` (line 445). | — |
| Chart connection flags | `getChartContext()`'s offline fallback carries `connected:false` / `engine_running:false` placeholders. `ChartPage` read those straight into `mt5Connected` and `cexStatus`, rendering a definitive red "MT5 · off" and a fabricated "CEX · binance · paper · off" chip from a failed fetch. Status flags are now set only from a live envelope; an offline first load reads unknown (`null`, neutral "MT5 …", no CEX chip), and a failed silent refresh keeps the last live reading while `error`/`provenance` mark it stale. | **Fixed + tested** | `TAIG Dash/src/components/pages/ChartPage.tsx` (`statusLive` gate); new source guard `test_chart_connection_flags_are_not_set_from_an_offline_response` in `tests/test_operations/test_dashboard_honesty.py`. | — |

**Verification:** `python -m pytest tests/test_operations/test_dashboard_honesty.py -q` → **100 passed** (the +1 is the new offline-status guard); `npx tsc --noEmit` clean; `npm run build` successful (1062 modules, existing non-blocking chunk-size warning); `ruff check` and `py_compile` clean on the changed test file; full `python -m pytest -q` → **3210 passed, 1 warning in 509.55s (0:08:29)** (the +1 is the new guard; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; backend authority and the fail-closed posture are unchanged.

### 12.33 An operator's own choice cannot become a provider-verified fact via the API

The §12.13 "Operator prefill truth" row enforced its invariant only in the dashboard. `ChallengeManager` stamps every operator-prefilled field with `[operator:unverified]` and forces it back to `unknown` before POST, but `POST /challenge/policies` accepted any non-empty source string. A direct API caller could therefore register the very same manual choice as a *known* provider rule — the UI honesty check was cosmetic from the server's point of view.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Server-side source structural check | `OPERATOR_UNVERIFIED_SOURCE_MARKER` and `_reject_operator_unverified_sources()` walk only provenance-bearing fields (`source` / `*_source`, including nested rule objects and lists) and refuse any source carrying the marker with a 400 naming the exact field. Notes and free text stay free; no claim is made about what a valid provider document must look like, which would be an invented rule. The check runs after both entitlement guards, so an unentitled caller still gets 403 without probing payload validity. | **Fixed + tested** | `operations/api.py` (`challenge_policy_register`); `tests/test_operations/test_challenge_routes.py::test_operator_unverified_marker_cannot_be_registered_as_provider_evidence` (top-level source, nested rule source and nested list source all refused; registry unchanged; a genuine document source still registers). | — |
| Shared UI/backend contract | The marker literal is now a documented protocol constant on both sides, pinned by a source guard so changing one side alone cannot silently disable the other. | **Fixed + tested** | `test_operator_unverified_marker_is_a_shared_ui_backend_contract` in `tests/test_operations/test_dashboard_honesty.py`. | — |

**Verification:** targeted challenge route + dashboard honesty → **156 passed, 1 warning**; `ruff check` and `py_compile` clean on `operations/api.py` and both changed test files. Full suite: **3210 passed, 1 warning in 509.55s (0:08:29)** — that run covered §§12.29–12.33 before the §12.34 edit; the final-state run is recorded under §12.34. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; the rule refuses only a source that already declares itself unverified and leaves all other provider-document sources untouched.

### 12.34 The same unverified marker cannot become a governing account binding

`POST /accounts/{account_id}/challenge-binding` was the remaining place where a source carrying `[operator:unverified]` could take effect. A binding is the per-account claim that decides which policy governs the account, so a source that says in so many words it is an operator's own choice must not carry that authority — the same invariant §12.33 enforced for policy registration.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Binding source check | `account_challenge_bind()` refuses the marker after field validation and before any registry write or audit entry, returning 400 `{code:"operator_unverified_binding_source", message:...}`. The shared marker constant is resolved at call time, so the route defined earlier in the module uses the same literal as registration. | **Fixed + tested** | `operations/api.py` (`account_challenge_bind`); `tests/test_operations/test_account_challenge_routes.py::test_binding_source_cannot_be_an_operator_unverified_choice` (binding list and audit unchanged). | — |
| Shared contract guard | The dashboard-honesty guard now also pins the binding-source refusal, so the UI demotion marker, policy-registration check and binding check cannot drift apart. | **Fixed + tested** | `test_operator_unverified_marker_is_a_shared_ui_backend_contract`. | — |

**Verification:** `python -m pytest tests/test_operations/test_account_challenge_routes.py tests/test_operations/test_challenge_routes.py tests/test_operations/test_dashboard_honesty.py -q` → **163 passed, 1 warning** (the +7 over §12.33's targeted run are the account-challenge route tests, including the new refusal); `ruff check` and `py_compile` clean on `operations/api.py` and both changed test files; full `python -m pytest -q` → **3213 passed, 1 warning in 510.35s (0:08:30)** (the +3 over the §12.33-era run are the two §12.33 guards plus the §12.34 binding refusal; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `docs/architecture/CHALLENGE_MT5_SURFACE_PARITY_PLAN.md` updated with the shared marker contract. No governance approvals, policy fields, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` were changed; existing genuine binding sources are unaffected.

### 12.35 A simulated position's uuid must not be stored as a venue ticket

`persist_position()` fell back to `position_id` when an incoming position carried no `venue_position_ref`. On the MT5/worker path that is harmless — `position_id` *is* the broker ticket there — but the paper/engine path deliberately sets `venue_position_ref=None` ("simulated: no venue ticket", `execution/engine.py`) while `position_id` is a system uuid. The fallback therefore wrote a synthetic uuid into the venue-native column, making a reconciliation bug look like a valid broker/exchange identifier — exactly what the `position_id`/`venue_position_ref` split in `persistence/models_trades.py` exists to prevent. `persist_order()` already leaves an absent `venue_order_ref` as `None`; positions were the inconsistent half.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Write path | `persist_position()` now normalises an absent venue ref to `None` instead of `position_id`. The repository's `_venue_ref()` maps `None` to a SQL `NULL`, which the unique constraint permits repeatedly; reconciliation already excludes empty refs. MT5/worker positions arrive with a real ref and are unchanged. | **Fixed + tested** | `execution/trade_persistence.py`; `tests/test_trade_schema.py::test_persist_position_does_not_invent_a_venue_ticket_for_paper_fills` (a paper position persists with `venue_position_ref IS NULL` and its uuid only in `position_id`); existing MT5 test still asserts a real ref round-trips. | — |
| Considered, not changed | `persist_order()` derives `filled_at` from `updated_at`/now and `filled_qty` from `volume` on a filled order. `updated_at` is set at fill time on both the engine and MT5 paths, and a fully filled order's filled quantity equals its requested quantity, so these are approximations of a single-fill model rather than invented venue facts. There is no separate fill row written by `persist_order` (deals are ingested independently), and inventing a "truer" timestamp here would itself be fabrication. Left unchanged. | **Reviewed** | `execution/trade_persistence.py::persist_order`; `execution/engine.py` fill path. | A native per-fill timestamp/quantity on `OrderState` would be needed to do better; not present today. |

**Verification:** `python -m pytest tests/test_trade_schema.py -q` → **69 passed**; targeted execution/reconciliation set (`test_trade_schema.py`, `test_execution_truth.py`, `test_execution_intelligence_phase_c.py`, `test_challenge_execution_gate.py`) → **101 passed, 1 warning**; `ruff check` and `py_compile` clean on `execution/trade_persistence.py` and `tests/test_trade_schema.py` (three pre-existing unused imports in the touched module were removed). full `python -m pytest -q` → **3214 passed, 1 warning in 500.44s (0:08:20)** (the +1 is the new paper-venue-ref guard; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). No governance approvals, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` changes; only the storage of an absent venue position ref changed, from a fabricated uuid to SQL `NULL`.

### 12.36 Deferred: round-trip cost sign convention (needs a decision, not a patch)

While auditing the reconciliation path I found that `execution/normalize.py::build_round_trip` sums **both** legs' `fee` values but takes only **one** leg's `swap` (`entry_swap if entry_swap is not None else exit_swap`). MT5 entry deals commonly report `swap=0.0` as a real value, so the exit leg's accumulated charge would be discarded — an asymmetry worth fixing on its own.

It is not independently fixable, however, because the surrounding sign convention is entangled: `normalize_deal` passes venue fee/swap values through unchanged (MT5 commission is negative), `build_round_trip` computes `net = gross - fees - swap`, and the existing test `test_round_trip_is_net_of_fees` encodes negative fees producing a *higher* net P&L (gross 2.0, fees −4.0 → net 6.0). Under that encoding, making swap symmetric would move net P&L in the *optimistic* direction — the opposite of the intended honesty fix. Correcting both coherently requires deciding the canonical sign for venue costs across MT5, CEX and the normaliser, then updating the calculation, the round-trip/cycle tests and any downstream win-rate logic that feeds promotion decisions.

**Status: deferred pending that sign-convention decision.** No code was changed in this increment; the full suite remains **3214 passed, 1 warning**. This is logged so the coupling is not mistaken for a one-line bug on a future pass.

### 12.37 Partner-network attestation/status are entitlement-gated (P0/P1 parity)

The mutating-route audit flagged `POST /partner-network/{provider_id}/attest` and `POST /partner-network/{provider_id}/status` as sensitive trust-plane controls pending verification. Both required only that an acting principal *exist*; they had no `CAN_MANAGE_RISK` gate, so any authenticated FREE user could attest a provider (marking its venues `accounted` in the network view) or suspend/retire one in the global registry. Their sibling `research/partners` and `/status` routes were already gated, so this was a parity hole rather than a new policy decision.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Attest/status guards | Both routes now call `_guard(Entitlement.CAN_MANAGE_RISK)` after the principal check. A missing principal still returns 409 (unchanged); a FREE principal now gets 403 before any registry write or audit entry. | **Fixed + tested** | `operations/api.py` (`partner_network_attest`, `partner_network_set_status`); `tests/test_operations/test_partner_network_routes.py::test_attest_and_status_require_the_entitlement` (a real attestation is created while entitled, then both routes refuse after downgrade and the attestation is unchanged). | — |
| Test fixture honesty | The partner-network route fixture now registers a real institutional identity and restores the identity maps after each test, so the entitlement gate resolves a real user and the suite stays order-independent (matching the established `test_partner_routes.py` pattern). | **Fixed + tested** | `_principal` fixture in `tests/test_operations/test_partner_network_routes.py`. | — |

**Verification:** `python -m pytest tests/test_operations/test_partner_network_routes.py -q` → **9 passed, 1 warning**; broader guard set (`partner_network_routes`, `partner_routes`, `entitlements`) → **37 passed, 1 warning**; `ruff check` and `py_compile` clean on `operations/api.py` and the changed test file; full `python -m pytest -q` → **3215 passed, 1 warning in 507.37s (0:08:27)** (the +1 is the new entitlement-refusal test; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` rows 2769/2807 updated. No governance approvals, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` changes; this only applies an existing entitlement to two routes that lacked it.

### 12.38 Evidence intake writes the trust plane, so it is entitlement-gated too

The mutating-route audit listed `POST /evidence/intake` as a sensitive knowledge/trust-plane write that "must be authenticated/signed and provenance-enforced". It required only that an acting principal exist: an authenticated FREE principal could write durable rows into the evidence plane that later feeds governed research. Its own `classify`/`trust` siblings and the typed `research/market-data/intake` seam already carry `CAN_MANAGE_RISK`, so this was the same parity hole closed in §§12.37 and 12.34 — not a new policy decision.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Intake guard | `POST /evidence/intake` now calls `_guard(Entitlement.CAN_MANAGE_RISK)` after the `409 no_principal` check, before normalisation or any service ingest. A missing principal still gets 409; a FREE principal now gets 403 with no evidence written. | **Fixed + tested** | `operations/api.py::evidence_intake`; `tests/test_operations/test_evidence_routes.py::test_intake_requires_the_entitlement` (downgrades the sole operator to FREE, asserts 403 and an empty `/evidence` listing). | — |
| Trust boundary clarity | This gate is about *who may call the operator intake seam*; it does not replace the signed external-evidence webhooks (`/webhooks/{macro,sentiment,ssrn,news}`), which remain the provenance/authenticity boundary for provider deliveries. | **Unchanged by design** | `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` webhook rows and §12.26. | Mandating signed headers on operator intake is not needed; the operator is authenticated by session/principal. |

**Verification:** `python -m pytest tests/test_operations/test_evidence_routes.py -q` → **19 passed, 1 warning**; broader set (`evidence_routes`, `test_market_data`, `evidence_bus`, `entitlements`) → **91 passed, 1 warning**; `ruff check` and `py_compile` clean on `operations/api.py` and the changed test file; full `python -m pytest -q` → **3216 passed, 1 warning in 512.18s (0:08:32)** (the +1 is the new entitlement-refusal test; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` evidence row updated. No governance approvals, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` changes; this only applies an existing entitlement to a route that lacked it.

### 12.39 Strategy-intake audit actors come from the principal, not the body

While closing the stale audit rows I found a second instance of the governance-actor problem fixed for change requests: `POST /strategies/intake/{entry_id}/promote` is `CAN_MANAGE_RISK`-gated and audited, but it took `requested_by` straight from the JSON body and wrote that into `identity.record_audit`. An entitled caller could therefore attribute a governed promotion to a namesake. Its sibling `test` route had a quieter version: it audited the entry's *proposer* as the actor of a test that any entitled trader may run.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Promote attribution | `requested_by` is now `_acting_actor() or "operator"`, matching propose/change-request fallbacks. A forged body field can no longer enter the audit ledger. | **Fixed + tested** | `operations/api.py::strategy_intake_promote`; `tests/test_operations/test_api_intake.py::test_promote_attributes_the_authenticated_actor_not_the_body`. | — |
| Test attribution | The `test` action now audits `_acting_actor() or entry["requested_by"]` — the runner when a principal exists, the proposer only in bootstrap. The proposer stays on the entry itself. | **Fixed + tested** | `operations/api.py::strategy_intake_test`; `tests/test_operations/test_api_intake.py::test_test_action_is_attributed_to_the_runner_not_the_proposer` (entry proposed by one identity, tested by another, ledger names the tester). | — |
| Scope check | `propose`, `vet`, `revalidate` and the change-request routes already resolved the actor first with a body fallback only when no principal exists; no change needed. | **Reviewed** | `operations/api.py` actor call sites. | — |

**Verification:** `python -m pytest tests/test_operations/test_api_intake.py tests/test_governance_actor_attribution.py tests/test_operations/test_http_surface.py tests/test_operations/test_api_lab.py -q` → **46 passed, 1 warning**; `ruff check` and `py_compile` clean on `operations/api.py` and the changed test file; full `python -m pytest -q` → **3218 passed, 1 warning in 502.73s (0:08:22)** (the +2 are the two attribution tests; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` strategy-intake row updated. No governance approvals, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` changes; this only corrects who is named in two existing audit records.

### 12.40 Mutating-route audit reconciled: no further code gap found in the flagged set

After §§12.37–12.39 I re-read every remaining "verify/pending" row of `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` against the current handler bodies. Each one already has the enforcement the baseline audit asked for; the rows were stale, not the code. No runtime file was changed in this increment.

| Area | What was confirmed | Status | Evidence | Remaining |
|---|---|---|---|---|
| Account/ops/admin controls | `desk-auto/cycle`, `system/expire-check`, `alerts/test`, both `ops/exercise*` mutations are `CAN_MANAGE_RISK`-gated; decision-desk stop resolves ownership through `_account_risk_policy_access`. | **Verified by source inspection** | `operations/api.py` handlers; existing route suites. | `/alerts/test` has no dedicated rate limit beyond the entitlement — needs a notification-cost budget decision, not an invented cap. |
| Webhooks & credentials | Provider referral, ForTraders affiliate-entitlement and SKRO webhooks prove the provider by secret/HMAC (SKRO fails closed with no secret); developer tokens require a principal and revoke is owner-only. | **Verified by source inspection** | `operations/api.py`, `governance/attribution/service.py`, `governance/attribution/webhooks.py`. | Mandatory signed headers on operator intake are unnecessary (operator is session-authenticated); provider webhook header rollout stays a client-rollout gate. |
| Research/strategy/economy | `research/packages`, all five `research/missions*`, `research/run`, `research/live-feed`, `economy/nfts*` and the governance routes carry the expected ownership/entitlement checks; strategy-intake actors are now principal-sourced (§12.39). | **Verified by source inspection** | `operations/api.py` handlers; `tests/test_governance_actor_attribution.py`. | — |

**Verification:** documentation-only increment — no code, test, or database change; the authoritative full suite remains **3218 passed, 1 warning in 502.73s** from §12.39. The audit doc's stale rows and its P0/P1 summary were rewritten from "verify" to the observed enforcement, and a grep confirms no "verify/still to review" claims remain outside the historical baseline heading. `TRADERAIG_MARKET_EXERCISE_AUTO` remains `0`; no governance approvals, bindings, live trades, or commits.

### 12.41 Where execution genuinely stops (gates, not gaps)

The remaining plan items cannot be advanced without an external decision or rollout. They are **separated into a dedicated register** so they are not mistaken for unimplemented code work or quietly assumed:

> **See `docs/architecture/DECISION_GATES_AND_EXTERNAL_DEPENDENCIES.md`** for the full D1–D9 register: current verified state, the exact decision required, who owns it, the required input, what is forbidden while waiting, and the single bounded step that follows each decision.

| Gate | One-line stop condition | Reference |
|---|---|---|
| **D1** | No official November Clash source for `drawdown_type` / `instruments.default`; official policy stays `unknown` and operator values stay `[operator:unverified]`. | §11, §12.33–12.34 |
| **D2** | Date-only windows need a sourced provider-day boundary; daily-loss verdict stays fail-closed. | §12.30–12.31 |
| **D3** | Canonical fee/swap sign across MT5, CEX and the normaliser is undecided; a one-line patch would make P&L optimistic. | §12.36 |
| **D4** | CEX adapters expose no real venue position / per-fill trade ID; round trips cannot be grouped honestly. | §12.35 |
| **D5** | Mandatory `Idempotency-Key` / `X-TAIG-Event` need client/provider rollout; both stay optional with fail-closed dedupe. | §§12.25–12.26 |
| **D6** | Durable ledger wiring, multi-account runtime, wallet persistence and edge/WAF need design/deployment approval. | §10 |
| **D7** | End-to-end live verification needs real credentials and an approved window; never simulated as success. | §8 |
| **D8** | `/alerts/test` has no dedicated cost/rate budget beyond its entitlement. | §12.40 |
| **D9** | No admin role by design; plan grants and bootstrap policy need explicit product/governance decision. | §12.40 |

### 12.42 Owner-scoped account mutations name the principal in the audit ledger

This increment was already in flight before the P0 discovery directive; it is recorded here for evidence continuity, not as a new production change in P0. Four account mutations resolved `principal` for ownership but audited the literal `"api"` as actor: `account.credentials.set`, `account.delete`, `account.runtime.start`, `account.runtime.stop`. The audit actor now uses `principal or "api"` in each handler; auth-flow `"api"` entries (login/recovery/logout) are unchanged.

| Area | What was done | Status | Evidence | Remaining |
|---|---|---|---|---|
| Account writes | All four owner-scoped mutations now write the authenticated principal into `identity.record_audit`, with `"api"` kept only as the no-principal bootstrap fallback. | **Fixed + tested** | `operations/api.py::set_account_credentials`, `::delete_account`, `::account_runtime_start`, `::account_runtime_stop`; `tests/test_operations/test_account_runtime_routes.py::test_account_mutations_attribute_the_authenticated_principal` (asserts all four actors equal `OPERATOR`, not `"api"`). | — |
| Scope | No entitlement, ownership, live-arming or policy rule was changed; only audit attribution. | **Reviewed** | Targeted suites `test_account_runtime_routes.py`, `test_account_onboarding_routes.py`, `test_ownership_isolation.py`. | — |

**Verification:** targeted suite → **34 passed, 1 warning**; `python -m ruff check operations/api.py tests/test_operations/test_account_runtime_routes.py` → clean; `python -m py_compile` → clean; full `python -m pytest -q` → **3219 passed, 1 warning in 552.10s (0:09:12)** (the +1 over §12.39 is the new attribution test; the sole warning remains the pre-existing Starlette `anyio.abc.BlockingPortal` deprecation). No governance approvals, bindings, live trades, or `TRADERAIG_MARKET_EXERCISE_AUTO` changes; this only corrects who is named in four existing audit records. P0 discovery documents (`NINE_GATES_*.md`) now use 3219 as the authoritative chain result and do **not** treat any D1–D9 gate as closed.
