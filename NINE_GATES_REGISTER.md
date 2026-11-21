# سجل الأبواب التسعة — NINE_GATES_REGISTER

> **المرحلة الحالية:** P0 فقط (Repository and Evidence Audit).
> **القاعدة:** لا يُغلق أي باب لمجرد وجود كود أو وثيقة سابقة. الإغلاق يتطلب:evidence + authorized decision + implementation أو documented non-applicability + passing tests + acceptance record.
> **تغييرات إنتاجية في P0:** لا شيء. هذا الملف وأخواته وثائق اكتشاف فقط.
> **المراجع الأساسية:** `docs/architecture/DECISION_GATES_AND_EXTERNAL_DEPENDENCIES.md` (D1–D9), `ARCHITECTURE_ALIGNMENT_AND_EXECUTION_PLAN.md` (§§12.25–12.41), `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md`, `docs/architecture/EXECUTION_TRUTH_AND_TRADE_SCHEMA.md`.
> **مدخل تصميم جديد في P0:** `FORTRADERS_MONTHLY_TOURNAMENT_P0_DESIGN_INTAKE.md` — توجيه المُوجِّه لتكامل البطولات الشهرية؛ مُثبَّت كمبدأ تصميم، **لا كاعتماد مرحلة ولا كتنفيذ** (انظر §6 أدناه).
> **حالة الاختبار:** أحدث سلسلة كاملة فعلية: `python -m pytest -q` → **3219 passed, 1 warning in 552.10s (0:09:12)**. التحذير الوحيد هو Starlette `anyio.abc.BlockingPortal` (سابق). هذه النتيجة تثبت عدم تراجع السلوك fail-closed، ولا تُستخدم كدليل على إغلاق أي باب.

---

## 1. مفتاح الحالة

| الرمز | المعنى |
|---|---|
| `FAIL_CLOSED_PARTIAL` | السلوك الحالي يمنع الاختراع/الادعاء، لكنه جزئي مقابل الرؤية النهائية. |
| `OPTIONAL_ROLLOUT` | الآلية موجودة وتعمل، لكن فرضها اختياري بانتظار نشر العملاء/المزوّدين. |
| `AWAITING_EXTERNAL_DECISION` | لا يمكن إغلاق الباب بدون مدخل خارجي موثّق أو اعتماد صريح. |
| `CLOSED_BY_DECISION` | أُغلق بقرار حوكمة صريح موثّق؛ لا يعني أن التنفيذ أو الاختبارات أُنجزت. |
| `PROPOSED_AMENDMENT` | تعديل مقترح على باب مغلق؛ يُسجَّل للشفافية ولا يُغيّر الحالة ولا يُنفَّذ بلا قرار صريح. (`D9-R1` — **رُفض 2026-11-20**، انظر §6.12). |

> ثمانية أبواب مفتوحة (D1–D8) وباب واحد مغلق بقرار (D9، 2026-11-20). لا يُترجم إغلاق D9 إلى إذن تنفيذ أو P1.2.

---

## 2. الجدول الملخّص

| Gate | الباب | الحالة | صاحب القرار حسب الوثائق | دليل القرار/المرساة | ما يمنع الإغلاق |
|---|---|---|---|---|---|
| **D1** | سياسة November Clash الرسمية (`drawdown_type` / `instruments.default`) | `AWAITING_EXTERNAL_DECISION` | مالك المصدر الرسمي للبطولة / المشغّل | `DECISION_GATES...md` D1؛ `ARCHITECTURE...md` §§12.33–12.34 | مصدر رسمي خاص بالبطولة؛ القيم الرسمية تبقى `unknown`. |
| **D2** | اتفاقية يوم المزوّد للنوافذ بتاريخ فقط | `AWAITING_EXTERNAL_DECISION` | مزوّد / وثيقة البطولة | `DECISION_GATES...md` D2؛ `TIME_WINDOW_FAIL_CLOSED_HARDENING.md` | تعريف مُسنَد لليوم (توقيت/تحوّل صيفي/rollover). |
| **D3** | إشارة تكلفة الـ fee/swap في الجولة | `AWAITING_EXTERNAL_DECISION` | هندسة/منتج | `DECISION_GATES...md` D3؛ `ARCHITECTURE...md` §12.36 | قرار إشارة معيارية عبر MT5 وCEX والمُطبيع. |
| **D4** | هوية مركز/صفقة CEX الحقيقية | `FAIL_CLOSED_PARTIAL` | طبقة CEX / المزوّد | `DECISION_GATES...md` D4؛ `ARCHITECTURE...md` §12.35 | معرّف مركز ومعرّف صفقة حقيقيان، أو تصميم بديل صريح لا يخترع خصائص. |
| **D5** | فرض `Idempotency-Key` و`X-TAIG-Event` | `OPTIONAL_ROLLOUT` | نشر العملاء/المزوّدين | `DECISION_GATES...md` D5؛ `EVIDENCE_INTAKE_CONTRACTS.md` | تأكيد نشر الرؤوس لدى كل العملاء/المزوّدين + فترة انتقال. |
| **D6** | تصميم البنية التحتية الدائمة | `FAIL_CLOSED_PARTIAL` | هندسة/هجرة/نشر | `DECISION_GATES...md` D6؛ `EXECUTION_TRUTH_AND_TRADE_SCHEMA.md` | مخطط/هجرة معتمدان + نموذج تشغيل متعدد الحسابات + سياسة WAF + محفظة دائمة. |
| **D7** | التحقق الحي الكامل | `AWAITING_EXTERNAL_DECISION` | المشغّل ببيانات اعتماد حقيقية | `DECISION_GATES...md` D7؛ `blockers.yaml`؛ `.env` مقابل `.env.example` | اعتمادات حقيقية + نافذة موافقة + حل BL-01–03؛ تعارض أعلام محلي يلزم توضيح مشغّل. |
| **D8** | ميزانية إشعارات `/alerts/test` | `FAIL_CLOSED_PARTIAL` | العمليات/المنتج | `DECISION_GATES...md` D8؛ `MUTATING_ROUTE_GUARD_AUDIT...md` L44 | سياسة تكلفة/عدد للإشعارات + اختبار مخصص للحد. |
| **D9** | دور إداري ومنح الخطط | `CLOSED_BY_DECISION` (2026-11-20) | حوكمة/منتج | `NINE_GATES_DECISIONS.md` §4؛ `NINE_GATES_ACCEPTANCE_REPORT.md` §17 | **مغلق**: لا دور admin؛ entitlement/ownership مع الفصل الخماسي. `EG-11` تحقق منفصل لا يُوسَّع ضمنياً. |

---

## 3. تفاصيل الأبواب

### D1 — سياسة البطولة الرسمية

- **المرفقات والوحدات:**
  - `challenge/operator_defaults.py`: `DEFAULTS` (L30–42) يحمل `drawdown_type="trailing"` وقائمة أدوات مع `origin="operator"` و`provider_verified=False`؛ `get/update` (L167–263) يفرضان الوسمين دائماً.
  - `challenge/policy.py`: `missing_rules()` (L556–590) يُضيف `drawdown_type` عندما يكون `None`، و`instruments.default` عندما يكون `Restriction.UNKNOWN` بلا allow-list.
  - `challenge/service.py`: مسار `evaluate()` (L997–1005) يُخفّض العنوان إلى PROTECT عند وجود قواعد ناقصة، ويعرض `missing_rules` (L1077).
  - `operations/api.py`: `OPERATOR_UNVERIFIED_SOURCE_MARKER` (L11350)، `_reject_operator_unverified_sources()` (L11353–11376)، `challenge_policy_register()` (L11379–11394)، ورفض ربط الحساب بمصدر غير موثّق (L11029–11061، code `operator_unverified_binding_source`).
  - `TAIG Dash/src/components/pages/ChallengeManager.tsx`: `OPERATOR_MANUAL_MARKER` (L62)، `isOperatorManualSource()` (L63)، ومنطق الـ prefill/الإخفاض (L136، L551–552، L680–693).
