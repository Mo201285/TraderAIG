# مصفوفة اختبارات الأبواب التسعة — NINE_GATES_TEST_MATRIX

> **المرحلة:** P0. هذه مصفوفة اكتشاف وتخطيط، ليست سجل إغلاق.
> **آخر سلسلة كاملة فعلية:** `python -m pytest -q` → **3219 passed, 1 warning in 552.10s (0:09:12)**. التحذير الوحيد هو `anyio.abc.BlockingPortal` من Starlette (سابق).
> **تنبيه:** النتائج أدناه منسوبة من الخطة الرئيسية وملفات المسح، ولم تُعَد كلها داخل P0؛ السلسلة الكاملة أعلاه هي المرجع الحالي.

---

## 1. المصفوفة

| Gate | الاختبارات الموجودة | نتيجة موثّقة | ما ينقص للإغلاق | المرحلة |
|---|---|---|---|---|
| **D1** | `tests/test_challenge_policy.py` (L177، L480، L546، L591)؛ `test_challenge_fail_closed_hardening.py` L119؛ `test_operations/test_challenge_routes.py` L1380؛ `test_operations/test_account_challenge_routes.py` L276؛ `test_operations/test_dashboard_honesty.py` L3361؛ `test_operator_mt5_defaults.py` | §12.33 156 passed؛ §12.34 163 passed؛ السلسلة 3219 passed | اختبار يثبت تسجيل سياسة بمصدر رسمي ويُخرج القيم من `unknown`؛ اختبار بقاء وسم المشغّل منفصلاً | P1 |
| **D2** | `tests/test_challenge_day_boundary_persistence.py` (L46، L55، L65، L76، L90، L98، L112)؛ `test_challenge_fail_closed_hardening.py` L75/L106؛ `test_challenge_tournament_window.py` L55/L176/L291/L317/L341/L474/L494؛ `test_challenge_policy.py` L1633/L1647/L1746؛ `test_challenge_durability.py`؛ `test_dashboard_honesty.py` L2485 | §12.31 59 passed؛ `-k challenge` 338 passed؛ durability 43 passed؛ السلسلة 3219 passed | اختبار نافذة بتاريخ فقط بإزاحة مُسنَدة مع `day_boundary_known=true` واختبار إعادة تشغيل | P1 |
| **D3** | `tests/test_trade_schema.py::test_round_trip_is_net_of_fees` (L605)، `test_a_short_round_trip_computes_the_right_sign` (L590)، `test_an_incomplete_exit_yields_no_result` (L621)، `test_cycle_counts_wins_and_losses` (L691)، rebuild tests L985/L1058/L1132/L1192/L1251 | §§12.10–12.13: 62/63/68/69 passed؛ السلسلة 3219 passed | اختبار الإشارة المعيارية الجديدة، أثرها على `net`/`outcome`/`win_rate`، وعدم تغيّر CEX NULL | P1 |
| **D4** | `tests/test_trade_schema.py::test_persist_venue_deal_requires_stable_identity_and_keeps_nulls` (L1361)، `::test_cex_observed_fill_persists_only_measured_increments` (L1407)، `::test_persist_position_does_not_invent_a_venue_ticket_for_paper_fills` (L926)؛ `tests/test_execution/test_cex_gateway.py` (12)، `test_cex_reconciliation.py` (6)، `test_cex_live_engine.py` (12)، `tests/test_operations/test_cex_api.py` (5) | §12.35 `test_trade_schema.py` 69 passed؛ مجموعة تنفيذية 101 passed؛ السلسلة 3219 passed | اختبار تجميع جولات CEX بمعرّفات حقيقية، dedupe بعد المزامنة، وبقاء الحقول غير المعروفة NULL | P2 |
| **D5** | `tests/test_payments/test_payment_hardening.py` (replay durable/atomic/fail-closed، تكرار charge/product، in-flight 409، تحرير المفتاح)؛ `tests/test_operations/test_evidence_bus.py` (إعلان اختياري، duplicate، ادعاء ذري، 503 عند فشل المتجر)؛ `test_fortraders_affiliate_entitlements.py`؛ `test_ft_affiliate/test_delivery_and_provision.py` | §12.25 payment hardening 13 passed / السلسلة 659؛ §12.26 evidence bus 31 / السلسلة 663؛ السلسلة الحالية 3219 passed | اختبار رفض الطلب القديم برسالة مُهيكلة، التزامن، إعادة الإرسال، وdedupe دائم عبر العاملين | P2 |
| **D6** | `tests/test_trade_schema.py`: reingest dedupe، lineage idempotent، worker-routed rebuild، venue deal identity، observed fills، paper lineage، rebuild after restart | مراحل 57/62/63/68/69 passed؛ السلسلة 3219 passed | اختبار تطبيق الهجرة المعتمدة، مصالحة بعد إعادة تشغيل، تعدد عمال، عدم فقدان أحداث/أرصدة المحفظة | P3 |
| **D7** | `tests/test_launch.py`، `test_operations/test_market_exercise_auto.py`، `test_launch_routes.py`، `test_mt5_live_arming.py` | السلسلة 3219 passed | سجلات read-only/paper/controlled-live/reconciliation فعلية، acceptance موقّع، دليل حل BL-01–03، دليل بقاء fail-closed | P5 |
| **D8** | **لا يوجد اختبار مخصص لـ `/alerts/test`**؛ الدليل هو فحص المصدر §12.40 | السلسلة 3219 passed | اختبار الـ guard، no-op عند غياب Telegram، 429 عند تجاوز الحد المعتمد، عدم إرسال مكرر، وaudit | P4 |
| **D9** | `tests/test_entitlements.py`، `test_governance_identity.py`، `test_operations/test_ownership_isolation.py`، `test_owner_scope.py`، `test_per_tenant_enforcement.py`، `test_offer_routes.py` | السلسلة 3219 passed | **أُغلق 2026-11-20** بالمسار الثاني: acceptance يوثّق «لا دور إداري» في `NINE_GATES_ACCEPTANCE_REPORT.md` §17؛ لا اختبارات جديدة. أي دور لاحق يحتاج قراراً واختبارات deny/allow منفصلة. **`D9-R1` (استثناء Admin) رُفض 2026-11-20 (§19) — D9 يبقى مغلقاً؛ لا اختبارات جديدة ولا تغيير حالة.** | مغلق بقرار |

