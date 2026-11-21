# مدخل تصميم P0 — تكامل بطولات ForTraders الشهرية

> **المرحلة:** P0 فقط.
> **الحالة:** مدخل تصميم مُثبَّت من المُوجِّه — **غير مُعتمد للتنفيذ، غير مُنفَّذ، ولا يُغلق أي باب**.
> **التاريخ:** 2026-11-20.
> **القاعدة الحاكمة:** لا يُنتقل إلى P1 قبل اعتماد صريح لمخرجات P0. لا تُفعّل قاعدة مزوّد أو مالية أو تداولية بلا مصدر/اعتماد. لا إنشاء حسابات خارجية آلياً قبل تأكيد المزوّد. لا نظام حسابات موازٍ لنظام TraderAIG الحالي، ولا مركز قرار ثانٍ خارج Backend وRisk Governor.
> **تحديث نطاق لاحق في P0:** `FORTRADERS_PRODUCT_ECOSYSTEM_P0_DESIGN_INTAKE.md` هو **المرجع الحاكم لتوسيع النطاق** (مسابقات + تحديات + تمويل مباشر). هذا المستند يبقى المرجع التفصيلي للمسابقات فقط؛ كل تعارض بينهما يُحسم لصالح مستند المنظومة فيما يخص التصنيف والنطاق.
> **تضييق P1 اللاحق (2026-11-20):** صدر أمر صريح بتنفيذ `P1.1 — Tournament Evidence` **لبطولتي `Monthly Clash` و`Wednesday Clash` فقط** وتأجيل كل منتجات التحدي/التمويل. ليس تراجعاً عن مستند المنظومة، بل تضييق لمرحلة P1 الحالية. المُوجِّه نصّ على أنه لم يعدّل المستودع أو التقرير فعلياً؛ التثبيت والتنفيذ التوثيقي من جانب المساعد. التفاصيل والسجل في §20.

---

## 1. طبيعة هذا المدخل وحدوده

| البند | الحكم |
|---|---|
| مصدر المدخل | توجيه صريح من المُوجِّه (user directive) داخل P0. |
| هل هو اعتماد P0؟ | **لا.** اعتماد مرحلة P0 ما زال معلّقاً في `NINE_GATES_ACCEPTANCE_REPORT.md` §9. |
| هل يسمح ببدء P1؟ | **لا كمرحلة.** لكن توجيهاً لاحقاً صرّح بتنفيذ **P1.1 فقط** لبطولتين؛ ترتيب P1.2–P1.6 أدناه يبقى خطة مقترحة غير مأذونة. انظر §20 وتقرير القبول §13. |
| هل غيّر كوداً أو جداول أو إعدادات؟ | **لا.** هذا مستند اكتشاف/تصميم فقط. |
| هل يحوّل معلومة غير مؤكدة إلى حقيقة مزوّد؟ | **لا.** الفصل بين «موثّق / داخلي / مطلوب تأكيد» مُطبَّق في §3. |
| هل ينشئ نظام حسابات موازياً؟ | **لا.** الكيانات المقترحة في §6 توسيع للنموذج الحالي لا بديل عنه؛ التحقق في §18. |

---

## 2. القراران الحاكمان (مُثبَّتان كمبدأ تصميم داخلي)

1. **November Clash هو المرجع الأول لتكامل ForTraders.** قواعد البطولة الرسمية — لا قواعد حسابات التحدي العامة — هي المرجع لأهلية المشاركة وحدودها وتقييم نتائجها.
2. **كل شهر حساب تداول جديد ومستقل.** لكل مستخدم ولكل نسخة شهرية حساب مخصص، بسجل تاريخي منفصل لا يُعاد استخدامه في شهر آخر.

> هذان قراران **تصميميان داخليان** صدرًا عن المُوجِّه. هما مُلزمان لاتجاه التصميم، لكنهما **ليسا** موافقة على تنفيذ P1، وليسا **ادّعاءً بأن ForTraders يفرض التفاصيل كلها**.

**نتيجة مباشرة:P1** ليس «إضافة نوع حساب جديد إلى نظام حسابات التحديات المعتاد»، بل **تصميم تكامل بطولات شهرية** بسلسلة/نسخة/مشاركة/ربط مستقلين.

---

## 3. فصل المصادر — ما تثبت وثائق ForTraders، وما يقرره TraderAIG، وما يحتاج تأكيداً

### 3.1 ما تثبت وثائق ForTraders

- التداول في البطولات على **حسابات MT5 تجريبية بأموال افتراضية**، لا حسابات أموال حقيقية.
- قاعدة مركز المساعدة: **حساب واحد لكل شخص في كل بطولة**.
- البطولة الشهرية عادةً مدتها شهر، لكن **الجداول والصيغ قابلة للتغيير**.
- **الحد الأقصى للسحب يحدَّد لكل بطولة**، وعادةً 10%.
- **الأدوات تحدَّد لكل بطولة**.
- الهدف: **أعلى نسبة ربح عند انتهاء البطولة**.
- بلوغ حد السحب ⇒ **خروج من البطولة بلا إعادة دخول إلى النسخة نفسها**.
- **Margin Stop-out عند انخفاض مستوى الهامش عن 95%**.
- الأهلية: **18 سنة أو أكثر**، و**لا مناطق محظورة**، و**حساب واحد لكل شخص في البطولة**.
- منع **التلاعب بالتحوط لتحرير الهامش وزيادة التعرض بصورة مصطنعة**.
- **ForTraders يملك سلطة الاستبعاد النهائية**.

### 3.2 ما يقرره TraderAIG داخلياً (قرار تصميم، لا ادّعاء مزوّد)

- نسخة شهرية جديدة ⇒ حساب خارجي جديد لكل مشارك.
- لا إعادة استخدام حساب الشهر السابق، ولا نقل رصيد/ملكية/مراكز مفتوحة/سجل صفقات.
- لا إعادة استخدام معرّف حساب ForTraders الخارجي في نسختين.
- قواعد كل شهر تُحفظ في **Snapshot مستقلة**؛ نتائجه تُحفظ **غير قابلة للتعديل بأثر رجعي**.
- غياب بطولة منشورة للشهر التالي ⇒ **لا مشاركة ولا حساب افتراضي**.
- الحساب الجديد لا يُعتبر صالحاً حتى **التحقق من ملكيته وربطه بالنسخة الصحيحة**.
- لا انتقال إلى `ACTIVE` مع قواعد أو هوية حساب أو إثبات تسجيل مجهولة.
- تسجيل اسم البطولة كما ينشرها المزوّد وربطها بسلسلة TraderAIG؛ **لا افتراض تكرار اسم November Clash كل شهر**.
- نتيجتان منفصلتان: تقدير TraderAIG ونتيجة المزوّد الرسمية.

### 3.3 ما يحتاج تأكيداً رسمياً من ForTraders

