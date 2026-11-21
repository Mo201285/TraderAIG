# TraderAIG — AI-Powered Institutional Investment & Digital Economy Platform

## AI Enterprise & Digital Economy Architecture

| الحقل | القيمة |
|---|---|
| الحالة | **DESIGN / PLANNED** — سجل تصميمي، **ليس** إذناً بتنفيذ أي وحدة أو تشغيلها. |
| التاريخ | 2026-11-20 |
| المستودع | `C:/projac/TraderAIG` (وهو المستودع الفعلي؛ `D:/TraderAIG` مسار تاريخي غير موجود على هذا المضيف، انظر `PROJECT_MAP.md:655` و`row 911`). |
| الأساس | مراجعة معمارية قراءة فقط (المرحلة الأولى): جرد الموجود مقابل المذكور تصميمياً، وتحديد السلطات والدفاتر ونقاط التكامل. |
| المرجع الحاكم | `PROJECT_MAP.md` (DECISION_LOG)، `ENGINEERING MAST.md`، `NINE_GATES_ACCEPTANCE_REPORT.md`. |
| المرجع الجامع للصورة | [`TRADERAIG_INSTITUTIONAL_ECOSYSTEM_MASTER_ARCHITECTURE.md`](TRADERAIG_INSTITUTIONAL_ECOSYSTEM_MASTER_ARCHITECTURE.md). |
| قيد الحكم | كل ما في هذه الوثيقة `PLANNED` ما لم يُنص صراحةً على أنه موجود ومُختبَر. |

---

## 0. القرار المعماري الحاكم

> **الهيكلة المؤسسية طبقة تنظيم وتنسيق فوق وحدات TraderAIG الحالية — ليست بديلاً عنها، ولا مشروعاً منفصلاً، ولا Backend ثانياً.**

- لا يُنشأ **نظام ثانٍ** للهوية أو الصلاحيات أو التداول أو الاستحقاقات أو الدفاتر المالية أو ناقل الأحداث أو كتالوج المسارات.
- `AI Executive Orchestrator` **ينسّق ويتابع مؤشرات الأداء**؛ لا يملك موافقة مالية، ولا منح استحقاق، ولا إذن تداول، ولا إصدار عملة.
- الوكلاء **يحللون ويقترحون ويطلبون**؛ الوحدة المتخصصة تُنفّذ منطق العمل؛ الحوكمة تتحقق من صلاحية العملية.
- `risk/governor.py` يبقى سلطة القرار التجاري؛ `research/workforce/gateway.py` يبقى بوابة الأفعال المحظورة.
- الثلاثية يجب أن تظل منفصلة: **Development Agents** (`egm/`, `.github/agents/`, `.opencode/commands/`) أدوات بناء ومراجعة؛ **Runtime Agents** (داخل المنظومة)؛ **Governance Core** الذي يحدد ما يجوز. لا يتحول وكيل برمجة إلى سلطة تشغيلية أو مالية.

---

## 1. التصنيف المعماري: TraderAIG ليس بوت تداول فقط

**الرؤية:** `AI-Powered Institutional Investment & Digital Economy Platform` — استثمار، تداول، أعمال، مالية، تسويق، منتجات، اقتصاد رقمي، وحوكمة مركزية.

**الدورة:** `Research → Build → Trade → Earn → Grow → Reward → Learn`.