---

## 2. ملاحظات منهجية

- الاختبارات الموجودة تثبت **السلوك الحالي fail-closed**، ولا تثبت إغلاق الباب. مثال: اختبار `test_round_trip_is_net_of_fees` يُشفّر الرسوم السالبة الحالية، لا الإشارة المعيارية المرغوبة.
- D8 هو أخف باب من حيث التغطية المباشرة؛ لا اختبار.route مخصص.
- D7 لا يمكن تغطيته باختبارات آلية فقط؛ يحتاج سجلات تشغيل حية واعتماد مشغّل.
- `tests/conftest.py` L23–32 يُجبر أعلام الخلفية على `0`؛ لذلك نتائج الاختبارات لا تثبت أن بيئة `.env` المحلية آمنة.
- لا تُستخدم نتيجة السلسلة الكاملة كدليل على أن أي باب مغلق؛ بل كدليل على أن الحالية fail-closed لم تتراجع.

---

## 3. خطة الاختبارات المطلوبة حسب المرحلة

| المرحلة | اختبارات إلزامية قبل الانتقال |
|---|---|
| P1 | سياسة مصدرها رسمي + يوم مزوّد مُسنَد + إشارة تكلفة معيارية مع اختبارات net/win-rate. |
| P2 | معرّفات CEX حقيقية/build، رؤوس إلزامية مع توافق/تزامن/إعادة إرسال. |
| P3 | هجرة ومصالحة/تعدد عمال/محفظة دائمة. **D9 أُغلق بقرار منفصل «لا دور إداري»؛ لا ينتظر اختبارات deny/allow.** |
| P4 | حد إشعارات معتمد + 429 + منع تكرار + audit. |
| P5 | read-only → paper → controlled live → reconciliation → acceptance. |