| ID | الغموض | الأثر على التصميم |
|---|---|---|
| FT-NC-011 | الشروط تقول «حساب بطولة واحد لكل فرد»، ومركز المساعدة يقول «حساب واحد لكل شخص لكل بطولة»، والشروط تسمح بدخول بطولات لاحقة. | نعتمد صياغة مركز المساعدة **مبدئياً**، لكن **الغموض القانوني غير محسوم**. يمنع فقط **إنشاء الحسابات الخارجية آلياً** قبل التأكيد الكتابي. |
| FT-NC-008 | المنطقة الزمنية للنسخة (مع DST) | لا تُفعّل نافذة البطولة تلقائياً؛ لا ساعة جهاز/Windows. |
| FT-NC-009 | طريقة حساب الـ10% (static/trailing، Balance/Equity) | تبقى `UNKNOWN`؛ لا ادّعاء امتثال. |
| FT-NC-010 | معالجة الرسوم والـ swap في الترتيب الرسمي | نتيجتان منفصلتان؛ لا ادّعاء أن تقديرنا ترتيب رسمي. |
| FT-NC-012 | وجود API/Webhook موثّق لبيانات البطولة والنتائج | Adapter يعتمد على وسائل وصول يصرّح بها المزوّد؛ لا تكامل مفترض. |
| — | مصير حساب البطولة بعد الانتهاء (إغلاق/تعطيل/احتفاظ، وأهليته لبطولة لاحقة) | يؤثر على سياسة الأرشفة لا على التصميم المبدئي. |
| — | الحصول على القواعد الكاملة الموثّقة لكل شهر (الأدوات، كل شروط الاستبعاد) | نسخة مؤرشفة إلزامية لكل شهر لأن صفحات المزوّد قد تتغيّر. |

---

## 4. سجل الأدلة الرسمي الأولي

> كل دليل يجب أن يحفظ أيضاً: تاريخ الاطلاع، رابط المصدر، نص الادعاء، النسخة التي ينطبق عليها، واسم الجهة التي اعتمدته. يجب الاحتفاظ بنسخة مؤرشفة من قواعد كل شهر.

| Evidence ID | الادعاء | المرجع | الحالة |
|---|---|---|---|
| FT-NC-001 | November Clash تعرض رأس مال $100K | صفحة البطولة | موثّق |
| FT-NC-002 | الحد الأقصى للسحب 10% | صفحة البطولة | موثّق |
| FT-NC-003 | البطولة تستخدم MT5 Demo | مركز المساعدة والشروط | موثّق |
| FT-NC-004 | هدف المنافسة أعلى نسبة ربح | مركز المساعدة | موثّق |
| FT-NC-005 | حساب واحد لكل شخص لكل بطولة | مركز المساعدة | موثّق |
| FT-NC-006 | قواعد الأدوات والسحب تختلف لكل بطولة | مركز المساعدة | موثّق |
| FT-NC-007 | إعادة الدخول للنسخة نفسها ممنوعة | مركز المساعدة والشروط | موثّق |
| FT-NC-008 | المنطقة الزمنية للنسخة | لم تثبت | **مفتوح** |
| FT-NC-009 | طريقة حساب Maximum DD | لم تثبت | **مفتوح** |
| FT-NC-010 | Commission وSwap في الترتيب | لم تثبت | **مفتوح** |
| FT-NC-011 | السماح بحساب جديد لكل بطولة شهرية لاحقة | صياغة الشروط تحتاج توضيحاً | **تأكيد مطلوب** |
| FT-NC-012 | API أو Webhook لبيانات البطولة | لم يثبت | **غير مثبت** |

**المراجع المذكورة:** November Clash (البطولة الحالية)؛ Tournaments For Traders (مركز المساعدة)؛ Tournaments Terms & Conditions؛ Trading Tournaments (أنواع البطولات).
> هذه المراجع مسجّلة **كما وردت في التوجيه**؛ لم يتحقق P0 من روابط فعلية أو تواريخ اطّلاع مستقلة، لذلك لا تُرفع إلى «مصدر مُسنَد نهائي».

---

## 5. سياسة الحسابات الشهرية وقواعد الفصل

### 5.1 مثال توضيحي (أسماء ومعرّفات توضيحية فقط)

| الشهر | نسخة البطولة | حساب ForTraders | مصير الحساب |
|---|---|---|---|
| نوفمبر 2026 | November Clash 2026-11 | حساب جديد A | أرشفة بعد الإغلاق |
| ديسمبر 2026 | Monthly Tournament 2026-12 | حساب جديد B | أرشفة بعد الإغلاق |
| يناير 2027 | Monthly Tournament 2027-01 | حساب جديد C | أرشفة بعد الإغلاق |
| فبراير 2027 | Monthly Tournament 2027-02 | حساب جديد D | أرشفة بعد الإغلاق |

> A/B/C/D و«Monthly Tournament» **توضيحية**؛ ليست أسماء بطولات أو حسابات خارجية مؤكدة. لا نفترض تكرار اسم November Clash.

### 5.2 قواعد الفصل الإلزامية (قرار داخلي)

1. حساب خارجي جديد لكل نسخة شهرية.
2. لا إعادة استخدام حساب الشهر السابق.
3. لا نقل `Balance` أو `Equity` أو المراكز المفتوحة أو سجل الصفقات بين حسابين.
4. لا إعادة استخدام معرّف حساب ForTraders الخارجي في نسختين شهريتين.
5. قواعد كل شهر تُحفظ في `Snapshot` مستقلة.
6. نتائج كل شهر تُحفظ بصورة غير قابلة للتعديل بأثر رجعي.
7. غياب بطولة منشورة للشهر التالي ⇒ عدم إنشاء مشاركة أو حساب افتراضي.
8. الحساب الجديد لا يُعتبر صالحاً إلا بعد **التحقق من الملكية** و**الربط بالنسخة الصحيحة**.

> هذا **فصل داخلي في TraderAIG**، وليس ادّعاءً بأن ForTraders يفرض جميع هذه التفاصيل.

---

## 6. النموذج المعماري والكيانات المقترحة

```text
Tournament Series          ForTraders Monthly Competitions
 └─ Tournament Instance     نسخة محددة: السنة + الشهر + معرف المزوّد
     ├─ November  → New MT5 Demo (Isolated)
     ├─ December  → New MT5 Demo (Isolated)
     └─ January   → New MT5 Demo (Isolated)
         └─ Account Binding + Rules Snapshot + Performance Ledger
            (ربط مستقل، قواعد مستقلة، أداء مستقل لكل نسخة)
```

### 6.1 الكيانات المقترحة (توسيع للنموذج القائم — لا نظام موازٍ)

| الكيان | المسؤولية |
|---|---|
| `TournamentSeries` | تعريف السلسلة الشهرية. |
| `TournamentInstance` | نسخة البطولة الفعلية المنشورة من المزوّد. |
| `TournamentParticipant` | مشاركة المستخدم في نسخة محددة. |
| `TournamentAccountBinding` | ربط حساب MT5 الخارجي بالمشاركة. |
| `TournamentRulesSnapshot` | حفظ قواعد النسخة وإصدارها. |
| `TournamentEvidence` | حفظ أدلة المزوّد ومراجعها. |
| `TournamentPerformanceLedger` | حفظ الأداء والصفقات والتكاليف. |
| `TournamentResult` | النتيجة الرسمية أو النتيجة المقدرة. |
| `TournamentAccountHistory` | أرشيف الحسابات الشهرية. |

### 6.2 قيود قاعدة البيانات الأساسية

- `UNIQUE (user_id, tournament_instance_id)`
- `UNIQUE (provider_id, provider_account_id)`
- `UNIQUE (tournament_instance_id, provider_participant_id)` — **يُستخدم فقط عندما** يوفّر المزوّد معرّف مشارك ثابتاً وموثوقاً.