| # | الإدارة | الوكلاء | السلطة المسموحة |
|---|---|---|---|
| 0 | **AI Executive Orchestrator** | تنسيق، توزيع مهام، متابعة KPI | تنسيق فقط؛ **لا موافقة** |
| 1 | **Investment & Trading** | Research, Quant, Strategy, Risk, Execution Monitoring | تحليل ومراقبة؛ القرار لـ`risk/governor.py` |
| 2 | **Economy & Finance** | Chief Economist, Financial Planning, Treasury, Revenue, Cost Controller, Pricing, Unit Economics, Financial Auditor | قياس وتوقع ومطابقة؛ **لا صرف ولا تسعير تنفيذي** |
| 3 | **Marketing & Growth** | Marketing Director, Market Research, Persona, Content, SEO, Campaign, Growth, CRM/Retention, Partnership | اقتراح حملة ومحتوى؛ **لا منح اشتراك ولا صلاحية تداول** |
| 4 | **Commercial & Offers** | Product Manager, Offer Strategist, Subscription, Referral, Promotion, Partnership, Entitlement Auditor | تصميم عرض ومراجعة استحقاق؛ المنح الفعلي عبر `products.grant` / `identity.activate_subscription` |
| 5 | **XTAIG Economy** | Tokenomics Architect, Supply Controller, Mining Ops, Reward Distribution, Treasury & Reserve, Token Analytics | حساب واقتراح ومراجعة؛ **لا إصدار ولا تعديل معروض** |
| 6 | **Engineering & AI** | Backend, Agents, Models, QA, Infrastructure | بناء واختبار وتشغيل ضمن الحوكمة |
| 7 | **Governance, Security & Audit** | Identity, Permissions, Risk Controls, Compliance, Evidence, Independent Review | السلطة الحاكمة؛ لا يُستبدل بأي إدارة أخرى |
| — | **Institutional Backend** | — | مصدر الحقيقة للسجلات والاستحقاقات والعمليات والأرصدة والصلاحيات |

**الفصل الإلزامي في إطلاق عرض:** التسويق يقترح → التجارية تعتمد السعر والشروط والميزانية → الإدارة (Human) توافق → Backend يمنح الاستحقاق → Analytics يقيس. لا قفز بين هذه المراحل.

---

## 2. نتيجة الجرد (ما هو موجود فعلاً مقابل التصميم)

### 2.1 موجود — نقاط ارتكاز حقيقية

| المسار | الحقيقة |
|---|---|
| `governance/` | هوية، مصادقة، منتجات، دفع/محفظة، رموز API، تغييرات محكومة. |
| `research/workforce/gateway.py` | بوابة أفعال حقيقية: `FORBIDDEN_ACTIONS`، والفعل المسموح الوحيد `propose`. |
| `research/workforce/{registry,service}.py`, `research/missions/service.py` | سجل وكلاء تشغيلي وحلقات مقترحات/بعثات — البذرة الطبيعية للمنسق. |
| `agent_runtime/` | منسق P0 محدود يمر عبر بوابة Workforce ويصدر مقترحات استشارية؛ ليس قائمة وكلاء أو سلطة مستقلة. |
| `company/economy.py` | نموذج P1 للقراءة فقط فوق مصادر الدفع/المنتجات/PnL؛ ليس دفتر محاسبة أو خزينة. |
| `governance/payments.py` | دفتر محفظة واحد (`credit`, `transfer`, `balance`) مع تحذيرات idempotency في الذاكرة. |
| `accounts/{referral_rewards,research_rewards,strategy_nft}.py` | مكافآت إحالة، رصيد بحثي، تسوية NFT عبر `PaymentService.transfer()`. |
| `operations/api.py` | مسارات قراءة جاهزة وتحقق/جاهزية إثباتية. |
| `TAIG Dash/` | واجهة واحدة تحمل تسمية "Command Center" وDeveloper Hub. |

### 2.2 موجود جزئياً
كتالوج المنتجات والتسعير، الاشتراكات، عروض ForTraders، حلقة المراجعة الاستقلالية، مسارات الحالة الصحية والإيرادات/المحفظة/الاستحقاق.

### 2.3 ما يزال غائباً أو مخططاً

`agents/` كتعريف لوكلاء أقسام، و`digital_economy/`, `orchestrator/` كحزمة مستقلة، و`tasks/`, `memory/`, `evaluation/`, `treasury/`, `finance/`, `economy/` كأنظمة مستقلة، و`tokenomics/`, `ledger/` لم تُنشأ. وجود `agent_runtime/` و`company/economy.py` لا يعني اكتمال هذه الأنظمة: الأول منسق مقيد، والثاني نموذج ملاحظات مالي للقراءة فقط. كذلك لا تعدين ولا معروض/توزيع/احتياطي ولا عملة `XT` مستقلة.

**تنبيه توثيقي:** `MASTER_ARCHITECTURE.md` يذكر توزيع 100 مليار XTAIG وفكرة التعدين كرؤية فقط؛ `governance/EGM.md:71` يقول المصادقة opt-in بينما `governance/auth.py` opt-out — **الكود هو الحق**.

---

## 3. الهيكل المستهدف داخل المستودع (إضافة تدريجية بلا نقل ملفات)