- **التنفيذ الموجود فعلياً:**
  - نسخة السياسة الرسمية `2026-11-v3` تُبقي `drawdown_type` و`instruments.default` `unknown`. قيم `trailing`/قائمة الأدوات تعيش فقط في `operator_defaults` موسومة `origin:"operator"` / `provider_verified:false` وتظهر `[operator:unverified]` في الواجهة.
  - كلا سطحَي الإدخال يرفضان مصدراً يُعلن عن نفسه غير موثّق: تسجيل السياسة (400 بعد الصلاحيات) وربط الحساب (400 مُهيكلة). الفحص يمشي على الحقول المتداخلة `source`/`*_source` بما في ذلك القوائم، دون اختراع شكل «مستند مزوّد».
  - `missing_rules()` يمنع ALLOW؛ `/challenge/status` و`/challenge/headroom` يعرضان UNKNOWN. قواعد `fortraders.com/our-rules` الخاصة بالتحدي لا تُطبَّق على البطولة.
  - §12.11 يسجّل أن قائمة forex+crypto الواسعة كانت اختيار مشغّل معترفاً به عبر `operator_mt5_defaults.update(..., account_type='tournament')`، ليست لقطة حية شاملة ولا حقيقة مزوّد؛ المخزن تحت `settings.logging.directory / "operator_mt5_defaults.json"` وليس ملفاً مودعاً.
- **الاختبارات ونتائجها:**
  - `tests/test_challenge_policy.py`: `test_an_unknown_drawdown_basis_does_not_default_to_either_way` (L177)، `test_an_unlisted_symbol_is_not_inferred_from_an_unknown_default` (L480)، `test_a_policy_with_an_unread_instrument_default_is_not_fully_specified` (L546)، `test_no_policy_with_a_missing_rule_ever_reports_itself_complete` (L591).
  - `tests/test_challenge_fail_closed_hardening.py::test_unknown_drawdown_basis_downgrades_the_headline_to_protect` (L119).
  - `tests/test_operations/test_challenge_routes.py::test_operator_unverified_marker_cannot_be_registered_as_provider_evidence` (L1380).
  - `tests/test_operations/test_account_challenge_routes.py::test_binding_source_cannot_be_an_operator_unverified_choice` (L276).
  - `tests/test_operations/test_dashboard_honesty.py::test_operator_unverified_marker_is_a_shared_ui_backend_contract` (L3361)؛ `tests/test_operator_mt5_defaults.py`.
  - نتائج موثّقة: §12.33 → **156 passed, 1 warning**؛ §12.34 → **163 passed, 1 warning**؛ السلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219).
- **الأدلة/الوثائق:** `DECISION_GATES...md` D1؛ `ARCHITECTURE...md` §§11، 12.11، 12.13، 12.33، 12.34، 12.41؛ `CHALLENGE_MT5_SURFACE_PARITY_PLAN.md` L10، L41؛ `TIME_WINDOW_FAIL_CLOSED_HARDENING.md` L28؛ `MUTATING_ROUTE_GUARD_AUDIT...md` L72.
- **القرار الناقص:** مصدر رسمي خاص بـ November Clash يحدّد أساس الـ drawdown ونطاق الأدوات.
- **الجهة صاحبة القرار:** مالك المصدر الرسمي للبطولة / المشغّل (كما ورد في الوثيقة؛ لا اسم شخصي موثّق).
- **التبعيات والمخاطر:** يؤثر على `/challenge/status` و`/challenge/headroom` وتسجيل السياسة وربط الحساب ووسم الواجهة. خطر «غسل» اختيار يدوي إلى حقيقة مزوّد عبر API مباشر أُغلق في §§12.33–12.34؛قبول سلاسل مشغّل عشوائية كـ«مصدر» متروك عمداً دون اختراع شكل مستند.
- **التغيير المقترح بعد الاعتماد:** تسجيل نسخة سياسة موثّقة المصدر، ثم إعادة `tests/test_challenge_policy.py` و`tests/test_challenge_routes.py`.
- **الاختبارات المطلوبة عند الإغلاق:** إثبات أن القيم الرسمية لم تعد `unknown`، وأن `[operator:unverified]` بقي موسوماً كذلك حيث يظهر.

### D2 — اتفاقية يوم المزوّد

- **المرفقات والوحدات:**
  - `challenge/live.py`: `measured_server_utc_offset_hours()` (L402–441)، `day_boundary_offset()` (L444–459)، `server_utc_offset_hours()` للعرض/التوافق (L462–481)، `offset_drift()` (L484–516)، `verdict()` (L519–563؛ `day_offset`/`day_source`/`day_boundary_known`).
  - `challenge/service.py`: `_Baseline.observe()` (L178–219) يُبقي الحقبة السابقة أو يتركها unset عند `None`.
  - `challenge/policy.py`: `server_utc_offset_hours: Optional[float] = None` (L407)، و`missing_rules()` تُضيفه عند معرفة حد الخسارة اليومي وغياب الإزاحة (L568–575).
  - `challenge/headroom.py`: `daily_loss_headroom` يُعيد `is_known=False` عند غياب الإزاحة (L351–359).
  - `challenge/registry.py`: `clock_known` / `resolve_ex` / `_window_open` (L111، L278–290، L309، L341).
  - واجهة: `TAIG Dash/src/components/pages/RiskCenterPage.tsx` (`challengeClockUnknown`/`challengeUnverifiable`)؛ `docs/architecture/TIME_WINDOW_FAIL_CLOSED_HARDENING.md`.
- **التنفيذ الموجود فعلياً:**
  - أولوية `day_boundary_offset()`: إزاحة مسجّلة في السياسة ← قياس حي من الوسيط ← `None`. لا اختراع UTC.
  - `verdict()` يمرّر `Optional` إلى `observe()` وينشر `day_boundary_known` مع `day_boundary_source` = `registered`/`measured`/`unknown`.
  - `server_utc_offset_hours()` يُرجع `0.0` للعرض/التوافق فقط، وليس لمسار الكتابة. الحد اليومي يبقى UNKNOWN والعنوان يُخفّض من ALLOW.
  - نافذة بساعة مجهولة الإزاحة ⇒ `clock_unknown`، لا تُفتح، والدخول مرفوض حتى في مسار `ignore_window=True` الذي يمرّر `clock_known=False`. النافذة المغلقة تُبقي الرقابة فعّالة.
- **الاختبارات ونتائجها:**
  - `tests/test_challenge_day_boundary_persistence.py`: اختبارات L46، L55، L65، L76، L90، L98، L112 (عدم اختراع حقبة UTC، الإبقاء على حقبة معروفة، أولوية registered ثم measured، تقرير `unknown`).
  - `tests/test_challenge_fail_closed_hardening.py` L75، L106؛ `tests/test_challenge_tournament_window.py` L55، L176، L291، L317، L341، L474، L494؛ `tests/test_challenge_policy.py` L1633، L1647، L1746.
  - `tests/test_challenge_live_resolution.py`، `test_challenge_server_offset.py`، `tests/test_operations/test_challenge_durability.py`، `test_dashboard_honesty.py::test_risk_center_clock_unknown_is_not_attributed_to_the_governor` (L2485).
  - نتائج موثّقة: §12.31 → **59 passed, 1 warning**؛ `pytest -k challenge` → **338 passed, 1 warning**؛ السلسلة الكاملة **3209 passed, 1 warning**؛ ملف durability **43 passed** (§12.19).