> لا يُوضع قيد يمنع المستخدم من دخول البطولات اللاحقة؛ يُمنع **تعدد مشاركاته في النسخة نفسها** فقط، مع مراعاة تأكيد المزوّد (FT-NC-011).

---

## 7. عقد الحساب الشهري المقترح

> **نموذج مقترح، وليس ملفاً ثبت وجوده في المستودع بعد.** لا يُنشأ كملف 실행ي في P0.

```json
{
  "provider": "fortraders",
  "series_key": "fortraders_monthly_tournaments",
  "instance": {
    "provider_tournament_id": "REQUIRED",
    "display_name": "November Clash",
    "competition_year": 2026,
    "competition_month": 11,
    "instance_status": "DISCOVERED"
  },
  "participant": {
    "user_id": "INTERNAL_USER_ID",
    "provider_participant_id": null,
    "eligibility_status": "PENDING"
  },
  "account": {
    "environment": "MT5_DEMO",
    "provider_account_id": null,
    "account_status": "NOT_ISSUED",
    "is_new_for_instance": null,
    "previous_instance_account_reused": false
  },
  "rules": {
    "snapshot_id": null,
    "version": null,
    "evidence_status": "PENDING"
  },
  "performance": {
    "starting_balance": null,
    "currency": null,
    "realized_pnl": null,
    "floating_pnl": null,
    "commission": null,
    "swap": null
  },
  "lifecycle": {
    "registered_at": null,
    "activated_at": null,
    "completed_at": null,
    "archived_at": null
  }
}
```

---

## 8. حالات الحساب/المشاركة المقترحة

| الحالة | المعنى |
|---|---|
| `DISCOVERED` | اكتشاف نسخة البطولة. |
| `RULES_PENDING` | القواعد لم تكتمل. |
| `ELIGIBILITY_PENDING` | فحص أهلية المشارك. |
| `ACCOUNT_PENDING` | انتظار إصدار حساب جديد. |
| `ACCOUNT_VERIFIED` | التحقق من الحساب الجديد. |
| `BOUND` | ربط الحساب بالمشاركة. |
| `REGISTERED` | تأكيد التسجيل لدى المزوّد. |
| `ACTIVE` | المشاركة نشطة. |
| `DISQUALIFIED` | استبعاد موثّق. |
| `COMPLETED` | انتهاء المنافسة. |
| `RECONCILIATION_PENDING` | انتظار مطابقة النتائج. |
| `VERIFIED` | اعتماد النتيجة. |
| `ARCHIVED` | حفظ السجل التاريخي. |

**حارس الانتقال:** لا انتقال إلى `ACTIVE` إذا كانت **قواعد النسخة** أو **هوية الحساب** أو **إثبات التسجيل** مجهولة.

---

## 9. سياسة القواعد والأدلة — أثر D1–D3

### D1 — Drawdown

النسخة الحالية تعرض: Starting Balance `$100,000`، Maximum Drawdown `10%`، السوق Forex، المنصة MT5. **لا إثبات كافٍ لطريقة احتساب الـ10%** من ملخص الصفحة وحده.

| الحقل | القيمة |
|---|---|
| `max_drawdown_pct` | `10` |
| `drawdown_type` | `UNKNOWN` |
| `calculation_basis` | `UNKNOWN` |
| `daily_drawdown_pct` | `UNKNOWN` |
| `breach_action` | `Eliminate` (وفق قاعدة البطولة العامة) |
| `reentry_same_instance` | ممنوع |

> **لا نستورد `Trailing` أو `Static` من حسابات FAST أو CLASSIC**؛ تلك حسابات تقييم منفصلة وليست دليلاً على طريقة حساب سحب November Clash.
> **اختبار القبول:** لا يسمح Risk Governor بتصنيف حساب البطولة ملتزماً بحد السحب اعتماداً على نموذج حساب غير موثّق.

### D2 — الوقت

مركز المساعدة يثبت أن لكل بطولة وقت بداية ونهاية محددين، وأن الجدول قابل للتغيير. الحقول المطلوب حفظها:

`provider_start_time`, `provider_end_time`, `provider_timezone`, `start_at_utc`, `end_at_utc`, `timezone_evidence`, `schedule_version`.

November Clash المعروضة: بداية `2026-11-02 10:00` ونهاية `2026-11-30 21:00` — **المنطقة الزمنية غير مثبتة قبل تأكيد المزوّد**.

**سياسة TraderAIG:** لا تُستخدم ساعة جهاز المستخدم ولا خادم Windows لتحديد نافذة البطولة؛ يُستخدم UTC **بعد** إثبات المنطقة الزمنية الأصلية.

### D3 — التكاليف والربح

| البيان | المصدر |
|---|---|
| Closed P/L | MT5 Deal History |
| Floating P/L | MT5 Positions |
| Commission / Swap | MT5 Deal وPosition Costs |
| Official Ranking | ForTraders Tournament Results |

مركز المساعدة يقول إن الفائزين يُحدَّدون بأعلى نسبة ربح، لكنه لا يقدّم وحده المعادلة كاملة ولا طريقة معالجة الرسوم. لذلك نستخدم نتيجتين منفصلتين:

- `TAIG_ESTIMATED_TOURNAMENT_RESULT`
- `FORTRADERS_CONFIRMED_RESULT`

> لا يُعلن ترتيب TraderAIG بوصفه ترتيب ForTraders الرسمي.

---

## 10. الأهلية ومكافحة التلاعب

المصادر الرسمية تثبت: 18 سنة أو أكثر، لا مناطق محظورة، حساب واحد لكل شخص في البطولة، ومنع التلاعب بالتحوط لتحرير الهامش وزيادة التعرض مصطنعياً.

سياسة TraderAIG المطلوبة:

1. ربط المشاركة بهوية المستخدم الداخلية.
2. منع تكرار التسجيل في نسخة الشهر نفسها.
3. التحقق من معرّف الحساب الخارجي وعدم استخدامه في نسخة أخرى.
4. حفظ حالة KYC كـ `PENDING` / `VERIFIED` / `REQUIRED` / `FAILED` **دون** الاحتفاظ بنسخ وثائق الهوية في سجل التداول.
5. رصد أنماط التحوط المحظورة وتسجيل أدلتها.
6. احترام قرار الاستبعاد الصادر عن ForTraders.
7. عدم منح المستخدم حق إعادة الدخول إلى النسخة نفسها بعد الاستبعاد.

> **ملاحظة حوكمة:** ForTraders يملك سلطة الاستبعاد النهائية. TraderAIG يكتشف المخاطر ويوثّقها، لكنه **لا يضمن** قبول المزوّد لتفسيره الخاص للمخالفة.

---

## 11. تكامل MT5 والمصالحة

```text
ForTraders MT5 Demo Account
  → MT5 Read Adapter (Account / Orders / Deals / Positions / History)
  → Tournament Performance Ledger (Immutable events + deduplication + snapshots)
  → TAIG Estimate        ┐
                         ├→ Reconciliation & Audit
  → Provider Result      ┘
```

نقاط يجب حمايتها:

- معرّف الصفقة الخارجية **ليس** المعرّف الداخلي في TraderAIG.
- كل صفقة تنتمي إلى **حساب ونسخة بطولة محددين**.
- إعادة استيراد سجل MT5 **لا تنشئ صفقة مكررة**.
- الانقطاع وإعادة الاتصال **لا يؤديان إلى فقد سجل الصفقات**.
- **لا يُنقل أي مركز مفتوح** إلى حساب الشهر التالي.
- **لا يُسمح لـ EA أو Python بتنفيذ أوامر متعارضة** على الحساب نفسه.
- اكتمال بيانات MT5 وحده **ليس** دليلاً على النتيجة الرسمية.