```text
C:/projac/TraderAIG
├── agent_runtime/          [EXISTS: bounded P0 coordinator; not a full runtime]
├── company/economy.py      [EXISTS: read-only P1 observations; no accounting ledger]
├── agents/                 [PLANNED] research trading economy marketing commercial
│                                  xtaig engineering audit     (تعريف أدوار فقط)
├── digital_economy/xtaig/  [NEW] tokenomics supply mining identity_verification
│                                  rewards distribution treasury ledger reconciliation
├── docs/architecture/      [EXISTS: architecture references]
├── docs/{agent-system,economy,xtaig}/                [PLANNED]
├── tests/test_agent_runtime/, tests/test_company/   [EXISTS: bounded P0/P1 suites]
├── tests/{agents,economy,commercial,xtaig}/          [PLANNED]
└── egm/, operations/, execution/, accounts/, governance/, providers/,
    intelligence/, decision/, risk/, TAIG Dash/       (موجودة — تُستهلك ولا تُنقل)
```

> `[NEW]` يعني **مقترح فقط**. أما `[EXISTS]` فيصف شريحة محدودة لا اكتمال البنية المستهدفة. أي توسيع أو إنشاء جديد يحتاج بوابة صريحة منفصلة.

**قاعدة المكان:** تعريف الوكيل في `agents/<dept>/`؛ منطق العمل في الوحدة المتخصصة؛ التحقق في الحوكمة. وكيل XTAIG في `agents/xtaig/` يتصل بـ`digital_economy/xtaig/` ولا يملك مفاتيح الإصدار.

---

## 4. مصفوفة السلطة (من يفعل ماذا)

| الفعل | يقترح | يوافق | ينفّذ | يسجّل | يراجع |
|---|---|---|---|---|---|
| حملة تسويقية | Marketing | الإدارة البشرية | Commercial + Backend | Backend | Governance/Analytics |
| اشتراك/استحقاق | Commercial | الإدارة/الحوكمة | `products.grant` / `identity.activate_subscription` | Backend | Entitlement Auditor |
| قرار تداول | Research/Quant | `risk/governor.py` | `execution/` + worker | Backend | Audit |
| منح XTAIG | Reward Agent | قواعد حتمية + ميزانية معتمدة | `PaymentService.credit` (اليوم) | دفتر منفصل | مراجعة مستقلة |
| تغيير إنتاج | Agent | `change_requests.py` | Backend | سجل التغيير | Independent Review |

القاعدة: **لا سلطة تنفيذية و لا مالية للوكيل** — حتى لو كان «مديراً» في الاسم.

---

## 5. عقود التكامل (تُستهلك، لا تُبنى مجدداً)

| الحاجة | الواجهة الحالية | ما يُمنع |
|---|---|---|
| هوية/جلسة | `governance/identity.py`, `governance/auth.py` | مخزن مستخدمين أو جلسات موازٍ |
| استحقاق فعّال | `identity.can(...)` **OR** `products.has(...)` (`api.py:6766-6808`) | طيّ المصدرين في سلطة واحدة |
| رصيد/دفع | `governance/payments.py` | دفتر أرصدة محلي أو تحويل خارج الخدمة |
| منح منتج | `products.grant`, `identity.activate_subscription` | منح مباشر من وكيل |
| أحداث | `core/events.py` (`EventBus` المفرد) | ناقل أحداث ثانٍ |
| سجل أحداث | `operations/event_feed.py`, `event_archive.py` | أرشيف موازٍ؛ فراغ السجل ≠ «لم يحدث شيء» |
| كتالوج API | `/system/routes` من `app.openapi()` | قائمة مسارات مكتوبة يدوياً |
| أفعال الوكلاء | `research/workforce/gateway.py` | تجاوز `FORBIDDEN_ACTIONS` |
| اللوحة | `TAIG Dash/src/lib/api.ts` | قيمة `live` مُختلقة؛ غياب البيانات ⇒ `EmptyState` |

**مسارات قراءة مقترح استهلاكها:** `/system/health`, `/system/routes`, `/system/verification`, `/system/launch-readiness`, `/roadmap/status`, `/entitlements/status`, `/payments/status`, `/wallet/{user_id}`, `/products`, `/accounts/isolation`, `/accounts/{id}/runtime`, `/execution/truth-by-venue`, `/ops/events`.

---