- **الأدلة/الوثائق:** `DECISION_GATES...md` D2؛ `TIME_WINDOW_FAIL_CLOSED_HARDENING.md`؛ `ARCHITECTURE...md` §§12.13، 12.19، 12.29، 12.31، 12.41.
- **القرار الناقص:** مصدر مُسنَد يحدّد بداية يوم التداول لدى المزوّد (المنطقة الزمنية، التحوّل الصيفي، لحظة الـ rollover).
- **الجهة صاحبة القرار:** مزوّد / وثيقة البطولة.
- **التبعيات والمخاطر:** التسجيل يحمل `{value, source}` لـ `server_utc_offset_hours` (`operations/api.py` L11597–11600، L11760–11761)، والقياس عبر MT5 tick. خطر انحراف الإزاحة مع DST (`offset_drift`)، وبقاء حقبة وهمية بعد إعادة تشغيل أُغلق في الكود؛ إعادة التنفيذ الإنتاجية تتطلب `python -m main` لتحقيق rehydrate.
- **التغيير المقترح بعد الاعتماد:** حفظ الإزاحة المسجّلة من المصدر، ثم تمكين مسار النافذة بتاريخ فقط واختباره.
- **الاختبارات المطلوبة عند الإغلاق:** حكم يومي داخل نافذة بتاريخ فقط مع `day_boundary_known=true` ومصدر مُسنَد، مع اختبار إعادة تشغيل.

### D3 — إشارة تكلفة الـ fee/swap

- **المرفقات والوحدات:**
  - `execution/normalize.py`: `normalize_deal()` (L242–286) يمرّر `fee`/`swap`/`pnl` كما هي؛ `build_round_trip()` (L324–394) يجمع رسوم الطرفين (L360–364) لكنه يأخذ swap طرف واحد فقط (L366–368)، ثم `net = gross - fees - swap` (L369–371)؛ `_outcome()` (L397–402).
  - `tests/test_trade_schema.py`: `test_round_trip_is_net_of_fees` (L605–618)، `test_a_short_round_trip_computes_the_right_sign` (L590)، `test_an_incomplete_exit_yields_no_result` (L621)، `test_cycle_counts_wins_and_losses` (L691) واختبارات rebuild (L985، L1058، L1132، L1192، L1251).
  - مستهلكو النسبة: `research/strategy_lab/validation.py` (L55–67)، `live_feed.py` (L56)، `research_bridge.py` (L630، `registry.promote`)، `learning/performance.py` (L133–134).
- **التنفيذ الموجود فعلياً:**
  - عدم التماثل ما زال في المصدر: collected fees من الطرفين، لكن `entry_swap` إن وُجد وإلا `exit_swap` فقط. قيمة `swap=0.0` عند الدخول في MT5 قيمة حقيقية، فتُهمَل تراكمات الخروج.
  - عمولة MT5 تمرّ سالبة؛ وبسبب `net = gross - fees - swap` تجعل الرسوم السالبة الصافي أعلى. الاختبار `test_round_trip_is_net_of_fees` يُشفّر gross 2.0 وfees −4.0 ⇒ net 6.0.
  - لذلك أي «إصلاح سطر واحد» للـ swap يُحرّك الصافي نحو التفاؤل؛ هذا هو سبب التأجيل الموثّق.
- **الاختبارات ونتائجها:** `tests/test_trade_schema.py` اختبارات الجولة/الدورة وإعادة البناء أعلاه؛ لا يوجد اختبار يفرض الإشارة المعيارية المرغوبة بعد. نتائج موثّقة: §12.10 → **62 passed**، §12.11 → **63 passed**، §12.12 → **68 passed**، §12.13 → **69 passed**؛ المجموعة التنفيذية **101 passed, 1 warning**؛ السلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219) دون تغيير كود D3.
- **الأدلة/الوثائق:** `DECISION_GATES...md` D3؛ `ARCHITECTURE...md` §12.36 (سجل التأجيل الصريح)؛ `execution/normalize.py` docstring L9–18 («no fabricated defaults»).
- **القرار الناقص:** الإشارة المعيارية للرسوم والـ swap عند حدّ المُطبيع عبر MT5 وCEX، مع بيان أثرها على الصافي.
- **الجهة صاحبة القرار:** هندسة/منتج.
- **التبعيات والمخاطر:** تغيير مترابط: المُطبيع + الحساب + اختبارات الجولة/الدورة + منطق نسبة الفوز الذي يغذّي الترقية. صافٍ متفائل ⇒ win-rate/expectancy مضخّمان ⇒ قرارات ترقية منحرفة.
- **التغيير المقترح بعد الاعتماد:** تعديل `normalize.py` والحساب والاختبارات معاً، ثم إعادة `tests/test_trade_schema.py` والسلسلة الكاملة.
- **الاختبارات المطلوبة عند الإغلاق:** اختبار إشارة معيارية صريحة للرسوم/الswap، اختبار أثرها على net/outcome/win_rate، واختبار عدم تغيّر CEX (حقول NULL).

### D4 — هوية مركز/صفقة CEX الحقيقية

- **المرفقات والوحدات:**
  - `execution/cex/gateway.py`: `_persist_venue_fill` (L651–691) يبني المفتاح المشتق `venue_order_ref:kind:cumulative_qty` ويوسمه `cex:<venue>:derived-observation`؛ `_save_durable_position` (L626–649) لا يكتب `venue_position_ref`.
  - `execution/cex/venues.py`: عقد `VenueAdapter.query_order` (L322–324) يُرجع `order_id`/`client_order_id`/الحالة/الكمية التراكمية/السعر فقط، بلا معرّف صفقة لكل تعبئة ولا جلب مركز مفتوح.
  - `operations/cex_engine.py`: `connect()`/`cycle()` لا يستدعيان `rebuild_round_trips_and_cycles`.
  - `execution/trade_persistence.py`: `persist_venue_deal` (L441–481) يسمح بالمفتاح المشتق فقط مع وسم المصدر؛ `rebuild_round_trips_and_cycles` (L198+) موجّه لـ MT5 ويتخطّى المراجع الفارغة.
  - `persistence/models_trades.py` و`persistence/repositories_trades.py`: قيود `(account_id, venue_deal_ref)` وعدم تعيين معرّف مركز.
  - `execution/mt5_adapter.py` L1059–1070: المسار المقارن يعيد بناء الجولات بعد المزامنة.
- **التنفيذ الموجود فعلياً:**
  - تعبئات CEX تُحفظ كـ «ملاحظة مشتقة» حتمية؛ لا يُخترع `fee`/`swap`/`pnl`/`executed_at` (تبقى NULL).
  - مراكز CEX تحصل على UUID نظامي مع `venue_position_ref=NULL`؛ لذلك تتخطّى إعادة البناء كل صفقات CEX.
  - رفض غير `APPROVED`، والمركز غير المرتبط، والمفتاح الفارغ يبقى fail-closed؛ حفظ الصفقة best-effort ولا يكسر التنفيذ.
- **الاختبارات ونتائجها:**
  - `tests/test_trade_schema.py::test_persist_venue_deal_requires_stable_identity_and_keeps_nulls`
  - `::test_cex_observed_fill_persists_only_measured_increments`
  - `::test_persist_position_does_not_invent_a_venue_ticket_for_paper_fills`
  - اختبارات CEX المجاورة: `tests/test_execution/test_cex_gateway.py`، `test_cex_reconciliation.py`، `test_cex_live_engine.py`، `tests/test_operations/test_cex_api.py`.
  - نتائج موثّقة: §12.35 → `test_trade_schema.py` **69 passed**؛ مجموعة تنفيذية **101 passed, 1 warning**؛ السلسلة الكاملة **3214 passed, 1 warning**. لا يوجد اختبار تجميع جولات CEX.