> لا توجد في المصادر التي راجعها المُوجِّه وثيقة تثبت توفر API أو Webhook عام؛ لذلك يبقى Adapter معتمداً على **وسائل الوصول التي يصرّح بها المزوّد**، ولا يُبنى تكامل مفترض.

---

## 12. مسار مستندات P1 المقترح (لم يُنشأ)

```text
docs/providers/fortraders/tournaments/
├── README.md
├── TOURNAMENT_SERIES_POLICY.md
├── MONTHLY_ACCOUNT_POLICY.md
├── NOVEMBER_CLASH_RULES.md
├── PROVIDER_EVIDENCE_REGISTER.md
├── UNKNOWN_RULES_REGISTER.md
├── TOURNAMENT_DATA_CONTRACT.md
├── ACCOUNT_LIFECYCLE.md
├── RECONCILIATION_POLICY.md
└── TEST_ACCEPTANCE_MATRIX.md
```

> هذا **مسار مقترح لـ P1 بعد التأكد من بنية المستودع الفعلية**. لم تُنشأ أي من هذه الملفات في P0.

---

## 13. اختبارات قبول P1 المقترحة

> تُعدّ دون تداول حي، ببيانات اصطناعية وحسابات اختبارية مصرّح بها.

| الاختبار | معيار النجاح |
|---|---|
| إنشاء نسخة شهرية | لكل بطولة منشورة معرّف مستقل. |
| حساب جديد | لا يُعاد استخدام حساب شهر سابق. |
| حساب غير مثبت | لا ينتقل إلى `ACTIVE`. |
| مشاركة مكررة | رفض المشاركة الثانية في النسخة نفسها. |
| شهر جديد | لا تنتقل إليه بيانات حساب الشهر السابق. |
| قواعد جديدة | لا تُعدَّل `Snapshot` الشهر السابق. |
| Drawdown مجهول | لا يدّعي النظام تحقق الامتثال. |
| Timezone مجهولة | لا تُفعّل نافذة البطولة تلقائياً. |
| رمز غير مثبت | لا يُسمح باعتباره رمزاً مسموحاً. |
| تكرار MT5 History | لا ينشئ صفقات مكررة. |
| انقطاع MT5 | استعادة البيانات دون فقد أو ازدواج. |
| نتيجة المزوّد | تُحفظ منفصلة عن تقدير TraderAIG. |
| انتهاء الشهر | أرشفة الحساب مع حفظ سجل الأداء. |
| البطولة غير المنشورة | لا ينشئ النظام حساباً وهمياً. |

### معيار قبول P1 المقترح

- [ ] قواعد November Clash موثقة ومحددة الإصدار.
- [ ] سياسة الحسابات الشهرية موثقة.
- [ ] تأكيد المزوّد بشأن إصدار حساب جديد لكل بطولة لاحقة.
- [ ] عقد البيانات يمر عبر نماذج المشروع القائمة دون تكرار.
- [ ] اختبارات العزل بين الحسابات الشهرية ناجحة.
- [ ] سجل الأدلة يميّز المؤكد والمجهول والمتعارض.
- [ ] تقرير قبول P1 يحفظ النتائج الفعلية.

---

## 14. رسالة الأسئلة المقترحة إلى ForTraders (لم تُرسل)

> **لم تُرسل هذه الرسالة في P0.** لا يُرسل أي شيء إلى المزوّد بلا توجيه صريح لاحق.

```text
Hello ForTraders Support Team,

We are designing an integration with ForTraders monthly trading tournaments for our platform, TraderAIG.

We would appreciate written clarification on the following points:
1. Monthly tournament accounts: Does each participant receive a newly issued, separate MT5 demo account for every monthly tournament they join? Can a participant who joined November Clash register for the following month's tournament using a newly issued account?
2. One-account restriction: Your tournament Help Center states one account per person per tournament, while the Tournament Terms & Conditions refer to a single Tournament account per individual. Please confirm that this restriction applies separately to each tournament instance and does not prohibit participation in subsequent monthly tournaments.
3. Monthly account lifecycle: After a tournament ends, is its MT5 demo account closed, disabled, or retained? Is the account eligible for any subsequent tournament?
4. Maximum Drawdown: For November Clash, how exactly is the 10% maximum drawdown calculated? Is it static or trailing? Is it based on Balance, Equity, or another calculation?
5. Tournament schedule: What timezone applies to the published start and end times, including daylight-saving transitions?
6. Trading costs: How are commission, swap, and other trading costs reflected in the official tournament ranking?
7. Official integration: Do you provide an authorized API, webhook, or another supported method for verifying tournament registration, account identifiers, trading history, and final leaderboard results?
8. Rules versioning: Where can we obtain the authoritative, complete rules for each monthly tournament, including permitted instruments and all disqualification conditions?

Our intended model is one independent MT5 demo account per participant per monthly tournament instance, with no account reuse or transfer of trading history between months.

Thank you for your clarification.

Best regards,
TraderAIG Integration Team
```

---

## 15. أثر التصميم على الأبواب التسعة

| الباب | أثر November Clash / البطولات الشهرية |
|---|---|
| D1 | قواعد Drawdown للبطولة الشهرية وإثبات طريقة حسابها (`FT-NC-009`). |
| D2 | وقت كل نسخة شهرية ومنطقتها الزمنية (`FT-NC-008`). |
| D3 | تكاليف التداول ومعادلة الربح والترتيب (`FT-NC-010`)؛ نتيجتان منفصلتان. |
| D4 | معرّفات MT5 الخارجية للصفقات والمراكز؛ عقد CEX يبقى **منفصلاً**. |
| D5 | منع تكرار التسجيل والربط واستيراد الأحداث. |
| D6 | سجل دائم وعزل بيانات الحسابات الشهرية. |
| D7 | التحقق الحي يبقى **مؤجلاً**. |
| D8 | ميزانية إشعارات دورة كل بطولة. |
| D9 | صلاحيات إدارة البطولة والحسابات والنتائج. |

> توسيع D9: «صلاحيات إدارة البطولات والحسابات والنتائج» — **حُسم 2026-11-20 بـ«لا دور admin، الإبقاء على entitlement/ownership»**؛ انظر `NINE_GATES_ACCEPTANCE_REPORT.md` §17. لا صلاحية ضمنية عبر جسم الطلب.

---

## 16. ترتيب تنفيذ P1 (P1.1 مأذون به؛ الباقي مقترح)

1. **P1.1** توثيق مصادر البطولة والأسئلة المفتوحة — **مأذون به صراحةً وهو ما نُفِّذ في §20**، ويقتصر على `Monthly Clash` و`Wednesday Clash`.
2. **P1.2** فحص `accounts/` و`providers/` وMT5 adapters والنماذج الحالية قبل إنشاء أي ملفات أو جداول جديدة.
3. **P1.3** تحديد كيفية توسيع البنية الموجودة لتمثيل السلسلة والنسخة الشهرية والحساب الجديد.
4. **P1.4** إعداد عقد القواعد والأدلة وربطه بـ Risk Governor.
5. **P1.5** اختبارات عزل الحسابات والمصالحة ومنع التكرار.
6. **P1.6** تقرير قبول P1، مع إبقاء أي معلومة لم يثبتها المزوّد مفتوحة.

