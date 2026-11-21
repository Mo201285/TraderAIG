# TraderAIG — Institutional Master Blueprint

> **الطبيعة:** مرجع حاكم للصورة المؤسسية وخريطة المكوّنات وحالتها. **تصميم وتوثيق قراءة فقط.**
>
> **مأذون بإعداده في:** `NINE_GATES_ACCEPTANCE_REPORT.md` §30 (2026-11-20).
>
> **لا يُجيز هذا المستند أي تنفيذ.** لا كود، لا DB، لا اختبارات ولا تشغيلها، لا أعلام، لا مستدعين، لا تداول، لا فتح مراحل أو بوابات، ولا تغيير ترتيب الأبواب المعتمدة.
>
> **القاعدة العليا:** لا قرار بلا دليل، ولا تنفيذ بلا حوكمة، ولا نمو بلا قياس.
>
> **قاعدة التصنيف:** لا يُرفع مكوّن إلى `VERIFIED` لمجرد وروده في رؤية أو وثيقة أقدم؛ يلزم كود أو اختبار أو إسناد `file:line` قابل لإعادة التحقق.

---

## 0. العلاقة بالوثائق القائمة (عدم الاستبدال)

| الوثيقة | دورها | حكم هذا المستند تجاهها |
|---|---|---|
| `TRADERAIG_INSTITUTIONAL_OPERATING_BLUEPRINT.md` | مدخل رؤية P0 (2026-11-20): ست طبقات، P0–P8، معايير جاهزية | **لا تُمسّ ولا تُستبدل**؛ هذا المستند يكملها بطبقة «الحالة والمالكون» لا لتحلّ محلّ رؤيتها |
| `MASTER_ARCHITECTURE.md` | تصور «الصورة الكبرى» ونظام AI-Native | مرجع تصميمي؛ لا يُترجم تلقائياً إلى منجز |
| `NINE_GATES_ACCEPTANCE_REPORT.md` §§17–30 | السجل الحاكم للأذونات والقرارات والنتائج | المرجع الأول للبوابات |
| `PROJECT_MAP.md` و`CURRENT_STATE_SUMMARY.md` و`FINAL_CLOSURE_SUMMARY.md` | سجل تنفيذي تاريخي لأنظمة RMI وS | مرجع إثبات، مع تسجيل التعارض في §8 |
| `P1_1_*` / `P1_2_*` / `P1_3_*` / `P1_4_*` | مسار ForTraders والاستحقاقات الجاري | جزء من الطبقة 02، وليس المشروع كله |

**الفرق بين المستندين:** `OPERATING_BLUEPRINT` يجيب «ما الصورة المستهدفة؟»؛ `MASTER_BLUEPRINT` يجيب «ما الموجود فعلاً، ومَن يملك مصدر الحقيقة، وما الذي يمنع التشغيل؟».

---

## 1. هوية النظام

**TraderAIG = Institutional Multi-Layer Investment Operating System**: مختبر بحث كمي متعدد المدارس، ومحرك قرارات منضبط، ومنظومة تنفيذ وإدارة ومراقبة وتعلم.

دورة التشغيل: `Research → Validate → Decide → Execute → Measure → Learn`، وكل انتقال يحتاج دليلاً وموافقة مناسبة.

---

## 2. مالكو مصادر الحقيقة (Source-of-Truth Owners)