- **الأدلة/الوثائق:** `DECISION_GATES...md` D4؛ `ARCHITECTURE...md` §12.35 والجدول L345؛ `docs/control-room/evidence/S1-A2_CEX_COMPONENT_CLASSIFICATION.md`؛ `S1-B2_VENUE_SYNC_RESPONSIBILITIES.md`؛ `S1-A5_SINGLE_EXECUTION_AUTHORITY_DECISION_2026-11-12.md`.
- **القرار الناقص:** معرّف مركز حقيقي من المنصة ومعرّف لكل تعبئة، أو قرار تصميم بديل صريح لا يخترع خصائص غير معلومة.
- **الجهة صاحبة القرار:** طبقة CEX / المزوّد (لا جهة شخصية أدق موثّقة).
- **التبعيات والمخاطر:** يحتاج سطحadapter جديد في Binance/OKX/Bybit وبيانات اعتماد خاصة؛ بعض أسواق spot ليس لديها مفهوم «معرّف مركز». إعادة البناء مرتبطة أيضاً بـ D3. المفتاح المشتق يستخدم تنسيق float `.10g`، وحفظ الصفقة best-effort.
- **التغيير المقترح بعد الاعتماد:** تمرير المعرّفات الحقيقية في `execution/cex/gateway.py`، ثم تمكين إعادة البناء في `operations/cex_engine.py` واختبارها.
- **الاختبارات المطلوبة عند الإغلاق:** اختبار تجميع جولات CEX بمعرّفات حقيقية، واختبار dedupe بعد المزامنة، واختبار بقاء الحقول غير المعروفة NULL.

### D5 — فرض `Idempotency-Key` و`X-TAIG-Event`

- **المرفقات والوحدات:**
  - `governance/payments.py`: `PaymentService._idem_results/_idem_inflight` (L359–438)، `handle_webhook` (L804–879)، `_production_webhook_event_store` (L988–1014).
  - `operations/api.py`: `EVIDENCE_WEBHOOK_EVENT_HEADER` L65؛ عقد `GET /webhooks` L3440–3468؛ `_payment_idempotency_key` L7909–7922؛ `_payment_idem_replay` L7925–7941؛ `_deliver_webhook` L3962–4034.
  - `persistence/models_accounts.py`: `PaymentWebhookEventRecord` L454–477 و`EvidenceWebhookEventRecord` L480–501.
  - `persistence/repositories_accounts.py`: مستودعات الادعاء L1239–1322.
  - `ft_affiliate/delivery.py` L20–39 و`providers/fortraders_affiliate_entitlements.py` L227–236: عميل يرسل `Idempotency-Key` بالفعل.
- **التنفيذ الموجود فعلياً:**
  - مفاتيح الدفع مقبولة من الرأس أو الجسم واختيارية؛ الادعاء قبل المزوّد، إعادة نتيجة محفوظة، `409` للتزامن، وتحرير المفتاح عند رفض بلا حركة مال.
  - webhook الدفع يتحقق من التوقيع ويادّعي `event.id` في جدول دائم قبل أي منح؛ الفشل يُغلق (409 والشحنة تبقى PENDING).
  - `X-TAIG-Event` اختياري على تسليم موقّع؛ الادعاء دائم قبل bus، والتكرار `duplicate:true, accepted:0`، وتعذّر المتجر 503. بدونه يبقى dedupe حسب content-hash.
- **الاختبارات ونتائجها:**
  - `tests/test_payments/test_payment_hardening.py` (replay durable/atomic/fail-closed، تكرار charge/product، in-flight 409، تحرير المفتاح عند الفشل).
  - `tests/test_operations/test_evidence_bus.py` (إعلان الاختيارية، إعادة تسليم duplicate، ادعاء ذري، فشل المتجر 503).
  - نتائج موثّقة: §12.25 →payment hardening **13 passed** والسلسلة **659 passed**؛ §12.26 →evidence bus **31 passed** والسلسلة **663 passed**.
- **الأدلة/الوثائق:** `DECISION_GATES...md` D5؛ `EVIDENCE_INTAKE_CONTRACTS.md` L42–57؛ `MUTATING_ROUTE_GUARD_AUDIT...md` L31 وL45؛ `ARCHITECTURE...md` §§12.25–12.26.
- **القرار الناقص:** تأكيد أن جميع العملاء والمزوّدين يرسلون الرؤوس، وتحديد فترة انتقال.
- **الجهة صاحبة القرار:** نشر العملاء/المزوّدين (لا فريق/شخص موثّق).
- **التبعيات والمخاطر:** تغيير كاسر قبل النشر؛ دفتر المحفظة وادعاء المفتاح على مستوى الطلب ما زالا محليّين للعملية؛ جداول الادعاء تعتمد على `create_all` لا على SQL migration صريح.
- **التغيير المقترح بعد الاعتماد:** تحويل الرأسين إلى إلزامي مع 400/401 مُهيكلة، وتحديث `GET /webhooks` والعملاء.
- **الاختبارات المطلوبة عند الإغلاق:** رفض الطلب القديم برسالة مُهيكلة، اختبارات التزامن، اختبارات إعادة الإرسال، واختبار بقاء dedupe دائماً.

### D6 — تصميم البنية التحتية الدائمة

- **المرفقات والوحدات:**
  - المواصفة: `docs/architecture/EXECUTION_TRUTH_AND_TRADE_SCHEMA.md` و`ACCOUNT_REGISTRY_AND_STRATEGY_BINDING_MODEL.md`.
  - المخطط/الهجرة: `migrations/postgresql/2026_11_19_trade_execution_truth.sql`، `persistence/models_trades.py`، `persistence/repositories_trades.py`، `persistence/db.py`.
  - مسار الكتابة: `execution/trade_persistence.py`، `execution/mt5_adapter.py`، `scripts/account_worker.py`، `execution/engine.py`، `execution/cex/gateway.py`.
  - المحفظة: `governance/payments.py` — `PaymentService.__init__` يضبط `self._ledger: List[WalletEntry] = []`.
  - النشر/الحافة: `Dockerfile`، `docker-compose.yml`، `main.py`، `operations/api.py`.
- **التنفيذ الموجود فعلياً:**
  - مخطط التداول والنماذج والمستودعات موجودة، والهجرة idempotent، لكن لا دليل على تطبيقها على قاعدة حية.
  - كتابة الحقيقة التنفيذية موصلة جزئياً؛ ليست دورة مغلقة بعد.
  - نموذج تعدد الحسابات وربط الاستراتيجيات موثّق لكن غير معتمد/مُشغَّل بالكامل.
  - دفتر المحفظة **في الذاكرة لعمر العملية**؛ ادعاءات إعادة webhook دائمة، أرصدة المحفظة ليست كذلك.
  - لم يُعثر على سياسة WAF/edge في ملفات النشر المفحوصة. `Dockerfile` يستخدم `uvicorn operations.api:app` مباشرة، بينما §12.19 يبيّن أن الإنتاج يحتاج `main.py` لإعادة تحليل هوية (rehydrate).
- **الاختبارات ونتائجها:**
  - `tests/test_trade_schema.py`: `test_reingesting_a_fill_does_not_duplicate_history`، `test_persist_order_preserves_governed_lineage_and_is_idempotent`، `test_worker_routed_lineage_persists_and_rebuilds_round_trip`، `test_persist_venue_deal_requires_stable_identity_and_keeps_nulls`، `test_cex_observed_fill_persists_only_measured_increments`، `test_paper_execution_persists_governed_lineage_when_account_supplied`، `test_rebuild_is_reproducible_after_restart`.
  - نتائج موثّقة في الخطة: 57/62/63/68/69 passed عبر المراحل، ثم السلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219). اختبارات الدفع لا تجعل دفتر المحفظة دائماً.
- **الأدلة/الوثائق:** `DECISION_GATES...md` D6؛ `ARCHITECTURE...md` §§10، 12.19، 12.40، 12.41؛ الوثيقتان المعماريتان أعلاه؛ ملف الهجرة.
- **القرار الناقص:** اعتماد المخطط والهجرة، ونموذج التشغيل متعدد الحسابات، ومكان ثبات دفتر المحفظة، وسياسة الحدّ عند الحافة.
- **الجهة صاحبة القرار:** هندسة/هجرة/نشر.
- **التبعيات والمخاطر:** وجود المخطط في الكود لا يعني تطبيقه؛ خسارة أرصدة المحفظة عند إعادة التشغيل؛ تشغيل `operations.api:app` قد يفتقد rehydrate؛ غياب WAF ثغرة تحكم خارجية. أي ترحيل بيانات يحتاج نسخاً احتياطياً واستعادة واختبار توافق.
- **التغيير المقترح بعد الاعتماد:** تطبيق الهجرة المعتمدة، ربط المسارات المتبقية، واختبارات lineage/idempotency/إعادة بناء صريحة.
- **الاختبارات المطلوبة عند الإغلاق:** مصالحة بعد إعادة تشغيل، اختبار تعدد العمال، واختبار عدم فقدان الأحداث/الأرصدة.