**القرار الهندسي الحاكم:** لا نظام حسابات موازٍ لنظام TraderAIG الموجود، ولا تُصبح قواعد ForTraders العامة مركز قرار ثانٍ؛ يُضاف **Tournament Adapter** متخصص، ويبقى **Backend وRisk Governor** مصدر القرار الداخلي الوحيد.

---

## 17. ما لم يحدث في P0 (سجل صريح)

- لم يُعتمد P0، ولم تُبدأ مرحلة P1 ككل؛ **نُفِّذ P1.1 فقط** بصفته مهمة أدلة مأذوناً بها صراحةً (§20).
- لم تُنشأ جداول أو ملفات تنفيذية أو كيانات كود.
- لم يُرسل أي سؤال إلى ForTraders.
- لم يُنشأ حساب MT5 خارجي، ولم يُربط أي حساب.
- لم تُ فعّل نافذة بطولة، ولم تُطبَّق قاعدة drawdown/يوم/تكلفة.
- لم يتغيّر `TRADERAIG_MARKET_EXERCISE_AUTO` أو أي علم حي.
- سجل زمني: لم تُغلق أي باب وقت كتابة هذا القسم. **لاحقاً أُغلق D9 وحده بقرار 2026-11-20** (`NINE_GATES_ACCEPTANCE_REPORT.md` §17)؛ D1–D8 ما زالت مفتوحة.
- لا توجد commits أو pushes.

---

## 18. التحقق من البنية الحالية (فحص P1.2 مُقدَّم في P0 كدليل اكتشاف)

> مسح **قراءةً فقط** لكل من `accounts/` و`providers/` و`execution/mt5_adapter.py` و`persistence/` و`challenge/` و`operations/api.py`. لا شيء من أدناه يُنفَّذ في P0. الغرض: التأكد أن الكيانات المقترحة في §6 هي **توسيع** للنموذج القائم لا نظام موازٍ.

### 18.1 النتيجة الصريحة

- **لا يوجد كيان `Tournament` من الدرجة الأولى في الكود.** البحث في `*.py` عن `TournamentInstance` و`tournament_instance` و`series_key` و`provider_account_id` و`provider_participant_id` → **صفر نتائج**.
- **مسار `docs/providers/fortraders/tournaments/` غير موجود**، بل لا يوجد `docs/providers/` أصلاً. المادة الحالية عن البطولات في `docs/control-room/` (`specs/`, `audits/`, `evidence/`, `gates/`).
- «tournament» اليوم يعني: تصنيف كتالوج مزوّد (`providers/fortraders_catalog.py:48–54`، `program_type = "tournament"`)، ونوع حساب مشغّل (`challenge/operator_defaults.py:25–26`)، وقيمة `program` في `challenge_program_bindings`، وسياسة `ChallengePolicy` بإصدار و`effective_from/until` و**server إلزامي**، و`TournamentStatus` يُحسب عند القراءة (`challenge/live.py:33–117، 194–305`).
- توجد **مقترحات سابقة** بالفعل في `docs/control-room/specs/TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md:114–134` (`persistence/models_tournaments.py`، `repositories_tournaments.py`، `tournaments/instances.py`) و`P3A_FORTRADERS_INTEGRATION_SPEC.md` (`program_instance_id`). يجب **تسوية التداخل معها في P1.3** حتى لا يصبح لدينا مصدران للحقيقة.

### 18.2 المالكون الحاليون الذين يجب توسيعهم (لا إنشاؤهم من جديد)

| المفهوم | المالك الحالي (يُوسَّع هنا) | الدليل |
|---|---|---|
| هوية المزوّد والكتالوج | `external_providers` + `ExternalProviderRepository` + `providers/seed.py:21–61` + `providers/fortraders.py:25–26` | `models_accounts.py:146–214`؛ مصفوفة `SUPPORTED_ACCOUNTS` لا تحتوي `tournament` |
| هوية حساب MT5 ومالكه | `accounts` + `account_identity` + `AccountRegistryRepository.register` + `accounts/isolation.py` | `models_accounts.py:54–143`؛ UNIQUE `(venue, venue_login, venue_server)` عند L112؛ `owner_user_id` |
| بيانات الاعتماد/الاتصال | `account_connections` + vault slot + `CredentialService` | `models_accounts.py:217–269`; `accounts/registry.py` |
| «أي برنامج ينتمي لهذا الـ login؟» | `challenge_program_bindings` + `ChallengeService.bind_program/unbind_program` + `challenge/programs.py::resolve_program` | `models.py:195–231` (UNIQUE `(account_login, server)` L230)؛ `service.py:810–869`؛ `programs.py:100–121، 197–254` |
| قواعد البطولة/الإصدار/النافذة/الدليل | `ChallengePolicyDB` + `ChallengePolicy` + `PolicyRegistry` + `challenge/live.py::TournamentStatus` | `models.py:163–192`؛ `policy.py:300–689`؛ `registry.py:160–194، 240–292`؛ `server` جزء من هوية السياسة (`key` L592–600، `matches_server` L602–622) |
| الأساس/الحالة لكل حساب | `challenge_baselines` + `challenge_states` + `ChallengeService` | `models.py:96–160`؛ `service.py:378–754` |
| التاريخ/الأداء/PnL | `orders`، `deals`، `positions`، `round_trips`، `trade_cycles` + `persist_mt5_deal` | `models_trades.py:86–397`؛ `trade_persistence.py:484–492`؛ `mt5_adapter.py:870–922` (`mt5:{account_scope_id}:{deal_id}`) |
| ملكية المستخدم والصلاحيات | `users` + `IdentityService` | `models.py:25–45`؛ `identity.py:138–178، 220–628` |
| الوصول المدفوع/المنتجات | `Product` + `ProductEntitlement` + `ProductService` | `governance/products.py:50–451`؛ المنتج الوحيد `challenge_basic` مع `grants_trade_permission=False` |
| الإحالة/التحويل والمنح | attribution models/repositories + `ForTradersAffiliateEntitlementService` | `models_attribution.py:25–159`؛ `fortraders_affiliate_entitlements.py:28–311`؛ ينتهي بـ `products.grant` مع `is_authorisation: False` |
| تسجيل المخطط/الهجرة | `persistence/db.py::_register_models` + `_required_schema` + `ensure_schema` | `db.py:114–182، 225–267`؛ أي نموذج جديد **لن يوجد** على محرك التشغيل ما لم يُسجَّل هنا |
| قراءة مرجع ForTraders العام | `providers/fortraders_reference.py:68–96` + `operations/api.py:2574–2591` | للمراجعة الإدارية فقط، قراءة عامة غير مُسنَدة للبطولة |

> قاعدة إضافية: `challenge/service.py:1–6` يصرّح أن طبقة التحدي **لا تفتح حساباً ولا تضع أمراً ولا تملك حالة حساب**؛ لذلك أي تنفيذ يجب أن يبقى داخل `MT5Adapter`/Backend، لا داخل طبقة البطولة.

### 18.3 ما يُعدّ «نظام حسابات موازياً» (ممنوع إنشاؤه في P1.3)