---

## 4. اختبارات قبول P1 — تكامل البطولات الشهرية (مقترحة، لم تُنفَّذ)

> المصدر: توجيه المُوجِّه داخل P0، مُثبَّت في `FORTRADERS_MONTHLY_TOURNAMENT_P0_DESIGN_INTAKE.md` §13.
> **كلها اختبارات مقترحة** تُعدّ ببيانات اصطناعية وحسابات اختبارية مصرّح بها، **دون تداول حي**. لا اختبار من هذه القائمة موجود اليوم، ولا يُحتسب ضمن الـ3219 passed.
> بوابات الأدلة: `FT-NC-008/009/010/011/012` تمنع **التفعيل** لا **كتابة الاختبار**.

| # | الاختبار المقترح | معيار النجاح | Gate |
|---|---|---|---|
| 1 | إنشاء نسخة شهرية | لكل بطولة منشورة معرّف مستقل. | D6 |
| 2 | حساب جديد | لا يُعاد استخدام حساب شهر سابق. | D6 |
| 3 | حساب غير مثبت | لا ينتقل إلى `ACTIVE`. | D5/D6 |
| 4 | مشاركة مكررة | رفض المشاركة الثانية في النسخة نفسها. | D5 |
| 5 | شهر جديد | لا تنتقل إليه بيانات حساب الشهر السابق. | D6 |
| 6 | قواعد جديدة | لا تُعدَّل `Snapshot` الشهر السابق. | D1/D6 |
| 7 | Drawdown مجهول | لا يدّعي النظام تحقق الامتثال. | D1 |
| 8 | Timezone مجهولة | لا تُفعّل نافذة البطولة تلقائياً. | D2 |
| 9 | رمز غير مثبت | لا يُسمح باعتباره رمزاً مسموحاً. | D1 |
| 10 | تكرار MT5 History | لا ينشئ صفقات مكررة. | D5/D6 |
| 11 | انقطاع MT5 | استعادة البيانات دون فقد أو ازدواج. | D6 |
| 12 | نتيجة المزوّد | تُحفظ منفصلة عن تقدير TraderAIG. | D3 |
| 13 | انتهاء الشهر | أرشفة الحساب مع حفظ سجل الأداء. | D6 |
| 14 | البطولة غير المنشورة | لا ينشئ النظام حساباً وهمياً. | D6 |

### 4.1 ملاحظات تنفيذية لهذه الاختبارات

- يجب أن تمرّ عبر **نماذج المشروع القائمة** (`accounts`، `challenge_program_bindings`، `ChallengePolicy`، `orders/deals`) لا عبر جداول موازية؛ انظر مدخل التصميم §18.2–18.3.
- `tests/conftest.py:136–180` يُظهر أن تسريب `challenge_program_bindings` يلوّث الاختبارات اللاحقة؛ عزل الحالة شرط لهذه المجموعة.
- معيار قبول P1 كامل (سبعة بنود، منها تأكيد ForTraders الكتابي) في مدخل التصميم §13 — **لم يتحقق أي بند منها في P0**.

---

## 5. ما لا يُحتسب دليلاً

- القائمة في §4 هي **خطة** لا نتائج؛ لا تُستخدم كدليل إغلاق لأي باب.
- السلسلة 3219 passed تثبت أن السلوك fail-closed الحالي لم يتراجع، ولا تشمل أي اختبار بطولة شهرية.
- D7 لا يُغطّى بهذه الاختبارات؛ يبقى محتاجاً إلى اعتماد مشغّل وسجلات حية فعلية.

---

## 6. أثر توسيع نطاق المنظومة على المصفوفة (مقترح، لم ينفَّذ)