## 6. اقتصاد XTAIG — الحقيقة اليوم مقابل التصميم

### 6.1 الحقيقة اليوم
- `XTAIG` = إدخالات رصيد محفظة عبر `accounts/research_rewards.py`؛ **ليست** عملة على سلسلة ولا معروضاً مُداراً.
- `MASTER_ARCHITECTURE.md:622-756` = رؤية (100 مليار، تعدين، حلاقة قيمة) **غير مُنفَّذة**.
- `XT` = **غير موجود** في المستودع. الفصل بين XTAIG وXT هو فصل بين «موجود كرصيد» و«غائب تماماً»؛ لا تُستنتج علاقة.

### 6.2 التصور المعلَّق للمراجعة (لا إصدار)
100,000,000,000 XTAIG = 20% حصة المالك + 80% المستخدمون والخدمات — **تصور أولي غير معتمد**؛ لا جدول استحقاق، لا قفل، لا حرق، لا آلية منع تجاوز، لا استخدامات مؤكدة داخل المنظومة بعد.

### 6.3 دورة التعدين المقترحة (تصميم فقط)
1. تسجيل وتحقق هوية عبر مزود موثوق — **إثبات محدود فقط، بلا بصمة/وجه خام**.
2. التحقق من الأهلية (منع التكرار والاحتيال).
3. احتساب النشاط وفق سياسة معلنة.
4. حساب المكافأة بمحرك حتمي (معدل، حدود، ميزانية).
5. مراجعة مستقلة للتكرار والتلاعب.
6. اعتماد الإصدار (سقف المعروض، الاحتياطي، الميزانية).
7. التسجيل في دفتر موثوق ثم التسوية/التوزيع إن صُمم ذلك.

> **الوكيل لا يُصدر عملة.** الإصدار عبر قواعد حتمية وحدود معتمدة ومفاتيح محمية وسجل قابل للتدقيق. لا تُطلق توزيعات أو وعود قيمة قبل المراجعة القانونية والتنظيمية والضريبية. **دفتر XTAIG منفصل عن دفتر الدولار والإيرادات** مع مطابقة مستقلة.

---

## 7. AI Corporate Command Center (داخل TAIG Dash — لا تطبيق مستقل)

| القسم | يعرض | مصدر القراءة |
|---|---|---|
| AI Workforce | الوكلاء، المهام، التفويضات | سجل الوكلاء + بوابة الأفعال |
| Economy / Finance | إيرادات، تكاليف، خزينة | محفظة/منتجات + تقرير مالي جديد `PLANNED` |
| Growth / Marketing | حملات، تحويل، احتفاظ | تحليلات مقترحة `PLANNED` |
| Commerce / Offers | عروض، اشتراكات، إحالات | `/products`, `/entitlements/status` |
| XTAIG | معروض، تعدين، مكافآت، توزيع، احتياطي | **كلها `PLANNED`**؛ لا تعرض أرقاماً غير موجودة |
| Governance | موافقات، تدقيق، أدلة | `/system/verification`, `/roadmap/status` |
| Operations | صحة النظام، تكلفة تشغيل الوكلاء | `/system/health` + قياس مقترح |

**المؤشرات المشتركة:** الإيرادات/التكلفة، العملاء الجدد/النشطون/المشتركون، أداء الحملات، التزامات المكافآت، XTAIG مخصص/مكتسب/موزع/متبقي، تكلفة فريق الذكاء، المهام المعلقة للموافقة البشرية. كل مؤشر يحمل `source: live|mock`؛ absent ⇒ `—` لا صفر.

---

## 8. سير عمل بين الإدارات (مثال حملة استقطاب 5,000 مستخدم)

1. Marketing يقترح الحملة.
2. Commercial يصمم العرض وشروط الاشتراك والإحالة.
3. Economy يحسب التكلفة والإيراد ونقطة التعادل.
4. XTAIG Economy يدرس تخصيص مكافآت مؤهلة.
5. Risk & Governance يراجع الاحتيال والميزانية والالتزامات.
6. **الإدارة البشرية تعتمد** الحملة والميزانية.
7. Backend ينفّذ الاستحقاق والتسجيل والتوزيع المصرّح به.
8. Analytics يقيس النتائج ويقارنها بالتوقعات.

---

## 9. ترتيب البناء الموصى به (معدَّل على الجرد)