### D7 — التحقق الحي الكامل

- **المرفقات والوحدات:**
  - الإقلاع/الحياة: `operations/launch.py`، `operations/live_engine.py` (`mt5_live_armed()`)، `operations/api.py` (`/ops/exercise*`).
  - التمرين الصناعي: `operations/market_exercise.py` (`enabled_by_env()`، `cycle()`).
  - بوابات CEX/الدفع: `execution/cex/gateway.py`، `governance/payments.py` (`CEX_LIVE_ALLOWED`، `PAYMENTS_LIVE_ALLOWED`).
  - أدلة/حواجز: `docs/control-room/ledger/blockers.yaml`، `PRODUCTION_READY.md`، `LIVE_REQUIREMENTS.md`، `FINAL_CLOSURE_SUMMARY.md`، `.env`، `.env.example`، `core/config.py`.
- **التنفيذ الموجود فعلياً:**
  - فحص الجاهزية للإقلاع read-only ويتحقق من فرض المصادقة، وتسليح المسار الحي، واتساق البوابات، وأدلة MT5.
  - `mt5_live_armed()` يقرأ `MT5_LIVE_TRADING` عند كل استدعاء.
  - التمرين الصناعي افتراضياً مغلق في `.env.example`، و`cycle()` يُعلن `synthetic_data: True` و`live_authority: False` و`is_authorisation: False` و`trade_authority: "risk/governor.py"`.
  - بوابتا CEX والدفع موجودتان عبر `CEX_LIVE_ALLOWED` و`PAYMENTS_LIVE_ALLOWED`.
- **الاختبارات ونتائجها:** `tests/test_launch.py`، `tests/test_operations/test_market_exercise_auto.py`، `test_launch_routes.py`، `test_mt5_live_arming.py`. تثبت الافتراضي المغلق، والopt-in الصريح، والإخراج الصناعي فقط، وسلوك التسليح. السلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219).
- **الأدلة/الوثائق:** `DECISION_GATES...md` D7؛ `ARCHITECTURE...md` §8؛ `LIVE_REQUIREMENTS.md`؛ `FINAL_CLOSURE_SUMMARY.md`؛ `blockers.yaml` (BL-01: عدم اعتماد حصرية مصدر أوامر MT5، مع حواجز إضافية BL-02/BL-03).
- **تعارض-config حرج (دليل P0 جديد):** `.env` المحلي (مستبعد عبر `.gitignore`، سطر 5) يحمل `MT5_LIVE_TRADING=1` (L31)، `TRADERAIG_AUTONOMOUS_OPS=1` (L32)، و`TRADERAIG_MARKET_EXERCISE_AUTO=1` (L47)، بينما `.env.example` L70 يضبط الأخير `0`. `core/config.py` L16 يحمّل `.env` فعلياً. هذا **تعارض تهيئة محلي خطير وليس دليلاً على تنفيذ صفقات حية ولا على اعتماد حي**؛ اختبارات `tests/conftest.py` L23–32 تُجبر هذه الأعلام على `0` أثناء التشغيل الآلي. لم يُغيّر أي علم في P0.
- **القرار الناقص:** اعتمادات MT5 والدفع وwebhooks حقيقية، ونافذة تشغيل موافق عليها، وحل حواجز `blockers.yaml`، وتأكيد مرور أي تداول بمسار `APPROVED` الحاكم.
- **الجهة صاحبة القرار:** المشغّل ببيانات اعتماد حقيقية.
- **التبعيات والمخاطر:** يعتمد على D1–D6 وD8–D9؛ التعارض أعلاه يضعف الضبط التشغيلي؛ لا محاكاة نجاح حي ولا تشغيل التمرين التلقائي لتغطية الغياب.
- **التغيير المقترح بعد الاعتماد:** read-only → paper → controlled live → reconciliation → operational acceptance.
- **الاختبارات المطلوبة عند الإغلاق:** سجلات مصالحة فعلية، acceptance record موقّع، دليل حل BL-01/BL-02/BL-03، ودليل بقاء fail-closed عند أي غموض.

### D8 — ميزانية إشعارات `/alerts/test`

- **المرفقات والوحدات:** `operations/api.py` L7543–7552 (`@app.post("/alerts/test")`، `send_test_alert`) و`_guard`؛ `docs/architecture/MUTATING_ROUTE_GUARD_AUDIT_AND_PLAN.md` L44؛ `ARCHITECTURE...md` §12.40
- **التنفيذ الموجود فعلياً:** `_guard(Entitlement.CAN_MANAGE_RISK)` قبل أي إرسال. عند غياب إعداد Telegram يُعيد بصدق `sent:false` و`reason:"telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)"`. لا يوجد limiter مخصص للتكلفة/العدد ولا سجل استخدام مستقل.
- **الاختبارات ونتائجها:** لم يُعثر على اختبار مخصص لـ `/alerts/test`؛ الدليل الحالي هو فحص المصدر في تدقيق المسارات §12.40 والسلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219).
- **الأدلة/الوثائق:** `DECISION_GATES...md` D8؛ `MUTATING_ROUTE_GUARD_AUDIT...md` L44؛ `ARCHITECTURE...md` §12.40.
- **القرار الناقص:** سياسة تكلفة/عدد مقبولة للإشعارات.
- **الجهة صاحبة القرار:** العمليات/المنتج.
- **التبعيات والمخاطر:** الـ entitlement يمنع غير المخول لكنه لا يمنع الإرسال المتكرر من مخول؛ تفعيل Telegram بلا ميزانية يعني تكلفة/إزعاج غير محدودين؛ السلوك غير مختبر مباشرة.
- **التغيير المقترح بعد الاعتماد:** limiter بالقيمة المعتمدة، منع الإرسال المكرر، وتسجيل كل عملية.
- **الاختبارات المطلوبة عند الإغلاق:** 429 عند تجاوز الحد، عدم إرسال مكرر، audit لكل محاولة، واختبار المسار غير المُعدّ.

### D9 — دور إداري ومنح الخطط

- **المرفقات والوحدات:** `governance/identity.py` (`Entitlement`، `PLAN_ENTITLEMENTS`، `effective_entitlements()`، تجاوز المالك الأساسي عبر `IDENTITY_PRIMARY_EMAIL`)؛ `governance/products.py` (`CHALLENGE_MANAGEMENT` مع `grants_trade_permission=False`)؛ `operations/api.py` (`POST /users` bootstrap على متجر فارغ ثم جلسة إلزامية، `_own`، `/users/{id}/subscription/activate`، `confirm_downgrade`، session middleware).
- **التنفيذ الموجود فعلياً:** الخطط تُترجم إلى entitlements لـ free/starter/pro/institutional؛ فصل منتج/تداول قائم عبر `CHALLENGE_MANAGEMENT`؛ إنشاء المستخدم bootstrap فقط على متجر فارغ؛ مسارات المستخدم تستخدم `_own`؛ تفعيل الاشتراك يتطلب خطة صريحة وتأكيد downgrade؛ **لا دور admin** في النموذج ولا حقل admin في جسم الطلب؛ قدرة المشغّل المؤسسي مُمثَّلة عبر entitlements لا عبر دور خاص.
- **الاختبارات ونتائجها:** `tests/test_entitlements.py`، `tests/test_governance_identity.py`، `tests/test_operations/test_ownership_isolation.py`، `test_owner_scope.py`، `test_per_tenant_enforcement.py`، `tests/test_offer_routes.py`. تسمية «admin surface» في `test_offer_routes.py` تعني صلاحيات مشغّل مؤسسي، ولا تثبت وجود دور admin. السلسلة الكاملة يومها **3218 passed, 1 warning** (المرجع الحالي 3219).
- **الأدلة/الوثائق:** `DECISION_GATES...md` D9؛ `MUTATING_ROUTE_GUARD_AUDIT...md`؛ `ARCHITECTURE...md` §§12.40–12.41.
- **القرار المُعتمد (2026-11-20):** **الإبقاء صراحةً على نموذج entitlement/ownership؛ لا دور admin.** سُجّل في `NINE_GATES_DECISIONS.md` §4 و`NINE_GATES_ACCEPTANCE_REPORT.md` §17.
- **الجهة صاحبة القرار:** حوكمة/منتج — المُوجِّه (خيار «اعتماد القرارات أولاً»).
- **التبعيات والمخاطر:** المصطلحات قد تُوهم بوجود دور رسمي؛ تجاوز المالك الأساسي (`EG-11`) يبقى تحققاً منفصلاً؛ إضافة دور لاحقاً تتطلب قراراً جديداً deny-by-default معزولاً عن `CAN_TRADE`. لا منح صلاحية إدارية ضمنية عبر جسم الطلب، والفصل عن صلاحية التداول إلزامي.
- **حالة الإغلاق:** documented non-applicability (لا دور جديد)؛ الأدلة والاختبارات السابقة (`3219 passed, 1 warning`) كدليل عدم تراجع. **لا يُترجم الإغلاق إلى تعديل كود أو P1.2.**
- **الاختبارات المطلوبة عند الإغلاق:** deny لغير المخول، allow للمخول، وعدم منح تداول عبر الدور الإداري.