| # | النمط الممنوع | البديل الحالي الواجب استخدامه |
|---|---|---|
| 1 | جدول `tournament_accounts` يحفظ login/server/رصيد بديلاً عن `accounts` | `accounts` + `account_identity` + `challenge_program_bindings` + `external_providers` |
| 2 | جدول هوية مشارك/مستخدم جديد بديلاً عن `users.user_id` | `AccountRecord.owner_user_id` + `IdentityService` |
| 3 | ربط بمعرّف `provider_account_id`/`series_key` جديد بديلاً عن ربط `(account_login, server) → program` | `challenge_program_bindings` (UNIQUE L230) + `bind_program` |
| 4 | بيانات اعتماد/جلسات طرفية خاصة بالبطولة | `account_connections` + vault slot + `CredentialService` |
| 5 | إسقاط MT5 ثانٍ login/server → معرّف محلي | `account_identity` + `AccountRegistry().for_login("mt5", login, server)` (`mt5_adapter.py:162–189`) |
| 6 | تنفيذ أوامر/مراكز خاص بالبطولة | `MT5Adapter` + `risk/governor.py` فقط |
| 7 | تخزين صفقات/PnL خاص بالبطولة | `orders`/`deals`/`positions`/`round_trips`/`trade_cycles` مع UNIQUE `(account_id, venue_*_ref)` |
| 8 | إصدار سياسات/محرك قواعد ثانٍ | `ChallengePolicyDB` + `ChallengePolicy` + `PolicyRegistry`؛ أي حكم drawdown/نافذة/server في مكان ثانٍ = مركز قرار ثانٍ |
| 9 | دفتر منتج/دفع/منح خاص بالبطولة | `ProductService` + attribution/affiliate ledger |
| 10 | تعداد «نوع حساب» ثانٍ | `accounts/onboarding.py:89` (`real/demo/challenge`) + `challenge/operator_defaults.py:25–26` (`challenge/tournament/funded`) + `providers/fortraders.py:25–26` |
| 11 | مسار تسجيل مخطط ثانٍ | `persistence/db.py::_register_models` (225–245) و`_required_schema` (114–182) |

### 18.4 فجوة الربط الكمية (ما لا يوجد اليوم)

- لا عمود `tournament_instance_id` و لا `series_id` و لا `provider_participant_id` في أي نموذج: لا في `accounts`، ولا في `challenge_program_bindings`، ولا في جداول التداول.
- لذلك القيود المقترحة في §6.2 (`UNIQUE (user_id, tournament_instance_id)` إلخ) **لا يمكن تحقيقها اليوم**؛ تحتاج قرار P1.3 حول：**إضافة أعمدة/جداول توسّعية مسجّلة في `persistence/db.py`** مقابل **إعادة استخدام `challenge_program_bindings` بمفتاح `(account_login, server, program)`** مع حفظ النسخة في إصدار السياسة.
- **لا تعديل مباشر لـ `.data/traderaig.db`**؛ أي تغيير مخطط يمر عبر `_required_schema`/الهجرة المعتمدة في D6.
- `tests/conftest.py:136–180` يحذّر أن تسريب صف `challenge_program_bindings` يُبقي حساب الاختبار داخل برنامج لاحق؛ عزل الاختبارات شرط لأي اختبار P1.5.

### 18.5 حكم P0 النهائي على التصميم

الكيانات في §6 **مقبولة كتصميم مقترح** بشرط أن يُعاد صياغتها في P1.3 كـ **امتدادات مرتبطة** بـ `accounts` و`users` و`challenge_program_bindings` و`ChallengePolicy` و`orders/deals`، لا كجداول مستقلة موازية. لا يُعتبر أي منها «موجوداً» أو «مُعتمداً»؛ لا جداول أُنشئت، ولا ملفات P1 أُنشئت، ولا كيان كود أُضيف.

---

## 19. تسوية تداخل المقترحات القديمة (تعديل P0 المطلوب)

> **سبب هذا القسم:** طلب المُعتمِد «تسوية تداخل المقترحات القديمة». الغرض هو **مرجعية واحدة لكل مفهوم** قبل أي اعتماد أو تنفيذ.
> **حدود صارمة:** **لم يُعدّل أي ملف قديم**، ولم يُحذف شيء، ولم تُصحَّح أي بصمة (`checksum`)، ولم يُسجَّل اعتماد، ولم يُبدأ P1. هذا القسم **تسوية وثائقية في P0** فقط.

### 19.1 حصر الملفات القديمة وحكم P0 لكل منها

| الملف | دوره الحالي | حكم P0 بعد التسوية |
|---|---|---|
| `docs/control-room/specs/TOURNAMENT_HUB_PRODUCT_MODEL_SPEC.md` | مقترح نموذج منتج (template/instance/lifecycle/reporting/console). | **مرجع تاريخي للمقترح القديم فقط.** لا يُستخدم كمصدر حقائق عن ForTraders؛ أسماء القوالب والنسخ فيه **توضيحية غير مُسنَدة**. |
| `docs/control-room/specs/P3A_FORTRADERS_INTEGRATION_SPEC.md` | مقترح تكامل P3A بثلاث عائلات وثلاثة قوالب. | **مقترح قديم محكوم بالتوجيه الجديد:** نطاق توجيه المُوجِّه هو **البطولات الشهرية**، ولا يوجد إذن بإضافة Wednesday/Weekend أو عائلة `real`. |
| `docs/control-room/specs/TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md` | خطة S1-D5 المعتمدة كـ «خط-working baseline» في `PROJECT_MAP.md` (row 853). | **مرجع خطة التنفيذ القديمة (غير مُعتمدة للتنفيذ)**. محتواها مطابق تقريباً لنسخة `evidence/`؛ تُترك كما هي. |
| `docs/control-room/evidence/S1-D5_TOURNAMENT_HUB_IMPLEMENTATION_SLICES_RESTART.md` | نسخة إعادة تشغيل من خطة S1-D5. | **نسخة مكرّرة من الخطة نفسها.** تُترك كما هي؛ لا تُعتمد نسخة منها قبل حسم بصمة الـ snapshot (انظر §19.5). |
| `docs/control-room/evidence/S1-D5_TOURNAMENT_HUB_IMPLEMENTATION_SLICES.md` | مسوّدة قديمة. | **موسومة صراحةً «Superseded» داخل نفسها**؛ لا تُستخدم كمرجع حالي. |
| `docs/control-room/evidence/S1-D1_TOURNAMENT_VOCABULARY_MAP.md` | خريطة المفهوم مقابل الكود الحالي. | **مرجع موثوق للحقائق الحالية فقط** (ما يوجد في الكود اليوم). |
| `docs/control-room/evidence/S1-D2_PROVIDER_FAMILY_INTEGRATION_SEAMS.md` | seams عائلة المزوّد. | **مرجع موثوق للحقائق الحالية**؛ يثبت غياب أي مرادف مُسنَد بين `funded`/`real` أو `tournament`/`challenge`. |
| `docs/control-room/evidence/S1-D3_TOURNAMENT_TEMPLATE_INSTANCE_SEAMS.md` | seams القالب/النسخة. | **مرجع موثوق للحقائق الحالية**؛ يثبت عدم وجود نسخة أو قالب من الدرجة الأولى. |
| `docs/control-room/evidence/S1-D4_TOURNAMENT_ACCOUNT_BINDING_SEAMS.md` | seams ربط الحساب. | **مرجع موثوق للحقائق الحالية**؛ يثبت أن الربط الحالي قابل للتبديل ولا يحفظ سجل دورات. |
| `docs/control-room/audits/FORTRADERS_TOURNAMENT_SUBSYSTEM_AUDIT.md` | تدقيق فجوة النظام. | **مرجع تاريخي للتدقيق**؛ «Missing or Not Yet Proven» فيه وصف للحالة وقت كتابته، لا حكم نهائي. |
| `docs/control-room/sprints/P3A_TOURNAMENT_HUB_BACKLOG.md` | backlog مقترح. | **خطة مقترحة قديمة**؛ تُقرأ بعد مرجعية التوجيه الجديد، لا قبلها. |
| `docs/control-room/ledger/blockers.yaml` (`BL-04`) | حاجز «إعادة تحقق فجوة نموذج البطولات». | **ما زال `needs_revalidation`**؛ لا يُغلق بهذا القسم. |