| الأولوية | الإدارة | ما يُبنى أولاً | الحالة |
|---|---|---|---|
| P0 | Agent Foundation & Governance | منسق يستهلك `research/workforce/gateway.py` + adapters + اختبارات حارس | `IMPLEMENTED` (كود فقط، 2026-11-20 — انظر §13) |
| P1 | Economy & Finance | نموذج إيرادات/تكاليف/خزينة **قرائي** فوق الدفتر الحالي | `IMPLEMENTED` (كود فقط، 2026-11-20 — انظر §14) |
| P1 | Commercial & Offers | adapters للمنتجات/الاستحقاقات + تدقيق | `PLANNED` |
| P1 | Marketing & Growth | تحليل عملاء وحملات وقياس | `PLANNED` |
| P2 | XTAIG Tokenomics | قواعد تخصيص/إصدار **قبل أي تعدين** | `PLANNED` |
| P2 | XTAIG Mining | تحقق واحتساب ومكافحة احتيال | `PLANNED` — محظور التشغيل قبل قواعد معتمدة ومراجعة قانونية |
| P3 | Autonomous Enterprise | تنسيق الإدارات وتحسين الأداء | `PLANNED` |

لا يعني تأجيل XTAIG إهمال تصميمه؛ بل يُصمَّم بالتوازى مع منع تشغيل التعدين أو الإصدار قبل تثبيت قواعده.

---

## 10. اختبارات مانعة للازدواج (مطلوبة قبل أي تنفيذ)

- حارس «لا دفتر ثانٍ»: كل حركات الرصيد تمر عبر `PaymentService`.
- حارس «لا منح خارج القنوات»: الاستحقاق عبر `products.grant` / `identity.activate_subscription` فقط.
- حارس «البوابة ترفض الأفعال المحظورة»: promote/risk/execute/production.
- حارس «الاستحقاق = identity.can OR products.has».
- حارس فصل دفتر XTAIG عن دفتر الدولار: لا تحويل مباشر ولا تسوية ضمنية.
- حارس «لا مخزن هوية/جلسات موازٍ».
- حارس صدق اللوحة: `source: live|mock`، لا قيمة مُختلقة عند غياب المصدر.
- حارس «XTAIG ≠ XT»: لا استنتاج علاقة من الاسم.
- حارس «لا سلطة مالية للوكيل»: أدوار الوكلاء لا تُضمّن tendencies صرف أو منح.

---

## 11. قرارات معلَّقة (تحتاج بوابة صريحة)

1. **محسوم على مستوى الشريحة الحالية:** أُنشئ `agent_runtime/` كمنسق محدود فوق `research/workforce/`، دون إنشاء roster أو سلطة بديلة. أي توسيع لاحق يحتاج بوابة جديدة.
2. ما مصدر الميزانية المعتمدة، ومن يوقعها، وكيف تُسجَّل؟
3. ما العلاقة بين XTAIG وXT (أصلان منفصلان أم تكامل)؟
4. هل يُنشأ دفتر XTAIG مستقل الآن، أم يبقى رصيد محفظة حتى المراجعة القانونية؟
5. ما المؤشرات التي تُعد `live` فعلياً اليوم مقابل `PLANNED`؟
6. **محسوم على مستوى الشريحة الحالية:** نُفّذ نموذج Economy/Finance للقراءة فقط؛ لا يعني ذلك اعتماد دفتر مالي أو تفعيل Commercial.

---

## 12. بيان عدم الإذن

نُفّذت شريحتا P0 وP1 (§13 و§14) **كوداً محدوداً**: تنسيق مقترحات استشارية ونموذج اقتصاد للقراءة فقط. لا تمثلان الإدارات السبع كوكلاء منفذين، ولا تنشئان `digital_economy/` أو دفتر XTAIG أو مسار API أو صلاحية مالية/تداولية. لا تعدين أو إصدار أو خزينة أو تكامل سلسلة، ولا يُستنتج من وجود الكود إذن تشغيل أو تفويض جديد. تبقى بقية الرؤية تصميمية، وأي شريحة أخرى تحتاج بوابة وقبولاً صريحين مستقلين.

---

## 13. تنفيذ شريحة P0 وسلسلة مزوّد الاستدلال (2026-11-20)