| الحقيقة | المالك الحاكم | الإسناد | التصنيف |
|---|---|---|---|
| الهوية والاشتراك والصلاحية | `governance/identity.py` | `identity.py:375-393,476-507` | `VERIFIED` |
| استحقاق المنتج | `governance/products.py` (Backend وحده) | `products.py:203-220,291-363` | `PARTIAL` (تنفيذ انتقائي) |
| قرار المخاطرة/التنفيذ | Risk Governor — فيتو نهائي | `risk/` + بوابات `operations/api.py` | `VERIFIED` كقاعدة، `PARTIAL` كتغطية |
| الحسابات وملكيتها | `accounts/` + `persistence/models.py` | `tests/test_account_ownership.py` | `PARTIAL` |
| التخزين والمخطط | `persistence/db.py` + models | `db.py:115-222` | `VERIFIED` |
| أحداث الدفع | `governance/payments.py` | `payments.py:815-844,904-926` | `VERIFIED` |
| استراتيجيات البحث | `research/strategy_lab/` | `factory.py` / `assets.py` / `research_bridge.py` | `PARTIAL` |
| تنفيذ MT5/CEX | `execution/` + `mt5/` + `bridge/` | `execution/mt5_adapter.py`؛ `tests/test_execution/` | `PARTIAL` |
| الواجهة | `TAIG Dash/` (React/TS) | `TAIG Dash/package.json` | `UNKNOWN` (لم يُفحص محتواها هنا) |
| خدمات Firebase | `firebase.json` + `.firebaserc` | وجود ملفات التهيئة | `UNKNOWN` (العقود لم تُفحص) |
| الإنتاج (Oracle) | لا يوجد مالك مُثبت بعد | لم يُفحص | `UNKNOWN` |

**قاعدة حاكمة:** تعدد التقنيات لا يعني تعدد مصادر الحقيقة. Firebase لا يمنح حق تداول، Activepieces لا يتجاوز Backend، وكلاء AI لا ينفذون أمراً خارج حوكمة التنفيذ، React لا يقرر أهلية الحساب، وMT5 EA لا ينشئ قراراً مستقلاً.

---

## 3. خريطة الطبقات الثماني — الحالة والدليل

| # | الطبقة | مكوّنات مثبتة الوجود | التصنيف | الفجوة المانعة |
|---|---|---|---|---|
| 01 | User Experience | `TAIG Dash/` مع `package.json`؛ اختبارات `test_dashboard_honesty.py` و`test_design_system.py` | `PARTIAL / UNKNOWN` | لم يُفحص اكتمال اللوحات أو صدق البيانات |
| 02 | Identity & Commercial Access | `governance/identity.py`، `products.py`، `payments.py`، `accounts/referral_rewards.py`، `offers/eligibility.py` | `PARTIAL` | التزامن، `source_event_key`، دلالة `charge_id`، `EG-03/04/09` غير منفذة |
| 03 | Investment Intelligence | `intelligence/`، `research/`، `schools/`، `ai/dspy/`؛ اختبارات `tests/test_schools/` و`test_intelligence/` | `PARTIAL` | لم يكتمل ربط النتائج بقرار تنفيذ مؤسسي موثّق |
| 04 | Strategy Research & Validation | `research/strategy_lab/factory.py`، `assets.py`، `research_bridge.py`؛ `tests/test_strategy_lab/` | `PARTIAL` (الكود موجود) | التعارض في سجل RMI (§8.1)؛ المنظومة الإنتاجية غير مثبتة |
| 05 | Decision & Risk Governance | `governance/`، `risk/`، `decision/`؛ `tests/test_risk/` | `PARTIAL` | سلطة قرار واحدة كقاعدة، لكن فجوات `_own`/`_guard` و`AD-05` معلّقة |
| 06 | Execution & Account Management | `execution/mt5_adapter.py`، `tests/test_execution/` (CEX/MT5/reconciliation)، `tests/test_operations/test_cex_api.py` | `PARTIAL` | Reality Audit غير منفذ؛ D4 مفتوح؛ انفصال محتمل بين Backend والوسيط |
| 07 | Evidence, Monitoring & Learning | `tests/test_execution_truth.py`، `test_evidence_plane.py`، `learning/` | `PARTIAL / UNKNOWN` | سلسلة Truth كاملة (نية→ربح فعلي) لم تُثبت طرفياً |
| 08 | Operations & Developer Platform | `operations/api.py`، `scripts/verify_all.ps1`، اختبارات `test_operations/` | `PARTIAL` | مؤشرات التشغيل والاستعادة تحتاج إثباتاً حياً |

---

## 4. سجل حالة المكوّنات (Component Status Register)