> وصل توجيه يوسّع النطاق إلى ثلاث فئات؛ ثُبّت في `FORTRADERS_PRODUCT_ECOSYSTEM_P0_DESIGN_INTAKE.md`. **لا اختبار من أدناه موجود اليوم**، ولا يُحتسب ضمن الـ3219 passed.

| المجال الجديد | الاختبار المقترح | معيار النجاح |
|---|---|---|
| فئات المنتجات | فصل `tournament` / `challenge` / `funded` | لا دمج في نوع حساب واحد؛ لا وراثة قواعد بين المنتجات. |
| `Master` | انتقال التحدّي إلى `Master` | يحفظ هوية المنتج الأصلي ونسخة قواعده؛ لا انتقال مزدوج. |
| سقف التخصيص | `$300K` على `Master`/`Instant Master` | لا يُطبَّق على حسابات التحدّي ولا على المسابقات؛ لا قاعدة منع عامة للتعدد. |
| الإصدارات القديمة | فصل حسابات ما قبل تحديث القواعد | لا تُخلط بحسابات المنتجات الجديدة؛ لا تطبيق قاعدة بأثر رجعي. |
| الأسعار | `ProviderOfferSnapshot` | لا سعر ثابت في الكود؛ كل لقطة تحمل `captured_at`. |
| `Demo Funded` | تمييز عن `Real Trading Account` | لا تحويل تلقائي إلى رصيد محفظة أو إذن تداول حقيقي. |

> معيار P1 المقترح في مدخل المنظومة §8 **لم يتحقق أي بند منه**. لا تُعدّ هذه القائمة دليل إغلاق باب.

### 6.1 تضييق نطاق P1 وتأثيره على المصفوفة

توجيه لاحق (2026-11-20) يقصر P1 الحالي على `Monthly Clash` و`Wednesday Clash` ويؤجل منتجات التحدي/التمويل. لذلك تُقرأ اختبارات §4 و§6 كـ **خطة غير منفذة**، وتُضاف لها لاحقاً في P1.5 حالات Wednesday المستقلة ومنع إعادة استخدام الحساب بين الشهرية والأربعاء. **لم يُنفَّذ أي اختبار جديد**؛ P1.1 أدلة فقط، انظر `P1_1_FORTRADERS_TOURNAMENT_EVIDENCE_REGISTER.md`، ومدخل التصميم §20، وتقرير القبول §13.

### 6.2 سياسة الاستحقاقات — اختبارات مقترحة لم تُنفَّذ

| الحالة | الاختبار المقترح | معيار النجاح |
|---|---|---|
| نطاق الإحالة | منح عبر إحالة مؤهلة | البطولتان فقط؛ لا امتداد إلى حسابات MT5/CEX أخرى. |
| نطاق الاشتراك | تفعيل اشتراك مدفوع | يشمل الحسابات المؤهلة الحالية والمستقبلية بلا سقف عددي، وفق دعم المنصة ونوع الحساب. |
| فصل التداول | محاولة منح إذن تداول عبر أي استحقاق | تُرفض؛ `grants_trade_permission=False`؛ Risk Governor هو سلطة التنفيذ. |
| انتهاء الاشتراك | انتهاء اشتراك أثناء مسابقة مُستحقة بالإحالة | تبقى إحالة المسابقة سارية حتى نهاية نسختها. |
| تكرار الإحالة | إعادة إرسال حدث التسجيل/رابط الإحالة | استحقاق واحد، نتيجة `duplicate`، بلا أثر جانبي مكرر. |
| الحدود الخارجية | محاولة تجاوز Risk Governor أو حدود الحساب أو سياسة الوسيط بالاشتراك | تُرفض؛ لا مركز قرار ثانٍ. |

> لم يُنفَّذ أي اختبار من هذا الجدول؛ لا يُحتسب ضمن الـ3219 passed. المرجع: `FORTRADERS_ENTITLEMENT_POLICY_P0_DESIGN_INTAKE.md` §§5–9.