**المنفّذ فعلاً (كود فقط):** `agent_runtime/{__init__,orchestrator,adapters,inference}.py` و`tests/test_agent_runtime/`. المنسق يمرّر كل فعل عبر `AIActionGateway` الحالي، وينتج مقترحاً استشارياً عبر `WorkforceService` الحالي، ولا يملك أي طريقة `approve/grant/credit/mint/promote/trade`.

**سلسلة المزوّد بوابة صريحة:**
- **الأساسي `omniroute`** — عبر `ai.gateway.omniroute.complete()` (العميل الحالي، استيراد كسول، فحص `MODEL` و`KEY`). يُستخدم **اختيارياً** (`draft_with_model=True`) لإلحاق نص استشاري بملاحظة المقترح فقط. لا يغيّر قرار البوابة، ولا حالة المقترح، ولا يمنح صلاحية.
- **البديل `suparagent`** — **موثّق وغير مُفعّل**: تطبيق دردشة بلا أدوات، يتطلب تسجيل دخول، ويستخدم نفس منبع OmniRoute؛ لا يوجد بديل مستقل ولا واجهة تشغيلية اختراعاً. عند تعذّر OmniRoute يفشل الاستدلال مغلقاً ويُبلَّغ عن البديل بصدق بدلاً من التحويل الصامت.
- لا قيمة مفتاح تُطبع أو تُخزَّن؛ `status()` يعرض علماً منطقياً فقط. لا مكالمة شبكة في الاختبارات (العميل يُحقن).

**الحدود:** لا تشغيل terminal، لا أمر تداول، لا تغيير علم أو قاعدة بيانات، لا مصادقة حساب خارجي، ولا أي سلطة مالية أو تنفيذية. `AGENTS.md` عُدّل ليوضّح الاستثناء الاستشاري المحدود مع بقاء OmniRoute مزوّد تطوير وليس سلطة تنفيذ.

---

## 14. تنفيذ شريحة P1 Economy & Finance (2026-11-20)

**المنفّذ فعلاً (كود فقط):** `company/economy.py` و`tests/test_company/test_economy.py`. جرد قرائي كامل للأسطح المالية سبق الكتابة ولم يُنشئ أو يعدّل أي ملف.

**ما يفعله النموذج:** يعرض «حقائق ملاحظة» (`observations`) من دوال القراءة الحقيقية فقط — `PaymentService.status()/wallet()`، `ProductService.catalog()/status()`، `PnLAttribution.report()` — عبر حقن الدوال، مع حقلَي `source` و`caveat` لكل حقيقة، واستيراد كسول للخدمات القانونية عند الطلب فقط.

**ما لا يفعله النموذج (حوارس مختبرة):**
- لا يحفظ أي رصيد أو دفتر أو استحقاق أو جلسة؛ حالته الوحيدة دوال القراءة المحقونة.
- لا يملك أي طريقة `charge/refund/credit/transfer/grant/issue/mint/promote/approve` — السطح العام مقصور على `report/observations/unavailable_metrics/xtaig/surface`.
- لا يحوّل كريدت المحفظة، ولا مبالغ `sandbox`، ولا أسعار الكتالوج المعلنة، ولا PnL التداول إلى إيراد أو تكلفة أو خزينة مُدقّقة. كلmetric مالي غير مقاس يُعرض `measured: False, value: None, reason`.
- فشل القراءة يُسجَّل «غير مقاس» لا صفراً، ونص الاستثناء لا يُعاد إخراجاً (منع تسريب مفتاح).
- `xtaig` نطاق منفصل تماماً: كريدت بحثي اليوم، `XT` غائب، لا إصدار، لا تحويل إلى دفتر الدولار، لا بيانات حيوية خام.

**الأساس:** الجرد أثبت عدم وجود محاسبة إيراد/تكلفة، أو خزينة/احتياطي/تدفق نقدي، أو فوترة، أو قياس تكلفة النماذج/البنية التحتية، أو CAC/LTV في الكود. لذلك تُعلَن هذه المقاييس غير متاحة بسببها الصريح بدلاً من تخمينها.

**الحدود:** لا مسار API، لا لوحة، لا دفتر ثانٍ، لا سلطة مالية، لا تغيير أعلام أو قاعدة بيانات، لا تشغيل أو تداول. `D7` لا يزال `BLOCKED`.