### 19.2 مصفوفة التسوية مفهوماً بمفهوم

> «الحكم في P0» يحدد **أي مرجع يُحتذى به الآن**، لا ما سيُنفَّذ. «مفتوح لـ P1.3» هو قرار هندسي لم يُتخذ.

| المفهوم | التسمية/المقترح القديم | تسمية مدخل P0 | الحكم في P0 | مفتوح لـ P1.3 |
|---|---|---|---|---|
| السلسلة/القالب | `Program Template` مع `monthly_clash`, `wednesday_clash`, `weekend_crypto_clash` (P3A spec) | `TournamentSeries` | الأسماء **توضيحية غير مُسنَدة**؛ S1-D1/D3 يثبتان أنها ليست معرّفات تشغيلية. **تحديث لاحق:** توجيه المُوجِّه أدرج صراحةً Monthly Clash وWednesday Clash في النطاق؛ Weekend Crypto Clash **لم يُذكر** فيبقى غير مؤكد. لا إذن بإضافة قالب جديد. | هل السلسلة تغطي Weekend Crypto Clash؟ |
| النسخة | `Program Instance` / `program_instance_id` (product model, S1-D5) | `TournamentInstance` | **مفهوم واحد باسمين.** الاسم الحاكم في هذا المدخل هو `TournamentInstance` (توجيه المُوجِّه)؛ `program_instance_id` يُسجَّل **كاسم مرادف سابق** للتوافق مع الوثائق القديمة. **لا يُعدّ هذا إنشاء جدول.** | تثبيت الاسم النهائي في العقد. |
| اسم النسخة | `2026-12_december_clash` و`December Clash` (product model §5) | اسم ينشره المزوّد | **الأمثلة القديمة توضيحية فقط.** لا يُفترض تكرار اسم November Clash، ولا يُختار اسم شهر مسبقاً. | مصدر الاسم الرسمي لكل نسخة. |
| المشارك | غائب في المقترحات القديمة (S1-D4: لا سجل مشاركة لكل نسخة) | `TournamentParticipant` | مفهوم **جديد** لا تعارض معه؛ يجب أن يشير إلى `users.user_id` لا إلى هوية موازية. | cardinality وحالة `provider_participant_id`. |
| ربط الحساب | `challenge_program_bindings` بمفتاح `(account_login, server) → program`، قابل للتبديل (S1-D4/D3) | `TournamentAccountBinding` | الربط القديم **هو المالك الحالي** لحكم «أي برنامج يحكم هذا الـ login». الجديد يجب أن يشير إلى `AccountRecord.account_id` **كمرجع** لا كإسقاط ثانٍ لـ login/server. | توسيع مخطط مسجّل مقابل إعادة استخدام الربط القديم (P1.3). |
| القواعد | `ChallengePolicy` + `PolicyRegistry` + `rule_profile_id` | `TournamentRulesSnapshot` | السياسة القديمة **هي المالك الوحيد** للقيم المُسنَدة والإصدارات. الـ Snapshot المقترح هو **تثبيت مرجعي** لإصدار سياسة + دليل مزوّد، **ليس محرك قواعد ثانياً**. | صيغة التثبيت والأسبقية (instance override مقابل template default). |
| دورة الحياة | `scheduled / active / ended / locked / archived` (product model §8) | 13 حالة في §8 من هذا المدخل | **تعارض غير محسوم؛ لا دمج عشوائي.** كلا القائمتين مقترح غير مُعتمد. تُؤخذ من القديم خصائص `ended` (لا يوقف إنفاذ المخاطر) و`locked`/`archived` (لا رجوع)، ومن الجديد حارس «لا `ACTIVE` بلا قواعد/هوية/إثبات تسجيل». | رسم حالة وحيد في P1.3. |
| الأداء/التقارير | لا تقرير لكل نسخة (S1-D1/D3)؛ منع صريح لمخزن PnL موازٍ (S1-D5 slice 6) | `TournamentPerformanceLedger` | الاسم الجديد مقبول **كعرض مشتق/لقطة** فوق `orders/deals/positions/round_trips`؛ **ممنوع** أن يصبح مخزن صفقات أو ربح ثانياً. | المصدر الكنوني للاشتقاق وحقوق القراءة. |
| النتيجة الرسمية | غائبة في المقترحات القديمة | نتيجتان منفصلتان | مفهوم **جديد**؛ `FORTRADERS_CONFIRMED_RESULT` لا يُستبدل بتقدير TraderAIG. | مصدر نتيجة المزوّد (`FT-NC-012`). |
| عائلة الحساب | `real / challenge / tournament` (P3A spec وaudit وbacklog) | MT5 Demo فقط في نطاق البطولة | **تعارض محكوم بالتوجيه:** المقترح القديم غير مُسنَد (S1-D2 يثبت غياب المرادفات). **تحديث لاحق:** توجيه المُوجِّه اعتمد تصنيفاً ثلاثياً `tournament` / `challenge` / `funded` (راجع مستند المنظومة §2) ويثبت أن كل منتجات ForTraders **Demo ممولة افتراضياً**؛ عائلة `real` تبقى **خارج النطاق**. | تأكيد المزوّد؛ قرار منفصل قبل أي رفع إلى `real`. |
| إعادة استخدام الحساب | «لم يُحسم» في S1-D4 وS1-D5 (القرار 4) | **حساب جديد لكل نسخة، بلا إعادة استخدام** | **محسوم داخلياً بتوجيه المُوجِّه.** يُعدّ إجابة عن سؤال S1-D5 المفتوح رقم 4، **لكنه يبقى معلّقاً خارجياً** على `FT-NC-011`. | التأكيد الكتابي من ForTraders. |

### 19.3 تصحيح مهم لتجنّب الإفراط في الحظر

§18.3 يحظر **نظام حسابات موازٍ**. التسوية لا تلغي ذلك، لكنها تُوضّح الحدود حتى لا يُمنع ما هو مسموح:

| مسموح كطبقة تنسيق/تقارير (بعد اعتماد P1.3) | ممنوع كنظام موازٍ |
|---|---|
| سجل نسخة يخزّن `instance_id` ومرجعاً إلى `AccountRecord.account_id` | جدول حسابات يخزّن login/server/رصيد بديلاً عن `accounts` |
| سجل مشاركة يخزّن `user_id` + مرجع النسخة | جدول مستخدم/مشارك بديلاً عن `users`/`IdentityService` |
| تثبيت إصدار سياسة + دليل مزوّد للنسخة | محرك قواعد ثانٍ يقرر السحب/النافذة/الخادم |
| لقطة/عرض مشتق من `orders/deals/positions` | مخزن صفقات أو ربح أو مراكز ثانٍ |
| ربط جديد **يشير** إلى الحساب الكنوني | إسقاط ثانٍ لـ login/server أو اعتمادات/جلسات خاصة بالبطولة |