---

## 4. خريطة القرار ← الدليل

| القرار المطلوب | الدليل الحالي | الجهة | حالة الدليل |
|---|---|---|---|
| D1: مصدر رسمي للبطولة (drawdown/أدوات) | `operator_defaults` موسوم `operator` + رفض `[operator:unverified]` في التسجيل/الربط + `missing_rules()` | مالك المصدر الرسمي / المشغّل | كافٍ لإثبات بقاء القيم الرسمية `unknown`؛ غير كافٍ للإغلاق |
| D2: يوم المزوّد (توقيت/DST/rollover) | `day_boundary_offset()` → registered/measured/None + `clock_unknown` + اختبارات day-boundary | مزوّد / وثيقة البطولة | كافٍ لإثبات fail-closed؛ غير كافٍ للإغلاق |
| D3: إشارة fee/swap معيارية | `build_round_trip` يجمع الرسوم ويأخذ swap طرف واحد + اختبار يُشفّر رسوماً سالبة | هندسة/منتج | كافٍ لإثبات عدم الحسم؛ غير كافٍ للإغلاق |
| D4: معرّفات CEX حقيقية أو تصميم بديل صريح | `gateway.py` derived-observation + `venues.py` عقد بلا معرّفات + غياب rebuild في `cex_engine.py` | طبقة CEX / المزوّد | كافٍ لتأكيد presence_of_gap؛ غير كافٍ للإغلاق |
| D5: نشر رؤوس idempotency/event | رؤوس اختيارية + dedupe دائم + عميل واحد يرسل `Idempotency-Key` | نشر العملاء/المزوّدين | كافٍ لتأكيد presence_of_gap؛ غير كافٍ للإغلاق |
| D6: مخطط/هجرة/نموذج تشغيل/محفظة/WAF | ملف الهجرة + نماذج/مستودعات + `_ledger` في الذاكرة + `Dockerfile` يستخدم bare uvicorn | هندسة/هجرة/نشر | كافٍ لإثبات الجزئية؛ غير كافٍ للإغلاق |
| D7: اعتمادات حية ونافذة وحل حواجز | `blockers.yaml` BL-01–03 + بوابات live + تعارض `.env` مع `.env.example` | المشغّل | كافٍ لإثبات عدم الاعتماد؛ غير كافٍ للإغلاق |
| D8: ميزانية إشعارات | `_guard(CAN_MANAGE_RISK)` + رد عدم التهيئة + غياب limiter وغياب اختبار مخصص | العمليات/المنتج | كافٍ لإثبات الجزئية؛ غير كافٍ للإغلاق |
| D9: دور admin أو إبقاء النموذج الحالي | `PLAN_ENTITLEMENTS` + `_own` + غياب أي دور admin في النموذج/الجسم | حوكمة/منتج | كافٍ لوصف الحالة؛ غير كافٍ للإغلاق |

---

## 5. ملاحظات P0

- لا يُعدّ أي باب مغلقاً هنا. كل «تنفيذ موجود» هو أثر fail-closed أو جزئي، وليس قبولاً نهائياً.
- `TRADERAIG_MARKET_EXERCISE_AUTO` في `.env.example` والاختبارات يساوي `0`، لكن `.env` المحلي يساوي `1`؛ لم يُغيّر في P0، ويحتاج توضيحاً من المشغّل ضمن D7. القاعدة السابقة ببقائه `0` ما زالت سارية في السلوك المُختبر.
- لا يُرفع `[operator:unverified]` إلى حقيقة مزوّد، ولا تُ اخترع قواعد drawdown/يوم/رسوم.
- الوثائق المرافقة: `NINE_GATES_DECISIONS.md`, `NINE_GATES_DEPENDENCIES.md`, `NINE_GATES_TEST_MATRIX.md`, `NINE_GATES_ACCEPTANCE_REPORT.md`، ومدخل التصميم `FORTRADERS_MONTHLY_TOURNAMENT_P0_DESIGN_INTAKE.md`.

---

## 6. مدخل تصميم ForTraders الشهرية — أثره على السجل (P0 فقط)

> هذا القسم **يُثبّت التوجيه** ولا يغيّر حالة أي باب. كل الأبواب التسعة ما زالت مفتوحة، وP1 لم يبدأ. التفاصيل الكاملة في `FORTRADERS_MONTHLY_TOURNAMENT_P0_DESIGN_INTAKE.md`.

### 6.1 القراران الحاكموان

1. **November Clash هي المرجع الأول لتكامل ForTraders**: قواعد البطولة الرسمية هي مرجع الأهلية والحدود وتقييم النتائج.
2. **حساب جديد ومستقل لكل شهر**: لكل مستخدم ولكل نسخة شهرية حساب مخصص وسجل تاريخي منفصل لا يُعاد استخدامه.

> نطاق P1 يصبح «تصميم تكامل بطولات شهرية» لا «إضافة نوع حساب». حدود المراحل لا تتغيّر.

### 6.2 سجل الأدلة المرجعي

`FT-NC-001`–`FT-NC-007` موثّقة كالقدر الذي ورد في التوجيه؛ `FT-NC-008` (timezone)، `FT-NC-009` (طريقة DD)، `FT-NC-010` (تكاليف الترتيب)، `FT-NC-011` (حساب جديد للأشهر اللاحقة)، `FT-NC-012` (API/Webhook) **مفتوحة/غير مثبتة**. لا تُرفع أي معلومة إلى «حقيقة مزوّد نهائية» دون رابط وتاريخ اطّلاع.

### 6.3 أثر التوجيه على الأبواب (لا يُغيّر حالتها)