| المكوّن | الحالة | الدليل | ما ينقص للارتقاء |
|---|---|---|---|
| Backend API وواجهات | `PARTIAL` | `operations/api.py`; `tests/test_operations/` | تشغيل حي؛ تدقيق أمني |
| React Dashboard | `UNKNOWN` | `TAIG Dash/package.json` | فحص مباشر للوحة وصدق البيانات |
| MT5 Adapter/Bridge/EA | `PARTIAL` | `execution/mt5_adapter.py`; `tests/test_execution/test_mt5_adapter.py`; `mt5/`، `bridge/` | منع سلطتين مستقلتين للصفقة؛ arming حي |
| CEX (Binance/Bybit/OKX) | `PARTIAL` | `tests/test_execution/test_cex_gateway.py`، `test_cex_reconciliation.py`، `test_cex_live_engine.py` | معرّفات حقيقية، مصالحة حية، D4 |
| Strategy Factory | `PARTIAL` | `research/strategy_lab/factory.py`; `tests/test_strategy_lab/test_strategy_factory.py` | إثبات التشغيل الإنتاجي (انتهى تعارض RMI، §8.1) |
| Autonomous Learning | `PLANNED / UNKNOWN` | `learning/LEARNING_EXECUTION_ROADMAP.md` | بوابات سابقة؛ دورة قابلة للتدقيق |
| Referrals | `PARTIAL` | `accounts/referral_rewards.py`; `tests/test_referral_rewards.py` | نطاق المسابقتين؛ `source_event_key` |
| Entitlements | `PARTIAL` | `products.py:291-363`; `tests/test_governance/test_product_grant_dedupe.py` (`8 passed`) | التزامن، `source_event_key`، دلالة `charge_id`، backfill |
| ForTraders P1 | `PARTIAL` | `P1_1_*` / `P1_2_*` / `P1_3_*` / `P1_4_*` | بيانات `UNKNOWN`؛ لم يُفتح اتصال بالمزوّد |
| Firebase | `UNKNOWN` | `firebase.json`، `tests/test_firebase_auth.py` | عقود وصلاحيات؛ لا سلطة بديلة |
| Support Center | `UNKNOWN` | ورد في الرؤية فقط | تكامل منفصل |
| Operations Dashboard | `UNKNOWN` | `test_dashboard_honesty.py` | اكتمال مؤشرات التشغيل |
| Developer Hub | `PARTIAL` | `tests/test_operations/test_developer_routes.py` | توسيع ما بعد فهرس API |
| Oracle Production | `UNKNOWN / NOT READY` | لم يُفحص | الأمن، النشر، الاستعادة، المراقبة |
| Execution Truth Chain | `PARTIAL` | `tests/test_operations/test_execution_truth.py` | إثبات طرفي لكل حلقة حتى Real P/L |

**قراءة الأرقام:** `3219 passed` (تاريخي قبل تعديل المنتج)، `2276 passed` (بوابة 2026-10-12)، و`8 passed` (شريحة dedupe) أرقام من أزمنة ونطاقات مختلفة. **لا تُجمع ولا تُستخدم وحدها كدليل جاهزية.**

---

## 5. حدود السلطة (Authority Boundaries)

| الجهة | مسموح | ممنوع |
|---|---|---|
| AI / Schools / Agents | البحث، التحليل، توليد الفرضيات، التقييم، الاقتراح | إرسال أمر تنفيذ؛ منح صلاحية؛ تجاوز الحوكمة |
| Backend | الهوية، الاستحقاق، الحسابات، السياسات، القرار الإداري | منح `CAN_TRADE` عبر منتج؛ تجاوز Risk Governor |
| Risk Governor | الفيتو النهائي على المخاطر والتنفيذ | أن يكون بديلاً عن الملكية أو الاستحقاق التجاري |
| Execution Layer | تنفيذ ما أُذن به فقط، مع إثبات المصدر | أن تكون Python وEA سلطتين مستقلتين للصفقة نفسها |
| Firebase / Activepieces | خدمات مساندة وتدفقات | سلطة تداول أو تجاوز صلاحيات Backend |
| React / UI | عرض ما تسمح به الصلاحيات | تحديد أهلية الحساب أو الاستحقاق |
| Admin (كمفهوم تجاري) | إدارة العروض والخدمات وفق صلاحيات | دور بديل عن الملكية؛ تخطي التدقيق أو الحماية (`D9` مغلق، `D9-R1` مرفوض) |

---

## 6. سلسلة إثبات التنفيذ (Execution Truth Chain)