> الخلاصة: **النسخة والمشاركة طبقة تنسيق**؛ **الحساب والقرار والتنفيذ والتاريخ لها مالك واحد**. أي فصل بينهما في P1.3 يُلغى.

### 19.4 ترتيب المرجعية في P0

1. **حقائق الكود اليوم:** `S1-D1`–`S1-D4` هي المرجع (وهي متوافقة مع مسح §18).
2. **ما تثبت وثائق ForTraders / قرار المُوجِّه:** هذا المدخل (§2–§5) هو المرجع؛ أسماء القوالب والعائلات في المقترحات القديمة ليست حقائق مزوّد.
3. **خطة تنفيذ البطولات القديمة:** `TOURNAMENT_HUB_*` و`P3A_*` هي **خطة مقترحة غير مُعتمدة**؛ تُقرأ كخلفية فقط.
4. **خطة مراحل البوابات التسع:** `NINE_GATES_DEPENDENCIES.md` (P1.1–P1.6) هي المرجع لهذا المسار. المساران **لا يُدمجان**؛ يُربطان في P1.2.
5. **حالة الاعتماد:** `NINE_GATES_ACCEPTANCE_REPORT.md` §9/§10 هي المرجع الوحيد. `BL-04` في `blockers.yaml` ما زال `needs_revalidation`.

### 19.5 مشكلة بصمة الـ snapshot (مُثبَّتة، غير مُصحَّحة)

- ملف `S1-D5_TOURNAMENT_HUB_IMPLEMENTATION_SLICES_RESTART.md` يسجّل أن البصمة المُسجَّلة لملف `TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md` هي `75c10dbd…` وأن «الملف المُعاد بنائه» تبلغ بصمته `9737f30a…`، ويتركهما دون تغيير.
- القياس الفعلي في P0: `TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md` → `6718f8ef4d7f69b78ebebb5efeedb77bd21de02b4669456054d65e336a97709d`؛ نسخة `evidence/..._RESTART.md` → `F130E8B5039AA0C8BEFB333D27590891ABC02FDD733A428A8B5561D6A138B3B8`؛ نسخة `evidence/..._SLICES.md` → `3E0EFDFAAC985DD99E1E431C5702660FD4CE206B51EFC7DFA37CEE923AFACD11`.
- المحتوى النصي لملف `specs/` ونسخة `RESTART` متطابق سطرياً (بفارق 3 بايتات)، وكلتاهما تحملان العنوان «S1-D5 — Tournament Hub implementation slices (restart)». النسخة القديمة موسومة «Superseded» داخلها.
- **الحكم:** تعدد المراجع + تعارض البصمات **عائق توثيقي** يُضاف إلى `BL-04` عند إعادة تحققه؛ **لا يُصلح في P0**، ولا تُحذف نسخة، ولا تُحدَّث بصمة.

### 19.6 ما لم يحدث في هذه التسوية

لم يُعدَّل أي ملف قديم؛ لم تُحذف نسخة مكرّرة؛ لم تُحدَّث بصمة؛ لم يُغلق `BL-04`؛ لم يُسجَّل اعتماد؛ لم يُنتقل إلى P1؛ لم يُنشأ كود أو جدول؛ لم يُرسل سؤال إلى ForTraders. **التسوية وثائقية فقط داخل مدخل P0.**

---

## 20. تنفيذ `P1.1 — Tournament Evidence` (أمر صريح، بطولتان فقط)

> **المرجع الحاكم لهذه المهمة:** `P1_1_FORTRADERS_TOURNAMENT_EVIDENCE_REGISTER.md`. هذا القسم **مؤشر وملخص** فقط؛ لا يُكرِّر السجل ولا يُنشئ مصدراً موازياً.
> **الأمر الذي نُفِّذ:** توجيه 2026-11-20 يقصر P1 على `Monthly Clash` و`Wednesday Clash`، ويأمر بتنفيذ P1.1 ثم التوقف لعرض الأدلة والأسئلة. المُوجِّه نصّ على أنه لم يعدّل المستودع أو التقرير فعلياً؛ كل تحديث هنا من جانب المساعد.

### 20.1 ما أُنجز

- فُحصت مصادر رسمية: صفحة Tournaments، مركز المساعدة، شروط البطولات، ونسخ فعلية من `November Clash` و`December Clash` و`October Clash` وخمس نسخ من `Wednesday Clash`.
- حُفظت الأوقات **كما عُرضت** لكل نسخة، من دون تحويل UTC، لأن المنطقة الزمنية غير منشورة.
- حُفظت بنية الجوائز لكل نسخة؛ تبيّن أن الجداول والجوائز **تختلف بين النسخ**.
- صُنِّف كل ادعاء إلى: ما تثبت وثائق ForTraders / ما يقرره TraderAIG داخلياً / ما يحتاج تأكيد المزوّد.
- بُقيت `drawdown_type` و`calculation_basis` و`daily_drawdown_pct` و`provider_timezone` و`start_at_utc/end_at_utc` و`instruments` و`fee/swap ranking` و`API/Webhook` وسياسة الحساب الخارجي الجديد على `UNKNOWN`.

### 20.2 أبرز النتائج

| البطولة | ما ثبت | ما بقي مجهولاً |
|---|---|---|
| `Monthly Clash` | `$100K`، Max DD `10%`، قواعد عامة (حساب واحد/18+/استراتيجية مفتوحة/منع تحوط صناعي)، نسخ مستقلة بأسماء وجداول وجوائز مختلفة. | نوع DD وطريقة حسابه، المنطقة/DST، قائمة أدوات النسخة، معالجة التكاليف، وصول النتيجة. |
| `Wednesday Clash` | `$10K`، DD `10%`، 24 ساعة، Entry Fee `No`، 3 جوائز challenge في النسخ المفحوصة، ساعات بداية مختلفة بين النسخ (`10:00`/`11:00`). | المنطقة/DST (اختلاف الساعات المعروضة دليل إضافي على عدم كفاية الرقم وحده)، نوع DD، أدوات، تكاليف، API/Webhook. |

### 20.3 نقطة التوقف

انتهى P1.1 عند السجل المذكور. **لا يُنتقل إلى P1.2** قبل مراجعة السجل والأسئلة المفتوحة (`FT-NC-008`–`012` و`FT-NEW-013`–`015`) وصدور توجيه صريح. لم يُرسل أي استفسار للمزوّد، ولم يُنشأ حساب خارجي (وصدر Wednesday مشروط صراحةً)، ولم تُفعّل قاعدة، ولم تتغيّر أعلام التشغيل أو قاعدة البيانات.

### 20.4 مدخل تجاري منفصل لا يغيّر هذه الأدلة

توجيه 2026-11-20 أضاف نموذجي استحقاق (إحالة البطولتين / اشتراك شامل لكل الحسابات المؤهلة بلا حد عددي). سُجِّل في `FORTRADERS_ENTITLEMENT_POLICY_P0_DESIGN_INTAKE.md` كمدخل P0 **غير مُنفَّذ**. **لا يغيّر** نتائج P1.1 ولا قيم `UNKNOWN` ولا بوابة التوقف قبل P1.2؛ ولا يمنح إذناً بإنشاء حساب خارجي أو تفعيل اشتراك أو تداول.