| Gate | الأثر الموثّق في P0 | ما يمنع الإغلاق |
|---|---|---|
| D1 | `max_drawdown_pct=10` مع `drawdown_type/calculation_basis/daily_drawdown_pct = UNKNOWN`؛ لا استيراد trailing/static من FAST/CLASSIC. | `FT-NC-009`؛ لا ادّعاء امتثال بنموذج غير موثّق. |
| D2 | حفظ `provider_start_time/end_time/timezone` و`start_at_utc/end_at_utc` و`timezone_evidence` و`schedule_version`؛ Nov: `2026-11-02 10:00`→`2026-11-30 21:00` بلا منطقة مثبتة. | `FT-NC-008`؛ لا ساعة جهاز/Windows. |
| D3 | أربعة مصادر منفصلة (Deals/Positions/Costs/Official Ranking) ونتيجتان: `TAIG_ESTIMATED_TOURNAMENT_RESULT` و`FORTRADERS_CONFIRMED_RESULT`. | `FT-NC-010`؛ لا إعلان تقديرنا كترتيب رسمي. |
| D4 | معرّفات MT5 الخارجية للصفقات/المراكز مطلوبة لكل نسخة؛ عقد CEX **منفصل** عن نطاق البطولة. | لا rebuild بمعرّفات وهمية؛ لا خلط CEX بسجل MT5. |
| D5 | منع تكرار التسجيل والربط واستيراد الأحداث؛ رأسان اختياريان حتى نشر العملاء/المزوّدين. | `FT-NC-012` لا يمنع dedupe؛ فرض الرؤوس معلّق. |
| D6 | سجل دائم وعزل بيانات الحسابات الشهرية؛ `UNIQUE (user_id, instance)` و`(provider_id, provider_account_id)` مقترحة. | لا جداول أُنشئت؛ لا تعديل مباشر لـ `.data/traderaig.db`؛ قرار P1.3 بين التوسيع وإعادة الاستخدام. |
| D7 | التحقق الحي **مؤجل**؛ لا حساب MT5 خارجي أُنشئ ولا سؤال أُرسل للمزوّد. | كما كان: اعتمادات/نافذة/BL-01–03/تعارض `.env`. |
| D8 | ميزانية إشعارات **دورة كل بطولة** تُضاف إلى نطاق الباب. | لا رقم حد عشوائي. |
| D9 | تُضاف إدارة البطولات والحسابات والنتائج إلى نطاق الصلاحيات. | **حُسم 2026-11-20**: لا دور admin، الإبقاء على entitlement/ownership (§2، §4، و`NINE_GATES_ACCEPTANCE_REPORT.md` §17). |

### 6.4 قيود التوسيع المكتشفة قراءةً فقط (P1.2 مُقدَّم في P0)

- **لا كيان `Tournament` من الدرجة الأولى في الكود**: `TournamentInstance`, `tournament_instance`, `series_key`, `provider_account_id`, `provider_participant_id` → صفر نتائج في `*.py`.
- **مسار `docs/providers/fortraders/tournaments/` غير موجود**؛ توجد مقترحات سابقة في `docs/control-room/specs/` (`TOURNAMENT_HUB_*`, `P3A_FORTRADERS_INTEGRATION_SPEC.md`) يجب تسويتها في P1.3 لتجنّب مصدرَي حقيقة.
- المالكون الحاليون الواجب **توسيعهم**: `accounts`/`account_identity`، `users`/`IdentityService`، `challenge_program_bindings`، `ChallengePolicy`/`PolicyRegistry`، `orders/deals/positions/round_trips`، `external_providers`، `account_connections`، `governance/products.py`.
- **11 نمطاً يُعدّ نظاماً موازياً** (جدول حسابات منفصل، هوية مشارك منفصلة، ربط بـ `series_key` منفصل، اعتمادات خاصة، إسقاط MT5 ثانٍ، تنفيذ أوامر خاص، تخزين صفقات خاص، محرك قواعد ثانٍ، دفتر منتج/دفع خاص، تعداد نوع حساب ثانٍ، مسار تسجيل مخطط ثانٍ) — انظر مدخل التصميم §18.3.
- القيود المقترحة في §6.2 من مدخل التصميم **لا يمكن تحقيقها اليوم**؛ تحتاج قرار P1.3: توسيع مخطط مسجّل في `persistence/db.py::_register_models`/`_required_schema` مقابل إعادة استخدام `(account_login, server) → program` مع إصدار السياسة.
- `challenge/service.py:1–6`: طبقة التحدي لا تفتح حساباً ولا تضع أمراً ولا تملك حالة حساب؛ القرار الداخلي يبقى في Backend وRisk Governor.

### 6.5 سجل «لم يحدث»

لم يُعتمد P0؛ لم يُبدأ P1؛ لم تُنشأ جداول/ملفات تنفيذية/كيانات كود؛ لم يُرسل سؤال إلى ForTraders؛ لم يُنشأ حساب MT5؛ لم تُفعّل نافذة؛ لم تُطبَّق قاعدة drawdown/يوم/تكلفة؛ لم يتغيّر `TRADERAIG_MARKET_EXERCISE_AUTO`. **هذا سجل زمني لمرحلة التوسيع؛ لاحقاً أُغلق D9 وحده بقرار (§6.9 و§6.11)، وD1–D8 ما زالت مفتوحة.**

### 6.6 تسوية تداخل المقترحات القديمة (تعديل P0)

بناءً على طلب المُعتمِد، أُضيفت تسوية وثائقية في `FORTRADERS_MONTHLY_TOURNAMENT_P0_DESIGN_INTAKE.md` §19: مرجعية واحدة لكل مفهوم، وحصر لملفات `docs/control-room/` القديمة، ومصفوفتا تعارض/حكم، وتوضيح الفرق بين «طبقة تنسيق مسموحة» و«نظام حسابات موازٍ ممنوع». **لم يُعدَّل أي ملف قديم، ولم تُحدَّث أي بصمة، ولم يُغلق `BL-04`.** التعارضات غير المحسومة (الاسم النهائي، دورة الحياة، عائلة الحساب، بصمة الـ snapshot) مُحالة إلى P1.3 ولا تُعدّ قرارات اعتماد.

### 6.7 توسيع نطاق P1 — منظومة منتجات ForTraders (تعديل P0 إضافي)

وصل توجيه ثانٍ يوسّع النطاق من المسابقات الشهرية إلى **ثلاث فئات**: مسابقات (`Monthly Clash` + `Wednesday Clash`)، وتحديات تؤدي إلى تمويل (`FAST`، `FAST STATIC`، `CLASSIC`، `PAY AFTER PASS`)، وتمويل مباشر (`INSTANT`، `INSTANT PRO`). ثُبّت في `FORTRADERS_PRODUCT_ECOSYSTEM_P0_DESIGN_INTAKE.md` وهو **المرجع الحاكم للتصنيف والنطاق**. **لا يغيّر حالة أي باب، ولا يُفعّل أي قاعدة مالية/تداولية، ولا يُعدّ اعتماداً.** الأرقام المُبلَّغة (أهداف، سحوبات، حصص أرباح، سقف `$300K`) مدخل تصميم غير مُسنَد؛ `Provider Demo Funded` يبقى مميزاً عن `Real Trading Account`. `FT-NC-008`–`012` ما زالت مفتوحة.

**تضييق لاحق للنطاق (2026-11-20):** توجيه أحدث حصر P1 الحالي في البطولتين `Monthly Clash` و`Wednesday Clash` وأجّل منتجات التحدي/التمويل. لا يُغيّر حالات الأبواب ولا يُلغي مدخل المنظومة. صرّح بتنفيذ `P1.1` فقط؛ السجل الحاكم في `P1_1_FORTRADERS_TOURNAMENT_EVIDENCE_REGISTER.md`، والمؤشر في مدخل التصميم §20 وتقرير القبول §13. `FT-NC-008`–`012` ما زالت مفتوحة.

### 6.8 سياسة استحقاقات إدارة الحسابات (تعديل P0 إضافي)

توجيه تجاري جديد يُثبّت نموذجين: **الإحالة** تمنح إدارة البطولتين فقط، و**الاشتراك المدفوع** يمنح إدارة كل حسابات MT5 وCEX المؤهلة بلا حد عددي افتراضي (إجابة المُوجِّه: «نعم جميع الحسابات مؤهلة بلا حد عددي»). المرجع الحاكم: `FORTRADERS_ENTITLEMENT_POLICY_P0_DESIGN_INTAKE.md`. **لا يغيّر حالة أي باب.**