`Intention → Candidate → Approval → Order → Acknowledgement → Fill → Position → Close → Real P/L`

| الحلقة | الحكم | ملاحظة |
|---|---|---|
| Intention / Candidate / Approval | `PARTIAL` | مسارات Research→Strategy موجودة؛ الاعتماد عبر ReviewLoop |
| Order / Acknowledgement / Fill | `PARTIAL` | محولات MT5/CEX واختباراتها موجودة؛ الإثبات الحي غير مؤكد |
| Position / Close / Real P/L | `UNKNOWN` | المطابقة الطرفية مع الوسيط لم تُثبت في هذا الفحص |

**القاعدة:** إرسال الأمر ليس دليلاً على تنفيذه؛ كل حلقة تحتاج معرّفاً ووقتاً ومصدراً.

---

## 7. الاعتماديات (Dependencies)

1. **Identity & Ownership** قبل أي استحقاق أو تنفيذ.
2. **Entitlement Integrity** قبل أي وصول تجاري (مسارنا الحالي).
3. **Account & Execution Integrity** قبل أي اتجاه حي.
4. **Research → Strategy** قبل أي تحسين ذاتي.
5. **Evidence & Monitoring** قبل أي ادّعاء أداء.
6. **Production Readiness** بعد كل ما سبق، لا قبله.

لا يجوز تجاوز ترتيب الأبواب المعتمد بحجة «الرؤية الشاملة»؛ الرؤية تُنظّم ولا تُفتح.

---

## 8. التعارضات والفجوات الحرجة

### 8.1 تعارض RMI-04 / RMI-05 — محسوم توثيقياً (2026-11-20)

| المصدر | الادّعاء | الترجيح |
|---|---|---|
| رؤية المُوجِّه (§29 من التقرير) | «بوابات RMI-04/RMI-05 ما زالت مفتوحة»؛ S1 ينتظر إغلاق RMI-05 | يعكس الصف 772 من `PROJECT_MAP.md` (2026-10-09)؛ صحيح في ذلك التاريخ، ثم استُبدل لاحقاً |
| سجل المستودع | `CURRENT_STATE_SUMMARY.md:9-16` و`FINAL_CLOSURE_SUMMARY.md:15-25` و`PROJECT_MAP.md:1041,1043,1045`: أُغلقتا 2026-10-12، وS1 نُفّذ | **مُرجَّح** — مدعوم بـgit `f9ccdbc` / `3e6110a` / `11a541d` |
| الفحص الأصلي | وجود `factory.py` و`assets.py` و`research_bridge.py` واختبارات `test_strategy_lab/` | مؤكَّد بالمسح |
| تدقيق §35 (قراءة فقط) | كود + 41 دالة اختبار + مسارات `operations/api.py:9093-9440` + أربع وثائق تصحيح | يُرجّح طرف الإغلاق |

**الحكم:** `RESOLVED — TEMPORAL_SUPERSESSION` (تعاقب زمني، لا تناقض قائم). الوصلات الهندسية `CLOSED 2026-10-12`؛ الجاهزية الإنتاجية لـStrategy Factory تبقى `PARTIAL`. الإسناد الكامل في `NINE_GATES_ACCEPTANCE_REPORT.md` §35، والإذن في §36. رؤية §29 تُقرأ كمتطلب إثبات إنتاجي، لا كوصف للحالة الحالية. **لا يُستخدم الحكم لفتح Phase 3 ولا لإغلاقه.**

### 8.2 انحراف وثائقي داخلي

**حُسم توثيقياً في 2026-11-21.** كانت §17.3 في `TRADERAIG_INSTITUTIONAL_OPERATING_BLUEPRINT.md` تدرج إغلاق D9 ضمن غير المنفذ رغم أن §17.1 وسجل البوابات يثبتان إغلاقه بقرار. صُحّح النص ليميّز بين إغلاق القرار وعدم تنفيذ دور admin؛ D9 لا يمنح صلاحية أو استثناءً تشغيلياً.

### 8.3 انحراف بيئة التشغيل

سُجّل سابقاً انحراف محتمل في `.env` مقابل السلوك المُختبر (أعلام autonomic/live). لم يُعد فحصه ضمن هذا الإذن؛ يبقى `UNKNOWN` ويخص مسار «صحة التشغيل» لا «صحة الاستحقاق».