| Gate | الأثر كمدخل تصميم | ما يمنع الإغلاق |
|---|---|---|
| D5 | ضابط منع تكرار الإحالة يستند إلى dedupe القائم `(provider_id, external_registration_id)` ومنح من الكتالوج عبر `products.grant`. | الرأسان ما زالا اختياريين؛ `FT-NC-012`. |
| D6 | أي نموذج استحقاق/انتهاء جديد يمر عبر `persistence/db.py::_register_models`/`_required_schema`. | لا جدول ولا هجرة ولا تعديل مباشر لـ `.data/traderaig.db`. |
| D9 | يضيف قيود «الإحالة للبطولتين فقط»، «الاشتراك لكل الحسابات المؤهلة»، «الفصل عن التداول»، و«بقاء إحالة سارية بعد انتهاء الاشتراك». | القيود مُعتمدة تصميمياً، والباب **أُغلق 2026-11-20** بـ«لا دور admin»؛ لا صلاحية ضمنية عبر جسم الطلب. |
| D1–D4, D7, D8 | لا أثر مادي على قواعد البطولة، التوقيت، النتيجة، هوية CEX، التحقق الحي أو ميزانية الإشعارات. | كما كان في §§3 و6.3. |

> لم يُنشأ منتج أو entitlement أو جدول أو واجهة أو دفع؛ لم يُعتمد P1.2.

### 6.9 حوكمة الاستحقاقات — أثر مُعتمد على D9

توجيه Entitlement Governance أضاف أربع قرارات تأسيسية؛ المرجع `ENTITLEMENT_GOVERNANCE_AND_D9_DECISION.md`. في 2026-11-20 صدر اعتماد صريح للقرارات الأربعة، فأُغلق D9 وحده.

| الباب | الأثر المُعتمد | الحالة |
|---|---|---|
| D9 | الإبقاء على entitlement/ownership ورفض دور `admin`؛ فصل `Identity` / `Ownership` / `Entitlement` / `Authorization` / `Risk Governor`. | **مُغلق 2026-11-20** — `NINE_GATES_DECISIONS.md` §4، `NINE_GATES_ACCEPTANCE_REPORT.md` §17. `EG-11` تحقق منفصل. |
| D5, D6 | dedupe واستقلال الدورة يؤثران على منع التكرار ومكان الحالة، دون إنشاء جداول الآن. | كما كانت؛ لا تغيير مخطط، لا P1.2. |
| D1–D4, D7, D8 | لا أثر مادي مباشر. | مفتوحة كما كانت. |

> إغلاق D9 **لا** يُجيز تعديل كود أو قاعدة بيانات أو P1.2. انظر §6.11.

### 6.10 Institutional Operating Blueprint — لا أثر على حالات الأبواب

توجيه شامل بعنوان «الصورة الشاملة لمشروع TraderAIG من الألف إلى الياء» سُجّل في `TRADERAIG_INSTITUTIONAL_OPERATING_BLUEPRINT.md`. هو **تصور مستهدف وتوصية معمارية**؛ صرّح المُوجِّه بأن الصور والروابط **تصور بصري**، وأن المكونات ليست بالضرورة منفذة أو مختبرة.

| الباب/المجال | الأثر |
|---|---|
| D1–D9 | Blueprint نفسه **لا يغيّر حالة**. D9 أُغلق لاحقاً بقرار مستقل (§6.9 و§6.11)، لا بسبب Blueprint. |
| P1 | لا توسيع؛ البطولتان فقط، P1.1 منفّذ، P1.2–P1.6 غير مُصرَّح بها. |
| Entitlement Governance | Blueprint يُحيل إلى `ENTITLEMENT_GOVERNANCE_AND_D9_DECISION.md` كمرجع؛ القرارات اعتُمدت بقرار منفصل، وD9 أُغلق بذلك القرار لا بـ Blueprint. |
| Reality Audit / خارطة P0–P8 | مقترحة وغير مُنفَّذة؛ لا تُبدأ دون إذن صريح. |

> القاعدة الحاكمة المقترحة: لا بناء مكوّن جديد قبل معرفة وجود بديل، ولا إعلان اكتمال بلا دليل قابل لإعادة التحقق. هذه قاعدة تصميم، لا باب مُغلق.

### 6.11 إغلاق D9 رسمياً — سجل مختصر (2026-11-20)

| العنصر | القيد |
|---|---|
| القرار | لا دور `admin`؛ الإبقاء على entitlement/ownership مع الفصل إلى خمس طبقات. |
| الجهة/التاريخ | المُوجِّه — خيار «اعتماد القرارات أولاً»، 2026-11-20. |
| مسار الإغلاق | `CLOSED_BY_DECISION` — documented non-applicability (لا دور جديد يُنفَّذ). |
| الأدلة | `governance/identity.py` (`PLAN_ENTITLEMENTS`)، `governance/products.py` (`grants_trade_permission=False`)، `operations/api.py` (`_own` / `_guard`). |
| الاختبارات | `3219 passed, 1 warning` كدليل عدم تراجع؛ لا اختبارات جديدة لهذا القرار. |
| السجل | `NINE_GATES_DECISIONS.md` §4؛ `NINE_GATES_ACCEPTANCE_REPORT.md` §9 و§17؛ `ENTITLEMENT_GOVERNANCE_AND_D9_DECISION.md` §6.3 و§10. |
| التحفّظ | `EG-11` (`IDENTITY_PRIMARY_EMAIL`) تحقق منفصل؛ أي دور لاحق يحتاج قراراً جديداً deny-by-default معزولاً عن `CAN_TRADE`. |
| ما لا يترتب على الإغلاق | لا كود، لا جدول، لا هجرة، لا واجهة، لا اشتراك، لا علم حي، لا P1.2، لا Reality Audit. |

> الحالة الإجمالية: **D1–D8 مفتوحة، D9 مغلقة بقرار.** صدر إذن منفصل بـ P1.2 / Reality Audit كفحص قراءةً فقط (2026-11-20، `NINE_GATES_ACCEPTANCE_REPORT.md` §18)؛ اكتمل الفحص في `P1_2_ARCHITECTURE_AND_REALITY_AUDIT.md`؛ لا يُغيّر حالة أي باب ولا يُجيز تنفيذاً.

### 6.12 `D9-R1` — تعديل مقترح **مرفوض** (لا يُغيّر الحالة)

| العنصر | القيد |
|---|---|
| التعديل | `ADMIN_COMMERCIAL_ENTITLEMENT_EXEMPTION`: استثناء Admin من الاستحقاقات التجارية + `Full Admin Access`، مقابل قرار D9 «لا دور admin». |
| الحسم (2026-11-20) | **رُفض** — المُوجِّه اختار «أبقِ D9 مغلقاً». التوجيه يُثبت كتصور مستهدف ثلاثي المسارات **تصميماً فقط**. |
| `AD-03` (حُسم معه) | **إدارة فقط** — الاستثناء لا يشمل ملكية الحسابات؛ لا نقل سجل ملكية ولا إعادة تعريف `AccountRecord.owner_user_id` (`persistence/models_accounts.py:96`). |
| أثر الحالة | **D9 يبقى `CLOSED_BY_DECISION`** كما في §6.11؛ لا يُعاد فتحه، لا يُستبدل، لا دور تقني، لا تنفيذ. |
| ما زال مطلوباً | إذن تنفيذ منفصل فقط (كود/جداول/واجهة/دفع) بعد مراجعة `P1_3_DESIGN_DECISIONS.md` (`DD-P1.3-12`) و`P1_2_ARCHITECTURE_AND_REALITY_AUDIT.md`. إذن P1.3 كان تصميمياً فقط، وقد أُنجز في `NINE_GATES_ACCEPTANCE_REPORT.md` §20. |
| ثوابت لا تُمسّ | مصادقة/تدقيق/حماية بيانات إلزامية؛ Risk Governor وقواعد المنصة/البطولة إلزامية؛ لا `is_admin=true` من العميل؛ لا نظام entitlement موازٍ. |
| فحص مرتبط | `P1_2_ARCHITECTURE_AND_REALITY_AUDIT.md` §§4 (`EG-06`, `EG-09`, `EG-11`) و5.1؛ `AD-05` ربط البريد `UNKNOWN`. |