### 8.4 فصل المسارين

نجاح `P1.3`/`P1.4` في الاستحقاق **لا يثبت** صحة التنفيذ ولا الأمان التشغيلي، والعكس صحيح.

---

## 9. ربط خارطة المُوجِّه بالأبواب المعتمدة

| Phase (رؤية المُوجِّه) | العنوان | الحكم هنا |
|---|---|---|
| 0 | Repository Integrity | اكتشاف موثق؛ بوابات P0 سابقة |
| 1 | Governance & Commercial Integrity | **مسارنا الحالي** — قيد التطوير |
| 2 | Account & Execution Integrity | `PLANNED` — يحتاج Reality Audit وإذناً |
| 3 | Research & Strategy Factory | `RESOLVED — TEMPORAL_SUPERSESSION` (§8.1)؛ الجاهزية الإنتاجية `PARTIAL` |
| 4 | Learning & Intelligence | `PLANNED` |
| 5 | Product & User Experience | `PLANNED` |
| 6 | Integrations & Cloud Operations | `PLANNED` |
| 7 | Production Readiness | `NOT PROVEN` |

هذه خريطة تنظيمية مقترحة؛ **ليست** اعتماداً لفتح أي مرحلة.

---

## 10. معايير القبول المقترحة (غير مُعتمدة)

Identity · Ownership · Entitlements · Research · Governance · Risk · Execution · P/L · Operations · Security · Reliability · Production.

لكل معيار: دليل قابل لإعادة التحقق + إسناد + نطاق اختبار + قرار اعتماد صريح. لا يكفي مرور الواجهة أو اختبار شريحة.

---

## 11. ما اكتمل وما بقي

**مكتمل توثيقياً:** P0 Discovery، القرارات الأربعة، إغلاق D9، P1.1، P1.2، تصميم P1.3، تصميم P1.4، رؤية §29، وهذا Blueprint.

**مُثبت جزئياً:** Backend API، أدوات MT5/CEX، Strategy Factory، الاستحقاقات (شريحة `8 passed`)، Risk Governor كقاعدة.

**غير مثبت / مخطط:** التشغيل المؤسسي الكامل، Execution Truth طرفياً، CEX حي، Autonomous Learning، Firebase/Activepieces كعقود، Oracle Production.

**يمنع التشغيل الآن:** التزامن و`source_event_key`، فجوات `_guard`، `AD-05`، بيانات ForTraders `UNKNOWN`، انحراف البيئة، غياب دليل جاهزية إنتاج.

---

## 12. انضباط البوابات

المنهج الوحيد المسموح: `دليل → قرار → إذن صريح → تسجيل → تنفيذ محصور → تحقق → توقف عند البوابة`.

«اكمل» وحدها لا تفتح بوابة. تفاصيل التصميم ليست إذناً بالتنفيذ. نجاح شريحة ليس إثباتاً للنظام.

---

## 13. سجل `UNKNOWN`

`U-MB-01`: محتوى واجهة React وصدق لوحاتها. `U-MB-02`: عقود Firebase/Activepieces وصلاحياتها. `U-MB-03`: المطابقة الطرفية للتنفيذ والربح الفعلي. `U-MB-04`: جاهزية Oracle والأمن والاستعادة. `U-MB-05`: حسم تعارض RMI = `RESOLVED 2026-11-20` (§8.1)؛ إثبات التشغيل الإنتاجي لا يزال `PARTIAL`. `U-MB-06`: انحراف `.env` الحالي. `U-MB-07`: بيانات ForTraders و`AD-05`.

---

> **الخلاصة:** الخريطة الآن واحدة، لكن الحالة ليست واحدة: الأجزاء المثبتة البرمجية لا تعني نظاماً مؤسسياً قابلاً للتشغيل، والرؤية لا تعني اعتماداً. ما يمنع TraderAIG هو تحويل المكوّنات المتفرقة إلى مصادر حقيقة واضحة وسلطة قرار واحدة وسلسلة تنفيذ قابلة للإثبات — وهذا عمل يحتاج بوابات منفصلة، لا قفزة تنفيذية.
