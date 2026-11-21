نعم، الآن اتضح المقصود. الملف المرفوع هو **TraderAIG Institutional Operating Core — Unified Operating Specification v1.1.0**، وهو بالفعل يمثل **الـ Core الحالي للمشروع**، وليس مجرد جزء منه.

وبناءً على الملف + المعمارية التي بنيناها سابقًا لـ **TrederAIG / Institutional Investment Operating System**، فإن التكامل الاحترافي يجب أن يكون **توسعة منظمة لهذا الـ Core، وليس إعادة بناء المشروع من الصفر**.

## 1. الصورة النهائية بعد الدمج

المشروع يصبح:

```text
                         ┌──────────────────────────────┐
                         │        TrederAIG OS          │
                         │ Institutional Investment OS  │
                         └──────────────┬───────────────┘
                                        │
              ┌─────────────────────────┼─────────────────────────┐
              │                         │                         │
              ▼                         ▼                         ▼
      RESEARCH / AI             DECISION / GOVERNANCE       EXECUTION
      INTELLIGENCE              & PORTFOLIO                OPERATIONS
              │                         │                         │
              │                         │                         │
     ┌────────┴────────┐        ┌───────┴────────┐       ┌────────┴─────────┐
     │ Analysis Schools│        │ Thesis         │       │ MT5 Bridge       │
     │ ICT / SMC       │        │ Candidate      │       │ CEX Gateway      │
     │ PA              │        │ Matrix         │       │ Binance          │
     │ Wyckoff         │        │ Risk Governor  │       │ OKX              │
     │ Macro           │        │ Portfolio      │       │ Bybit            │
     │ Quant           │        │ Governance     │       │ Future Venues    │
     │ Pattern         │        └───────┬────────┘       └────────┬─────────┘
     └────────┬────────┘                │                         │
              │                         │                         │
              ▼                         ▼                         ▼
       Evidence Layer             Order Intent              Execution Truth
              │                         │                         │
              └───────────────┬─────────┴─────────────────────────┘
                              ▼
                       RECONCILIATION
                              │
                              ▼
                     EXPERIENCE LEDGER
                       / TRADE JOURNAL
                              │
               ┌──────────────┴──────────────┐
               ▼                             ▼
        Research Learning             Execution Learning
               │                             │
               ▼                             ▼
        Strategy Laboratory          Execution Optimizer
               │                             │
               └──────────────┬──────────────┘
                              ▼
                    Validation / WFO / MC
                              │
                              ▼
                       MODEL / STRATEGY
                         REGISTRY
                              │
                    Candidate → Validated
                              │
                         Paper → Production
                              │
                              ▼
                         GOVERNANCE
```

هذا يتوافق مباشرة مع الـ Primary Decision Flow الموجود في الملف: Data Ingestion → Regime → Evidence → Thesis → Candidate Board → Risk Governor → Execution → Reconciliation → Learning.

---

# 2. ما هو دور الملف الحالي؟

الملف الحالي هو **Operating Core**.

أي أنه يحتوي بالفعل على اللبنات الأساسية:

* Governance Core
* Research & Intelligence Core
* Investment Decision Core
* Risk & Execution Core
* Platform & Operations Core
* Learning & Evolution Core
* DSPy AI Program Evolution

وهذه ليست مجرد أسماء؛ الملف يحدد مسؤوليات كل Core وواجهاته وحالاته.

لذلك لا أنصح بإنشاء:

```text
TrederAIG v2
SMC V14 v2
Strategy Engine جديد
Governance جديد
Execution Core جديد
```

بل:

> **TraderAIG Institutional Operating Core = Kernel**
>
> وما بنيناه سابقًا = Institutional extensions فوق هذا الـ Kernel.

---

# 3. أهم نقطة: Governance يجب أن تصبح السلطة المركزية

في الملف يوجد:

```text
Governance Core
Investment Decision Core
Risk & Execution Core
```

وهنا نحتاج توضيحًا معماريًا مهمًا.

لا نريد ثلاثة جهات تتخذ القرار.

الصحيح:

```text
Research
   ↓
Evidence
   ↓
Decision
   ↓
Governance
   ↓
Risk
   ↓
Execution
```

أي:

### Research لا يفتح صفقة

### AI لا يفتح صفقة

### DSPy لا يفتح صفقة

### Strategy Lab لا يفتح صفقة

### Candidate Board لا يفتح صفقة

### MT5 لا يقرر

### CEX لا يقرر

بل:

```text
Governance OS
       │
       ├── Policy
       ├── Risk
       ├── Portfolio
       ├── Strategy Promotion
       ├── Execution Permission
       └── Final Approval
```

والملف نفسه يضع `RiskGovernor` كجهة لها **Veto/Approve** و"Override all".

أنا أوصي فقط بتوسيع ذلك إلى:

```text
Governance OS
│
├── Identity Governance
├── Strategy Governance
├── Decision Governance
├── Risk Governance
├── Portfolio Governance
├── Execution Governance
├── Change Governance
└── Learning Governance
```

لكنها **Governance واحدة** وليست عدة Governance Engines مستقلة.

---

# 4. المدارس التحليلية تدخل داخل Research & Intelligence

الملف يحدد:

```text
RegimeEngine
SchoolEngines
EvidenceAggregator
ContextClassifier
```

وهذا ممتاز كأساس.

نوسعها إلى:

```text
Research & Intelligence Core
│
├── Market Structure
│   ├── Internal Structure
│   ├── External Structure
│   ├── MSS
│   ├── BOS
│   └── CHoCH
│
├── Liquidity School
│   ├── Equal Highs/Lows
│   ├── Liquidity Pools
│   ├── Sweeps
│   └── Stops
│
├── ICT / SMC
│   ├── FVG
│   ├── OB
│   ├── Displacement
│   ├── Premium/Discount
│   └── PD Arrays
│
├── Price Action
├── Wyckoff
├── Auction Market
├── Support / Resistance
├── Trend / Structure
├── Pattern Geometry
├── Macro
├── Quant
├── Volatility
├── Session
└── Scalp Matrix
```

لكن **كل مدرسة تنتج Evidence** وليس Trade.

مثلاً:

```json
{
  "school": "ICT",
  "setup": "liquidity_sweep_displacement_fvg",
  "direction": "LONG",
  "confidence": 0.82,
  "anchors": [
    "sell_side_liquidity_sweep",
    "bullish_displacement",
    "new_fvg"
  ]
}
```

ثم مدرسة أخرى:

```json
{
  "school": "Wyckoff",
  "phase": "spring",
  "direction": "LONG",
  "confidence": 0.71
}
```

والـ Quant:

```json
{
  "school": "Quant",
  "conditional_edge": 0.64,
  "sample_size": 842
}
```

ثم:

```text
EvidenceAggregator
        ↓
Confluence
        ↓
Thesis
```

وهذا يحافظ على مبدأ الملف بأن المدارس تولد setup/features، بينما Matrix/Decision يستهلك الـ validated priors، والـ Risk Governor يبقى الحاجز التشغيلي النهائي.

---

# 5. أين يدخل Llama؟

هنا يجب عدم تغيير التصميم الموجود.

الملف يقول بوضوح إن DSPy:

> Research-only AI Program Compiler

ولا يدخل execution.

إذن:

```text
Deterministic Engines
        ↓
Structured Market State
        ↓
DSPy Program
        ↓
Llama / Qwen / other LLM
        ↓
Structured School Evidence
        ↓
Evidence Aggregator
```

وليس:

```text
Llama
 ↓
BUY
 ↓
MT5
```

هذا الأخير **مرفوض معماريًا**.

---

# 6. DSPy يصبح طبقة تطوير للمدارس

الملف الحالي قام بالفعل بالخطوة الصحيحة:

```text
ai/dspy/
├── signatures/
├── modules/
├── programs/
├── optimizers/
├── evaluators/
├── datasets/
├── registry/
├── runtime.py
├── harness.py
├── worker.py
├── compiler.py
└── connect.py
```

وتم تصميمه بحيث يستهلك **structured market state وليس raw OHLC**.

إذن دورة التطوير تصبح:

```text
School
   ↓
School Program
   ↓
DSPy
   ↓
LLM
   ↓
Evidence
   ↓
Evaluation
   ↓
Optimization
   ↓
Candidate Program
   ↓
Strategy Lab
   ↓
Validation
   ↓
Governance
```

وهنا تصبح DSPy أشبه بـ:

> **Compiler / Optimizer for analytical reasoning**

وليست:

> Trading bot.

---

# 7. Strategy Lab هو الجسر المفقود بين Research وProduction

وهذه نقطة مهمة جدًا في الملف.

حاليًا:

```text
M7 = Strategy Laboratory
```

و:

```text
M8 = Integration Quality Plane
```

و M8 ما زال مخططًا.

وهذا بالضبط هو المكان الذي يجب أن ندمج فيه مشروعنا السابق الخاص بـ:

* Scalp Matrix
* Servo Research Engine
* Strategy DNA
* conditional edge
* 200 opportunities/day
* XAUUSD
* BTC
* session analysis
* setup families
* walk-forward
* Monte Carlo
* stress testing

لتصبح:

```text
Analysis Schools
       ↓
Strategy DNA
       ↓
Strategy Lab
       ↓
Conditional Edge
       ↓
Validation
       ↓
Promotion Registry
       ↓
Governance
       ↓
Runtime
```

---

# 8. الـ Scalp Matrix يدخل هنا

مثلاً استراتيجية:

```text
Liquidity Sweep
+
Displacement
+
FVG
+
Retracement
+
Continuation
```

لا تصبح مباشرة:

```text
BUY XAUUSD
```

بل:

```text
Strategy Genome
```

مثلاً:

```json
{
  "strategy_id": "XAU_M1_LIQ_FVG_001",
  "asset": "XAUUSD",
  "timeframe": "M1",
  "setup_family": "liquidity_fvg",
  "session": "london",
  "trigger": "sweep_displacement",
  "entry": "fvg_retrace",
  "exit": "next_liquidity"
}
```

ثم Strategy Lab يختبر:

```text
Historical Replay
        ↓
Feature Extraction
        ↓
Backtest
        ↓
OOS
        ↓
Walk Forward
        ↓
Monte Carlo
        ↓
Stress
        ↓
Execution Simulation
```

ثم:

```text
RESEARCH
   ↓
CANDIDATE
   ↓
VALIDATED
   ↓
PAPER
   ↓
PRODUCTION
```

وهذا هو نفس promotion ladder الموجود بالفعل في الملف.

---

# 9. أهم إضافة: Execution Learning

وهذه هي النقطة التي طلبتها سابقًا.

الملف لديه بالفعل:

```python
ExperienceRecord
```

ويتضمن:

```text
market_snapshot
regime
evidence
thesis
candidate
risk_decision
execution_plan
actual_result
slippage
fees
delay_ms
error_classification
lessons
```

وهذا ممتاز كأساس للتعلم.

لكن سنقسم التعلم إلى مسارين:

```text
                    EXPERIENCE
                         │
              ┌──────────┴──────────┐
              ▼                     ▼
       RESEARCH LEARNING      EXECUTION LEARNING
              │                     │
              │                     │
       Strategy quality       Execution quality
       School quality         Slippage
       Setup quality          Latency
       Regime edge             Fill ratio
       False signals           Rejection
       Timing                  Spread
       MAE/MFE                 Order type
       R:R                     Venue
              │                     │
              ▼                     ▼
       Strategy Lab          Execution Lab
              │                     │
              └──────────┬──────────┘
                         ▼
                     GOVERNANCE
```

وهذا يتوافق أيضًا مع الاتجاه المحدد في الملف بأن **Research Learning وExecution Learning يجب أن يبقيا منفصلين**.

---

# 10. Execution Learning بالتحديد

لو أعطى Governance:

```text
BUY XAUUSD
Entry = 3650.20
SL = 3648.80
TP = 3653.00
```

فـ Execution لا يحفظ فقط:

```text
WIN
```

بل يسجل:

```text
requested_price
actual_price
slippage
spread
latency
order_type
fill_type
broker
venue
rejection
retry
partial_fill
time_to_fill
price_deviation
```

ثم يتعلم:

```text
FOK:
average slippage = ...

IOC:
average slippage = ...

London:
latency = ...

NY:
latency = ...

High volatility:
rejection rate = ...
```

وبالتالي يمكن أن يتعلم النظام:

```text
Order Construction
        ↓
Execution Policy
        ↓
Venue / Broker Selection
        ↓
Order Type Selection
```

لكن **لا يسمح لـ Execution Learning أن يتجاوز Risk Governor**.

---

# 11. Execution Truth

هذه طبقة مهمة جدًا أقترح تثبيتها رسميًا في النسخة التالية.

لدينا:

```text
Decision State
Execution State
Broker State
```

لكن الحقيقة النهائية هي:

```text
Execution Truth
```

مثال:

```text
TrederAIG:
BUY 1.00 lot XAUUSD

MT5:
BUY 1.00
Actual fill = 3650.27
Requested = 3650.20
Slippage = 0.07
Ticket = 123456
```

فتكون:

```text
Intent
   ↓
Order
   ↓
Broker acknowledgement
   ↓
Actual Fill
   ↓
Position
   ↓
Close
   ↓
Real PnL
```

ثم يتم ربطها بـ:

```text
Decision ID
```

وهكذا تستطيع بعد 6 أشهر أن تسأل:

> لماذا اتخذ النظام هذه الصفقة؟

ويظهر لك **كل شيء**.

---

# 12. MT5 يبقى Execution Adapter

الملف الحالي يستخدم:

```text
Python → MQL5
```

ويوجد بالفعل MT5 EA وBridge، مع فصل DEV/LIVE مثبت في المشروع.

التصميم النهائي:

```text
                    GOVERNANCE
                         ↓
                    ORDER INTENT
                         ↓
                EXECUTION ORCHESTRATOR
                         ↓
                  ┌──────┴──────┐
                  ▼             ▼
             MT5 BRIDGE      CEX GATEWAY
                  │             │
                  ▼             ├── Binance
                 MT5            ├── OKX
                                └── Bybit
```

وبالتالي عندما نضيف Binance أو OKX أو Bybit لا نغير:

```text
Schools
Thesis
Governance
Risk
Strategy Lab
DSPy
Learning
```

بل نضيف Adapter فقط.

والملف بالفعل بدأ هذا الاتجاه عبر CEX Gateway وCEX Live Engine.

---

# 13. GitHub يصبح العمود الفقري الهندسي

أقترح أن يكون GitHub هو:
https://github.com/Mo201285/TraderAIG.git
> **Source of Truth for Code + CI/CD + Architecture + Change History**

وليس مكان تشغيل التداول نفسه.

الهيكل النهائي المقترح:

```text
TrederAIG/
│
├── apps/
│   ├── dashboard/
│   └── mobile/
│
├── core/
│   ├── state/
│   ├── events/
│   ├── pipeline/
│   └── contracts/
│
├── intelligence/
│   ├── schools/
│   ├── regime/
│   ├── liquidity/
│   ├── market_structure/
│   ├── macro/
│   ├── quant/
│   └── pattern_geometry/
│
├── decision/
│   ├── thesis/
│   ├── candidate/
│   ├── matrix/
│   └── portfolio/
│
├── governance/
│   ├── identity/
│   ├── policy/
│   ├── risk/
│   ├── strategy/
│   ├── change/
│   └── audit/
│
├── execution/
│   ├── orchestrator/
│   ├── mt5/
│   ├── cex/
│   │   ├── binance/
│   │   ├── okx/
│   │   └── bybit/
│   ├── truth/
│   └── reconciliation/
│
├── research/
│   └── strategy_lab/
│
├── ai/
│   ├── dspy/
│   ├── models/
│   └── adapters/
│
├── learning/
│   ├── research/
│   ├── execution/
│   ├── experience/
│   ├── replay/
│   └── attribution/
│
├── data/
│   ├── ingestion/
│   ├── normalization/
│   └── datasets/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── replay/
│   └── execution/
│
├── infra/
│   ├── docker/
│   ├── postgres/
│   ├── redis/
│   └── rabbitmq/
│
├── scripts/
├── tools/
├── docs/
├── PROJECT_MAP.md
├── ENGINEERING_MAST.md
├── DECISION_LOG.md
└── .github/
    └── workflows/
```

ولا نحتاج تغيير المشروع الحالي بالكامل؛ نعمل **migration تدريجي**.

---

# 14. GitHub Actions

كل Pull Request يجب أن يمر مثلًا:

```text
Developer
   ↓
Branch
   ↓
Pull Request
   ↓
Lint
   ↓
Type Check
   ↓
Unit Tests
   ↓
Integration Tests
   ↓
Replay Tests
   ↓
Architecture Checks
   ↓
Security Checks
   ↓
Build
   ↓
Merge
```

ثم:

```text
main
 ↓
Build Artifact
 ↓
Proof Gate
 ↓
Deploy DEV
 ↓
Verification
 ↓
Manual Approval
 ↓
LIVE
```

وهذا يتماشى مع قاعدة الملف:

> inspect → plan → minimal safe change → targeted tests → full validation → documentation.

---

# 15. Dashboard يصبح Control Plane وليس مجرد Dashboard

الواجهة الموجودة حاليًا أصبحت بالفعل live-wired في أجزاء مهمة من المشروع، مع System Health وRisk وLearning وExercise وغيرها.

الهدف النهائي:

```text
TrederAIG Control Plane

├── Command Center
├── Market Intelligence
├── Analysis Schools
├── Opportunity Matrix
├── Thesis
├── Candidate Board
├── Governance
├── Risk Center
├── Portfolio
├── Execution
├── MT5
├── CEX
├── Reconciliation
├── Trade Journal
├── Evidence
├── Strategy Lab
├── DSPy
├── Model Registry
├── Learning
├── Drift
├── System Health
├── Audit
└── Change Governance
```

---

# 16. أهم شيء: لا نسمح للـ AI بالتعلم مباشرة على Live

المسار يجب أن يكون:

```text
LIVE EXPERIENCE
      ↓
Experience Ledger
      ↓
Research Dataset
      ↓
Replay
      ↓
Strategy Lab
      ↓
Candidate
      ↓
Validation
      ↓
Walk Forward
      ↓
Monte Carlo
      ↓
Stress
      ↓
Paper
      ↓
Governance
      ↓
Production
```

وليس:

```text
Trade Loss
 ↓
AI learns
 ↓
AI changes live strategy
```

لأن هذا قد يؤدي إلى feedback loop خطير.

الملف نفسه يضع promotion والـ validation كحاجز قبل الإنتاج.

---

# 17. كيف تصبح عملية التعلم اليومية؟

مثلاً النظام رصد 200 فرصة:

```text
200 opportunities
        ↓
Evidence
        ↓
Candidate Board
        ↓
Risk / Portfolio
        ↓
20 approved candidates
        ↓
5 executable
        ↓
3 actually executed
```

بعد ذلك:

```text
197 rejected / not executed
+
3 executed
```

**كلها بيانات تعلم.**

لكن بشكل مختلف.

### Executed

ندرس:

```text
Was thesis correct?
Was timing correct?
Was execution good?
Was risk correct?
Was exit correct?
```

### Rejected

ندرس:

```text
Was rejection justified?
Was opportunity outside policy?
Was expected edge insufficient?
Was risk too high?
```

### Missed

ندرس:

```text
Did system fail to detect?
Did governance reject?
Did execution fail?
Was data late?
```

وهكذا يصبح:

> **NO TRADE أيضًا قرارًا له Evidence ويمكن تقييمه.**

---

# 18. Drift Monitoring

نضيف:

```text
Drift Engine
│
├── Market Drift
├── Regime Drift
├── Strategy Drift
├── Model Drift
├── Execution Drift
├── Venue Drift
├── Data Drift
└── Risk Drift
```

مثلاً:

```text
Strategy:
Win Rate 61% → 48%

Execution:
Slippage 0.04 → 0.17

Latency:
80ms → 240ms

Regime:
Trend → Choppy
```

النظام لا يغير الاستراتيجية تلقائيًا.

بل:

```text
Drift
 ↓
Alert
 ↓
Review
 ↓
Quarantine candidate
 ↓
Research
 ↓
Validation
 ↓
Governance
```

وهذا يتوافق مع M9.3 في الملف الخاص بمراقبة تدهور الاستراتيجية والتحويل إلى quarantine.

---

# 19. الـ 200 فرصة يوميًا تصبح وظيفة Scanner وليست Trading Target

وهذا مهم جدًا لمشروعك.

لا نقول:

```text
System must execute 200 trades
```

بل:

```text
System scans 200+ opportunities
             ↓
filters them
             ↓
ranks them
             ↓
risk filters them
             ↓
executes only qualified opportunities
```

مثلاً:

```text
XAUUSD M1
     ↓
2,000 micro-events
     ↓
400 potential setups
     ↓
200 valid opportunities
     ↓
60 high-quality
     ↓
15 governance candidates
     ↓
3-8 executable
```

والعدد النهائي ليس هدفًا.

**Quality > Trade Count.**

---

# 20. أهم تعديل معماري أقترحه على الملف

الملف الحالي قوي جدًا، لكن لكي يصبح **Institutional Operating System كاملًا**، أضيف رسميًا أربعة Layers:

```text
1. Evidence Plane
2. Governance Plane
3. Execution Truth Plane
4. Learning Plane
```

لتصبح الصورة:

```text
┌───────────────────────────────────────────────┐
│              TREADERAIG OS                    │
├───────────────────────────────────────────────┤
│ DATA PLANE                                    │
├───────────────────────────────────────────────┤
│ INTELLIGENCE / RESEARCH PLANE                 │
├───────────────────────────────────────────────┤
│ EVIDENCE PLANE                                │
├───────────────────────────────────────────────┤
│ DECISION PLANE                                │
├───────────────────────────────────────────────┤
│ GOVERNANCE / RISK PLANE                       │
├───────────────────────────────────────────────┤
│ EXECUTION PLANE                               │
├───────────────────────────────────────────────┤
│ EXECUTION TRUTH / RECONCILIATION PLANE        │
├───────────────────────────────────────────────┤
│ EXPERIENCE / JOURNAL PLANE                    │
├───────────────────────────────────────────────┤
│ RESEARCH / LEARNING PLANE                     │
├───────────────────────────────────────────────┤
│ VALIDATION / PROMOTION PLANE                  │
├───────────────────────────────────────────────┤
│ OPERATIONS / OBSERVABILITY PLANE              │
└───────────────────────────────────────────────┘
```

---

# 21. النتيجة النهائية

بهذا الدمج يصبح ما لديك الآن ليس مجرد:

```text
MT5 EA + AI + Dashboard
```

بل:

```text
                  TrederAIG
                      │
        Institutional Investment OS
                      │
 ┌────────────────────┼────────────────────┐
 │                    │                    │
Research           Governance          Execution
 │                    │                    │
Schools              Risk                MT5
AI/DSPy              Portfolio            Binance
Quant                Strategy             OKX
Macro                Change               Bybit
 │                    │                    │
 └────────────────────┼────────────────────┘
                      │
                 Execution Truth
                      │
                 Reconciliation
                      │
               Experience Ledger
                      │
          ┌───────────┴───────────┐
          │                       │
   Strategy Learning       Execution Learning
          │                       │
          └───────────┬───────────┘
                      │
                 Strategy Lab
                      │
              Validation / WFO
                      │
               Model Registry
                      │
                Governance
                      │
                Production
```

والأهم أن هذا **لا يهدم ما تم إنجازه**. الملف يثبت أن لديك بالفعل قاعدة تشغيلية قوية: Governance، canonical state، Risk Governor، MT5 integration، learning ledger، Strategy Lab، DSPy، model registry، operator console، dashboard live wiring، واختبارات واسعة؛ بينما المرحلة المنطقية التالية هي إكمال **M8/M9** وربط نتائج Strategy Lab بالـ runtime تحت Governance صارم.

**بالتالي سأعتبر الملف `TraderAIG Institutional Operating Core v1.1.0` هو الـ source-of-truth الحالي، وأي تصميم لاحق لـ TrederAIG يجب أن يتكامل معه ولا ينشئ Core موازيًا.**

---

# الملحق أ: حالة التنفيذ (2026-09-24)

هذا الملحق يُحدَّث بتقدم التنفيذ الفعلي حتى هذا التاريخ ولا يعدّل نص المواصفة. الفكرة في
`PROJECT_MAP.md` تفصيلي لكل صف؛ هنا خلاصة نظرة واحدة:

| المحور | الحالة | النقاط المرجعية |
| --- | --- | --- |
| Governance Core — الهوية/الاشتراك/الصلاحيات/التدقيق | ✅ مكتمل + rehydrate | `governance/identity.py`, `persistence/` |
| Governance — Change Request (طلب تغيير + حلقة موافقة) | ✅ جديد 2026-09 | `governance/change_requests.py`, `/governance/change-requests*`, `tradraig change`, لوحة «حوكمة التغيير» |
| Research & Intelligence — المدارس/SMC/Wyckoff… | ✅ مكتمل | `research/…`, المدارس المعرّفة في `المدارس وتعريفها.md` |
| Strategy Lab — السجل/التحقق/الترقية والعزل | ✅ مكتمل | `research/strategy_lab/`, `/ops/review/apply`, مراجعة `monitoring/review` |
| Investment Decision — مرشِّح/مصفوفة | ✅ مكتمل | `decision/…`, `core/pipeline.py` |
| Risk Governor — البوابات/الرفض/التعلّم بالمخاطر | ✅ مكتمل | `risk/…`, `/risk/*`, التمرين `ops/exercise` يملأ الحيّ |
| Execution — CEX paper, MT5 live (ديمو) | 🟨 CEX ✅ · **MT5 الحقيقي ✅** جلسة ديمو كاملة (في خانات، إغلاق، سجل) · **قناة websocket اللحظية ✅ 2026-09-25** (server `operations/ws_bridge.py` ↔ proxy `scripts/mt5_bridge_proxy.py`) — الربط بمضيف تداول إنتاجي ⛔ قرار استضافة مستقبلي | `execution/mt5_adapter.py`, `scripts/mt5_live_session.py` (عبر بيانات `.env` على `mt5-dev`), `mt5/…`, `operations/ws_bridge.py` |
| Market Data Plane — مصدر سوقي قانوني واحد (28.6 / §3.1) | ✅ جديد 2026-09-28 — `core/market_plane.py`: نافذة محدودة لكل (رمز، إطار) مع أولوية المصدر `mt5 100 > cex 90 > bridge 50 > fallback 20 > backtest/demo 10`، المصدر الأدنى يُسجَّل في `shadowed` ولا يُدمج أبدًا مع نافذة المالك؛ العروض تتبع نفس الأولوية (لا يستطيع cex/bridge استبدال تكة mt5) والسعر المشتق من الشمعة لا يحل محل تكة حقيقية؛ القراءة `MarketRead` تحمل المصدر والإصدار والأعمار الحقيقية وحكم `single_source`؛ خنق السحب المشترك يجعل N مستهلكًا = رحلة طرفية واحدة. **قناة سوق الطرفية (الأسعار تتحرك من الطرفية إلى الخادم فقط)**: `market` frame مُصادَق عليه ومحدود المعدل عبر WebSocket + ملفات `bridge/market/<SYMBOL>.json` من `mt5/TraderAIG.mq5` v1.100، تُدخَل ضمن طبقة `bridge` الأقل من mt5/cex فلا تُبطل نافذة حيّة، وكل قيمة ناقصة/مبتورة/أحادية الجانب/بلا وقت تكة حقيقي **تُرفض بسببها ولا تُخمَّن**؛ `GET /market/*` و`GET /bridge/market` و`/system/health.market_data` تعرض الحالة الحقيقية (البصمة تذكر **الناشر الحقيقي** لا سجل السحب: `feeds` من يُسحَب منه، `sources` من نشر فعلًا). **إثبات حي 2026-09-28 على إقلاع uvicorn حقيقي**: إطار WS حقيقي دخل المستوى (`market_ack` ← `/market/data` بـ `source=bridge:<session>` و`single_source=True`)، وملف بإطار على شكل ما يكتبه EA استُقطب إلى المستوى (`frames_ingested=1`, `source=bridge:file`, `freshness=fresh`)، وإطار تالف رُفض بسببه وأبقى الرمز `missing` بلا تلاعب. وكشف هذا الإثبات ثلاثة عيوب صدق صُحّحت (البصمة كانت تنسب سعر الجسر إلى mt5 · المُلتقط لم يكن يعمل تحت `uvicorn operations.api:app` · الإطارات غير المتغيّرة كانت تضخّم عدّادات الإدخال) ولكلٍّ اختبار انحدار. builder: `research/strategy_lab/market_spec.py` يشتق `required market data` و`required features` من `FamilySpec` المستخدم فعليًا، ويكشف العبارات الغامضة («strong move»، «near support»…) مع التعريف القابل للقياس، ويسجّل منشأ كل تشغيل (المصطنع `live=False` صراحةً) + `assumptions` صريحة. ✅ **MQL5 مترجم فعليًا 2026-09-28**: `MetaEditor64.exe /compile` ⇒ `Result: 0 errors`، و`tests/test_execution/test_ea_compile.py` يترجم فعليًا ويفشل عند أي خطأ — كشف 27 خطأ حقيقيًا كانت قراءة المصدر تَعُدّها سليمة (كائن `CJAVal` متداخل ومصفوفة `CJAVal` لا يدعمهما `Json.mqh` لهذه الطرفية، و`input int` بدل `ENUM_TIMEFRAMES`، و`FolderExists()` غير الموجود أصلًا في MQL5). ⛔ **غير مثبت**: لا ربط طرفية حي | `core/market_plane.py`, `operations/market_bridge.py`, `operations/ws_bridge.py`, `execution/bridge.py`, `scripts/mt5_bridge_proxy.py`, `research/strategy_lab/market_spec.py` |
| Reconciliation — التحقق من المراكز | ✅ مكتمل | `core/pipeline.py::verify` |
| Experience Ledger — الرفض/التعلم/audit | ✅ مكتمل + دائم عبر SQLite | `learning/…`, `persistence/` |
| Validation/WFO — حارس الجودة والاختبار | ✅ مكتمل | `research/school_engine/…`, `/monitoring/quality` |
| Alerting — سلسلة قنوات | ✅ جديد 2026-09 | `operations/alerts.py` (`ALERT_CHANNELS`, `DISCORD_WEBHOOK_URL`), `/alerts/test` |
| ناقل الأحداث + copy-engine | ✅ جديد 2026-09 | `operations/event_feed.py`, `operations/copy_engine.py`, `/ops/events`, `/ops/copy/follower`, لوحة «العمليات الحية» |
| Disaster Recovery (backup/verify/restore) | ✅ جديد 2026-09 | `operations/dr.py`, `tradraig backup|verify|restore`, أوامر `--json` |
| DSPy AI Program Evolution | ✅ مكتمل (موصول محليًا؛ 1b/3b مُقاستان) | `ai/dspy/README.md`, `tradraig dspy …` |
| Operator Console — طبل ثنائي اللغة | ✅ 17 أمرًا + فحص حي | `tools/tradraig.py` |
| Dashboard (Control Plane) | ✅ 11 صفحة + LIVE wiring | `TAIG Dash/` — `tsc` نظيف، `vite build` سليم |
| الاختبارات | ✅ **879** عبر pytest | حسّي السطح + الحوكمة + الأحداث + التعافي + الجلسة الحية + جسر WebSocket اللحظي + الفواتير 16 + CEX ven/poke (curl/ISO) + استراتيجيات المستخدم 12 (وصف→تحقيق→اختبار→ترقية محكومة) + ذكاء المحفظة 13 (تعرض/سقوف/حوكمة/تشتّت) + الصلاحيات 11 (البوابة جهة الخادم/بوتستراب/403) + خزنة الأسرار 14+1 (DPAPI/لا تسريب/403/الكونسول/التدوير الحي) + محرك الفرص 24+7 (اللوحة/الفحص/البوابة/تأكيد المشغّل/تنفيذ الشمعة التالية/الكونسول) + مستوى السوق القانوني 95 (الأولوية/الظل/الحداثة/المصدر/التمويل/النسخ) + قناة سوق الجسر 32 (WS token + حد المعدل + رفض القيم + ملف market + إقلاع المُلتقط في lifespan التطبيق) + صحة مصدر السوق 7 (الناشر الحقيقي لا سجل السحب) + مواصفة سوق الاستراتيجية 18+16 (28.6) …
| Postgres إنتاجي | ✅ **موثّق على خادم حقيقي 2026-09-25** — كامل السويت 584 ناجحًا على PostgreSQL 16.15 (EDB محمول `E:\Postgres\pgsql`، كتلة `data16` منفذ 55432، إطلاق عبر WMI — لا تثبيت على C:) | `scripts\postgres_prod_test.ps1` + `scripts/postgres_deploytest.py` — خمسة جداول قانونية (`users/experiences/risk_vetoes/ops_runs/audit`)، وSQLite يبقى الافتراضي (`POSTGRES_HOST` فارغ) |
| دفع (Stripe/Pi) | ✅ **نظرة الرمل أولًا 2026-09-25** — محفظة + دفتر حساب + موفّرون (`governance/payments.py`): sandbox حتمي بلا شبكة؛ Stripe موصول (REST حقيقي، يُفعَّل فقط بـ `PAYMENTS_MODE=live` + `PAYMENTS_LIVE_ALLOWED=1` + مفتاح، الشحن PENDING حتى webhook مُتحقَّق منه HMAC-SHA256)؛ Pi مسخّرة صادقة غير موصولة. برهان حي 9/9 على uvicorn حقيقي (:8124) — أساس **619** | `tradraig pay status|providers|charge|wallet|refund`، `/payments/*`، `.env.example` |
| MT5 websocket إنتاجي | ✅ **قناة websocket اللحظية مكتملة ومثبتة 2026-09-25** (593 عبر pytest + wire-up حي عبر TCP على uvicorn) — الربط بمضيف التداول الإنتاجي قرار استضافة مستقبلي ⛔ | `operations/ws_bridge.py`, `scripts/mt5_bridge_proxy.py`, `execution/bridge.py` |
| Strategy Lab — استراتيجيات المستخدم | ✅ **جديدة 2026-09-25: «يصف المستخدم → المشروع يدقّق → يختبر → بعد التحقق ترقية محكومة»**: `research/strategy_lab/user_intake.py` — `UserStrategySpec` + `VetEngine` (تقديم يُدقَّق فورًا: VETTED/REVISE/REJECTED حسب التعيين الحتمي للعائلة: سيولة/متابعة FVG/كسر OB/BOS/CHoCH/Wyckoff/أنماط) + `IntakeBoard` (دفتر `user_intake.json` دائم) + `run_user_test` (نفس خط مختبر الاستراتيجيات؛ عند PASS يُسجَّل ويُرفق التحقق). الترقية للحالة الإنتاجية عبر ReviewLoop المحكوم فقط (`_lab_apply_guarded`، HTTP 409 عند تشغيل المحرك؛ CANDIDATE→VALIDATED يتطلب تقرير نجاح). API `/strategies/intake*` + الكونسول `tradraig strategy propose|vet|test|list|show|promote` — 12 اختبارًا (المرحلة 1/2 من مواصفة `research/USER_STRATEGY_INTAKE_AND_DEPLOYMENT_SPEC.md`؛ الربط بالمضيف/الحساب (المرحلة 3/4) مؤجّل) | `research/strategy_lab/user_intake.py`, `operations/api.py`, `tools/tradraig.py` |
| العقد المؤسسي (Master Prompt) | ✅ **ترقية حوكمة كاملة 2026-09-26 من `D:\TraderAIG\New Expind dev.md`**: أُضيفت حرفيًا إلى `ENGINEERING MAST.md` §27 TREDERAIG INTELLIGENCE & INVESTMENT ENGINEERING RULES (27.1-27.16: سلطة القرار للGovernance OS حصرًا؛ فصل أدوار الذكاء الاصطناعي — يفسّر/يقترح ولا يضع صفقات حية ولا يرقّي؛ دورة حياة استراتيجية المستخدم DRAFT→…→PRODUCTION مع REJECTED/QUARANTINED/NEEDS_REVISION الصريحة (لا حذف صامت)؛ الفرصة≠صفقة؛ تكرارية البحث؛ لا اختصار من Backtest إلى Live؛ فصل البحث عن الإنتاج؛ حوكمة النماذج/الانجراف؛ أولوية الخطر المؤسسي؛ قاعدة تغيير الإنتاج) و§28 PRODUCT & WEBSITE ENGINEERING RULES (28.1-28.21: ثلاث أسطح منتج — موقع عام/تطبيق مستخدم/لوحة تحكم مؤسسية؛ الواجهة ليست مصدر حقيقة ولا تحمل أسرارًا؛ صدق اللوحة؛ باني استراتيجية المستخدم؛ المواصفة القانونية للاستراتيجية؛ الفوائد على الخادم؛ منتج واحد/نموذج حالة واحد/سلطة حوكمة واحدة/سجل تدقيق واحد/واجهات متعددة) + §3.1 Investment Source-of-Truth Hierarchy (نية المستخدم→المواصفة القانونية→البيانات→الميزات→الدليل→القرار→حقيقة التنفيذ→النتيجة). 10 طبقات متبقية من الوثيقة مُدرجة كـ ORPHANS على مراحل A–E — هذا القرار حوكمة/قواعد فقط بلا كود ميزات | `ENGINEERING MAST.md` (§27، §28، §3.1), `AGENTS.md`, `PROJECT_MAP.md` |
| Portfolio Intelligence + تخصيص رأس المال (Phase A) | ✅ **جديد 2026-09-26 — أول بند من خريطة الطبقات العشر (27.14)**: `PortfolioIntelligence.snapshot()` (إجمالي/صافي/طويل/قصير حسب الرمز والاستراتيجية + تركّز) + `CapitalAllocationBoard` (سقوف دائمة لكل استراتيجية في `portfolio/data/allocation.json`؛ فوق سقف المؤسسة 20% يُغلَّق لمستوى المؤسسة إلا بتجاوز صريح) + `AllocationGate` **يمرّ افتراضيًا** (استراتيجية بلا سقف صريح لا تُحجب) + `strategy_correlation()` (Pearson بلا أرقام مختلقة؛ نافذة 3 صفقات فما فوق؛ تشتيت/تركّز). `strategy_id` على المركز/الأمر وطوابع عند فتحه في محركات MT5/CEX؛ بوابة `portfolio_allocation` تُلحق بحاكم المخاطر. API `/portfolio/state|correlation|allocation` + الكونسول `tradraig portfolio state|alloc|correlation|set|clear` (+13 اختبارًا) | `portfolio/investment.py`, `portfolio/correlation.py`, `core/state.py`, `risk/governor.py`, `operations/api.py`, `tools/tradraig.py` |
| Entitlements جهة الخادم (28.17) | ✅ **جديد 2026-09-26 — البوابة لا تثق بالواجهة**: `operations/api.py::_guard(ent, owner_user_id)` يقفل نقاط القرار على اشتراك الهوية الأساسية قبل أي تغيير دائم. لا هوية بعد = bootstrap صادق (`/entitlements/status` تُبلغ `inactive`)؛ بوجود هوية تصبح صلبة — 403 + `entitlement.denied` في `/audit` حتى التفعيل. محمي: `/users/{id}/risk-policy` (CAN_MANAGE_RISK)، `/cex/paper/execute`+`/cex/engine/start\|stop`+`/mt5/connect\|sync\|watcher` (CAN_TRADE)، `/portfolio/allocation` POST/DELETE (CAN_MANAGE_RISK)، `/research/promote\|quarantine\|revalidate`+`/ops/review/apply`+approve/deny/cancel لطلبات التغيير+`/strategies/intake/{id}/promote` (CAN_MANAGE_RISK)، `/strategies/intake/{id}/test` (CAN_TRADE). الدفع يبقى مفتوحًا (طريق الاكتساب). برهان حي: بعد إعادة تشغيل backend، POST /portfolio/allocation → **403** مع تدقيق. (+11 اختبارًا → 656) | `operations/api.py`, `tests/test_operations/test_entitlements.py`, `governance/identity.py` |
| استثناء المالك الأساسي الدائم (قرار 2026-11-12) | ✅ **مفعّل**: المطابقة محصورة بمستخدم مسجل يطابق `IDENTITY_PRIMARY_EMAIL` بعد trim ومقارنة غير حساسة لحالة الأحرف؛ لا امتياز من fallback لأول مستخدم. يمنح مجموعة ميزات الخطة المؤسسية وكل منتجات الكتالوج دون اشتراك/دفع، مع بقاء الخطة والحالة وسجل الرسوم كما هي. `/entitlements/status` يعرض `owner_override` و`product_entitlements`، و`/payments/products` يعرض الوصول الفعلي دون سجل شراء مصطنع، و`/users/current/plan` يصرّح بالاستثناء. لا تجاوز للمصادقة أو المخاطر أو سياسة المزوّد أو الحوكمة أو بوابات التنفيذ؛ تغيير إعداد المالك يزيل الاستثناء. | `governance/identity.py`, `governance/products.py`, `operations/api.py`, `tests/test_operations/test_entitlements.py` |
| خزنة الأسرار (28.18 حدود الأمان) | ✅ **جديد 2026-09-27 — الأسرار خارج الواجهة وبلا تسريب**: `core/secrets_vault.py` — خزنة مشفرة عند الراحة عبر Windows DPAPI (CryptProtectData via ctypes، سلوكيات per-user وrandom-per-encrypt) في `core/secrets/data/vault.json` (gitignored، chmod 0600، كتابة ذرّية)؛ 18 خانة قانونية إلى بيئات احتياطية (CEX binance/okx/bybit حي+تجريبي، Stripe/Pi). القيم **لا تُكشف أبدًا** عبر أي واجهة (status يُظهر bool فقط + backend + persistable)؛ `resolve()` قيمة الخزنة ثم env (bootstrap)؛ غير-Windows يرفض الحفظ بلا تشفير (صادق). المستهلكون أُعيد توصيلهم: منصّات CEX (Binance/OKX/Bybit) + `build_provider` (Stripe/Pi) + مسار Stripe في API — الحارس الخاص بخانة OKX التجريبية باقٍ (testnet لا يتسرب لأسرار الحي). API `/secrets/status` (مفتوح) + PUT/DELETE `/secrets/{slot}` خلف `_guard(API_ACCESS)` (مؤسسي فقط عند وجود هوية؛ bootstrap يمر) + تدقيق `secrets.set/secrets.delete`؛ الكونسول `tradraig secrets status|set|delete` حصرًا عبر API (لا يطبع القيم أبدًا)؛ تدوير حي بلا إعادة تشغيل — `secrets.set/delete` يُعيد تشغيل المُجاهرين (`cex_gateway.refresh()` مع إبقاء دفاتر التذاكر، `payments_service.refresh_provider()` مع إبقاء دفتر المحفظة). (+14 جديدًا + اختبار منصات مُحدَّث → **674**) | `core/secrets_vault.py`, `execution/cex/venues.py`, `execution/cex/gateway.py`, `governance/payments.py`, `operations/api.py`, `tools/tradraig.py`, `tests/test_operations/test_secrets_vault.py` |
| محرك الفرص (Phase B، 27.10/28.11: الفرصة ≠ الصفقة) | ✅ **جديد 2026-09-27 — الفرصة نوع صريح دائم بدليله الكامل**: `decision/opportunity.py` — `Opportunity` (حالة + دليل + تاريخ انتقالي) + `OpportunityBoard` دائم **محدود (250) بكتابة مؤجَّلة** (`decision/data/opportunities.json`، gitignored) حتى لا تتحوّل تسجيلات كل شمعة إلى عبء، مع كتابة فورية لأي انتقال محكوم + `flush()` + مسار بديل `TRADERAIG_OPPORTUNITY_BOARD` (اختبارات لا تكتب داخل المستودع) + `rebuild_candidate()` | `OpportunityEngine.screen()` يحزم **حكم Risk Governor الحقيقي** (`RiskDecision` بفحوصاته وسببه) + صفّ `portfolio_allocation` + مرحلة الترقية في ملف أدلة (`evidence`) — **بلا أي رقم مختلق** (الـ score = أولوية المرشّح الحقيقية). كلا نقطتَي التنفيذ في `core/pipeline.py` تسجّلان الفرصة **قبل** التنفيذ: المرفوضة مخبريًا `REJECTED` وعند البوابة التلقائية (gate=auto) يمر السجل حقيقيًا `approved -> executed` بملء حقيقي حقيقيًا ورقم التفيذ (ticket) وليس بقية معلقة بعد الملء الحقيقيًا؛ `state` يصبح `dispatched` عند الملء الحقيقي ويفقر عنده بسابًة التوقيت الصحية (UTC) بعد الإعادة بسبب الرفض الحقيقي، والمقبولة `QUALIFIED`. `TRADERAIG_OPPORTUNITY_GATE=0` (افتراضي) يُبقي التنفيذ المحكوم الآلي؛ `=1` = **تأكيد المشغّل**: لا تنفيذ تلقائي، الموافقة `POST /opportunities/{id}/approve` (`CAN_TRADE`) أو الرفض `POST .../reject` (`CAN_MANAGE_RISK`) — كلاهما موثّق — ثم ينفّذ خط الأنابيب المعتمد على **الشمعة التالية** بفحص Risk Governor **جديد وقت التنفيذ** (رفض متأخر = رفض صريح، لا تجاهل صامت)؛ `rebuild_candidate()` يقرأ من الفرصة نفسها. الأسطح: `GET /opportunities/status`، `GET /opportunities` (فلترة status)، `GET /opportunities/{id}` (الدليل الكامل + سجل الحالة)، و`GET /paper/requests` (يُغلق فجوة بطاقة Paper في اللوحة من سجل الفرص الحقيقي، بلا `pnl` مُختلق، `state` = queued/handoff/approved/dispatched/vetoed)، والكونسول `tradraig opportunity status|list|show|approve|reject` عبر API حصرًا. إضافة إلى ذلك: `tests/conftest.py` يعزل لوحة الفرص في مؤقّت، و3 اختبارات تحرس التأخير/التحديد/الكتابة الفورية (السبب الجذري: إعادة كتابة اللوحة كاملة عند كل شمعة أبطأت `test_pipeline`). (+29 جديدًا + 7 كونسول → **710**) | `decision/opportunity.py`, `core/pipeline.py`, `operations/api.py`, `tools/tradraig.py`, `tests/test_operations/test_opportunity_engine.py`, `tests/conftest.py`, `.env.example` |

**Strategy Episode Memory (2026-11-12):** `evidence.episode` records a
deterministic `per_bar` episode keyed by source, optional strategy id, symbol,
direction, timeframe/bar timestamp, and a one-way account-scope fingerprint.
The opportunity board persists up to 1000 episode summaries and reads older
board files without an `episodes` field. Attempts increment immediately before
an executor call; the latest outcome and actual rejection class/code are
observational only and never suppress a duplicate or change risk/execution
gates. Verified: 38 targeted opportunity/pipeline tests passed; Ruff and
`py_compile` passed.

التحقق من جاهزية الأسلاك في أي وقت (غير مدمر):

```text
powershell -ExecutionPolicy Bypass -File scripts\verify_all.ps1   # البوابات كلها بأمر واحد (ruff → py_compile → pytest → tsc/vite → smoke)
python -m ruff check .                                        # فحص نمط نظيف (0)
python -m pytest -q                                  # 710 اختتبارًا
cd "TAIG Dash" && node .\node_modules\typescript\bin\tsc --noEmit && node .\node_modules\vite\bin\vite.js build
powershell -ExecutionPolicy Bypass -File scripts\smoke_live.ps1     # 7/7 على خادم uvicorn حقيقي
```

---

# الملحق ب: تدقيق اتساق الدورة (2026-09-24)

نتيجة التدقيق الشامل الذي سأل عنه المستخدم: «هل الدورة كاملة متسقة مع بعضها (حوكمة اختيار
الصفقة ← إدارتها ← التعلم منها) وتتكامل مع سير المشروع في هذا التحديث؟». الحكم العام:
**العمود الفقري متسق** (سلطة واحدة `registry.json`، بوابة المخاطر تُرسَخ مرتين — مرة في
الاختيار ومرة عند محوّل MT5 — وكل أمر حقيقي يُسجَّل في الحالة الكنسية قبل السمسار)، لكن
التدقيق رصد **7 فجوات حقيقية** موزعة على المراحل الثلاث. هذه الصفحة توثّقها وتتبع معالجتها.

## ب1: فجوات التحكيم (اختيار الصفقة ← الحوكمة)

| # | الفجوة | الدليل | الحالة |
| --- | --- | --- | --- |
| G1 | مسارات `POST /research/promote` و`/research/quarantine` تُغيّر `registry.json` مباشرةً (بلا change request ولا حارس المُحرّك) — التفافية تعاكس عقد AGENTS «لا اختصار research→live» وخط «التمكين» في هذا الملحق | `operations/api.py` lab_promote/lab_quarantine مقابل `ReviewLoop.apply` المحكوم في review_apply | ✅ مُعالَج |
| G1b | `POST /research/revalidate` يرقّي تلقائيًا أي تقرير ناجح عبر `registry.promote` بدون الحارس | `operations/api.py:848` | ✅ مُعالَج (يرفق التحقق دائمًا ويؤجّل الترقية عند تشغيل المحرك) |
| G2 | مخبأ `default_provider` في `priors.py` يُحمَّل مرة واحدة لكل عملية؛ ترويج/عزل موقَّع في منتصف الدورة لن يظهر للـ pipeline حتى إعادة تشغيل | `priors.py` (`default_provider`) | ✅ مُعالَج (إبطال ذاكرة mtime — يُعيد قراءة الملف عند تغيّره) |
| G3 | `stage_resolver` غير محقون لا في الحاكم العام ولا في محوّل MT5 — استراتيجية معزولة وسط الدورة تستمر بالمرور على مرحلتها المسجّلة على المرشّح | `governor.py:345` (singleton بلا resolver) و`mt5_adapter.py:88` | ✅ مُعالَج (تحقين `live_stage_resolver` في المفرد وفي محوّل MT5) |

## ب2: فجوات الإدارة/التنفيذ (موثّقة بعيانية)

| # | الفجوة | الدليل | الحالة |
| --- | --- | --- | --- |
| E1 | ربط `order→position` مفقود في سجل MT5: الصفقات الحقيقية (mt5:/mt5o:) لا تحمل `strategy_id`، فكل من `drift` وترَّبُّع الأداء per-strategy لا يستطيعان تتبّع استراتيجية بصفقة | `_deal_to_record`/`_order_to_record` metadata = origin فقط | ✅ مُعالَج (جسر ticket→strategy + exec:/mt5:/mt5o:) |
| E2 | وضع CEX الحي ينكسر كل دورة: `PositionManager.tick` يستدعي `modify_position`/`close_partial` غير الموجودة في `CexGateway` → AttributeError | `position_manager.py:164,204-209` | ✅ مُعالَج (حُرّاس `_modify_position`/`_close_partial` بإسقاط صريح بدل AttributeError) |
| E3 | كان `LiveEngine.cycle()` يحدّث المواضع قبل التقاط خط أساس المصالحة، فيمكن أن يختفي الإغلاق الخارجي قبل المقارنة | `operations/live_engine.py::LiveEngine.cycle` و`_reconcile` | ✅ مُعالَج (المقارنة الآن قبل مزامنة المواضع وقبل قرارات السوق؛ الاختبار يثبت تسجيل الإغلاق الخارجي. اختلافات المصالحة سجل تاريخي process-local؛ نجاح الفحص الأخير لا يمحو الصفوف السابقة) |
| E4 | إغلاق جزئي خارجي لا يُقيّد `daily_pnl`؛ `realized_pnl=swap` (السواب يُحمَّل أرباحًا) | `mt5_adapter.py:257,490-497` | ✅ مُعالَج (حقل `swap` مستقل + `settle_realized` يُقيّد `daily_pnl` من أي إغلاق جزئي — حيًا وورقيًا؛ الإغلاق النهائي يتراكم ولا يمسح) |
| E5 | بعد انقطاع MT5 قد تستمر دورة باستعمال لقطة حساب قديمة، أو ينجح وضع الورقي دون قراءة حساب جديدة بعد إعادة الاتصال | `operations/live_engine.py::LiveEngine.cycle` و`_cycle_paper` | ✅ مُعالَج (قراءة الحساب مطلوبة في كل دورة قبل المصالحة والقرارات، وفشلها ظاهر ويترك المحرك ليعيد المحاولة في الدورة التالية. حدّ الاستعادة بعد إعادة تشغيل العملية باقٍ: baseline المواضع وسجل المصالحة مؤقتان، وأول تشغيل حي بمواضع قائمة قد يرفضه فحص المصالحة `missing_local`؛ موثق في `docs/control-room/evidence/S1-B4_RESTART_AND_DISCONNECT_RECOVERY.md`) |

## ب3: فجوات التعلم/إغلاق الحلقة

| # | الفجوة | الدليل | الحالة |
| --- | --- | --- | --- |
| L1 | أداء per-strategy غير موجود: `performance.generate` لا يقرأ `strategy_id` ولا يوجد rollup به | `learning/performance.py:61+` | ✅ مُعالَج (rollup `by_strategy` في `/performance`) |
| L2 | `drift` على بيانات حقيقية لا ينطلق (metadata بلا `strategy_id` لمعظم الصفقات) — يعالج بـ E1 ثم يقرأ `metadata["strategy_id"]` | `drift.py::_strategy_of` | ✅ مُعالَج تبعًا لـ E1 |
| L3 | `PnL` الحقيقي لا يبلغ مختبر الاستراتيجيات/الـ corpus (الكتابة الوحيدة `strategy_lab_run.py:304` محاكاة فقط) — حلقة بحثية مفصولة عن التنفيذ | `strategy_lab_run.py` | ✅ مُعالَج (تغذية وصفية metadata-only عبر `live_feed` من السجل — دوريًا في المحرك وعبر `POST /research/live-feed`؛ الترقية تبقى حصريًا عبر الحوكمة) |
| L4 | مكوّنات ميتة: `ReplayEngine`/`ErrorClassifier` بلا مستهلك، `intake.save_proposal` كتابة بلا قراءة، `/performance` لا يهيّدأ من DB | خبراء التدقيق | ✅ مُعالَج (إزالة المكوّنات الميتة؛ `intake.list_proposals` قارئ؛ `/performance/learning/stats` تستهين من DB) |

## ب4: عدم الاتساق المعلن مع مستندات المشروع

- AGENTS.md: «promote/quarantine applies run under the ReviewLoop guard» و«no research→live
  shortcut» — **G1 يخالفهما فعليًا** حتى الإصلاح.
- UPDATE.md (الخط الجديد: الحوكمة ← الأحداث ← التعافي): الإصلاح عبر `/ops/review/apply`
  محكوم، ولكن مسارات `research/*` نفسها خارج هذا الخط — G1.

## ب5: مصفوفة المعالجة

| الإصلاح | الملفات | بوابة التحقق |
| --- | --- | --- |
| F1: تمرير promote/quarantine/revalidate عبر `ReviewLoop.apply` + نشر حدث transition | `operations/api.py` | ✅ مُعالَج — اختبارات انحدار + 584 |
| F2: `PriorProvider.load` بإبطال ذاكرة mtime (نفس العملية ترى تبديلً ملف التسجيل) | `research/strategy_lab/priors.py` | اختبار انحدار |
| F3: حقن `stage_resolver` حي (قراءة التسجيل عند كل اختبار) في الحاكم العام ومحوّل MT5 | `risk/governor.py`, `execution/mt5_adapter.py` | اختبار انحدار (عزل وسط الدورة) |
| F4: حمل `strategy_id` في سجلات exec:/mt5: (خريطة ticket→strategy) + rollup per-strategy في `/performance` | `execution/mt5_adapter.py`, `learning/performance.py`, `operations/api.py` | اختبارات انحدار |
| F5: حماية `PositionManager` من تعاقد محوّل غير مكتمل (لا انهيار، تسجيل صريح) | `operations/position_manager.py` | اختبار |
| F6: غلق المدى الأخير الآن — E3/E4/L3/L4 | `core/state.py`, `execution/mt5_adapter.py`, `operations/live_engine.py`, `operations/position_manager.py`, `core/pipeline.py`, `learning/experience.py`, `research/strategy_lab/live_feed.py`, `research/strategy_lab/registry.py`, `research/strategy_lab/contracts.py`, `scripts/strategy_lab_run.py`, `ai/dspy/intake.py`, `operations/api.py` | ✅ مُعالَج — 14 اختبار انحدار جديد، cru **584 عبر pytest** |

# الملحق ج: عالم التداول والترتيب (2026-09-25، محدَّث)

قرار المشغّل: **BTC هو الأصل الرئيسي والذهب ثانيًا والبقية حسب الاختيار**، وBTC متاح
على **وسيط MT5 الحالي مباشرة** (تحقُّق حي `symbols_get()`: الرمز `BTCUSD` بين 60 رمزًا،
`trade_mode=4` تداول كامل، 0.01–100 لوت). يُنفَّذ على سكّتي التنفيذ معًا:

| الترتيب | الأصل | السكة | الرمز (الافتراضي) | الملاحظة |
| --- | --- | --- | --- | --- |
| 1 | **BTC (العرب الرئيسي)** | MT5 النموذج الحي (FTTrading-Server) | `BTCUSD` في `MT5_SYMBOLS` | مُفعَّل الآن: شموع كاملة + تنفيذ حقيقي على المنصة |
| 1′ | **BTC (نسخة CEX)** | CEX (Binance/Bybit/OKX) | `BTCUSDT` في `CEX_SYMBOLS` | نموذج ورقي مراقبة افتراضيًا (`CEX_MODE=paper`)؛ غير الورقي يتطلب `CEX_ACCOUNT_ID` مسجّلًا ومفاتيح حساب مشفّرة، والحي خلف `CEX_LIVE_ALLOWED=1` |
| 2 | **الذهب (XAUUSD)** | MT5 (FTTrading-Server) | `XAUUSD` في `MT5_SYMBOLS` | موثّق حيًا: تعبئة/إغلاق/سجل طويل |
| 3+ | بقية الأزواج حسب الاختيار | MT5 أو CEX | تحرير `MT5_SYMBOLS` / `CEX_SYMBOLS` (قائمة مفصولة بفواصل) | كتالوج MT5 المتاح: `BTCUSD,XAUUSD,EURUSD,GBPUSD,USDJPY,USDCAD,AUDUSD,NZDUSD,USDCHF,USDCNH,USDSEK,SP500m,NVDA,AMD,MSFT,INTC` |

ملاحظة فنية: كاشف الرموز المحلي (`mt5-dev\Bases\Default\Symbols\*.dat`) قديم ولا يعكس
الكتالوج الدفعي؛ **سلطة التعرّف هي استعلام التيرمنال الحي** (`symbols_get()`). كل أصل
يجري في `TradingLoop` مستقل له (نظام/توقيت/مدرس) مع إدارة مراكز/مخاطر منفصلة لكل رمز.

**حالة أوامر EA (تحديث 2026-11-12):** المسار الوحيد الذي يولّده التطبيق هو
Python (`LiveMT5Executor` ثم `MT5Adapter`/عامل الحساب). أزيل النشر اللاحق
للتعبئة من `TradingLoop`، كما أصبحت كتابات أمر التداول عبر جسر الملف/WebSocket
مرفوضة. مصدر `mt5/TraderAIG.mq5` الحالي ينشر بيانات السوق والجلسات ويرفض
`signal: trade` صراحةً؛ لا يحتوي مسارًا لإرسال الأوامر إلى MT5. يجب ترجمة
المصدر ونشره قبل توصيل EA، لأن ملف `.ex5` قديمًا لا يتغير بتحديث الشفرة، ولم
يُتحقق من نسخة منشورة على طرفية حية. إثبات الجسر الحي المؤرخ 2026-09-25 يوثق
السلوك التاريخي فقط. لا يثبت هذا التغيير إعداد نشر أو تنفيذًا حيًا.

## Appendix A — Implementation status (live execution)

### Live MT5 production entry (M8)
| Item | Status | Evidence |
|---|---|---|
| MT5_LIVE_TRADING arm flag (default off) | Implemented | operations/live_engine.py::mt5_live_armed(); tests 	ests/test_operations/test_mt5_live_arming.py |
| Promotion-cleared strategies (paper/production only) | Implemented | promotion_cleared_strategies() reads persisted registry; registry shows 5 strategies at paper |
| Strategy linkage required at order time | Implemented | RiskGovernor(require_strategy_linkage=True) on adapter; 	ests/test_risk/test_live_strategy_linkage_gate.py |
| Mutual exclusion (paper↔live) | Implemented | API/routes enforce stop of other desk; tests in 	ests/test_operations/test_mt5_live_engine_api.py |
| Endpoints: GET/POST /mt5/engine | Implemented | operations/api.py routes; read-only status + guarded start/stop |
| Engine-internal gate (fail-closed) | Implemented | LiveEngine.start() checks arm + promotion-cleared before connect |
| Identity/account linkage | Implemented | User active, account 1400167 linked to owner, challenge binding confirmed |
| Live MT5 loop operational (non-ordering verified) | Implemented | Engine runs cycles with armed+cleared; mutual exclusion verified |

All M8 safety gates active. Live trading remains off unless MT5_LIVE_TRADING is explicitly set and promotion-cleared strategies exist.

### Account registry + account ↔ strategy bindings (P1, row 741)
The D1–D5 multi-account foundation already existed in `persistence/models_accounts.py` / `models_trades.py` (accounts, account_identity, account_connections, orders/deals/positions/round_trips/trade_cycles — 18 tables); the impact report was corrected to match it. The one real gap — the Research↔Account seam — was implemented.

| Item | Status | Evidence |
|---|---|---|
| `account_strategy_bindings` table | Implemented | `persistence/models_trades.py::AccountStrategyBindingRecord`; keyed `(account_id, strategy_id, variant_hash)`; 19th table in `ensure_schema` |
| Binding repository (definite answer or raise) | Implemented | `persistence/repositories_trades.py::AccountStrategyBindingRepository` (bind upsert / get / list_for_account / list_for_strategy / set_status / unbind, all account-scoped) |
| Domain vocabulary | Implemented | `accounts/strategy_bindings.py::AccountStrategyBindings` — binds only registry-known, ≥ `validated` strategies; variant digest defaults to the registry's own; wrong digest refused (no silent substitution); `pending` excluded from eligibility |
| No trade-permission column / method | Implemented | Table and API deliberately carry **no** `grants_trade_permission`/`may_trade`; Risk Governor remains the only trade authority; tests enumerate the API and the columns to assert the absence |
| `pending` is a request, not a permission | Implemented | `CONSIDERED_STATES = ("enabled",)`; `eligible_strategies()` returns only enabled bindings |
| Orphaned-binding visibility | Implemented | `AccountConsistencyChecker.orphaned_bindings()` in `repositories_accounts.py`, surfaced in the isolation report |
| Fail-closed reads | Implemented | Unreadable registry → `[]` → bind refused; store failure raises (never "nothing allowed") |
| Tests | Implemented | 33 tests in `tests/test_account_strategy_bindings.py`; regression 102 passed (persistence + schema + registry + trade); ruff clean |

Bindings remain **records, not authorisation**. The owner-scoped `GET`,
`PUT` and `DELETE /accounts/{account_id}/bindings/{strategy_id}` surfaces
preserve the current research-registry variant and require `MULTI_ACCOUNT` plus
`CAN_TRADE` for writes. F5d.2b's in-process account desk now consumes only
enabled bindings whose variant still matches the registry, and rechecks them in
the Risk Governor path. The Risk Governor remains the sole trade authority;
`guard_account()` route wiring remains deliberately separate from
`own_record_access()` and the D5 auth-off posture.

### Per-account risk profile (row 864)
`accounts.risk_profiles.AccountRiskProfileService` stores an optional risk override
on the owned `accounts` row (`risk_policy_json`); `{}` means inherit the owner's
`User.risk_policy`. `GET /accounts/{id}/risk-policy` returns the effective policy
and its source. `PUT` updates only the six execution limits the Risk Governor
consumes, and refuses any value that loosens either the owner's effective policy
or the institutional defaults. `DELETE` clears the override and restores owner
inheritance. All three routes are account-owner scoped; writes require
`CAN_MANAGE_RISK` and append an account-scoped audit event. The live MT5 singleton
requires a registered account policy at start and resolves it again at each risk
decision; challenge-specific terms remain an additional account-bound gate.

This is policy configuration, not trade authorisation. The Accounts dashboard
does not yet expose a risk-profile editor.

### Per-account decision desk (F5d.2b, row 866)
`accounts.desk.AccountDecisionDeskManager` creates an in-process decision loop
per active registered MT5 account. Desks share the one process-wide
`MarketPlane`, partitioned by account id; each has its own canonical state,
candidate/opportunity boards, school board, governor, ledger and reconciliation.
`RemoteAccountAdapter` pins every worker response to the registered account and
routes that account's market reads and position management through its worker.
The executor refuses local-terminal fallback when a desk requires a worker.
Enabled strategy bindings are checked against the exact current registry
variant during selection and again by the account-scoped governor.

Owner-scoped API surfaces:

| Route | Purpose | Gate |
|---|---|---|
| `PUT/DELETE /accounts/{id}/bindings/{strategy_id}` | Enable the current validated/paper/production strategy version, or remove that binding | Owner + `MULTI_ACCOUNT` + `CAN_TRADE`; audited |
| `GET/POST /accounts/{id}/decision-desk[/start|stop]` | Status and in-process lifecycle | Owner; start also requires `MULTI_ACCOUNT` + `CAN_TRADE`; stop remains available to the owner |
| `GET /accounts/{id}/positions` | Read the account worker or the running desk's isolated positions | Owner; worker identity is verified |
| `GET /accounts/{id}/learning` | Read this account's owner-scoped MT5 history; return refresh errors and storage status explicitly | Owner; records are filtered by registered `account_id` |
| `GET /accounts/{id}/opportunities` | Read that account's opportunity board | Owner |
| `POST /accounts/{id}/opportunities/{opportunity_id}/approve|reject` | Record an account-scoped operator decision | Owner + `CAN_TRADE` to approve; owner + `CAN_MANAGE_RISK` to reject |

Starting a decision desk is operational, not a harmless preview: if the live
arming flag, worker, binding, account policy, challenge/risk checks and all
other launch gates pass, the loop can reach the governed execution rail. The
route never bypasses the Risk Governor and an approval is not a direct order.
The implementation was validated with fake engines/workers only; no worker was
started, no live order was sent, and no deployment was changed.

Account history is transferred through the registered account worker using
account-qualified MT5 record IDs and `metadata.account_id`, then imported into
the owner's learning ledger and the desk's own ledger. The owner-scoped
`GET /accounts/{id}/learning` route rechecks ownership, returns only that
account's rows, and exposes worker-sync errors plus whether persistence is
enabled. The Accounts page adds a bilingual per-account learning-history panel with explicit
loading, unavailable, empty, and storage-warning states. The existing
`TRADERAIG_MT5_HISTORY_*` settings control the desk's initial and periodic
history reads; the account route can also request a refresh on demand.

The Accounts page exposes the current live registry's bindable strategy
versions, disambiguated by strategy id and variant hash, plus owner-scoped
worker start and decision-desk status/start/stop actions. Worker start requires
confirmation and a live status that reports no worker, a disconnected row with
no PID, or a dead process; the server enforces ownership, `MULTI_ACCOUNT`, and
stored credentials. It launches
the account worker only, not the decision loop or an order, and the operator
must verify terminal connection before proceeding. The Accounts page now has a
confirmed worker-stop control; the server verifies worker identity and waits
for process/port exit, retaining the runtime record on uncertainty. It refuses
to stop a worker while its decision desk runs, and account deletion refuses
while either process is active. The page also manages tighter account risk
limits and explicit MT5 live authorization; neither action starts execution.
Binding is not authorisation; desk start
requires an explicit confirmation and the server repeats every account, worker,
entitlement, challenge, policy, and Risk Governor check. Desk stop does not
close positions; the account worker remains a separate runtime rail. No worker
or desk was started and no live order was sent. The shared dashboard initially
received 404 for
`GET /accounts/{account_id}/decision-desk`. After the operator confirmed a safe
maintenance state, the existing listener was restarted from this workspace
with `scripts\ensure_backend.py` (without starting any trading rails).
`/system/health` returned HTTP 200 with overall `Degraded`: no market feed has
published, optional DSPy is not installed, and no reconciliation pass has been
recorded for the attached venue. `/openapi.json` lists the desk status/start/
stop routes. Unauthenticated runtime-status reads returned 401, so the
operator's safe-state confirmation was not independently verified before the
restart. After the user logged in, the dashboard panel for the inspected
account rendered without 404: the desk showed `لم يبدأ`, no worker runtime was
recorded, cycles were `0`, no positions were displayed, and bind/start remained
disabled. This is a read of one account only, not a fleet-wide status check.
No trading rails were started. Do not start a second API process.
Operator-approved live readiness remains open.


### Evidence Plane / Research & Market Intelligence Factory (P1, row 746)
The operator's extension is ratified (ARCHITECTURE_DECISION row 746): TrederAIG becomes a Research & Market Intelligence Factory fed by exterior sources (arXiv / SSRN / GitHub / Macro / Sentiment) through `n8n -> TrederAIG API -> Canonical State`; n8n (or any channel) NEVER writes the database. `POST /evidence/intake` is the ONE intake seam. `evidence_items` is the 23rd persistence table: content-hash de-duplicated (the same inbound matter returns the stored row with `is_new: False`), nullable relevance/confidence/source_quality (absent is not zero), markets/timeframes/regimes, hypothesis, and a **monotonic trust ladder 0..9** (0 AI idea -> 1 external evidence -> 2 reproducible -> 3 backtest -> 4 walk-forward -> 5 Monte Carlo -> 6 stress -> 7 paper -> 8 governance -> 9 production). No `grants_trade_permission` anywhere; `is_authorisation: False` rides every row/summary; the Risk Governor remains the only trade authority. Normalisers (`providers/sources.py`) are pure and fail-closed; the domain is `research/evidence_plane.py::EvidencePlaneService`; routes: `POST /evidence/intake`, `POST /evidence/{id}/classify`, `POST /evidence/{id}/trust`, `GET /evidence`, `GET /evidence/{id}`, `GET /research/trust`. The checker audits a 7th kind (`evidence_drift`). Annex: ENGINEERING MAST §29; Strategy Lab lifecycle (§27.3) unchanged.

| Item | Status | Evidence |
|---|---|---|
| `evidence_items` table (23rd), content-hash UNIQUE | Implemented | `persistence/models_accounts.py::EvidenceRecord`; no FK, no trade-permission column |
| EvidenceRepository (ingest/get/list/classify/advance_trust) | Implemented | `persistence/repositories_accounts.py`; monotonic UP ladder, bounds validated |
| Pure intake normalisers (arxiv/github/macro/sentiment; ssrn/news join in row 750) | Implemented | `providers/sources.py`; honest absence (missing composite never fabricated), fail-closed dispatch |
| Domain surface | Implemented | `research/evidence_plane.py::EvidencePlaneService`; external starts at 1, internal at 0 |
| API + tenancy | Implemented | `operations/api.py` evidence routes; `_tenancy_report` names the surface |
| Checker drift (7th kind) | Implemented | `AccountConsistencyChecker.evidence_drift()` report/ok |
| Tests | Implemented | 47 tests (`tests/test_evidence_plane.py` + `tests/test_evidence_sources.py` + `tests/test_operations/test_evidence_routes.py`); ruff clean |


### Evidence delivery seams (P2, row 747)
`operations/bus.py::EvidenceIntakeBus` is the batch contract n8n works against: per-item receipts (`intaken` / `duplicate` / refused-with-reason) + a delivery summary; the same inbound matter stores once (`is_new: False` on re-delivery); one bad item or one store hiccup never kills the rest of a delivery (`store_unavailable` is retryable, never conflated with rejection). `POST /webhooks/macro` and `POST /webhooks/sentiment` are the raw-shaped seams whose URL fixes the source family (a mislabelled `source_kind` is refused with `kind_mismatch`); dict = one raw item, list = a burst; missing composites stay missing. Every receipt and record carries `is_authorisation: False` and names the Risk Governor; the tenancy report names both seams. 16 tests in `tests/test_operations/test_evidence_bus.py`; ruff clean.

| Item | Status | Evidence |
|---|---|---|
| `EvidenceIntakeBus` batch receipt | Implemented | `operations/bus.py`; per-item isolation + in-batch de-dup |
| Raw-shaped webhook seams | Implemented | `operations/api.py` `POST /webhooks/macro` + `POST /webhooks/sentiment` + `POST /webhooks/ssrn` + `POST /webhooks/news` (rows 747/750); pinned-kind mismatch refused |
| Tenancy naming | Implemented | `_tenancy_report()` `evidence_plane` + `ownership_enforced_on` |
| Tests | Implemented | 16 tests; regression 63 passed (bus + plane + sources + routes); ruff clean |

### Research Knowledge Factory (P3, row 748)
A Research Package is the object a research mission (Paperclip -> Research Mission -> CrewAI -> Research Package -> TrederAIG Research API, MASTER_ARCHITECTURE s9) returns INTO the canonical core. `research_packages` is the 24th table, self-contained (no FKs), and its lineage rule is fail-closed: `ResearchPackageRepository.record` resolves every cited `evidence_id` against `evidence_items` and refuses the WHOLE package on an empty citation list or any cited id the plane does not know. `research/knowledge.py::ResearchKnowledgeFactory` enriches reads with the resolved evidence lineage and `backed_trust` (the highest ladder among the cited evidence); `growth()` is the Evidence-Backed Growth surface reporting per source family evidence_count + package_count + `content_ready`, flagging `claimed_by_no_evidence` and never inventing a number. The checker audits an 8th kind (`research_packages_drift`). Routes: `POST /research/packages`, `GET /research/packages`, `GET /research/packages/{package_id}`, `GET /research/knowledge`, `GET /research/growth`; every payload `is_authorisation: False` naming the Risk Governor. The n8n seam is unchanged (a mission's conclusion returns via this API, never a direct DB write) and a package never promotes itself (Strategy Lab ladder s27.3 is the only road to production).

| Item | Status | Evidence |
|---|---|---|
| Research Package store | Implemented | `research_packages` 24th table; fail-closed lineage (empty/ghost citations refused whole) |
| Knowledge factory reads | Implemented | `research/knowledge.py` lineage + `backed_trust` enrichment; filters + distinct 404 |
| Evidence-Backed Growth | Implemented | `GET /research/growth` per-source counts + content_ready, no inventions |
| Checker 8th kind | Implemented | `research_packages_drift` in `AccountConsistencyChecker.report()` |
| Research API routes | Implemented | `POST`/`GET /research/packages` + `GET /research/knowledge` + `GET /research/growth` (row 748) |
| Tenancy naming | Implemented | `research_knowledge_factory` + `ownership_enforced_on` entry |
| Tests | Implemented | 28 tests in `tests/test_research_packages.py` + `tests/test_operations/test_research_routes.py`; regression 206 passed (research + evidence + checker families); ruff clean; canonical full run measured **1817 passing / 1817 collected / 0 failed** in 4070.54s (1:07:50) |

**RMI-01 (row 749): Source Registry + Research Queue.** The RMI Factory's phase-1 backend slice per the ratified Master Architecture (s9): the AI does not pick at random what to research. `source_registry` (25th table) and `research_queue_items` (26th table) are self-contained, carry no `grants_trade_permission` column, and are never a checker kind. Sources enter the registry with a canonical slug, one of seven `source_type` categories and a plane family; unknown type/kind/status/cost, an out-of-range reliability, an empty provider and a duplicate slug are all refused so no agent invents a source. Problems enter the queue scored deterministically by `research/queue/priority.py` (`ResearchPriorityScorer`: expected_value 0.30, data_availability 0.20, reproducibility 0.20, research_cost 0.15 inverted, novelty 0.10, risk 0.05 inverted), labelled high/medium/low, stored with the score, and read top-down. Grounding is provenance: an item MAY cite evidence, validated fail-closed, but an un-grounded problem is allowed (the queue holds matters still to be studied). Lifecycle `queued -> active -> completed | queued -> superseded`; terminal items stay as provenance. Bursts enqueue with per-candidate receipts (one bad candidate never kills the rest). Routes: `POST`/`GET /research/sources`, `GET /research/sources/{id}`, `POST /research/sources/{id}/sync`, `POST /research/queue` (dict or burst), `GET /research/queue`, `GET /research/queue/{id}`, `GET /research/queue/summary`, `POST /research/queue/{id}/start|complete|supersede`; every payload `is_authorisation: False` naming the Risk Governor; tenancy names `research_sources` + `research_queue`. 62 new tests in `tests/test_source_registry.py`, `tests/test_research_queue.py` and `tests/test_operations/test_research_queue_routes.py`; a 125-pass regression over the evidence plane/bus/packages/queue slices, ruff zero. Canonical full run measured **1879 passing / 1879 collected / 0 failed** in 5181.29s (1:26:21).

**FX/Crypto research classification (2026-11-14, RMI-01 extension).** The source registry accepts `source_type=fx|crypto` with the existing `kind=market` Evidence Plane family. Market evidence is accepted under `source_kind=market`. Queue rows optionally persist a validated research context: `market_type`, `candidate_type` (`price_context`, `event_driven`, `volatility_shift`, `session_structure`), `symbol`, and `timeframe`; partial classifications are refused, while unclassified legacy research remains unchanged. The `/research/queue` single and burst contracts carry this metadata, and the bilingual Research Queue view renders it when present. SQLite adds these columns through the additive schema patch; PostgreSQL has an explicit migration. Raw market evidence is not an allowed mission-model input. **Verified (row 879):** 116 focused source/evidence/queue/schema/route tests and the 81-test dashboard honesty suite passed; `scripts\\verify_all.ps1 -SkipSmoke` passed all five gates, including the full suite (**2984 passed, 0 failed**), Ruff, `py_compile`, dashboard TypeScript and Vite build. Live smoke was skipped.

**Bounded FX/Crypto bar intake and MarketPlane capture (2026-11-14, row 880).** `POST /research/market-data/intake` accepts already-fetched normalized OHLC windows; `POST /research/market-data/capture` captures the canonical `MarketPlane` cache with `allow_pull=False`, so it never starts a feed fetch. Both require an active source registered as `source_type=fx|crypto` with `kind=market`, and the requested symbol must be in its declared coverage. Provider, source URI and optional partner attribution come from the registry; the capture record additionally preserves the MarketPlane technical source, version, read time and freshness. The validator requires a supported timeframe, positive finite prices, strictly chronological unique timestamps, consistent OHLC, and at most 500 bars / 262,144 UTF-8 bytes; traded `volume` and `tick_volume` remain distinct optional fields. `market_data_json` retains actual normalized values in the existing Evidence Plane row; canonical SHA-256 makes repeated captures of the same bar version idempotent while excluding capture-time fields. Evidence list reads return an availability flag rather than the bar payload; one-row intake/detail reads preserve access to the data. This adds no feed process, MarketPlane write, candidate enqueue, model input, order, or trading authority. SQLite is additive and PostgreSQL has an explicit migration. **Verified:** 94 focused market/evidence/API/catalogue/schema regression tests passed; `scripts\\verify_all.ps1 -SkipSmoke` passed all five gates with **2999 passed, 0 failed**, plus Ruff, `py_compile`, dashboard TypeScript and Vite build. Live smoke was skipped.

**Operator-scored market evidence to Research Queue (2026-11-14, row 881).** `POST /research/queue/from-market-evidence/{evidence_id}` explicitly connects an existing market-evidence item to the existing scored queue. The operator must supply the question, candidate type and all six 0..1 priority dimensions; the API refuses missing or invalid values rather than defaulting them. It derives market type, symbol and timeframe from the stored market payload and pins the one evidence citation, refusing non-market/missing-bar evidence, caller-supplied derived fields and timeframes unsupported by the queue. The queue computes its aggregate priority with `ResearchPriorityScorer`; this route does not auto-enqueue at intake/capture, invent research content or scores, or pass raw bars to the model. Queue score validation now also rejects booleans and non-finite values. **Verified:** 74 focused market-evidence/queue/route tests passed, with 77 passing when the route-catalogue tests are included; Ruff passed. `scripts\\verify_all.ps1 -SkipSmoke` passed **5/5 gates**, including **3006 passed, 0 failed**, `py_compile`, dashboard TypeScript and Vite build. Live smoke was skipped.

**Evidence-to-queue operator workflow in TAIG Dash (2026-11-14, row 882).** The Evidence tab now shows a queue action only when `source_kind=market` and the API says `market_data_available=true`. Its bilingual form starts blank, requires the question, supported candidate type and all six bounded priority dimensions, and submits through the typed `lib/api.ts` service to row 881's API. It displays the server's item ID/priority and refreshes the queue after success; backend refusals remain visible as errors. No row, score, or question is fabricated, and there is no direct page-level fetch or queue write. **Verified:** 3 focused dashboard-honesty guards passed; `scripts\\verify_all.ps1 -SkipSmoke` passed **5/5 gates**, with **3008 passed, 0 failed**, plus Ruff, `py_compile`, dashboard TypeScript and Vite build. Live smoke was skipped.

**Deterministic market-window analysis (2026-11-14, row 883).** `GET /research/market-data/{evidence_id}/analysis` revalidates the Evidence Plane's stored OHLCV and returns bounded descriptive statistics only: first-to-last close change, up/down/unchanged close steps, mean intrabar range divided by open, mean absolute simple close change, sample standard deviation of close changes, and maximum close drawdown. Close changes are unannualized; sample deviation is `null` when fewer than two close-to-close observations exist. Non-finite derived metrics are refused. The versioned response carries a normalized window fingerprint plus the evidence record's original content hash and never transports raw bars. A bilingual, lazy Evidence-tab panel displays the summary only when stored bars are confirmed; errors remain visible. This does not feed the mission model or create predictions, strategies, signals, orders, or promotions. **Verified:** 110 focused market-data/dashboard tests passed; `scripts\\verify_all.ps1 -SkipSmoke` passed **5/5 gates**, with **3016 passed**, Ruff, `py_compile`, dashboard TypeScript and Vite build. Live smoke was skipped.

**RMI-02 (row 750): SSRN + News join the delivery seams (External Intelligence expansion).** The proven path `External Source -> n8n -> API -> Canonical State` now covers four families through the SAME normalisation, de-duplication, evidence and provenance as every shipped row -- new sources never create Strategies. `providers/sources.py` gains `normalize_ssrn_paper` (the abstract is the paper's claim and lands in `hypothesis`; keywords map to markets/regimes only on the known vocabulary, an unknown keyword stays in the note; provenance not reported is carried as "no provenance reported") and `normalize_news_article` (a story is NOT a hypothesis -- only the publisher's own summary becomes one, a body never is; markets come only from an explicit symbol list against `KNOWN_MARKET_SYMBOLS`, never from scanned prose), both pure and deterministic (`payload_hash` from `canonical_hash`, so re-delivery stores once). `KNOWN_SOURCE_KINDS` gains `news` (the plane could not receive news at all before) and `EXTERNAL_SOURCE_KINDS` follows; news rows are audited by the existing 7th-kind evidence drift like any other external family. `POST /webhooks/ssrn` + `POST /webhooks/news` reuse the `_deliver_webhook` / `EvidenceIntakeBus` receipt contract: the URL fixes the family (a payload claiming another `source_kind` is refused with `kind_mismatch` -- a news story cannot be delivered as an SSRN paper), dict = one raw item, list = a burst, 409 `no_principal` / 400 `invalid_delivery` / 503 `store_unavailable`; the tenancy report's `evidence_plane` block and `ownership_enforced_on` name all four seams. Every receipt and record carries `is_authorisation: False` and names the Risk Governor; external evidence starts at trust ladder 1, and the flow stays External Intelligence -> Evidence -> Research Queue. 14 new tests (`tests/test_evidence_sources.py` +9, `tests/test_operations/test_evidence_bus.py` +5); a 77-pass regression over the evidence plane/sources/routes/bus slices, ruff zero. Canonical full run measured **1890 passing / 1893 collected / 2 failed + 1 error in 4855.64s (1:20:55)**: all three non-passing markers are the documented load/infra markers -- the `test_system_health.py` market-feed pair (both sides failed this cycle through their shared feed state while the live host publishes a fresh feed) plus `test_challenge_durability.py::test_the_peak_is_written_and_reloaded_through_the_ordinary_paths` (uvicorn-subsystem HTTP under load) -- re-passed in isolation (3 passed in 116.02s).

| Item | Status | Evidence |
|---|---|---|
| SSRN + News normalisers | Implemented | `providers/sources.py::normalize_ssrn_paper` / `normalize_news_article`; pure, deterministic, honest absence |
| `news` known source kind | Implemented | `KNOWN_SOURCE_KINDS` + `EXTERNAL_SOURCE_KINDS`; external evidence starts at trust ladder 1 |
| Raw-shaped seams | Implemented | `POST /webhooks/ssrn` + `POST /webhooks/news` via `_deliver_webhook`; pinned-kind mismatch refused |
| Tenancy naming | Implemented | `_tenancy_report()` `evidence_plane` + `ownership_enforced_on` name all four seams |
| Tests | Implemented | 14 tests; regression 77 passed (plane + sources + routes + bus); ruff clean |

**TAIG Dash (row 751): the five research surfaces go live on the dashboard.** `TAIG Dash/src/components/pages/IntelligencePage.tsx` (nav entry `intelligence`) renders Research Sources (`GET /research/sources`), Research Queue (`GET /research/queue` + `GET /research/queue/summary`), New Intelligence (`GET /research/packages` -- what a Paperclip/CrewAI mission returns into the canonical core), Evidence (`GET /evidence` + the trust ladder from `GET /research/trust`) and Active Research (`GET /research/queue?status=active`) -- all through `lib/api.ts` +6 typed loaders and `lib/useData`, EN/AR, with the live/mock banner, a refresh, `EmptyState` when the store is empty and `--` for absent fields; the page carries no inline row data and never imports the mock catalogue. The same row fixes the filter drift row 750 left behind: `GET /evidence`'s `source_kind` validation now reads `KNOWN_SOURCE_KINDS`, so `news` (and any future family) is readable through the filter while an unknown family is still `invalid_filter`. Known follow-up, stated honestly: the legacy Research workspace's own board/notes/scenarios remain static demo content -- they are outside these five surfaces and are pinned by no guard yet. 4 new tests (+1 evidence routes, +3 dashboard honesty guards); a 178-pass regression over the research slices + dash honesty, ruff zero; `tsc --noEmit` + `vite build` pass. Canonical full run: **1897 passing / 1897 collected / 0 failed** in 7497.24s (2:04:57) -- all load markers passed this cycle.

| Item | Status | Evidence |
|---|---|---|
| IntelligencePage (5 surfaces) | Implemented | `TAIG Dash/src/components/pages/IntelligencePage.tsx`; EmptyState + live/mock banner, no inline data |
| +6 typed service loaders | Implemented | `TAIG Dash/src/lib/api.ts` -- sources/queue/summary/evidence/trust/packages, empty fallbacks only |
| Shell wiring | Implemented | `AppShell.tsx` `Page` union + NAV_EN/NAV_AR `intelligence` + render branch |
| `/evidence` filter reads the shared vocabulary | Implemented | `operations/api.py::list_evidence` validates against `KNOWN_SOURCE_KINDS` (news included) |
| Honesty guards | Implemented | 3 tests in `tests/test_operations/test_dashboard_honesty.py` (registered routes only, no mock rows + EmptyState, five tabs wired) |
| Tests | Implemented | 4 tests; regression 178 passed (plane + sources + routes + bus + packages + queue + dash honesty); ruff clean |


**Unified Interface System (row 753):** One system, three surfaces (User/Control/Developer), spec D:\Unified Interface System; no UI->DB; UI never source of truth (EmptyState/--); XTAIG utility never trade gate; recommendations -> RESEARCH->VALIDATION->GOVERNANCE. UX roadmap UX-01..UX-14; start UX-01 then UX-02/03.

**RMI-03 (row 752):** research_missions (27th)+deterministic 4-role crew+report-only Ollama router+9th checker drift; deliver fail-closed via ResearchKnowledgeFactory. The bounded model-assisted runner is an opt-in extension recorded in row 779: it persists runs, requires explicit model-processing confirmation, uses only supported source-provided abstracts/summaries, and returns a draft without delivery or trade authority. Canonical run: 1931 passing / 1932 collected / 0 failed + 1 error in 5939.85s (01:38:59) -- the error is the uvicorn-boot marker `test_a_trailing_peak_survives_a_restart`, re-passed in isolation.

**UX-02 + UX-03 (row 755): the public journey and the user home band.** The homepage journey is now the spec §6 eight-step core loop, walked interactively; the home page renders "Your Investment Intelligence" from six registered routes only.

| Item | Status | Evidence |
|---|---|---|
| Eight-step interactive journey | Implemented | `TAIG Dash/src/components/pages/LandingPage.tsx` — `journey:` EN (01 Observe..08 Improve) + AR (راقب/افهم/تحقق/قرّر/احكُم/نفّذ/تعلّم/حسّن) step rail + detail card (`setActiveStep`); consumer-safe wording, no internal control-plane names |
| Home band (6 tiles) | Implemented | `TAIG Dash/src/components/InvestmentIntelligence.tsx` — Market State, Opportunities, Risk, Strategies, Research, Learning; per-tile LoadingState/ErrorState/EmptyState by own `source`, bilingual heading |
| +3 typed service loaders | Implemented | `TAIG Dash/src/lib/api.ts` — `getRegimeSnapshot` (raw `/regime/state`; `adaptRegime`'s synthetic score never shown), `getOpportunities`, `getResearchSummary`; live-gated + try/catch to `{ok:false, source:"mock", error}` |
| Dashboard wiring | Implemented | `TAIG Dash/src/components/Dashboard.tsx` — time-aware greeting from server identity; fabricated `WIDGETS_EN/AR` catalogue removed, legacy cards gate per-source on EmptyState; band rendered under the header |
| Honesty guards | Implemented | 4 tests in `tests/test_operations/test_dashboard_honesty.py` (journey pairs + interactivity, band routes registered with `@app.get`, band EmptyState/no figures, Dashboard no fabricated fallbacks); 5/5 mutations caught |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, honesty 14 + design 6 = 20 passed, `ruff check .` zero; expected **1941 passing / 1942 collected** pending the next canonical full run |

**Developer Hub (row 756, M11.3): the route catalogue documents itself.** `GET /system/routes` generates route catalogue + contract docs from the registered app; the new Developer Hub page reads only that route.

| Item | Status | Evidence |
|---|---|---|
| Generated catalogue endpoint | Implemented | `operations/api.py::system_routes` (`GET /system/routes`) — derives every entry from `app.openapi()`: method/path/summary/docstring, parameters (name/location/required/type), request body, responses; self-listing; counts from the rows |
| Developer Hub page | Implemented | `TAIG Dash/src/components/pages/DeveloperHubPage.tsx` — groups by path prefix, filter by method/path/summary, per-route contract panel; Loading/Error/Empty by source; EN/AR, paths stay LTR in RTL |
| +1 typed service loader | Implemented | `TAIG Dash/src/lib/api.ts::getSystemRoutes()` — live-gated, try/catch to a zero-row view; types in `types/index.ts` (`SystemRoutesView`, `SystemRoute`, …) |
| Shell wiring | Implemented | `AppShell.tsx` `Page` union + NAV_EN/NAV_AR `developer` (`Developer Hub` / `بوابة المطوّر`) + `CodeIcon` + render branch |
| Honesty guards | Implemented | 3 source guards in `tests/test_operations/test_dashboard_honesty.py` (registered route end to end + shell wiring; `app.openapi()` derivation with no hand-list; bilingual + states + counts-from-payload) + 3 behavioural guards in `tests/test_operations/test_system_routes.py` (self-listing; set-equal to the live schema both ways; required path params / bodies / 2xx); 6/6 mutations caught |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; regressions 26 + 19 + 41 passed; expected **1947 passing / 1948 collected** pending the next canonical full run |

**Surface-wide honesty (row 757, M11.4): the row-751 guards now cover every surface — and the extension caught a live fabrication.**

| Item | Status | Evidence |
|---|---|---|
| Research Workspace fabrication retired | Implemented | `TAIG Dash/src/components/pages/ResearchPage.tsx` — the inline `const DATA` (evidence E-01..E-05, theses T-01..T-03, invented dated notes, 55/25/20 scenario percentages, pre-written "system explanation") removed; the Evidence Board reads `api.getEvidence()` (live `EvidenceRow`: source_kind, evidence_id, headline/topic, trust-ladder colour, created_at, markets) with LoadingState/EmptyState; the scenario sidebar derives from the registered theses' own `scenarios` (first thesis carrying any, symbol-labelled); Notes + AI Explain render EmptyState whose hints disclose not-stored / not-wired (no explain route exists) |
| Registered-route guard | Implemented | `test_dashboard_honesty.py::test_every_service_layer_target_is_a_registered_route` — every root-relative literal in `lib/api.ts` (38: `${baseUrl}` unwrap, template variables → `{}`, trailing-`{}` query targets matched to their registered base) is a route FastAPI registers; extraction pinned to ≥30 so it cannot pass vacuously |
| Page-wide service-layer guard | Implemented | `test_every_shell_surface_reads_through_the_service_layer` — every `components/pages/*.tsx` + Dashboard: no `lib/mocks` import, no inline `const DATA`, no bare `fetch`/`authorizedFetch`, and every reading page declares an absent-state (`EmptyState` / `.length === 0` / `!data`) |
| Research + shell wiring guards | Implemented | `test_research_workspace_reads_live_evidence_and_carries_no_fabricated_rows` (live loaders, 15 banned fabricated literals, states) and `test_every_page_union_member_is_wired_in_the_shell` (all 12 `Page` ids: ≥2 nav entries + a render branch) |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 21 + design 6 + route-catalogue 3 + evidence-routes 18 = 48 passed; 6/6 mutations caught; expected **1951 passing / 1952 collected** pending the next canonical full run |

**Command Center surface (row 758, UX-04): "What requires attention now?" is live on the Dashboard.**

| Item | Status | Evidence |
|---|---|---|
| System Status | Implemented | `TAIG Dash/src/components/Dashboard.tsx` — `/system/health` rendered as it comes: `Object.entries(health.data.components)` per-component chips (server keys prettified, never a hard-coded tile list), `label={health.data.overall}`, `generated_at`, plus the tenancy strip (model / authenticated / acting principal) |
| Attention Queue | Implemented | six payload-derived cards — Review Loop (`/monitoring/review` count/safe/promote/quarantine + first items), Drift Monitor (`/monitoring/drift` alerts/watch/watched + quarantine proposals), Quality Watch (`/monitoring/quality` verdict + three area verdicts), Validation Gates (`/research/gates` failing/passed/pending + failing gate names), Research (`/research/summary` registered/validated + top bottleneck), Promotions (`/research/promotions` by_stage + history count) — each card: Loading → unreachable(`/route`) → EmptyState(`/route`), EN/AR throughout |
| Service loaders | Implemented | 5 new typed loaders in `TAIG Dash/src/lib/api.ts` (`getResearchGates`, `getResearchPromotions`, `getMonitoringDrift`, `getMonitoringQuality`, `getMonitoringReview`) + types in `types/index.ts` (`ResearchGateRow`, `ResearchPromotionsView`, `DriftStatusView`, `QualityStatusView`, `ReviewQueueView`, `TenancyReport`) |
| Honesty guards | Implemented | 3 guards in `tests/test_operations/test_dashboard_honesty.py` — the seven reads end to end (api.ts literal + `@app.get` registration + Dashboard loader call); counts from payload fields with none of the §7 illustration literals and every card keeping its route hint; System Status iterates the server dict with overall + timestamp, hard-coded tiles banned |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 24 + design 6 + route-catalogue 3 + evidence-routes 18 = 51 passed; 6/6 mutations caught; expected **1954 passing / 1955 collected** pending the next canonical full run |

**Governance Center surface (row 759, UX-05): audit + gates + promotions join the change tracker.**

| Item | Status | Evidence |
|---|---|---|
| Four-tab Governance Center | Implemented | `TAIG Dash/src/components/pages/GovernancePage.tsx` — tabs Change Requests (pending/all + approve/deny preserved) / Audit / Validation Gates / Promotions over `getChangeRequests`/`getAudit`/`getResearchGates`/`getResearchPromotions`; the §7 `SYSTEM AUTHORITY → GOVERNANCE OS → APPROVE / VETO` strip; source badge follows the active tab's loader |
| Audit surface | Implemented | `/audit` rows render `entry.id` + category chip + `at` + `action` + `actor` + `detail` straight from `adaptAudit`; empty → EmptyState hint `/audit` |
| Gates + Promotions surfaces | Implemented | gates rows: stage chip + Passed/Failed/Pending verdict + samples/expected value + failing gate names; promotions: `by_stage` chips + per-strategy `kind#value` history events; empty → EmptyState hints `/research/gates` and `/research/promotions` |
| Shell rename | Implemented | `AppShell.tsx` nav `governance` → `Governance Center` / `مركز الحوكمة` (id unchanged; the shell wiring guard still passes) |
| Honesty guards | Implemented | +3 in `tests/test_operations/test_dashboard_honesty.py` — the four registered reads end to end; payload-field rows with four banned fabricated literals, route hints and the §7 strip; 18 UI keys present in both EN and AR catalogues and referenced from the render, loading card + EmptyState present |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 27 + design 6 + route-catalogue 3 + evidence-routes 18 = 54 passed; 6/6 mutations caught; expected **1957 passing / 1958 collected** pending the next canonical full run |

**Research Experience surface (row 760, UX-06): the RMI-03 mission widget joins the research page; row 779 adds opt-in draft execution.**

| Item | Status | Evidence |
|---|---|---|
| Research Missions tab | Implemented | `TAIG Dash/src/components/pages/IntelligencePage.tsx` — sixth tab over `getResearchMissions` / `getResearchMissionsSummary` / `getResearchIntelligence`; summary strip renders total / open / per-status chips from `/research/missions/summary` |
| Bounded mission runner | Implemented | `research/missions/runner.py` + `ResearchMissionRunRepository` — opt-in `TRADERAIG_RESEARCH_MISSION_RUNNER=1`, API-process worker, atomic/idempotent enqueue and persisted steps/results; each API run requires `confirm_model_processing: true`, exact configured-model match, source-content and size bounds; read-only status exposes input readiness and unsupported input is refused before enqueue; no automatic package delivery or trade authority |
| Run API + dashboard | Implemented | `POST`/`GET /research/missions/{mission_id}/run`; bilingual dashboard action uses explicit browser confirmation, shows persisted status/errors/draft, and remains disabled when the runner/model is unavailable |
| Content boundary | Implemented | Only source-provided arXiv/SSRN abstracts and news summaries are available as `research_content`; market-only or other unsupported evidence is marked ineligible and refused before enqueue; no full-text fetch or transmission |
| §6 mission widget | Implemented | `MissionCard` — Question from `brief`, queue problem, Data-required checklist from the four crew seats, AI Workforce chips (`role · task_class · model`), Evidence count from the delivered package's `evidence_ids`, Experiments as the honest em dash, next step from the lifecycle status, failed note + delivered package line from the payload |
| Ollama intelligence router | Implemented | `RouterCard` — probe reachable chip, local model count, configured model, tiers, task routes with their model/source, cloud-fallback wired state + note; absent → EmptyState hint `/research/intelligence` |
| Honesty guards | Implemented | +4 in `tests/test_operations/test_dashboard_honesty.py` — the three original registered reads plus the GET/POST run routes; widget fields remain payload-derived, and the runner action requires explicit bilingual confirmation; 35 UI keys present in EN and AR and referenced from the render, loading + EmptyState present |
| Gates | Implemented | Focused mission/domain/API/evidence regression: 62 passed; dashboard honesty slice: 4 passed; targeted Ruff + py_compile pass; dashboard `tsc --noEmit` + `vite build` pass; live smoke 7/7. The canonical `verify_all.ps1` run now measures 2969 passed / 0 failed, with all 6 gates green; the challenge-registry isolation test now injects its own registry instead of seeding the process-wide singleton |

**Strategy Builder surface (row 761, UX-07): the §6 word → Specification → Ambiguities path is live over the vetted intake.**

| Item | Status | Evidence |
|---|---|---|
| Strategy Builder page | Implemented | `TAIG Dash/src/components/pages/StrategyBuilderPage.tsx` — Build tab (propose form → `api.proposeIntake` → vet result card: status/verdict chips, ambiguities with phrase/meaning/resolved_to, assumptions/reasons/warnings, required data + feature counts, test trades/stage, registry id) + Board tab (`api.getIntakeBoard` over `GET /strategies/intake`: entry cards with created_at/requester, loading → EmptyState hint `/strategies/intake`) |
| §6 governed ladder | Implemented | contract strip VETTED → RESEARCH → BACKTEST → WFO → MONTE CARLO → STRESS → PAPER → GOVERNANCE under the live/mock banner with the no word→Live shortcut note; static copy that never claims an entry's position |
| Shell wiring | Implemented | `AppShell.tsx` nav id `builder` — `Strategy Builder` / `منشئ الاستراتيجيات` between Strategy Lab and Paper Workflow, new WandIcon, render branch, `Page` union extended |
| Service + types | Implemented | `TAIG Dash/src/lib/api.ts` — `getIntakeBoard` (GET `/strategies/intake` → entries) + `proposeIntake` (POST `/strategies/intake`, no client-supplied identity); 5 Intake types in `src/types/index.ts` (`IntakeSpec`, `IntakeAmbiguity`, `IntakeVet`, `IntakeTestResult`, `IntakeEntry`) |
| Honesty guards | Implemented | +3 in `tests/test_operations/test_dashboard_honesty.py` — the intake route end to end (service literal + registered GET and POST + loader calls, no direct postJson, shell nav/render); board fields payload-derived with four fabricated entry literals banned and the route hint kept; 38 UI keys present in EN and AR and referenced from the render, loading + EmptyState present |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 33 + design 6 + route-catalogue 3 + evidence-routes 18 = 60 passed; 6/6 mutations caught; expected **1963 passing / 1964 collected** pending the next canonical full run |

**Strategy Lab AI segment (row 762, UX-08): the DSPy compiler status, model registry and program-version ledger join the lab page.**

| Item | Status | Evidence |
|---|---|---|
| AI Programs tab | Implemented | `TAIG Dash/src/components/pages/StrategyLabPage.tsx` — fifth tab `ai` beside contracts / observations / promotions / audit; compiler status card (enabled chip, DSPy version, installed, configured model, gate env, reason, governance contract), school programs (program_id + school chip + modules + input→output forms), metric weights, corpus observation counts |
| Model registry | Implemented | `getDspyModels` over `GET /research/dspy/models` — providers (key present / reachable / model count), configured + auto model, local models with sizes, swap contract note, `local_reachable` state; absent → EmptyState hint `/research/dspy/models` |
| Program versions | Implemented | `getDspyRegistry` over `GET /research/dspy/registry` — payload `count` header + per-version program / status chip / optimizer / validation / created_at; absent → EmptyState hint `/research/dspy/registry` |
| Service + types | Implemented | 3 typed loaders in `TAIG Dash/src/lib/api.ts` (`getDspyStatus`, `getDspyModels`, `getDspyRegistry` over the registered `/research/dspy/*` GETs) + 6 DSPy view types in `src/types/index.ts` |
| Honesty guards | Implemented | +3 in `tests/test_operations/test_dashboard_honesty.py` — the three reads end to end (service literal + registered GET + loader call, no direct postJson, tab wired); every AI field payload-derived with four fabricated registry literals banned and all three route hints kept; 38 UI keys present in EN and AR and referenced from the render, loading + EmptyState present |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 36 + design 6 + route-catalogue 3 + evidence-routes 18 = 63 passed; 6/6 mutations caught; expected **1966 passing / 1967 collected** pending the next canonical full run |

**XTAIG Economy surface (row 763, UX-09): service access, the product catalogue and the wallet join the app over the payments routes.**

| Item | Status | Evidence |
|---|---|---|
| Economy page | Implemented | `TAIG Dash/src/components/pages/EconomyPage.tsx` — guardrail card (XTAIG is utility, never a trade gate), service-access band (wallet balance, settled charges, mode, provider), §6 utility table (seven service lines, access derived from the live payments state), provider-status card, product catalogue, acting-identity entitlements, §6 Earn→Reward rail, wallet ledger; each card loading → EmptyState with a route hint |
| Service + types | Implemented | 4 typed loaders in `TAIG Dash/src/lib/api.ts` (`getPaymentsStatus` / `getPaymentProviders` / `getWallet` / `getProducts` over the registered `/payments/*` GETs) + 8 payment view types in `src/types/index.ts` |
| Shell | Implemented | `AppShell.tsx` — nav id `economy` (`XTAIG Economy` / `اقتصاد XTAIG`) between Subscriber and Governance, new CoinIcon, `Page` union extended, render branch passing `lang` + `user` |
| Honesty guards | Implemented | +3 in `tests/test_operations/test_dashboard_honesty.py` — the four reads end to end (service literal + registered GET + loader call, no direct postJson, shell wired); every economy field payload-derived with fabricated economy literals banned and all four route hints kept; 67 UI keys present in EN and AR and referenced from the render, loading + EmptyState present |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 39 + design 6 + route-catalogue 3 + evidence-routes 18 = 66 passed; 6/6 mutations caught; expected **1969 passing / 1970 collected** pending the next canonical full run |

**Developer Home reads the measured verification run, and the Source-of-Truth Explorer joins the Developer Hub (row 764, UX-10).**

| Item | Status | Evidence |
|---|---|---|
| Verification route | Implemented | `GET /system/verification` in `operations/api.py` → `operations.verification.latest()`; read-only, never raises, `present:false` when no run was recorded |
| Measurement seam | Implemented | `operations/verification.py` (`parse_pytest_summary` / `normalize_gates` / `record` / `latest`) + `scripts/verify_all.ps1` records each gate's verdict and the pytest summary best-effort into `.data/verification.json` |
| Developer Home band | Implemented | `TAIG Dash/src/components/pages/DeveloperHubPage.tsx` — version tile (`/health`), repository-health tile (`/system/health`: overall + component count), verification tile (`/system/verification`: per-gate PASS/FAIL + measured test counts + run time), all EN/AR with loading + EmptyState; plus the §8 Source-of-Truth Explorer |
| Service + types | Implemented | 2 view types (`HealthView` / `VerificationGate` / `VerificationView`) in `src/types/index.ts` + 2 loaders (`getHealth`, `getVerification`) in `src/lib/api.ts` |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` + 5 behavioural tests in the new `tests/test_operations/test_verification.py` |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 42 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 = 74 passed; 6/6 mutations caught; expected **1977 passing / 1978 collected** pending the next canonical full run |

**Architecture Explorer renders the five planes from a static, self-checking registry (row 765, UX-11).**

| Item | Status | Evidence |
|---|---|---|
| Registry | Implemented | `TAIG Dash/src/lib/architecture.ts` — 11 nodes over DATA / RESEARCH / DECISION / GOVERNANCE / EXECUTION, each with the §8 nine fields (Purpose / Authority / Inputs / Outputs / Dependencies / API / Tests / Security / Change History) |
| Component | Implemented | `TAIG Dash/src/components/pages/ArchitectureExplorer.tsx` — plane tabs + expandable nodes, EN/AR, select-a-node + empty-plane states; rendered inside `DeveloperHubPage.tsx` |
| Honesty | Implemented | every `api` entry is a registered FastAPI route, every `tests` entry is an existing repo path, and each Change History token names a milestone or decision row present in `PROJECT_MAP.md` (all three enforced by the guards) |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 45 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 = 77 passed; 6/6 mutations caught; expected **1980 passing / 1981 collected** pending the next canonical full run |

**The Roadmap Explorer reads PROJECT_MAP.md live (row 766, UX-12).**

| Item | Status | Evidence |
|---|---|---|
| Roadmap route | Implemented | `GET /roadmap/status` in `operations/api.py` → `operations.roadmap.build()`; read-only, a request-time parse of `PROJECT_MAP.md`, `present:false` when the file is missing |
| Parser seam | Implemented | `operations/roadmap.py` — milestone phases (`### Phase N` + `\| M<phase>.<n> \| goal \| status \|`, done == the check marker), recent DECISION_LOG rows (newest-first, bold title as summary) and the `- [ ]` open work; every count a sum over parsed rows |
| Explorer | Implemented | `TAIG Dash/src/components/pages/RoadmapExplorer.tsx` — counts band, phase progress + expandable item lists (ref/goal/status/done), open work, decision log; EN/AR with loading + EmptyState; mounted in `DeveloperHubPage.tsx` |
| Service + types | Implemented | `getRoadmap` in `src/lib/api.ts` + `RoadmapView` / `RoadmapPhase` / `RoadmapMilestone` / `RoadmapDecisionRow` / `RoadmapWorkItem` / `RoadmapCounts` in `src/types/index.ts` |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` + 3 behavioural tests in the new `tests/test_operations/test_roadmap.py` |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 48 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 + roadmap 3 = 83 passed; 6/6 mutations caught; expected **1986 passing / 1987 collected** pending the next canonical full run |

**The AI Workforce surface ships (row 767, UX-13).**

| Item | Status | Evidence |
|---|---|---|
| Workforce registry | Implemented | `TAIG Dash/src/lib/workforce.ts` — the section-8 org chart (CEO / CTO / Research Director + 3 research seats + 4 engineering seats), the four runtime layers (Paperclip / CrewAI / Ollama / engineering workers) and the AI Action Gateway's four forbidden actions; every `observes` entry is a route FastAPI registers |
| Explorer | Implemented | `TAIG Dash/src/components/pages/AIWorkforceExplorer.tsx` — roster grouped by runtime layer (mission / layer / router task class / observed route), the gateway banner, the live Ollama router and the live mission ledger; EN/AR with loading + EmptyState; mounted in `DeveloperHubPage.tsx` |
| Live reads | Reused | `GET /research/missions`, `GET /research/missions/summary`, `GET /research/intelligence` via `getResearchMissions` / `getResearchMissionsSummary` / `getResearchIntelligence` in `src/lib/api.ts` — no new backend route, no UI write |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` — the live half is service-layer literals + registered GETs + page loader calls, the roster cites only registered routes and covers the ten seats with the four gateway actions, and the surface derives every live field from the payloads with EN/AR keys and visible states |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 51 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 + roadmap 3 = 86 passed; 6/6 mutations caught; expected **1989 passing / 1990 collected** pending the next canonical full run |

**The Research Factory surface ships (row 768, UX-14).**

| Item | Status | Evidence |
|---|---|---|
| Pipeline read | Implemented | `GET /research/factory` in `operations/api.py` \u2014 `RESEARCH_FACTORY_STAGES` (the twelve \u00a78 line-140 stages in spec order) + `_research_factory_pipeline()`: every `count` read live from the same canonical service the individual surfaces read (sources summary, evidence plane, queue summary, mission summary, lab registry, change-request store); a store that cannot be read, or the Ollama processing layer, reports `count: null` \u2014 read-only, `is_authorisation: False`, never a guess |
| Stage catalogue | Implemented | `TAIG Dash/src/lib/researchFactory.ts` \u2014 bilingual EN/AR name + note per stage; every `reads` entry is a route FastAPI registers |
| Explorer | Implemented | `TAIG Dash/src/components/pages/ResearchFactoryExplorer.tsx` \u2014 the pipeline top-to-bottom with each stage's live count (null renders `--`), the reads chip and the live/mock banner; loading + Error + EmptyState; mounted in `DeveloperHubPage.tsx` |
| Live read | New | `getResearchFactory` in `src/lib/api.ts` targets `authorizedFetch("/research/factory")`; `ResearchFactoryView`/`ResearchFactoryStage` added to `src/types/index.ts` |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` + 3 behavioural tests in `tests/test_operations/test_research_factory.py` (twelve canonical stages in order as stage+count; every figure equals its underlying surface's live read; registered read-only GET claiming no authority) |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 54 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 + roadmap 3 + factory 3 = 92 passed; 6/6 mutations caught -> MEASURED in the canonical full run: **1995 passing / 1996 collected / 0 failed + 1 error in 5722.18s (1:35:22)** -- the single non-passing marker is the documented uvicorn-boot marker 	est_challenge_durability.py::test_a_trailing_peak_survives_a_restart, re-passed in isolation (1 passed in 124.27s); the 14 tests of rows 766-768 produced zero product-code failures |

**The Risk Center surface ships (row 769, UX-15).**

| Item | Status | Evidence |
|---|---|---|
| Status band | Implemented | `TAIG Dash/src/components/pages/RiskCenterPage.tsx` \u2014 the spec \u00a77 band (Risk Status LOW + Daily Loss / Max Drawdown / Exposure / Concentration / Challenge / Governor) as seven tiles, each derived from a live payload: `/risk/state` (`daily_pnl`, `current_drawdown`, breach list), `/portfolio/state` (`gross_exposure`, `concentration.top_share`), `/challenge/status` (managed / can_open_new_position / program / headroom) and `/risk/policy/limits` (policy_source + enforced-gate count); EN/AR with loading + Error + EmptyState |
| TRADE BLOCKED affordance | Implemented | the \u00a77 rejection copy (Reason / Source Risk Governor / Action No override available) rendered once the challenge refuses a new position or the latest veto is a hard block |
| Mocks retired | Implemented | the four inline fabricated arrays (`mockWarnings`/`mockExposures`/`mockConstraints`/`vetoesFallback`) are gone; an absent source renders Loading/Error/Empty instead |
| Live reads | New | `getPortfolioState` targets `authorizedFetch("/portfolio/state")` and `getChallengeStatus` targets `authorizedFetch("/challenge/status")` in `src/lib/api.ts`; `PortfolioStateView`/`ChallengeStatusView`/`ChallengeDimension` added to `src/types/index.ts`; `adaptPortfolioState`/`adaptChallengeStatus` added to `src/lib/adapters.ts` |
| Tests | Implemented | +3 source guards in `tests/test_operations/test_dashboard_honesty.py` (routes end to end with no postJson; the band derives from payloads with the TRADE BLOCKED affordance and fabricated literals banned; EN/AR keys referenced + loading/Error/EmptyState + mocks retired) |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; honesty 57 + design 6 + route-catalogue 3 + evidence-routes 18 + verification 5 + roadmap 3 + factory 3 = 95 passed; 6/6 mutations caught; expected **1998 passing / 1999 collected** pending the next canonical full run |

**The Execution Center surface ships (row 770, UX-16).**

| Item | Status | Evidence |
|---|---|---|
| Read-only truth route | Implemented | `GET /execution/truth` in `operations/api.py` -- read_only, is_authorisation False, source overlay; aggregates state.orders + state.open_positions() + state.account with the experience ledger |
| Order pipeline + metrics | Implemented | `TAIG Dash/src/components/pages/ExecutionCenterPage.tsx` renders the section-7 pipeline (intent / order / ack / fill / position / close / real PnL) and truth metrics (win-rate / rejections / avg slippage / avg latency / fees / realized + unrealized PnL / total volume), every tile dipping a payload field with \u2014 for the absent value; loading + Error + EmptyState |
| Attribution + account | Implemented | venues (order venues + account broker), account strip, and the order cards (venue_order_ref / risk_decision_id / strategy_id / slippage) and position cards, plus the Learning tab |
| Live reads | New | `getExecutionTruth` targets `authorizedFetch("/execution/truth")` in `src/lib/api.ts`; `ExecutionTruthView` family in `src/types/index.ts`; `adaptExecutionTruth` in `src/lib/adapters.ts`; AppShell nav (Execution Center / مركز التنفيذ) |
| Tests | Implemented | +3 source guards in `test_dashboard_honesty.py` (route + service + loader with no postJson; word-boundary-pinned payload fields, no fabricated literals, no inline mocks; EN/AR keys + states) and +3 behavioural tests in `test_execution_truth.py` (registered read-only with stable reads; lifecycle equals a fresh derivation; empty store reports empty) |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; slice 101 passed; 6/6 mutations caught; expected **2004 passing / 2005 collected** pending the next canonical full run |

**The Learning Center surface ships (row 771, UX-17).**

| Item | Status | Evidence |
|---|---|---|
| Honest learning surface | Implemented | `TAIG Dash/src/components/pages/LearningPage.tsx` evolves (never a new page): four tabs -- Experience Records (`/learning/experiences`), Learning Split (`/learning/split`), Drift (`/monitoring/drift`), Recommendations (`/recommendations`) -- read-only, payload-derived truth with the `recommended \u2260 automatically applied` banner, four progress cards, EN/AR + RTL with loading + Error + EmptyState, and no fabricated rows (LRN-018 / +$1,740 / 4-6 retired) |
| Types + live reads | New | `LearningSplitView` / `DriftSignalView` / `StrategyLearnRow` / `ResearchLearnView` / `ExecutionLearnView` in `src/types/index.ts` (payloads already match the types -- no adapters); `getLearningSplit` + `getMonitoringDrift` in `src/lib/api.ts`; AppShell nav (Learning Center / \u0645\u0631\u0643\u0632 \u0627\u0644\u062a\u0639\u0644\u0651\u0645) |
| Tests | Implemented | +3 source guards in `test_dashboard_honesty.py` (now 63: the four reads end to end; word-boundary-pinned split/drift/recommendation fields with fabricated literals, protected-key loss and inline mocks banned; EN/AR keys + states) and +3 behavioural tests in `test_learning_center.py` (registered read-only stable reads; split == fresh ledger + corpus derivation, drift == fresh DriftMonitor, recommendations == live board + staged + vetoes; empty ledger -> execution 0 / drift 0 while research mirrors the real corpus) |
| Gates | Implemented | `tsc --noEmit` 0, `vite build` 0, `ruff check .` zero; slice 98 passed (incl. `tests/test_drift.py` + the new file); 6/6 mutations caught; expected **2007 passing / 2008 collected** pending the next canonical full run |

**The Learning Center exposes the opt-in autonomous loop status (row 884).**

| Item | Status | Evidence |
|---|---|---|
| Autonomous status | Implemented | A bilingual, read-only tab loads the registered `GET /ops/autonomous/status` through `lib/api.ts`. It reports the live opt-in/running state, interval, cycle/applied totals, last-cycle outcomes and errors, recent loop errors, and the ReviewLoop contract; it adds no start/stop/cycle action. |
| Authority copy | Corrected | The banner and review-queue hint now state that an opted-in Autonomous Operations loop can apply eligible transitions through ReviewLoop. The page itself remains read-only and claims no trading authority. |
| Tests | Verified | The dashboard route/service/loader, payload-field and bilingual-state guards were extended; the existing autonomous-status route test pins all displayed contract fields. **96** focused dashboard/autonomous tests passed. |
| Gates | Verified | `scripts\\verify_all.ps1 -SkipSmoke` passed **5/5 gates**: Ruff, `py_compile`, full suite (**3016 passed**), dashboard `tsc --noEmit`, and Vite build. Live smoke was not run. A temporary Vite preview served the public page, but the API on `127.0.0.1:8000` refused connections, so the authenticated Learning Center visual check remains pending. |

**The User Services Center ships as a read-only live view (row 832, UX-18).**

| Item | Status | Evidence |
|---|---|---|
| Services Center | Implemented | `TAIG Dash/src/components/pages/ServicesCenterPage.tsx` combines the authenticated identity/session (`GET /auth/session`), subscription plan/status/recorded expiry/capabilities, owner-scoped trading accounts and product entitlements, plus a five-entry billing preview from the existing owner-guarded `GET /payments/wallet/{user_id}` only when the API confirms an authenticated identity; each source has independent provenance and loading/unavailable/empty states, and mock/fallback records are never rendered |
| Acting plan contract | Corrected | `GET /users/current/plan` resolves `_acting_actor()` (the `owner_scope()` authority), returns the recorded subscription status, and derives capability access from `identity.can()` rather than the stored entitlement set |
| Subscription expiry | Automated | The API lifespan checks expiry immediately at startup and every 60 seconds; the existing identity transition sets due ACTIVE subscriptions to EXPIRED, clears their plan entitlements, and persists/audits the transition. Failures are logged and retried on the next cycle; the loop is cancelled at API shutdown and never closes existing executions |
| Shell + language | Implemented | AppShell nav id `services`, English and Arabic labels, page branch; no write actions or user-id input are introduced |
| Tests | Implemented | `tests/test_operations/test_api_live_feeds.py` pins acting-identity plan selection and effective capability state; existing auth tests pin that `/auth/session` never invents an identity; `tests/test_operations/test_dashboard_honesty.py` pins all four registered reads, provenance states, and read-only wiring |
| Gates | Verified | Targeted API + dashboard honesty tests, identity expiry tests, `ruff check` on modified Python files, dashboard `tsc --noEmit`, and `vite build` |

**The post-RMI roadmap is ratified (row 772, S1..S12 + the Autonomous Improvement Loop).**

| Item | Status | Evidence |
|---|---|---|
| Planning surface | Ratified | `PROJECT_MAP.md` gains the Post-RMI Roadmap block: each S-phase maps to a docking point already in the repo (Strategy Lab/registry for S1-S2, Workforce row 767 + mission crew for S3, Phase A portfolio for S4, MT5/CEX adapters + Execution Truth row 770 for S5, payments wallet rows 744-745/763 for S6, registry+wallet for S7, Research Knowledge Factory rows 746-748/752 for S8, Evidence Plane rows 746-750 for S9, Developer Hub row 756 for S10, provider registry row 743 for S11, bilingual surfaces for S12, Learning Center row 771 for the Autonomous Improvement Loop with ReviewLoop always the arbiter) |
| Ordering | Bound | RMI-04 (Research->Strategy) and RMI-05 (Strategy Asset/Economy) stay open; S1 Strategy Factory is the next large project only after RMI-01 -> RMI-05 all close |
| Tests | Unchanged | Zero code, zero new tests -- expected 2007 passing / 2008 collected pending the next canonical full run |

## Appendix D - Production live MT5 endpoints and semantics (2026-10-20)

This appendix documents the **live** MT5 surface exactly as the running code
serves it, so a production operator reads the contract from the API rather than
from a plan. Every row below is derived from `operations/api.py` and
`operations/live_engine.py`, not from an earlier design note. Where a value is
absent or a desk is off, the endpoint says so; no row implies authority the
Risk Governor has not granted.

### Read paths (no trade authority)

| Endpoint | Semantics | Notes |
|---|---|---|
| `GET /mt5/status` | Terminal/connection status straight from `mt5_adapter.status()` | Read-only. No credential or order data. |
| `GET /mt5/positions` | Open positions from the caller's canonical state (`_caller_state().open_positions()`) | Owner-scoped; the caller sees only its own positions. |
| `GET /mt5/history` | The experience ledger rows (`ledger.all()`) | Executed fills with their attribution, not the broker's raw deal list. |
| `GET /mt5/engine` | Arm state + promotion-cleared strategies + engine status | Read-only and **not** entitlement-gated on purpose: an operator must be able to see that live trading is *not* armed without holding `CAN_TRADE`. `armed` and `promotion_cleared` are reported separately so a single "ready" boolean cannot hide which of the two is missing. |

### State paths (CAN_TRADE gated)

| Endpoint | Semantics | Notes |
|---|---|---|
| `POST /mt5/connect` | Connect the terminal | `_guard(CAN_TRADE)`. |
| `POST /mt5/sync` | One sync cycle (optional `symbols`) then returns the caller's account + open positions + the sync result | `_guard(CAN_TRADE)`; the account/positions returned are the caller's. |
| `POST /mt5/watcher` | Start the watcher (optional `interval_seconds`, `symbols`) | `_guard(CAN_TRADE)`. |
| `POST /mt5/engine/start` | Start the live decision loop, placing **real venue orders** | Gated three ways: `CAN_TRADE`, the `MT5_LIVE_TRADING` arm flag, and at least one promotion-cleared strategy. Refusal reasons are returned (403/409), never swallowed. The engine re-checks the arm flag and the cleared set itself, so this route is convenience, not the security boundary. |
| `POST /mt5/engine/stop` | Stop the live decision loop | `_guard(CAN_TRADE)`. |

### Semantics that define the safety posture

- **Default-off arming.** `MT5_LIVE_TRADING` must be set explicitly; unset means
  the engine refuses to start (403, same convention as `CEX_LIVE_ALLOWED`). The
  arm flag is the *only* thing that turns the live rail on, and it is re-checked
  inside `LiveEngine.start()` (fail-closed), not trusted from the route.
- **Promotion-cleared only.** `promotion_cleared_strategies()` reads the
  persisted registry; only strategies at the paper/production stage are eligible.
  With none cleared, the governor would veto every candidate, so the route
  refuses rather than start a desk that can never trade.
- **One account, one desk (mutual exclusion).** Starting the live engine stops
  the paper desk (and vice-versa). A paper fill reported against a live account
  that never took it is worse than either desk being plainly off, so the rule is
  visible at both the route and the engine seam.
- **Strategy linkage required at order time.** The live adapter runs
  `RiskGovernor(require_strategy_linkage=True)`; an order without a linked,
  promotion-cleared strategy is refused by the governor, which remains the only
  trade authority.

### Authentication posture (28.19, updated 2026-10-20)

Session enforcement is **ON by default**: `AuthService.enforcement_enabled()` is
True when `TRADERAIG_AUTH` is unset (and for `1/true/yes/on`; OR'd with the
multi-tenant provider). An operator who wants an open single-operator box opts
out explicitly with `TRADERAIG_AUTH=0` (also `false/no/off/`empty). A fresh
install is never an open box by omission, and the one bootstrap seam --
`POST /users` while `identity.list_users()` is empty -- closes the instant the
first operator exists.  The earlier wording in this appendix that described route
wiring as guarded "while `TRADERAIG_AUTH=0`" is superseded: the default is now ON.


## Appendix E - Per-account onboarding and engine runtime (Phase F, 2026-10-20)

This appendix documents the **Phase F** surface -- a user registers its own MT5
or CEX account, enrolls its credentials into the vault, and an operator starts
and stops that account's engine process -- exactly as the running code serves it.
Every row is derived from `operations/api.py`, `accounts/registry.py`,
`accounts/supervisor.py`, `scripts/account_worker.py` and `core/secrets_vault.py`,
not from a plan. No row here places an order or grants trade authority; the Risk
Governor remains the only trade authority.

### The vault learns per-account slots (S-F1, row 805)

The vault's slot catalog used to be a fixed deployment-wide list, so the
per-account name the registry derived (`mt5.<label>.login`) was not a slot
`set()` would accept. It now accepts **derived, per-account slots**, and
`account_slots()` is the single construction site:

| Family | Slot shape | Fields |
|---|---|---|
| MT5 | `mt5.<account_id>.<field>` | `login`, `password`, `server` |
| CEX | `cex.<venue>.<account_id>.<field>` | `api_key`, `api_secret`, `passphrase` |

`<account_id>` is the opaque uuid4 hex the registry mints, so no slot name leaks
a login or a venue identity. A typo cannot mint a slot nothing reads: writes are
validated against the `DYNAMIC_SLOT_FIELDS` whitelist, so `mt5.<id>.passwrod` is
rejected, not silently stored. `list_slots()`/`status()` keep enumerating
**catalog slots only** -- per-account slots are read through
`account_slot_status(kind, account_id, venue)`, so `/secrets/status` never puts
every user's account ids on a shared endpoint -- and `delete_account_slots()`
removes an account's credentials when the account is deleted, so a removed
account leaves no decryptable secret behind for an id nobody can reach. Derived
slots have no env fallback (env is bootstrap-only, and a bootstrap account has no
id yet) and are still encrypted at rest, so the at-rest posture is unchanged.

### The account onboarding write surface (S-F2/F3, rows 806-807)

| Endpoint | Semantics | Notes |
|---|---|---|
| `POST /accounts` | Directly register an asserted, **unverified** account identity; MT5 needs `(venue_login, venue_server)`, CEX `(venue, venue_login)` | The configured primary owner is exempt from subscription expiry; other principals need an unexpired active subscription. Everyone still needs `CAN_TRADE`; owner is the acting principal, never a body field. Credentials are refused, not ignored. The row is marked `direct:unverified_assertion`; no probe, baseline, vault write, or trading authorization is created. A declared challenge still requires a matching binding and an in-force policy. |
| `POST /accounts/onboarding/approve` | Create the account from a scan report | Same primary-owner exception and `CAN_TRADE` gate; ownership, report TTL, classification refusal, and unverified acknowledgement checks remain in force. |
| `PUT /accounts/{id}/credentials` | Enroll an account's credentials into the vault | Full set required; a **partial submission is refused whole** (nothing is written). Secrets never reach a database row. |
| `GET /accounts/{id}/credentials` | Which credential fields are set (names, never values) | Owner-scoped. |
| `DELETE /accounts/{id}` | Clear the vault slots first, then delete the row | Owner-scoped; refuses while the account worker or decision desk is running. Removes operational connections and strategy bindings; trading and challenge history are retained. `credentials_cleared` is reported. |
| `GET /accounts/{id}` / `GET /accounts/{id}/bindings` | One account / its strategy bindings | 403 (not a lying 404) when the account belongs to somebody else, because on this single-operator deployment "this is not yours" is the useful answer. |
| `PUT|DELETE /accounts/{id}/bindings/{strategy_id}` | Enable the current research variant for this account, or remove its binding | Owner-scoped, `MULTI_ACCOUNT` + `CAN_TRADE`; refuses unknown, unvalidated, or stale variants; audited. Binding is not trade permission. |
| `GET /accounts/{id}/risk-policy` | Effective account limits and whether they are inherited from the owner | Owner-scoped; `is_authorisation: false`; names `risk/governor.py` as the trade authority. |
| `PUT /accounts/{id}/risk-policy` | Set account-specific execution limits | Owner-scoped and `CAN_MANAGE_RISK`-gated; only tighter limits are accepted; every write is audited with the account id. |
| `DELETE /accounts/{id}/risk-policy` | Clear the account override | Owner-scoped and `CAN_MANAGE_RISK`-gated; returns the effective inherited owner policy. |
| `GET/PUT/DELETE /accounts/{id}/live-authorization` | Read, explicitly grant, or revoke account-scoped MT5 live authorization | Owner-scoped; grant requires explicit consent and a fresh server-side MT5 identity check. It never starts a worker/desk or submits an order. |
| `GET/POST /accounts/{id}/decision-desk[/start|stop]` | Status and lifecycle of this account's in-process decision loop | Owner-scoped; start requires `MULTI_ACCOUNT` + `CAN_TRADE`; internal live gates still apply. |
| `GET /accounts/{id}/positions` / `GET /accounts/{id}/opportunities` | Read only this account's positions and opportunity board | Owner-scoped; position reads verify the worker account id. |
| `POST /accounts/{id}/opportunities/{opportunity_id}/approve|reject` | Record an account-scoped operator decision | Owner-scoped; approve requires `CAN_TRADE`, reject requires `CAN_MANAGE_RISK`; neither calls the executor directly. |

The onboarding **face** (row 808) is `AccountsPage.tsx` (nav id `accounts`): it
asks only for the fields the backend will require for the chosen venue, sends the
venue identity only with registration, reads each row's set-flags from its own
credential-status call, and is live-only with real loading/unreachable/empty
states -- no fabricated accounts while the API is down.

### The engine plan, the process, and the runtime routes (S-F5a/F5b/F5c, rows 809-812)

An MT5 terminal session lives inside the `MetaTrader5` package *in one process*,
so serving several accounts means one engine process per account, each on its own
port. `AccountSupervisor` is the planner and bookkeeper; `scripts/account_worker.py`
is the process; the routes expose both.

| Endpoint | Semantics | Notes |
|---|---|---|
| `GET /accounts/{id}/runtime` | The durable runtime: `pid`, `port`, `instance`, `status`, `process_alive` | Not entitlement-gated (like `/mt5/engine`): an operator must see an engine is **not** running without holding a trade entitlement. A `null` pid is "no engine recorded", a different fact from "stopped". Unknown account is 404. |
| `POST /accounts/{id}/runtime/start` | Plan, launch and record the engine | `_guard(MULTI_ACCOUNT)`. Refuses (409) when a live worker is already recorded -- a second worker on the same logins is two engines trading one account, not idempotent -- and (409) when no launcher is configured, because recording a "starting" runtime with no process is the exact lie the supervisor exists to prevent. |
| `POST /accounts/{id}/runtime/stop` | Gracefully stop a verified worker, then clear the durable runtime | Owner-scoped; refuses while the decision desk is running. Verifies worker account identity, requests shutdown with its account-scoped bearer, and waits for process exit and port release; on any ambiguity it retains the runtime record. |

Semantics that define the posture:

- **One engine, one account, one process.** `initialize()` binds an interpreter
  to one terminal, so the supervisor refuses to start an account whose
  credentials are incomplete -- a half-set MT5 account connects by *attach* to
  whatever terminal is running and can then trade on the wrong login, worse than
  one that never starts.
- **The worker holds a session, never a second canonical state.** The worker
  serves `GET /worker/health` and `POST /worker/sync` (one reconciliation pass)
  with an optional bearer, and exposes **no** trade route and no account-write
  route (`POST /worker/trade` is a 404 by test). It is built on the stdlib
  `ThreadingHTTPServer`, not the API app, precisely because a second process that
  duplicated `MarketPlane`/`state`/the opportunity board would make every fill
  invisible to `/system/health` and the dashboard (rule 28.1).
- **Port reuse over reassignment.** `allocate_port()` reuses an account's
  recorded port when still free (a restart must not move an account and
  invalidate the operator's firewall rule) and otherwise draws from
  `TRADERAIG_ACCOUNT_PORT_BASE`..`+COUNT`, refusing loudly when the range is
  exhausted rather than colliding.
- **Shutdown is verified, not forgotten.** The worker exposes an authenticated
  `POST /worker/shutdown`; `AccountSupervisor.stop()` first checks the health
  identity, requests graceful shutdown, and waits for both the PID and port to
  become inactive. A mismatched/unreachable worker, missing PID with an
  occupied port, or timeout leaves the durable runtime intact. The UI warns that
  stopping a worker does not close broker positions.
- **Account controls remain distinct.** The Accounts page exposes account risk
  overrides, explicit live authorization, worker lifecycle, and decision-desk
  lifecycle separately. Risk overrides can only tighten inherited limits;
  granting authorization repeats server-side MT5 identity checks and never
  starts execution. Account deletion is blocked while a desk or worker remains
  active and removes operational connections and current strategy bindings,
  while trade/challenge history is retained.
- **The machine rail is fenced by segment.** The runtime routes are
  service-token eligible, but a `/accounts` prefix would swallow `POST /accounts`,
  `PUT /accounts/{id}/credentials` and `DELETE /accounts/{id}` -- every
  ownership-gated client write. So the token scope in `governance/auth.py` names
  `/accounts/*/runtime[/start|stop]` by **segment** (`*` is exactly one path
  segment) and nothing else under `/accounts`; the auth suite asserts both that
  the runtime rail passes the token and that the client account writes (and
  `POST /offers/{id}/redeem`) do not.

### Commercial-offer note (Phase G, S1-S3, rows 811-812)

Alongside Phase F, the offer campaign layer shares this appendix's authority
rule: an offer grants a catalogue product or a plan upgrade and every payload
names `trade_authority: risk/governor.py` / `is_authorisation: False`. The
operator routes (`POST /offers`, `PUT /offers/{id}`, `POST /offers/{id}/status`)
are gated on the acting principal; the client routes (`GET /offers/available`,
`GET /me/redemptions`, `POST /offers/{id}/redeem`) resolve the user from the
acting principal and take no user id at all. `/offers/{id}/redeem` is
service-token-**ineligible** so a leaked machine credential cannot redeem as a
user.

Referral email lifecycle (row 878) is owner-scoped through
`PUT /offers/attributions/{attribution_id}/reminder-consent`. Consent starts
off; opt-in is accepted only for an unexpired pending attribution, a verified
Firebase email, and a referral window with at least 24 hours left. One bilingual
reminder is queued 24 hours after opt-in. Revoking consent cancels a queued
reminder; approving the purchase cancels it and queues a bilingual
congratulation. The ForTraders commission receiver queues the same congratulation
only after its catalogued first-commission grant. `referral_email_consents` and
`referral_email_outbox` are SQL tables in the existing store; the recipient is
resolved server-side from the verified identity, never accepted from the request.
No email provider or sender is configured: `queued` is not `sent` or `delivered`.
There is no click measurement for generic provider links; the reminder clock
starts at opt-in. Any future sender must recheck consent and attribution state /
expiry immediately before delivery.

## Appendix F - Inbound partner webhooks (G4, 2026-10-21)

This appendix documents the **partner webhook seam** -- the signed intake channel
for the T2 referral loop (row 745). Where the loop's *event store* and its
operator intake route (`POST /referral-events`) already existed, G4 adds the
*channel* a real partner (ForTraders first) uses to report a registration. It is
intake only: a delivery never verifies a purchase and never grants an
entitlement, so the MAST rule that a partner integration is an operator act is
preserved end to end.

### The signing secret lives in the vault, per provider (S-G4a)

A provider proves itself with an HMAC-SHA256 over the raw request body plus a
timestamp. The shared secret is a new **derived vault slot family**,
`webhook.<provider_id>.signing_secret` (`core/secrets_vault.py`), keyed by the
registry's opaque `provider_id`:

* same shape as the Phase F per-account slots: no env fallback, accepted by
  `set`/`resolve`/`exists` through `is_known_slot()`, and **never enumerated by
  `list_slots()`** -- a partner roster does not belong on the shared
  `/secrets/status` endpoint. `webhook_slot(provider_id)` is the single place a
  slot name is built.
* the value never leaves the server: the route reports only a boolean
  (`webhook_secret_set` in `GET /partner-network`), never the secret (28.18).

### The delivery log makes the seam observable (S-G4b)

`provider_webhook_deliveries` (`ProviderWebhookDeliveryRepository`) records
**every** inbound delivery -- accepted, duplicate or refused -- so a forged
signature, a stale timestamp, an unknown code or a re-sent registration is a row
in a log an operator can read, rather than a silently-swallowed hole. It is
deliberately independent of `referral_events`: a refused delivery creates no
event, yet still belongs in the record. `outcome` is the closed vocabulary
`accepted | duplicate | unknown_provider | bad_signature | stale_timestamp |
invalid_body | unknown_code`; `signature_status` records the verification verdict
separately, so "your signature was fine, the code was unknown" is one read.

### The route: open, signed, and intake-only (S-G4c)

`POST /webhooks/{provider_id}/referral` (`operations/api.py`) carries **no
session and no acting principal** -- the caller is a provider, authenticated by
signature, not a user. It is therefore an **open path** (`WEBHOOK_PREFIX` in
`governance/auth.py`), like `/payments/webhook`, and works with
`TRADERAIG_AUTH=1`. One path under the root stays gated: `GET /webhooks/deliveries`
is the operator's log (`WEBHOOK_OPEN_EXCLUDES`). `GET /webhooks` is the read-only
policy (header names, sign scheme, skew, outcomes) and carries no secret.

The service (`providers/webhooks.py::WebhookService`) authenticates fail-closed,
in order: registered provider -> enrolled secret -> signature + timestamp inside
a 300s window -> body fields -> the code resolves to an issued referral -> then
`RewardsService.record_event(channel="webhook")`. Status mapping: bad/missing/
stale signature or an unconfigured provider is `401`, an unknown code or
malformed body is `400`, and a re-sent registration is a truthful `200`
`duplicate` (providers retry). `sign_payload`/`verify_signature` are public so a
future egress signs exactly what the verifier expects.

### Provider tracking coordinates (S-G4d)

`external_providers` gains `affiliate_code` / `tracking_url` -- the provider's
public marketing facts, so a referral link is built from the registry row rather
than pasted in a UI. ForTraders is seeded with `affiliate_code=GL0TZ8VSBI` and
`tracking_url=https://app.fortraders.com/trading/new-challenge`
(`providers/seed.py`). These are **public** (they appear in the link a user
clicks); the signing secret is not here -- it lives in the vault. Both columns are
additive/nullable (`_required_schema()`), so a database created before them keeps
its rows.

## Appendix G - The REA unit: gated reverse-engineering investigation (2026-10-21)

This appendix documents **REA**, a new research unit (row 816) that asks a
reverse-engineering engine a question about an artefact and records the answer as
a job. REA is an investigation rail: it *proposes* an evidence-shaped reading and
records it. It never executes anything -- every payload carries
`is_authorisation: False` and `trade_authority: risk/governor.py`, and only the
Risk Governor acts (MAST 34.18).

### The engine is pinned locally, run through a bounded subprocess (S-REA-a)

REA wraps the `rea-agents` engine -- a Node package pinned under the gitignored
`_runtime/rea`, next to the pinned Node under `_runtime/node`. `ReaAdapter`
discovers both (`REA_NODE_BIN` / `REA_RUNTIME_DIR` override when a deployment
wants to move them) and calls the CLI through a **shell-free, bounded
subprocess**: no `npx`, no MCP, no network. The healthy path was confirmed live at
`rea-agents@6.5.0`: `analyze-javascript-application <path> --json` returns one
Evidence JSON on stdout plus `{"rea_progress": ...}` steps on stderr. The run is
time-bounded (`DEFAULT_TIMEOUT_SECONDS`) and output-bounded
(`DEFAULT_MAX_OUTPUT_BYTES`), and the outcome is a closed vocabulary:
`completed | timeout | engine_failed | invalid_output | unavailable |
invalid_request`.

### The capabilities are a declared contract, not a discovery (S-REA-b)

`research/rea/registry.py` declares eleven static, offline capabilities, each
with `needs_native_engine: False`. The surface is fixed and inspectable -- the
same deterministic shape as `research/missions/crew.py`, with no LLM and no
hidden tool. `ReaService.health()` reports the engine's presence and the registry
so an operator reads the contract rather than guessing it.

### A failed run is recorded; only a completed run feeds the plane (S-REA-c)

`ReaService.investigate` opens a job, runs the engine, and records the outcome. A
run the engine could **not** answer is a recorded failure with a named outcome
and is **never** fed to the Evidence Plane; a `completed` run may feed it
(`REA_EVIDENCE_SOURCE_KIND = "internal"`, trust 0, de-duped by content hash). REA
therefore adds signal to the plane as *our own* analysis -- never as external
truth -- and never advances trust. An automated reading earns nothing by itself.

### Durability and the routes (S-REA-d)

Jobs live in a new `rea_jobs` table (`ReaJobRecord`, string PKs like every other
table) with `ReaJobRepository` (`request`/`start`/`finish`/`fail`/`get`/
`list_all`/`summary`) enforcing a terminal-state lifecycle. The routes
(`operations/api.py`) are gated like every research route, behind the acting
principal (`_guard_factory(_acting_actor())`):

* `GET /rea/health` -- engine presence + registry.
* `POST /rea/investigate` -- `400 invalid_request` on an unrouted command or an
  empty target; `502` with the engine's named reason when the engine cannot
  answer; `200` with the recorded job on success.
* `GET /rea/jobs`, `GET /rea/jobs/summary`, `GET /rea/jobs/{job_id}`
  (`404 unknown_job`).

The one mutation rail, `POST /rea/investigate`, is also reachable with the
service token via `SERVICE_TOKEN_SEGMENT_PATTERNS` (`("rea", "investigate")`,
one segment) in `governance/auth.py`, with the negative cases pinned
(`/rea` and `/rea/investigatx` are refused).

### The edges: a bounded read, a declared roster, a registry-authoritative run (S-REA-e, 2026-10-21)

Three thin spots the first slice left are closed (row 817), none of which changes
what REA means:

* **The ledger reads as a bounded page.** `GET /rea/jobs` accepts
  `status`/`command`/`outcome` filters plus `limit`/`offset` and reports a true
  `total` beside the page, so a page is never mistaken for the whole table
  (28.15). An unknown status or outcome is a `400 invalid_filter`, not a silent
  empty page. `ReaJobRepository.count()` answers the same filter without
  materialising every row; the closed outcome vocabulary is pinned equal to the
  adapter's `OUTCOMES` by a test.
* **The declared roster has its own surface.** `GET /rea/capabilities` exposes
  the full `ReaRegistry` roster (one entry per routed command) as a read-only,
  non-leaking report. It was previously only a summary inside `/rea/health`.
* **An undeclared command is refused by the registry, before a job exists.**
  `ReaService.investigate` checks the declared registry first and raises on an
  undeclared command (the route maps it to `400 invalid_request`); the adapter's
  own `KNOWN_COMMANDS` check stays as the last line of defence. "Declared" now
  means "enforced".

### The face: the Reverse Engineering seat in the dashboard (S-REA-f, 2026-10-21)

Rows 816/817 built and hardened the REA rail; row 818 gives it an operator face
(`TAIG Dash/src/components/pages/ReaPage.tsx`), and the honest boundary is the
same one the API enforces -- REA proposes and records, it never trades and never
grants authority. The page reads only through the service layer
(`getReaHealth`/`getReaCapabilities`/`getReaJobs`/`getReaSummary`/`getReaJob`)
plus the single mutation `investigateRea` (`POST /rea/investigate`), so every
route it touches is a registered `/rea/*` route and the row-757 honesty guard
covers it automatically. It shows engine readiness, the declared capability
roster, and a **bounded** ledger (`PAGE_SIZE=25`, a real `total`, status filter,
prev/next) -- a page is never mistaken for the whole history. The one mutation
reports the honest outcome: `completed` reads as completed, any other outcome is
named, and a refusal (undeclared command, unreachable engine) renders as an
error, never a success. `is_authorisation: False` and
`trade_authority: risk/governor.py` are carried forward, not overridden. Offline
the ledger is deliberately EMPTY (`mockReaHealth`/`mockReaJobs`/`mockReaSummary`):
a mock that invented a completed reverse-engineering job would be exactly the
fabrication the honesty guards exist to prevent.

### The read-back: the linked Evidence item (S-REA-g, 2026-10-21)

The job row keeps only a digest-sized summary -- the full engine graph is
deliberately not copied onto it -- and a run is fed into the Evidence Plane only
when `feed_evidence` was set, at trust 0 (`internal`). Row 819 closes the read
loop: `GET /rea/jobs/{id}/evidence` resolves the linked plane item.

* `ReaService.job_evidence(job_id)` returns `None` for an unknown job;
  otherwise an envelope whose `linked` is True only when the job carries a linked
  plane `evidence_id` that still resolves to a row the plane holds.
* An unfed run reads `linked: False, reason: not_fed`; a fed run whose item is
  gone reads `reason: linked_evidence_missing`. Never a fabricated item, never
  the raw graph -- a read that resolves or states its absence.
* The route is `200` (or `404 unknown_job`). Any GET is already
  service-token-permitted, so no auth change was needed.
* The dashboard (`ReaPage`) shows a "view" affordance on a linked row and the
  linked item -- evidence id, source kind, topic, trust ladder, headline -- or
  the honest not-fed reason, in a panel.

### Operator triage for structured observations (2026-11-18)

Completed jobs now retain bounded `observations`, `inferences`, and `unknowns`
as separate fields in their digest-sized summary. Observations begin as
`unreviewed`; the REA page reads the full job on demand and records an operator
disposition with a required rationale through
`POST /rea/jobs/{job_id}/observations/{observation_id}/review`. The review events
are append-only rows in `rea_observation_reviews`, separate from the terminal
REA job, so triage cannot rewrite the engine outcome. The only dispositions are
`needs_verification`, `needs_external_research`, and `dismissed`; none means
verified or fixed. This is a human routing decision only: it does not create a
research queue item automatically, external evidence, an OmniRoute request, or
trade authority.

### Explicit REA-to-queue admission (RMI-06, row 908)

The operator can now admit one reviewed observation to the existing Research
Queue without creating a parallel research ledger. The bilingual REA page shows
the form only when the latest saved disposition is `needs_external_research`;
the investigation must already have been explicitly fed into Evidence at
internal trust 0. The operator writes the question and enters all six bounded
priority dimensions; no model fills or scores them. The API derives the sole
evidence citation from the stored job, records a stable `origin_ref`, and
rejects duplicate admission for that observation. The queue item retains the
REA job/observation and review ID as provenance. A Research Mission is still
created only through the existing queue-item workflow; this handoff never
verifies the observation, raises evidence trust, calls OmniRoute, or grants
trade authority.


## Appendix H - Secrets vault: the plaintext check (28.18, 2026-10-21)

An invigilation pass reported `secrets_leak: True` for three
`mt5.<account>.password` slots, which reads as plaintext secrets on disk. The
storage was opened and the opposite was true: the vault is **fully encrypted**.
All 24 entries are DPAPI ciphers -- every blob begins with the `01000000` header
-- and the three flagged passwords are **two characters long**. A value that
short appears somewhere in ten kilobytes of base64/JSON by pure chance, and the
old `secrets_leak()` asked only "is this decrypted value a substring of the
file". The vault was honest; the detector was not.

A false alarm on a security boundary is its own defect -- it teaches an operator
to ignore the real one -- so `secrets_leak()` now reports a leak only on evidence
of plaintext:

* an entry carries a string field other than its `cipher` blob and its `set_at`
  timestamp (a plaintext write, however it was shaped), or
* a decryptable value appears in the file as a quoted JSON string **and** is at
  least `_LEAK_MIN_LEN` (6) characters, so a chance substring match cannot trip
  it.

Both legs still catch a genuine leak; neither fires on a short secret that is in
fact encrypted. **No live secret was moved**: the vault needed no migration, only
an honest detector. Tests pin a two-character secret as encrypted-and-not-a-leak
and a value-in-a-plain-field as a real leak.


## Appendix I - The weekend close fails closed, and now says why (2026-10-21)

`challenge/weekend.py` decides two weekend rules -- a **close window** (forex,
metal, index stop two hours before their own Friday close) and a **reduced-risk
window** (crypto trades at half risk). Both are anchored to a per-symbol Friday
close read from the terminal, and both **fail closed** when that close cannot be
established: "cannot read the close" is treated as "the close has already
happened". That verdict was always correct.

What was not was the *reason*. It read only "its Friday close could not be read
from MT5", which put three different faults behind one sentence:

* **no schedule published at all** -- the terminal feed is absent; affects every
  symbol, and the fix is the EA / shared-files path, not the symbol;
* **a populated schedule that lacks this symbol** -- a per-symbol gap;
* **a close too far from its own reading** -- a clock or data fault.

A live pass made the ambiguity concrete: the EA had never published
`...\Terminal\Common\Files\sessions\sessions.json`, so `load_schedules` returned
`{}`, **every** symbol was closed, and the message read like a XAUUSD-specific
fault. `_close_unreadable_note(schedules, symbol)` now names the cause in one
clause, and both `in_close_window` and `risk_multiplier` append it. The verdicts
are unchanged -- the reason is only now actionable, which is the whole point of a
fail-closed rule whose value depends on the operator knowing what to fix.


## Appendix J - Live MT5 trading started on the challenge account (2026-10-21)

The live engine is running on the existing challenge account `1400167` (For
Traders `challenge`, $100,000). Activation was gated on a full read of the chain
first, at the operator's instruction:

* MT5 connected, `trade_allowed=true`;
* the EA market publisher live -- the bridge reports `active` with `rejections:[]`
  and both symbols return `fresh` quotes at `age 0.0s`;
* the engine `would_start=true` with `refusals:[]` and five promotion-cleared
  strategies;
* the operator principal holds `CAN_TRADE`;
* the governing policy `For Traders:challenge:oct-2026-v4` is fully resolved and
  its `instruments.allowed_symbols` are `[EURUSD, XAUUSD, BTCUSD]`, with the window
  open and headroom `allow`.

`POST /mt5/engine/start` (interval 30s) then returned `running=true`, and within
about four minutes the loop advanced `cycles` 0 -> 8 and `candles_fetched`
2100 -> 6600 with `errors: []`.

**The proof it is really trading** is not the `started:true` response but a real
XAUUSD candidate that reached the governor and was vetoed:

> challenge policy halt: XAUUSD: its Friday close could not be read from MT5, so
> the close window cannot be placed; closed

i.e. the decision pipeline is producing live MT5 candidates for real, and the
weekend rule is correctly failing closed on gold because the EA has published no
`sessions.json` (`InpPublishSessions` is off on the attached build). That veto is
the *intended* behaviour, not a fault to suppress: gold must not be held at full
size into an unpriceable weekend gap. BTCUSD is crypto and has no Friday close, so
it is not gated by that rule and can trade. The message still shows the wording
from before this session's `0d6c69a` fix (the running API process predates it);
after the next API restart the same veto will name the cause -- "no session
schedule has been published by the terminal".

**Operator action to unblock gold:** open the EA's properties on the BTCUSD
chart, set `InpPublishSessions = true` (and `InpSessionsSubDir = "sessions"`), and
OK. Within five minutes `<common>\Files\sessions\sessions.json` appears and the
XAUUSD weekend window can be placed. No code change is required either way.

## Appendix K - The live engine stops starving (2026-10-21)

With live trading on, the loop advanced `cycles` and `candles_fetched` with
`errors: []`, yet no new opportunity appeared after 06:41. It looked healthy. It
was doing nothing.

The engine reads a fixed 300-bar window from the market plane
(`read(..., 300)`) and hands the loop the last 120 bars, so the buffer length is
**capped**. New-bar detection was keyed on that length:

* `operations/live_engine.py` -- `len(candles) > self._last_len.get(sym, 0)`;
* `core/pipeline.py::TradingLoop.on_new_candle` -- `len(candles) <= self._last_len`.

Once the window filled, the engine's test was never true again, so
`on_new_candle` ran exactly **once** and then never. A four-cycle harness proved
it (`calls=1`, `engine._last_len=300`, `loop._last_len=120`). The same trap froze
the higher-timeframe filter (`on_htf_candles`, fed `[-200:]`) and sat in
`operations/cex_engine.py` in both its cycles.

All four sites now compare the last candle's **`time`** against a stored
`_last_bar_time` (per-symbol in the engines), recomputing only when the bar
advances. Callers that pass a growing buffer (`main.py`, `backtest.py`) are
unchanged in behaviour, because their last bar time still advances. Trading
semantics are identical: one run per closed bar, never twice on the same one.

The regression test drives three cycles over a full 300-bar window: the same bar
runs once, an advanced bar must reach the pipeline -- the old guard fails it.
`test_htf_feed_is_cached_and_respected` now follows the same bar-time contract.

Gate: ruff clean; 19 pipeline + live-engine tests, 56 cex/board/opportunity/
hygiene tests pass. Commit `8f5d0a9`.

## Appendix L - A failing revalidation cannot leave a live stage behind (2026-10-21)

Once the starvation fix let the pipeline reach the governor, every live order
was refused:

> candidate carries no strategy linkage; live orders require a
> promotion-cleared strategy, and this candidate resolved no live-stage prior

The two gates were reading different truths:

* `promotion_cleared_strategies()` -- the engine start gate -- reads **stage
  only** (`paper`/`production`), and reported five BTCUSD strategies;
* `PriorProvider` -- the order path behind `TradingLoop._resolve_prior` --
  exposes a prior only when `validation.passed` is true, and exposed none.

`research/strategy_lab/data/registry.json` showed all five at `stage=paper`
with `validation.passed=false`. They failed **only** the drawdown gate under
`gov_approve` mode: `max_drawdown_r=10.2` against the lab cap `3.0`. The
governance cap is `12.0`, so a governed revalidation would pass. The promotions
were legitimate; a later revalidation overwrote the passing report with a
failing one and left the stage untouched.

`StrategyRegistry.attach_validation` now refuses to store that contradiction: a
failing report on a VALIDATED/PAPER/PRODUCTION entry demotes it to QUARANTINED
in the same write, recording `quarantine#revalidation_failed`. A failing report
on a RESEARCH/CANDIDATE entry changes nothing -- that just means "not promoted
yet".

The live engine was stopped first (`stopped=true`, `cycles=100`, `errors=[]`).
The five existing entries were deliberately **not** auto-quarantined: whether
they are revalidated under the governed `12R` cap or left below the strict `3R`
cap is a governance decision, and the next revalidation will now either pass or
quarantine instead of drifting.

Gate: ruff clean; 68 registry/priors/arming/api-lab/assets/hygiene tests and 163
strategy-lab/quality/autonomous/scripts tests pass. Commit `29af1a6`.

## Appendix M - Revalidation without promotion, and the first live fill (2026-10-21)

The row-824 fix made the registry honest, but it left the five BTCUSD live-stage
strategies unusable: their passing evidence only exists under the governed `12R`
drawdown cap, and `/research/revalidate` did two jobs in one call -- it refreshed
the evidence *and* promoted a passing result. Re-checking the five under
`mode=governed` would therefore have advanced `paper` to `production` as a side
effect, while the engine was stopped, before anyone decided to ship them.

`POST /research/revalidate` now accepts `promote` (default `true`, so the
existing contract and its pinned tests are unchanged). With `promote=false` the
report is attached and the stage is left exactly where it is. The promotion path
runs only when the report passes **and** the caller asked for it; the response
states `promoted`.

The governed re-check was run with `promote=false`, `lab_cap_r=3.0`,
`gov_cap_r=12.0`. The HTTP client timed out at 240s; the server finished, which
is visible in `research/strategy_lab/data/registry.json`. All five entries
(`btcusd:ob_mitigation:v3` and `btcusd:ict_liquidity_sweep_reversal:v0/v2/v6/v7`)
came back `stage=paper`, `validation.passed=true`, drawdown `mode=governed`, with
max drawdown between `3.4R` and `11.301R` -- inside the `12R` cap and still on
`paper`. `PriorProvider.by_asset("BTCUSD")` now returns all five.

With the engine restarted, the chain that had been broken linked end to end on
live data:

```
BTCUSD: resolved validated prior btcusd:ict_liquidity_sweep_reversal:v7 (paper) edge=0.1960
New candidate 839bcbd5 BTCUSD long priority=83
Opportunity OPP-43AC7C32-975 BTCUSD long -> qualified (risk_ok=True, score=83.0)
Risk approved candidate 839bcbd5 (BTCUSD long)
MT5 FILLED BTCUSD long vol=0.1 @ 84505 (ticket=54968324)
Bridge signal written: BTCUSD buy vol=0.1
BTCUSD: school trade executed (institutional/sellside_raid)
```

The bridge signal carries `SL 84370.4` and `TP 84734.3`, and
`logs/position_manager.json` records `{"54968324": {"entry_volume": 0.1}}`.

The `0.1` lot is not a sizing fault. The governor computed `1.97` lots
(contract-aware, margin-capped) and `TradingLoop._resolve_position_size` applied
the pilot policy: `min(1.97 * 0.50, 0.10)` -- the `0.10` being
`TRADERAIG_PILOT_MAX_SIZE`. The pilot cap is doing exactly what it was set to do.

Gate: ruff clean; 20 api-lab/hygiene tests pass. Commit `6e62d29`.


## Appendix N - The worker executes, and accounts stop sharing one truth (2026-10-22)

Phase F built the account registry, the per-account supervisor and a worker that
hosts one account's terminal. Its docstring said, correctly, that the worker does
not trade. That was always a statement about **authority**, not capability: the
Risk Governor is the only approver. Row 826 adds the missing execution seam so a
second account's terminal can receive an approved order from the one canonical
process, and hardens reconciliation so two accounts can never overwrite each
other's truth.

### 1. The worker's two new routes

`scripts/account_worker.py`:

* `POST /worker/order` -- accepts one candidate frame. The caller has already
  obtained an `APPROVED` decision; the worker does not own the Risk Governor or
  approve or size trades. It validates the transport contract, then calls its
  account-bound `MT5Adapter.place_position`, which applies the adapter's local
  hard gate before any order send. The frame must be well-formed, have a positive
  finite volume, use `direction` in `long|short`, and match (or omit) the worker's
  `account_id`. `candidate_id` is the idempotency key: a duplicate returns the
  original ticket, and only successful sends are cached, so a genuine retry
  after a rejection is still allowed. The returned position is stamped with
  `account_id`, `venue="mt5"` and `venue_position_ref=ticket`.
* `GET /worker/positions` -- the terminal's open positions, straight from the
  venue. The main process mirrors them; the worker's own state is never served as
  canonical truth.

Both are behind the existing optional bearer. `accounts/worker_auth.py` derives
that bearer per account as `HMAC-SHA256(secret, "worker:<account_id>")`, keyed by
`TRADERAIG_WORKER_SECRET` when set, otherwise the vault's `auth.service_token`.
The supervisor's `plan()` puts it in the child environment and the API process
derives the same value -- no new secret store, no token row in the database, and
one account's token cannot drive another. When no secret is resolvable the token
is empty and the worker keeps its documented loopback-only default.

### 2. Routing (and why there is no fallback)

`execution/worker_client.py` resolves an account's recorded runtime to an
endpoint. It routes only to `starting|connected|degraded` rows with a live pid.
No recorded worker runtime returns no endpoint and allows the configured local
adapter path; a recorded but dead, non-routable, incomplete, or malformed worker
runtime raises instead.
A 5xx with a structured body is the worker reporting a venue outcome (terminal
refused the fill, no money) and is returned so the executor can report
`REJECTED`; a 4xx (bad frame, bad token) raises, because silently turning an auth
failure into "rejected" would hide a misconfigured rail.

`LiveMT5Executor` sends the approved candidate to that endpoint when one is
recorded. On lookup or request failure it returns `ERROR`/`REJECTED` and never
falls back to the local terminal: that terminal may be a different login, so a
fallback could fill the wrong account. The same executor and MT5 adapter form
the single Python order boundary for worker and local routes:
`MT5Adapter.place_position` applies its gates and builds the request, and
`MT5Adapter._dispatch` emits it through `mt5.order_send`.

### 3. Account-scoped reconciliation

This is the part that would have broken silently. `MT5Adapter.sync_positions`
closed every canonical position absent from *its* terminal. A bridged position on
account B would therefore be reported closed on the next account-A cycle -- a
"healthy-looking" lie of exactly the kind the reconciliation code exists to
prevent. Now:

* `MT5Adapter.account_id()` resolves `(login, server)` to the registry id once per
  session, and `sync_positions` tags every position with it.
* Its close-missing loop skips positions owned by another account (an untagged
  position is legacy single-account state and still behaves as before).
* `LiveMT5Executor.sync_remote_accounts()` mirrors each routed worker's positions
  and closes only positions tagged with **that** account.
* `LiveEngine._reconcile` scopes its pre-sync baseline to its own account, so the
  global reconciliation ledger does not call another account's positions
  "missing_remote".

### 4. The live restart caught what the fakes hid

Restarting the API to load the slice produced `"account_id": ""` in
`/mt5/engine/status`. The adapter called `AccountRegistry.by_identity`, which does
not exist; the `except Exception: resolved = ""` guard -- there so a missing
registry cannot break trading -- swallowed the `AttributeError`. The bridge tests
all injected identity with `monkeypatch.setattr(adapter, "account_id", ...)`, so
no test had ever exercised the lookup against the real method name.

The first correction (`e9637e3`) called `get_by_identity`, which is the
**repository's** method, not the registry's; a live probe showed the guard
swallowing that one too. The registry a caller actually holds exposes
`for_login(venue, login, server)`. Fixed in `execution/mt5_adapter.py` (commit
`a86bf0e`), with `test_adapter_resolves_its_account_from_the_registry`: a fake
registry exposes **only** `for_login`, asserts the `("mt5", "1400167",
"FTTrading-Server")` key, and the adapter must return the id and cache it. An
unknown identity still returns `""`, which keeps the documented legacy
behaviour. This is also the argument for reading identity from live state at
least once, not only from a fake: an optional-metadata guard is exactly where a
wrong method name survives -- twice, in this case.

### 5. What this slice does not do

Two accounts still cannot *generate decisions* simultaneously: the market feed,
the opportunity board and the pipeline loop remain one-per-process. This slice is
the execution and reconciliation half they will use. The next slice (F5d) is the
per-account candle/quote rail plus per-account loops; until then the honest
statement is "the bridge is ready, the multi-account engine is not".

### 6. Gate

`tests/test_worker_bridge.py` (15): frame validation including wrong account,
NaN and zero volume; idempotent placement; a retryable 502 versus a raising 401;
HTTP order and positions routes; worker routing with a local terminal that must
not trade; no fallback on rejection; account-scoped remote sync; account-scoped
adapter sync; registry identity resolution; token derivation; endpoint liveness.

Run: 15 bridge + 32 supervisor/bridge + 42 adapter/live-engine/bridge-paths/
ownership + 18 api-lab + 2 hygiene. Ruff clean. Commits `fec6744`, `e9637e3`,
`a86bf0e`.


## Appendix O - The cutover, one stopped-out trade, and the market rail (2026-10-22)

### 1. How the process was restarted

The engine was stopped through `POST /mt5/engine/stop` (so no fill could race the
kill), then **both** Python processes serving the API were stopped: the listener
and its parent. Killing only the listener leaves a parent that can respawn an
old-code child while the port is still bound; killing both and waiting for
`:8000` to be free is what makes the next start deterministic.

`scripts/ensure_backend.py --start-mt5-sync --wait 180` then launched the API.
Two things surfaced:

* A 90s wait was too short: startup rehydrates governance (18 users) and the
  market bridge, ~35-55s on this machine, and a first attempt reported "not
  healthy" while the server was still starting. 180s is the safe wait.
* `--start-mt5-sync` starts the **rail/watcher**, not the decision engine.
  `/mt5/engine/status` came back `running=false` after ensure reported the rail
  OK. The live engine is started explicitly with
  `POST /mt5/engine/start {"interval":30}`; its response is the confirmation,
  not ensure's log line.

After the explicit start: `running=true`, `connected=true`,
`account_id=5bd99e44bced439389a27fe4c333717b`, `login=1400167`,
`trade_allowed=true`. That id is the proof the F5c identity lookup now works in
the live process, not only in the fake-registry test.

### 2. The trade that closed during the sequence

A new BTCUSD long (`54980676`, 0.1 @ 84584.6, SL 84494.3, TP 84751.5) opened
between restarts. By the time the engine was verified, `/mt5/positions` was
empty and the balance had moved from `100021.03` to `100011.34` (-`9.69`),
consistent with the protective stop (0.1 x 90.3 plus costs). The stop is on the
broker, so restarting the process did not and cannot remove it; the process being
down means only that no new decision ran, not that the position was unprotected.
This is the expected behaviour of the design and is recorded here so the loss is
not later mistaken for a restart artefact.

### 3. The market rail (F5d.1)

`GET /worker/candles?symbol=&timeframe=&count=` and
`GET /worker/quotes?symbols=` are read-only, bearer-protected, and bounded
(count 1..5000, 50 symbols). Candles are the account's own window; quotes are
whitelisted market fields. `regime` stays out: the worker is not an analysis
surface. A worker that cannot see the market returns `ok=false` with the
adapter's last error -- it does not return empty bars as if they were a flat
market.

`WorkerClient.candles()/quotes()` are the client half. Tests: the candle
window and symbol/timeframe normalisation, the exact quote field set, a rejected
count (400 through `WorkerError`), plus the existing 15 bridge tests.

### 4. What is still missing (F5d.2)

The rail solves transport. It does **not** give a second account its own
decision loop. `core/pipeline.py` imports the process-global `state` and the
global candidate/opportunity boards, and `risk_governor` resolves account
context from that same process. Two loops deciding the same symbol would
therefore share positions, candidates and vetoes -- the "two accounts, one
truth" failure in the opposite direction from the reconciliation bug in
Appendix N.

F5d.2 is a state/board injection refactor: make `TradingLoop` take a
`CanonicalState` and account-scoped boards (or an account-scoped desk object),
then run one loop per routed account against the same plane. It changes decision
semantics, so it should be its own slice with its own failure tests, not a
route bolted onto this one.

Gate for this slice: 17 bridge + 32 supervisor/bridge + 42 adapter/live-engine/
bridge-paths/ownership + 18 api-lab + 2 hygiene; ruff clean. Commit `d8277e9`.


## Appendix P - Injecting a desk, before running two of them (2026-10-22)

The market rail made transport per-account. The next blocker was not a route:
`TradingLoop` read the process-global `state`, `candidate_board`,
`opportunity_board`, `opportunity_engine`, `school_board`, `risk_governor` and
`ledger` directly. Two loops on the same symbol would therefore share positions,
candidates and vetoes -- isolation in name only.

### 1. What is injectable now

`TradingLoop.__init__` accepts `state_ref`, `candidate_board_ref`,
`opportunity_board_ref`, `opportunity_engine_ref`, `school_board_ref`,
`governor_ref`, `ledger_ref` and `account_id`. Each defaults to the existing
module singleton, so the primary live engine, backtests and every existing test
resolve exactly what they resolved before. `OpportunityEngine` gained a
constructor-level `board` (falling back to the singleton), because `screen()`
previously reached the global board even when the pipeline was handed another.

`_decision_record` now reads the market snapshot from the desk's own state and,
when `account_id` is set, records it in `metadata`. The reconciliation engine
already accepted `state_ref`.

### 2. What the tests pin

`tests/test_core/test_desk_isolation.py` builds two desks for the same symbol
with different spreads/prices and different boards, then asserts:

* `_spread()`/`_volume()` read their own state (1.0/100 vs 2.0/200);
* state, candidate board, opportunity board, school board, governor and ledger
  are distinct objects;
* `_decision_record` snapshots the right market and carries the right
  `account_id`.

The default path is covered by the existing pipeline/opportunity/live-engine
suites; they pass unchanged.

### 3. F5d.2b decision desk delivered

The worker-backed account adapter, one in-process desk per account, partitioned
market plane, isolated positions/reconciliation, exact-version binding
consumption, and owner-scoped lifecycle/position/opportunity routes are
implemented. The current global singleton remains the primary deployment path;
these new routes do not automatically start any desk.

Gate: 41 focused account binding/desk/route tests, 91 worker/executor/position/
live-engine tests, 279 market-plane/arming/account-policy tests; Ruff clean for
changed code. The repository gate `scripts\verify_all.ps1 -SkipSmoke` also
passed all five gates, including **2878 passed / 0 failed**, `py_compile`,
dashboard TypeScript and Vite build. Live smoke was deliberately skipped. No
worker was started and no live order was sent.

### 4. Remaining lifecycle work

1. **Complete (row 868):** the Accounts page now has binding and decision-desk
   controls with explicit confirmation and visible error/absent states. The
   source and production build are verified; the shared dashboard's API still
   returns 404 for the new route, so the existing API must be safely restarted
   from this workspace before end-to-end UI/API integration can be claimed.
2. **Open:** perform an operator-approved, separately gated worker attachment
   and live readiness check before any real-account operation; do not infer
   deployment readiness from fake-worker tests.

### 5. Account-scoped learning transfer

The worker exposes `GET /worker/history?days=...` over its account-bound
loopback rail. It syncs MT5 history, then returns only records carrying that
worker's `account_id`. The main process validates the response identity and
record metadata, prefixes record IDs with the account, stamps the registered
owner, and writes the records to both the account desk ledger and the shared
owner learning ledger. Reads use `GET /accounts/{account_id}/learning`, with
ownership checked before the record filter; storage and sync errors are
explicit. The account card's Learning history panel displays those records
without presenting the owner-wide feed as account-specific.

Focused validation: 154 account-worker, remote-adapter, MT5-adapter, live
engine, desk-isolation, account-route and dashboard-honesty tests passed;
Ruff, dashboard TypeScript and Vite build passed. Live smoke and any real
worker/terminal path were not run.

### 5. Account-owned risk profile (2026-11-13)

`accounts.risk_profiles.AccountRiskProfileService` adds a durable optional
override to each registered account. An account inherits its owner's `RiskPolicy`
until an override is set. Per-account limits can only tighten the owner policy
and institutional defaults; challenge policy remains a separate account-bound
governance gate. Owner-checked `GET`, `PUT`, and `DELETE
/accounts/{account_id}/risk-policy` routes expose/read/reset the profile;
mutations require `CAN_MANAGE_RISK` and write an account-scoped audit event.

The MT5 live singleton resolves the registered account's effective policy before
it starts and on every governor decision. Missing identity/profile refuses start
or the decision; the resolver never falls back to another account's policy.
Paper behavior is unchanged. This does not yet create a second live desk: the
current singleton still has shared decision state, and strategy bindings remain
unwired. The Accounts dashboard editor, concurrent per-account loop lifecycle,
position/reconciliation isolation, and account-filtered learning remain open.

Verification: 9 new account-policy/desk-isolation tests; 80 passed across the
focused account-risk, runtime-route, desk-isolation, and MT5 live-engine suites;
Ruff clean. No live account was started, no order was sent, and no deployed copy
was updated.



## Appendix Q - Who refused, and why the bridge stayed quiet (2026-10-22)

### 1. What the last session actually produced

Two real BTCUSD trades, and two opportunities that never became trades. They
were being read as one story. They are not:

* `54968324` -- long 0.1 @ `84532.2`, closed by TP at `84742.5`; broker profit
  `+21.03` (`+18.08` after costs in the position manager's ledger).
* `54980676` -- long 0.1 @ `84584.6`, stopped out at `84487.7`; `-9.69`.
* `OPP-922DF3C9-CEC` -- entry `84442.4`, `SL 84439.94`, `TP 84511.95`. The risk
  layer **approved** it, and the broker refused the order: `Invalid stops`.
* `OPP-D4A4A822-379` -- entry `84376.6`, `SL 84375.94`, `TP 84538.5`. Also
  approved, also refused: `Market closed`.

Both refusals were filed as a generic operational error, both opportunities
stayed `qualified`, and -- the part that mattered -- the pipeline still wrote
the order to `TraderAIG_bridge.json`. That file is an *instruction to the EA*,
not a log. A refused order in it is a live order waiting to be picked up, and
one was still sitting there, unconsumed, at `84376.6`.

The generator was also misremembered: `v7` does not emit live signals. It is a
promotion-cleared prior attached as candidate provenance; the live path is the
school board (`schools:institutional`, `vacuum_raid long`), and the only
duplicate guard was `_last_bar_time` -- one signal per bar, and nothing else.
No episode, no fingerprint, no attempt count.

### 2. Three classes, one fine code

`core/rejection.py` now names the only three possible sources of a refusal:

| class | meaning | the system may |
|---|---|---|
| `governance` | the risk layer, the policy or the local hard gate said no | re-evaluate the idea, change the risk |
| `venue_send` | the broker answered and refused (`Invalid stops`, `Market closed`, `Not enough money`, `Requote`, ...) | fix the *order* (shape, volume, stops) or wait for the market |
| `transport` | nothing was ever tried (terminal or worker unreachable, no tick, unknown symbol) | retry, because nothing was sent |

The class is coarse on purpose: it decides what happens next. The venue *code*
is fine on purpose: it says what has to change before a retry is even
meaningful. Transport wording wins over venue wording when a message contains
both -- "not connected" means nothing was tried, while "market closed" means the
broker answered.

### 3. What carries the class

* `OrderState` -- `rejection_class`, `rejection_code`, `rejection_reason`,
  `rejection_details`, applied by `apply_rejection()`.
* `OrderTicket` -- `rejection_class` / `rejection_code`, so the pipeline can
  speak about the attempt without re-reading the adapter.
* `Opportunity` -- `evidence["rejection_class"]` and a `REJECTED` status with
  the reason, instead of a stranded `qualified` that looks re-runnable.
* `ExperienceLedger` -- `ErrorType.VENUE_REJECTION` plus
  `actual_result.rejection_class` / `rejection_code` / `filled:false`.
* `MT5Adapter.status()` -- `last_rejection`, so the operator surface can say
  what the broker said.

The adapter resets `_last_rejection` at the start of every attempt, so a
refusal from an earlier attempt can never be attached to a later fill.

### 4. The bridge writes only on a fill

All three execution sites (`_execute_approved_opportunities`, `_run_school_board`,
`_run_full_pipeline`) now publish to the bridge only when the ticket says the
order was filled. A refused order instead marks the opportunity rejected with
its class and reason, updates the board, and records the attempt.

The application no longer sends fills to the EA: the current EA source rejects
legacy trade frames, and the Python file/WebSocket bridge fails closed. Live
MT5 orders use the governed Python `LiveMT5Executor` path. This is a
repository-source guarantee only; an older compiled `.ex5` may still execute
frames until the updated EA is compiled and verified on the intended terminal.
Keep BL-01 open until deployment and system-wide ingress controls are verified.
See `docs/control-room/evidence/S1-A5_SINGLE_EXECUTION_AUTHORITY_DECISION_2026-11-12.md`
and `docs/control-room/evidence/S1-A6_EA_TRADE_FRAME_DISABLEMENT_2026-11-12.md`.

### 5. The verification gate was cancelling itself

The CI backend job had a 30-minute ceiling while the canonical full run
measures 1:07-2:05 on the dev box. Every push was killed mid-suite and
reported as **Cancelled** -- which is not a verdict. The ceiling is now 120
minutes; the suite itself is unchanged, because trimming it to fit a clock
would hide the failures the gate exists to find.

Two test-isolation leaks were closed in the same pass:

* `test_app_lifespan_starts_the_market_bridge` started the *global* poller
  against the operator's real bridge directory, so the operator's live market
  frames were published into the global market plane and a later health test
  counted them as its own quotes. The poller now reads an empty temporary
  directory.
* A worker-bridge fixture still carried a real MT5 login as test data; it now
  uses a fake one.

### 6. Next

1. **Deployment blocker (BL-01):** S1-A5 has selected the governed Python
   `LiveMT5Executor` as the application's MT5 order path, and S1-A6 disables
   legacy trade frames in repository source. The deployed terminal remains
   unverified: before any live attachment, inspect the intended terminal's
   bridge ingress and verify the EA actually attached. The local portable and
   supplied terminal data directories contain matching updated source and
   `.ex5` artifacts, and the saved Default charts in both roots reference
   `Experts\TraderAIG.ex5`; no stale `TraderAIG_bridge.json` was present in
   the inspected locations to quarantine. The terminal is stopped. Saved
   profile references do not establish active attachment or live-trading
   permission; the operator must review the intended profile and account
   before restarting. This is not deployment/exclusivity certification: do
   not send a live test order or treat the scratch proof as deployment
   evidence.
2. F5d.2b -- the second live desk -- stays blocked on a second account and a
   running worker.

Gate: ruff clean repo-wide; 8 new rejection tests, 54 adapter/pipeline/opportunity,
42 live-engine/bridge-paths/ownership/worker/desk, 19 hygiene+worker, and 2372
in the full run. The one non-passing marker is the documented uvicorn-boot
`test_challenge_durability.py`, which hangs identically on a clean HEAD
worktree (the .env-driven live host, not this slice). Commit `238eb01`.

## Appendix R - The desk that was silent, and the door with no handle (2026-10-22)

### 1. What was actually wrong

The account was flat and the desk had not decided anything since 04:07:35 --
before the 07:09 restart. The engine was not crashed, and the API was not
down. It refused to start, and it refused for a reason it would not name.

`/mt5/engine` said `armed: true`, `promotion_cleared: []`,
`refusals: ["no strategy is at the paper/production stage"]`.

`research/strategy_lab/data/registry.json` said why, if you opened the file:
all five BTCUSD strategies were `quarantined`, every one with the history tag
`quarantine#revalidation_failed`, written at 04:07:35 -- the same minute as
`results.json`. A revalidation had run with
`drawdown_policy: {mode: gov_approve, lab_cap_r: 3.0, gov_cap_r: 12.0,
gov_override: false}`.

That mode does not use the governed cap. `GOV_APPROVE` without an override
uses the `3R` lab veto. The strategies had been promoted under the governed
`12R` cap (row 824/825), with drawdowns between `3.4R` and `11.301R`. The
evidence had not changed; the policy used to score it had.

The row-824 invariant then did exactly what it was built to do:
`attach_validation` saw a failing report attached to a live stage and demoted
the entry to `QUARANTINED` in the same write. Correct.

The defect was the other half: `QUARANTINED` had no exit. `promote()` has no
transition out of it, `demote()` is the only way in, and nothing anywhere in
the system could bring a strategy back. A governed sink with no exit is a
one-way door -- so one strict re-run pulled five strategies out of the market
and the desk could not come back at all.

### 2. Why nobody saw it

* The engine was not running, so no cycle logged that it had no work.
* The refusal was correct and uninformative: it did not name a strategy, a
  reason, or the file where either lived.
* The demotion was not audited. `attach_validation` wrote the registry and
  nothing else, so "who refused, and why" was answerable only by reading a
  JSON history tag.

### 3. Three missing pieces, now in

1. **A way back.** `StrategyRegistry.reinstate()` restores the last stage the
   strategy was actually promoted into -- read from its own `promote#` history,
   never supplied by the caller -- and only when the caller attaches a passing
   report. `ReviewLoop.apply` learns the `reinstate` kind and keeps the
   engine-running deferral, so a registry change never lands mid-cycle.
2. **Evidence-bound, not operator-bound.** `POST /research/reinstate`
   re-scores the stored observations under the policy in force *now* and
   refuses unless that report passes. It does not accept the old report on
   trust, and it cannot be pointed at a stage the strategy never held.
3. **A refusal that can be acted on.** `GET /mt5/engine` now returns
   `quarantined: [{strategy_id, reason}]`, the refusal list carries
   `quarantined: <id> (<reason>)`, and the engine's `_errors` and log line carry
   the same names. A demotion inside `/research/revalidate` now writes a
   `lab.quarantine` audit row with the policy, the samples and the drawdown.

### 4. The restoration, as it happened

The box holds no human session (the operator's password is set, and it is not
stored anywhere the process can read), and the service token is deliberately
scoped to the engine rails -- opening `/research/reinstate` to it would have
widened a machine credential into the lab. The live restore therefore ran the
same governed code path in-process against the same durable registry the API
re-reads, and wrote the same `lab.reinstate` audit row.

* policy in force: `governed`, `lab_cap_r 3.0`, `gov_cap_r 12.0` -- the
  strategy was restored on the cap it was promoted under;
* report: 151 stored observations, `max_dd 11.301R` (`<= 12R`), `EV 0.196`,
  `PF 1.3326`, no failing gate;
* history: `quarantine#revalidation_failed` -> `reinstate#paper`;
* `/mt5/engine`: `promotion_cleared: ["btcusd:ict_liquidity_sweep_reversal:v7"]`,
  `would_start: true`, `refusals: []`;
* `POST /mt5/engine/start`: `started: true, live: true`;
* the loop logged `LiveEngine LIVE start: 1 promotion-cleared strategies`,
  `running: true`, `cycles` advancing, `errors: []`, `positions: 0`;
* the first candidate after the start (XAUUSD) was vetoed by the weekend rule
  (`no session schedule has been published`), which is the fail-closed path
  working on live data.

The other four quarantined strategies were reinstated in the same governed
action once the engine was stopped, because all four passed the policy in
force (v3 `dd 10.2R`, v0 `9.301R`, v2 `3.4R`, v6 `5.7403R`; 1067/152/151/153
rows) and each held `paper` before quarantine. After restart the engine runs
with five promotion-cleared BTCUSD strategies: `btcusd:ob_mitigation:v3`,
`btcusd:ict_liquidity_sweep_reversal:v0`, `btcusd:ict_liquidity_sweep_reversal:v2`,
`btcusd:ict_liquidity_sweep_reversal:v6`, `btcusd:ict_liquidity_sweep_reversal:v7`.
All were reinstated via the same code path and logged to the audit trail.

### 5. Next

1. Watch the first BTCUSD decision cycles under the restored registry: the
   live path is the school board with v7 attached as prior provenance, so a
   fill should resolve `BTCUSD: resolved validated prior
   btcusd:ict_liquidity_sweep_reversal:v7 (paper)` as it did in row 825. The
   desk is flat and the XAUUSD side stays gated by the unpublished session
   schedule until the EA publishes it.
2. The 04:07:35 revalidation's actor is still unresolved, but the audit trail
   now places it precisely: a `lab.policy_change -> gov_approve` row is stamped
   `2026-10-22T04:07:35Z`, the same second `registry.json` and `results.json`
   were written, while the access log holds no successful `POST
   /research/revalidate` (only a 401). So the revalidation did not arrive
   through an authenticated route -- it was a direct in-process invocation.
   The demotion is audited from this commit on, so the next one cannot be
   silent; the first one still cannot be attributed to a person.
3. The service-token scope question stays open on purpose: the lab routes are
   human-session surfaces, and a box with no session is a deployment problem,
   not a reason to widen the machine token.

Gate: ruff clean repo-wide; 137 strategy-lab, 22 api-lab, 23 arming, 14
engine-API, 37 quality/priors/live-engine, 32 http-surface/api-m8m9/research-
routes, all passing. Commit `27ff982`.










## Appendix S - Smart Account Onboarding (one flow, honest classification, 2026-10-27)

This appendix documents the unified account-add surface: a user chooses a
*source* (an MT5 terminal account or a crypto exchange account), the platform
discovers the provider/server, verifies the credentials with a read-only probe,
classifies the account (real / demo / challenge) from evidence, and shows one
card to approve. Adding an account and enabling live trading stay two separate
acts, and the approval never writes a secret.

### S1. The engine (`accounts/onboarding.py`)

`SmartAccountOnboarding` is the single engine behind every source. It declares
two sources and one shared classification vocabulary:

* `mt5` -> connector `mt5_terminal`, venue `mt5`, `requires_server: True`;
* `cex` -> connector `cex_read_only`, venues `binance`, `okx`, `bybit`;
* `ACCOUNT_KINDS = ("real", "demo", "challenge")`;
* `DEFAULT_SCAN_TTL_SECONDS = 1800` -- a report describes a probe that
  succeeded minutes ago, not a licence that outlives the key it read;
* `TRADE_AUTHORITY = "risk/governor.py"`, `IS_AUTHORISATION = False` on every
  payload, including every refusal.

The repository, provider registry, challenge bindings/policies and the probes
are injectable, so the engine is tested without a terminal, an exchange or a
network.

### S2. Discovery asks only for what it cannot discover

`discover(source, requested_kind, hint, venue)` merges three non-secret
catalogues and tags each candidate with where it came from:

1. **Verified memory** (`provider_server_memory`, confidence `verified`) --
   pairs this installation has actually verified before, with `hits` and
   `last_verified_at`;
2. the **external provider registry** (confidence `registered`) -- what a
   provider *is* and which venues it supports, never which server a given login
   lives on;
3. the **challenge policy catalog** (confidence `policy`, MT5 only) -- proof
   that a provider/server pair exists, never proof that *this* account belongs
   to it.

The response carries `candidates` (ordered verified -> policy -> registered),
`needs` (the fields discovery still cannot answer) and `questions` (the ones
worth asking a human). A discovery never asserts an account kind; it only
narrows what the operator must type.

### S3. Verification is read-only, and evidence outranks declaration

`scan(...)` runs the source's probe and never sends a credential anywhere but
the venue:

* **MT5** verifies through `scripts/mt5_account_probe.py`, a separate process
  behind `TRADERAIG_MT5_PROBE=1`. `MetaTrader5.initialize()` binds a *process*
  to one terminal and one login; running it in the API worker could disconnect
  the operator's live terminal, so the gate keeps it out of process. Gate off
  means *unverified*, never "real because the user said so".
* **CEX** verifies through the existing `execution/cex/venues.py` adapters with
  explicit read-only keys; a key that cannot trade is not a failure, it is a
  stated permission.

`_classify` then decides the kind from evidence, in this order:

* a declared `challenge` requires **both** a matching
  `challenge_program_bindings` row **and** an in-force persisted policy. No
  binding -> `account_kind: unknown`, refusal `challenge_requires_binding`; a
  binding without policy -> refusal `challenge_requires_policy`. A server name
  is never evidence of a challenge programme.
* an MT5 `trade_mode` (0 demo / 1 contest / 2 real) wins over the declaration:
  a match is `confirmed`, a mismatch returns the probed kind with
  `basis: probe:trade_mode=N` and records the correction, and contest mode
  without a binding stays `unknown` + `challenge_requires_binding`.
* with no probe evidence the kind is the user's declaration, labelled
  `basis: asserted` -- approvable, but only with an acknowledgement.

When the MT5 probe is disabled, the account form requests only the login and
server and sends no password. The resulting scan remains explicitly unverified
and approval still requires acknowledgement. This does not bypass the challenge
safeguards: a challenge account still needs its own sourced program binding and
an in-force policy. Monthly tournament names are separate programs; a prior
month's terms are never carried forward automatically.

`_uncertainties` is the visible price of honesty: `probe_unavailable`,
`credentials_not_verified`, `account_kind_unconfirmed`,
`trade_permission_unknown`, `login_corrected_by_probe`,
`server_corrected_by_probe`, `risk_rules_unknown`, plus the refusal code when
one applies. Nothing is hidden inside a green tick.

### S4. Approval creates an account; it does not arm anything

`approve(scan_id, acknowledge_unverified)` is fail-closed and idempotent:

| situation | answer |
|---|---|
| unknown scan / another user's scan | `404 unknown_scan` / `403 not_owner` |
| scan past its TTL | `410 scan_expired` (scan again, the report is stale) |
| classification refused | `409 classification_refused` + the refusal list |
| unverified and no acknowledgement | `409 acknowledgement_required` + uncertainties |
| login/server owned by another user | `409 account_conflict` (re-adding your own pair corrects the one row, never a second account) |
| already approved | `200` with `idempotent: true`, no second account |

On success it registers the account through `AccountRegistry` with a
`binding_source` that states its own strength (`onboarding:challenge_binding`,
`onboarding:verified_scan`, `onboarding:unverified_acknowledged`), writes
provider/server memory **only when the probe verified the pair**, and returns
`credentials_stored: false`, `arms_trading: false`, and
`next_actions: ["set_credentials", "arm_live_trading_separately"]`.

Credentials are enrolled afterwards through the existing, entitlement-gated
`PUT /accounts/{account_id}/credentials`. Approving an account must not become
a second, ungated way to store an exchange key -- so onboarding deliberately
never touches the vault. Live trading stays off until it is armed through the
Risk Governor.

### S5. Persistence (`persistence/models_onboarding.py`)

Two tables, neither holding a secret:

* `onboarding_scans` -- the durable scan report (source, venue, provider,
  server, login, requested/classified kind, verification status, uncertainties,
  evidence, owner, `created_at`, `expires_at`, `status`). Reports expire; a
  stale one cannot be approved.
* `provider_server_memory` -- durable, non-secret discovery memory keyed by
  source/venue/provider/server: `account_kind`, `connector`, `hits`,
  `first_seen_at`, `last_verified_at`. It remembers *servers*, not *users*.

`OnboardingRepository` is the only writer, and both tables are registered in
`persistence/db.py::_register_models` so they exist on the runtime default
(SQLite) as well as Postgres.

### S6. Routes (`operations/api.py`)

| route | kind | meaning |
|---|---|---|
| `POST /accounts/onboarding/discover` | read-only | candidates + needs + questions |
| `POST /accounts/onboarding/scan` | read-only probe | verify, classify, persist a report |
| `POST /accounts` | gated direct write | record an unverified assertion; configured primary owner or active subscription + `CAN_TRADE`; challenge binding + policy remain mandatory |
| `POST /accounts/onboarding/approve` | gated write | create the account from a valid scan; configured primary owner or active subscription + `CAN_TRADE`; never arm it |
| `GET /accounts/onboarding/policy` | read-only | sources, kinds, TTL, guarantees |
| `GET /accounts/onboarding/servers` | read-only | non-secret memory |
| `GET /accounts/onboarding/scans` | read-only | this owner's recent reports |

Discovery works without a principal (it reads catalogues), while `scan`,
`approve`, and direct registration require an acting principal. `approve` and
direct registration always require `CAN_TRADE`; non-owner principals also
require an unexpired active subscription. Only the explicitly configured
primary owner receives the subscription exception, and that exception does not
rewrite payment or subscription records. `/system` gains an
`account_onboarding` summary entry so the capability is discoverable.

### S7. The face (`AccountsPage.tsx`)

The page is an EN/AR wizard with two registration modes: direct registration
(no probe, explicitly unverified) and the existing Source & type -> Verify ->
Review -> Done evidence flow. Direct mode is offered and account-creating
actions are enabled only when the server reports `owner_override` or an active
subscription, together with `CAN_TRADE`; the API enforces that condition
independently. Step 3 renders the one
approval card: detected kind with its basis, verification status, permissions,
risk-rule terms, warnings and named uncertainties, and a checkbox that only
appears when the evidence is incomplete. Direct registration sends no
credentials and reports that no baseline or trading authorization was created;
challenge accounts still need a matching binding and in-force policy; direct
mode uses those records as-is and does not create or rewrite them. The
verified-flow Step 4 offers credential enrollment or an explicit skip, and says
plainly that the account is added but live trading is not armed. The existing
list / manage / delete surface is preserved below the wizard.

For the configured primary owner, direct unverified registration is the
default; read-only verification remains optional. Owner access removes only the
subscription-renewal requirement for registration: `CAN_TRADE` is still
required, and direct registration creates no verification, baseline, stored
credentials, or trading authority. The account list labels registry status
separately from a Governance program window. It shows a program window only for
an MT5 row with a recorded program, resolving provider, program, and server
from the account's Governance binding when available. It prefers a policy
version covering the account's registration date, but falls back to the newest
matching version so an older account still shows an expired event window.
Missing policy data or a non-matching program/server is shown as
unavailable/unmatched; real accounts do not inherit a challenge duration. A
displayed program expiry is not subscription or product expiry and grants no
service or trading permission.

The ForTraders · MT5 product channel exposes a curated, bilingual catalog for
Forex plans, event-specific free/one-time-paid tournament entry, and the other
public product families. Non-MT5 or unconfirmed options remain visible but
disabled. The catalog is not a live offer or price feed; each row links its
public source and carries a review date. The selected `provider_product_type`
is persisted as an unverified user assertion only. It neither changes the
account-kind classification nor proves purchase, event enrollment, payment,
policy, eligibility, or trade permission. Challenge registration still uses
its existing binding and in-force policy gates. Existing PostgreSQL databases
must apply the explicit additive migration before running this code; SQLite
uses the normal additive schema patch.

### S8. Referral links grant nothing on a click

`OffersPage.tsx` grew the client half of the attribution loop: a "Referral link"
button on each redeemable offer, a copyable tracking URL, and the user's own
attribution list with pending / pending-review / granted / declined status. The
link is built from the active provider registry row, replacing
`{affiliate_code}` with the registered public code; a provider with a code but
without a template is refused rather than given a misleading URL.

The user requests verification only after the qualifying external purchase.
The operator queue exposes the user identity, provider, offer and attribution;
approval requires the operator to compare the purchase with the provider's
official account record. A click, signup event or signed webhook does not grant
the product: signed SKRO events are recorded with
`manual_verification_required`. Approval grants the product from the server
catalogue once, with its configured duration; `challenge_basic` is 30 days,
zero grace days and no automatic renewal. The product still grants no trade
permission.

The webhook remains fail-closed. With no `SKRO_WEBHOOK_SECRET`,
`process_skro_webhook` refuses with `webhook_secret_not_configured`; an invalid
signature answers `invalid_signature`. The review queue and decision routes
require `API_ACCESS`, and review results are audited. Expired referral records
cannot be submitted for review, declined requests never grant, and repeated
approval is idempotent. Additional providers use active registry rows and
provider-specific tracking URL templates; no provider verification API is
assumed.

### Event-specific monthly challenge policy setup

The MT5 `challenge` path in `AccountsPage.tsx` collects a distinct program,
policy version, effective window, event terms source, enrollment-source claim,
and two separate UTC offsets. A timed policy window now requires its own
`window_utc_offset_hours` value and source at registration; the broker/server
offset remains separate, while existing date-only policies retain their legacy
clock fallback. Offsets must be finite and within -14 to +14 hours.

Before writing, the wizard reads the policy versions and account bindings. It
refuses a version with different terms or a login/server already bound to a
different program; it never replaces either. The binding source is operator
assertion, not independent proof of enrollment. After the policy and binding
exist, the wizard runs the read-only onboarding scan. A scan failure does not
undo those durable registrations. This records existing policy/binding facts;
it does not create a tournament-cycle model, account row, baseline, credential,
or trading authorization. Unknown tournament rules remain restrictive, and
each monthly event requires its own version and sourced terms.

### Competition Management center (row 870, 2026-11-13)

The Accounts page now opens a bilingual `ChallengeManager` for sourced policy
versions, owned MT5 enrollments, and opening baselines. This is a separate
management operation from account registration and onboarding: direct
registration still reads the existing matching binding/policy and never writes
either. Unknown rules remain unknown; each known term requires provenance, and
timed policy windows require a sourced event-clock offset distinct from the
broker/server offset.

The owner-scoped account routes read the account's binding/baseline state and
manage binding, unbinding, and baseline declarations. Replacements (including changes to the enrollment-source claim) require
explicit confirmation and a reason; binding writes refuse multiple matching
legacy rows, which the operator can clear with an audited unbind, while baseline
writes refuse an MT5 login registered on multiple servers because the existing
baseline store is keyed by login. These operations
do not verify provider enrollment independently, create a tournament-cycle
model, start a worker/decision desk, or grant trading authority. Focused
verification: 56 account/challenge route tests, 2 persisted case-insensitive
binding tests, all 74 dashboard honesty tests, dashboard `tsc --noEmit` and Vite
build, and Ruff on changed Python files passed. Full-suite and live-smoke gates
were not run.

### MT5 Contest auto-selection + ForTraders public reference (row 871)

In the read-only onboarding scan, an MT5 probe result with
`kind_basis=probe:trade_mode=1` now switches the wizard's selected kind to
`challenge` and returns to the details step. It does not create a binding,
policy, account, or enrollment claim: the operator must add the exact provider,
program, sourced rules, and enrollment source, then scan again. The Competition
Manager links the public ForTraders rules as a generic reference and explicitly
warns that customizable challenge terms are not imported as a specific account
policy. No authenticated ForTraders account data is read; the shared page had no
active challenges, and the app route redirects to sign-in without the user's
session. No public API documentation was established. Validation: 35 onboarding
tests, all 75 dashboard-honesty tests, `tsc --noEmit`, Vite build and
`git diff --check` passed; the full repository suite and live smoke were not run.

### MT5 challenge policy options in onboarding (row 873)

The MT5 challenge step offers options sourced only from the live challenge
policy registry, grouped by provider/program/MT5 server, in both verification
and direct registration. Each option shows every registered version's size,
drawdown, effective window, source references, and unresolved terms. In the
verification path, selection fills provider/program, while enrollment source
and confirmation remain required. In direct registration, selection is
reference-only and supplies the provider hint; the backend still requires an
existing matching binding and in-force policy and creates or changes neither.
The selector does not prove enrollment or grant trade authority. If an option
is absent, register a sourced policy in Competition Management first. Validation:
2 focused direct-registration guards passed; Ruff, dashboard `tsc --noEmit`,
Vite build, and `git diff --check` passed. Full suite and live smoke were not
run.

### ForTraders public tournament guide reader (row 872)

The Competition Manager now fetches the public ForTraders tournament guide
through `GET /challenge/providers/fortraders/public-reference` when opened with
a live API and supports an explicit refresh. It displays the fetched text,
fixed source URL, and fetch timestamp in both locales. The reader uses no
ForTraders credentials or browser cookies, caps the response at 512 KB, times
out after 8 seconds, and refuses redirects outside the trusted HTTPS help
host. It returns 503 explicitly when the source is unavailable. The content is
tagged as generic guidance, is not imported into a policy, and grants no
enrollment or trade authority. ForTraders' article says event-specific settings
are shown in its dashboard; those personalized details still require an
official export/API or operator review after sign-in. Validation: 5 route and
fetcher tests plus 2 dashboard source guards, Ruff on changed Python files,
dashboard `tsc --noEmit`, and Vite build passed. Full suite and live smoke were
not run. The fixed public URL was fetched successfully with no credentials.

### ForTraders product-type channel (row 874)

The MT5 onboarding wizard now reads a curated ForTraders catalog through
`GET /challenge/providers/fortraders/account-catalog`, groups options by
product family, disables products not confirmed as MT5-selectable, and shows
the fee model, source, and catalog review date. Event entry categories are
explicitly free or one-time-paid only when the selected event says so; the
catalog is not a live offer or price feed. `provider_product_type` is carried
through direct registration and scan approval into the account row as an
unverified user-selected label. Server validation rejects unknown/disabled
IDs, non-MT5 paths, and non-ForTraders providers; a product label does not
change account kind or bypass the existing challenge binding/policy gate.
Existing PostgreSQL databases need the explicit additive migration
`migrations/postgresql/2026_11_13_fortraders_product_type.sql`; SQLite receives
the column through `ensure_schema`. Validation: 46 focused onboarding/catalog
tests and 2 dashboard honesty guards passed; changed Python Ruff, dashboard
`tsc --noEmit`, Vite build, and `git diff --check` passed.
`scripts\verify_all.ps1 -SkipSmoke` passed 5/5 gates, including the full suite
(**2919 passed, 0 failed**). Live smoke was skipped.
No server deployment/restart, policy write, or trading action was performed.

### S9. Verification

* `tests/test_onboarding.py` (17) -- discovery ordering and hints, verified
  memory only on a verified pair, challenge needs binding *and* policy, probe
  evidence outranking declaration, login/server corrections surfaced,
  unverified approval requiring acknowledgement, TTL expiry, idempotent
  approval, no vault write, memory not written for an unverified scan,
  a same-owner re-add correcting one row instead of minting a second account,
  and another owner's pair refused as `account_conflict` without re-homing it.
* `tests/test_operations/test_onboarding_routes.py` (8) -- policy, discover,
  scan, approve, refusal envelopes, owner scoping, scan listing.
* `tests/test_governance/test_offer_attribution.py` (10 cases) -- link creation grants
  nothing, signed webhook remains review-only, operator-only review, approval
  grants once for the configured 30 days, decline and expiry refuse the grant,
  repeat approval is idempotent, and another registered provider can issue its
  own link. Backend execution is currently blocked by the local Python 3.12
  environment containing only a CPython 3.14 `pydantic_core` binary; restoring
  the compatible package could not reach PyPI from this host.
* Frontend: `tsc --noEmit` clean; `vite build` produced `dist/` (only the
  pre-existing Vite config/chunk-size warnings).

## Appendix T - Firebase sign-in (server-verified identity, 2026-10-27)

The dashboard could already sign a person in with a deployment password, but the
product needs registration from the public site. Firebase supplies that, and the
only honest way to use it here is to treat the browser as a *claim* and the API
as the *court*: the SDK signs someone in, and nothing about the resulting user is
believed until this process has verified Google's signature over the token.

### T1. The verifier (`governance/firebase_auth.py`)

Stdlib plus PyJWT, no Firebase Admin SDK. `verify_id_token` checks the RS256
signature against Google's published `securetoken` certificates for the token's
`kid`, `aud` equal to the configured project, `iss` equal to
`https://securetoken.google.com/<project>`, `exp`/`iat` presence and validity
(60 s leeway), a non-empty `sub`, a non-empty `email`, and `email_verified`.

Fail-closed in the ways that matter:

* no `FIREBASE_PROJECT_ID` => `503 firebase_not_configured`, never a guessed
  project. The web App ID is **not** an acceptable substitute: it identifies an
  app, not the security-token audience, and deriving an audience from it would
  look like a check while accepting tokens minted for a different project.
* PyJWT missing => `503 firebase_verifier_unavailable`.
* certificates unreachable and no cache => `503 firebase_certificates_unavailable`.
  A *stale* cache is preferred to a hard failure, which is still fail-closed: a
  token signed by a key we do not hold is refused as an unknown `kid`.
* unverified email => `403 email_not_verified` unless the operator deliberately
  sets `FIREBASE_ALLOW_UNVERIFIED_EMAIL=1`. The default matters because
  linking an unverified address to a pre-existing local account would let
  anyone who can type that address claim the account.

One message covers expiry, audience, issuer and signature (`id_token_not_accepted`)
because the caller already holds the token and naming the failed check only helps
someone probing the deployment. The token itself is never logged, echoed or
audited -- not even truncated.

`GET /auth/firebase/policy` states the whole posture (`configured`, `project_id`,
`email_must_be_verified`, `link_by_email`, certificate cache age) and is open
because a caller cannot hold a session before signing in. It names configuration
and never a key, so `configured: false` is the truthful answer on a deployment
that has not set a project yet -- and the dashboard shows that instead of a
sign-in form that cannot work.

### T2. Linking (`governance/firebase_login.py`, `firebase_identities`)

A Firebase UID is not a local `users.user_id`. Local identities own accounts,
audit rows and entitlements, and were created before Firebase existed, so they
must not be re-keyed. `firebase_identities` (one row per UID, `user_id` unique)
is the only place that says "this Firebase subject is this local user". It holds
no credential: no password, no refresh token, no ID token.

The decisions, each chosen to make a silent surprise impossible:

* **new subject** => a normal `free` / `pending` local user. Registered, not
  entitled, not armed. Same posture `POST /users` has; the entitlement gate and
  the Risk Governor remain the only answers to "may this user trade".
* **known link** => reused only while the local user still exists and the
  verified email still matches. A deleted user is not recreated from a token
  (`409 linked_account_missing`); a changed email is not silently re-pointed
  (`409 email_changed`). Recreating would undo a deliberate deletion; re-pointing
  would hand one identity's history to another.
* **existing local user with the same verified email** => attached when
  `FIREBASE_LINK_BY_EMAIL` is on (default). This is what lets the operator's
  pre-Firebase account sign in without a migration step, and it is safe only
  because the verifier refuses unverified addresses by default.
* **re-homing** => `409 firebase_uid_already_linked` (UID moved to another user)
  or `409 user_already_has_firebase_identity` (second UID on one user). Never a
  merge of two histories.

### T3. The exchange (`POST /auth/firebase`)

The route verifies first, then links, then issues the *same* `v1.<body>.<sig>`
session `POST /auth/login` issues, and returns the same `{token, token_type,
user_id, email, plan, session}` shape. Everything behind it therefore keeps
working unchanged, and the browser never supplies identity: a client-sent email
or uid is never read. Both Firebase routes joined `OPEN_PATHS` (pinned in
`tests/test_operations/test_auth.py`), because a caller cannot authenticate
without them.

### T4. The front door (`LoginPage.tsx`)

Two methods, both honest:

* **Firebase** -- sign in / create account with email+password, plus Google and
  Apple. On sign-up, an unverified address gets a verification mail and *no* session:
  pressing "I have verified -- continue" re-reads the user and exchanges only
  then. A resend button sits beside it.
* **Deployment password** -- the existing `/auth/login`, kept deliberately. An
  auth migration must not lock the operator out of the account that already
  exists.

Config gaps are stated rather than hidden: the build names the missing
`VITE_FIREBASE_*` variables, and the page repeats the API's own
`firebase_not_configured` answer, so "the form does nothing" never has to be
guessed at. A reload restores only a session `/auth/session` still honours
(`restoreSession`), and logout signs out of Firebase as well so the next sign-in
cannot silently reuse the account that just left.

### T5. Verification

* `tests/test_firebase_auth.py` (25) -- real RS256 tokens minted against a local
  key: valid token verifies; wrong audience, wrong issuer, expired, non-RS256,
  unknown `kid`, missing `sub`, missing email, tampered signature, blank and
  oversized tokens are all refused; unverified email refused by default and
  accepted only when relaxed; missing project fails closed; certificates cache
  and a stale cache survives an offline refresh; no cache is a refusal; policy
  names configuration and no secret; link round-trip, re-homing refused, second
  UID refused; new Firebase user is `free`/`pending` with no effective
  entitlement; link-by-email, email change and deleted-user refusals; the route
  exchanges once, reuses on the second call, and creates nothing on a bad token.
* `tests/test_operations/test_auth.py` -- `OPEN_PATHS` pin updated for both
  routes; the full file passes alongside the new one (76 passed).
* Backend `ruff` clean. Frontend `tsc --noEmit` clean; `vite build` produced
  `dist/assets/index-DKp0MpRF.js` and is served on `:8443`.
* Initial live check: `/auth/firebase/policy` answered `configured=false` and a
  bad token was refused as `firebase_not_configured`. On 2026-11-03, the local
  API was configured and `/auth/firebase/policy` reported Firebase configured
  with JWT verification available; `/system/health` returned 200, and the
  dashboard passed `tsc --noEmit` and a Vite production build. Two focused
  Firebase tests passed. Real provider sign-in has not yet been exercised.
* On 2026-11-04, the policy still reported configured with verification
  available; the `/system/health` probe exceeded six seconds. The Firebase
  Hosting origin initially failed CORS. The API now allowlists this project's
  exact `firebaseapp.com` and `web.app` origins; its targeted preflight test
  passed and Ruff is clean. The already-running API has not been restarted, so
  that CORS change is not active in the live process yet. A full Firebase test
  file run stalled before reporting test progress and was stopped.

### T6. Hosting deployment and remaining production work

The Firebase Claude plugin marketplace and `firebase@firebase` plugin v1.1.0
were installed for the user's Claude Code environment. The installed
`firebase-hosting-basics` skill was consulted for the static SPA configuration,
preview-channel validation, and deployment workflow. The Firebase CLI is
authenticated and can access project `light-mountain-364518` and Web app
`1:875593098770:web:9a077b26cc1765e6e9dacb`; the local dashboard environment
identifiers match these values.

On 2026-11-04 the dashboard passed `tsc --noEmit` and a production Vite build.
`VITE_API_URL` was supplied only to the build process and was not persisted in
the ignored dashboard `.env`; the built bundle points to the temporary API
tunnel described below. The build was first deployed to the one-day preview
channel `taig-deploy-check`, then released to live Firebase Hosting. The live
site is `https://light-mountain-364518.web.app/`; the same deployment is served
at `https://light-mountain-364518.firebaseapp.com/`. Both aliases returned
HTTP 200 and the live browser loaded the TraderAIG SPA. The preview channel
expires 2026-11-05. The repository's `TAIG Dash/firebase.json` keeps the
`dist` public directory and SPA fallback rewrite.

The Python API remains on this Windows host at port 8000; Firebase Hosting is
static and the two Hosting aliases are not separate frontend/API hosts.
The approved Cloudflare Quick Tunnel currently connects the built frontend to
that API. External checks returned HTTP 200 for `/auth/firebase/policy`,
HTTP 401 for an unauthenticated protected read, and HTTP 200 for the live
Hosting-origin CORS preflight. This account-less tunnel has no uptime guarantee
and its hostname is ephemeral. If it stops or changes, API-dependent features
will stop working until a new stable HTTPS API origin is provided, the
dashboard is rebuilt with that origin, and Hosting is redeployed. Do not treat
this Quick Tunnel as production infrastructure.

The API health route responds, but latency has been variable (up to 43 seconds
in the latest probe) and market data is disconnected. The USB selection is
`G:\MT5\mt5-portable\terminal64.exe`; this path is set in the local `.env`, but
MT5 has not been connected and no trading engine was started. No end-to-end
Firebase sign-up or session exchange was performed in the live browser.
Google and email/password sign-in still require a real user-flow test;
Apple remains unavailable until Apple Sign-In is configured in Firebase
Authentication and Apple Developer (Service ID, Team ID, Key ID, private key,
and Firebase callback URL). Never put Apple private keys in the repository or
chat.

`npx -y firebase-tools@latest` failed because the npx cache contained an
incomplete `deep-extend` package. Deployment used the installed Firebase CLI
v15.34.2 after verifying project and Web app access. Before production use,
replace the Quick Tunnel with a stable, secured HTTPS API endpoint and rebuild
the UI; keep the API and USB-attached MT5 together on Windows unless a separate
governed execution bridge is designed.

## Appendix T7 - Owner deployment-password recovery (2026-11-12)

The login page offers a separate recovery path for a forgotten deployment
password. `POST /auth/password/recover` accepts only a fresh (10-minute),
server-verified Firebase ID token with an explicitly verified email matching
`IDENTITY_PRIMARY_EMAIL`; the normal Firebase identity-link rules must resolve
that token to the same local owner. Passwords remain at least 12 characters.
Ordinary changes through `/auth/password` still require the current password.
Recovery failures and successes are audited without recording passwords or ID
tokens.

Firebase password-reset continue URLs normalize `127.0.0.1` to `localhost`,
avoiding `auth/unauthorized-continue-uri` when localhost is the authorized
domain. A local `localhost:8443` reachability check returned HTTP 200. This
change requested a Firebase password-reset email; the UI returned its generic
sent-if-account-exists notice. Delivery and link use have not been verified,
and no live Firebase sign-in or password reset was completed.

## Appendix U - OKX X-stock research preview (read-only, 2026-11-06)

`research/equities/okx.py` reads only OKX's public SPOT instrument catalogue and
candles endpoints. It filters live `X...-(USDT|USDC)` instruments, checks that a
requested market is still listed, and accepts only candles marked closed by
OKX. `EquityMarketWindow` retains the underlying ticker, OKX market ID in the
request provenance, quote currency, UTC timeframe, fetch time, and explicit
unknown delay/corporate-action adjustment. Traded volume remains `volume`; it
is never converted to MT5 tick volume. The research contract accepts ISO
three-letter currencies and the OKX quote currencies USDT/USDC.

The authenticated read routes are:

* `GET /research/equities/okx/instruments`
* `GET /research/equities/okx/candles?inst_id=XAAPL-USDT&timeframe=D1&limit=60`
* `GET /research/equities/okx/daily-validation?inst_id=XAAPL-USDT&limit=60`

The Strategy Lab and Strategy Builder bilingual **OKX data** tabs show the
public instrument catalogue and the latest closed daily bars. Provider failures remain explicit;
there is no mock or stale-data fallback. This surface does not publish to the
live `MarketPlane`, submit strategy proposals, or place orders.

**Important boundary:** this is not yet a Strategy Lab validation source.
The existing runner analyzes M1 bars and derives intraday sessions; the OKX
preview provides UTC daily bars. Row 835 also hardens
`scripts/strategy_lab_run.py::load_candles`: unsupported sources (including
`"okx"`) and a CSV request without a path now fail explicitly instead of
silently substituting synthetic candles. A daily-frequency strategy-validation
pipeline and an enforced production asset-type gate remain open in
`PROJECT_MAP.md` ORPHANS & PENDING. The public listing does not prove
ownership, regional availability, redemption rights, or trading eligibility.

The read-only `GET /research/equities/okx/daily-validation?inst_id=XAAPL-USDT`
now returns a versioned content fingerprint and checks that confirmed D1 bars
are unique UTC-midnight observations with matching OKX instrument provenance.
Missing calendar dates are reported without assuming an X-stock trading
calendar. The report is structural only (not a strategy test), returns a
per-preview assessment that tokenized-equity data is production-ineligible, and
does not feed the M1 runner, MarketPlane, or execution path. This assessment is not an
enforced system-wide promotion gate. Row 889 adds enforcement for registry
entries explicitly classified as `tokenized_equity`; legacy rows that omit the
field remain `unknown` and are not retroactively classified. The full
daily-frequency strategy-validation pipeline and a complete, registry-wide
production asset gate remain open.

**2026-11-16 extension:** the preview now displays that structural report and
its content fingerprint in EN/AR. The focused OKX/equity/dashboard-honesty
regression passed 115 tests; `verify_all.ps1 -SkipSmoke -SkipRecord` passed all
five selected gates, including the full suite (**3045 passed**), Ruff,
`py_compile`, dashboard `tsc --noEmit`, and Vite build. Live smoke was skipped
and no live market fetch was performed for this extension.

**2026-11-16 evidence-capture extension:** `POST
/research/equities/okx/daily-capture` now requires an active `market` source
registered as `tokenized_equity` with the requested OKX market ID in its
coverage. It fetches a fresh confirmed D1 window, reruns the structural
validator, and stores the bars plus validation report in the existing Evidence
Plane. The validation fingerprint is the evidence content hash, so repeat
captures of identical content are idempotent. This is a persistent research
capture, not a read-only request; it does not publish to MarketPlane, enqueue
research automatically, feed the M1 runner, test strategy performance, or
authorize production or execution. The focused route, source-registry, and
dashboard-honesty regression passed (123); `verify_all.ps1 -SkipSmoke
-SkipRecord` passed all five gates, including **3048 tests**, Ruff,
`py_compile`, dashboard TypeScript, and Vite build. Control Room validation
passed. Live smoke and live data capture were not run; see PROJECT_MAP row 886.

**2026-11-16 saved-window analysis extension:** the existing read-only
`GET /research/market-data/{evidence_id}/analysis` now also recognizes the
stored OKX daily-evidence shape. It normalizes and structurally revalidates the
window, compares its recomputed fingerprint with both the stored validation and
Evidence Plane content hash, and returns only deterministic close/range/drawdown
descriptives. A mismatch fails with `409 market_data_invalid`. The Evidence tab
uses the existing summary surface; its bilingual note explicitly says this is
not a strategy-performance test. It remains separate from the M1 runner,
predictions, production eligibility, and execution. Focused equity and market
analysis tests passed (**34**); Ruff passed for the changed Python files. No
live data was fetched; the daily strategy runner and enforced production asset
gate remain open (PROJECT_MAP row 887).

**2026-11-16 M1-bridge exclusion:** the research strategy compiler now refuses
packages whose resolved evidence lineage includes the canonical OKX
tokenized-equity D1 evidence topic. The current bridge defaults to an
intraday H1/M15/M1 definition and validation still loads M1 candles, so
refusing at compilation is safer than silently adapting daily observations.
The decision is preserved in PROJECT_MAP row 888; this is not a daily strategy
validator.
The focused bridge and OKX route tests passed (**25**), and Ruff passed for
the changed Python files.

**2026-11-16 typed-equity eligibility boundary:** `StrategyRegistry` refuses
typed `tokenized_equity` entries at or above `VALIDATED`, blocks transitions
into those stages and blocks reinstatement to them. ReviewLoop reports the
specific veto, `/research/promote` returns it as HTTP 409, `PriorProvider`
preserves the registry type and excludes typed entries, and account binding
and desk eligibility reject/exclude them. This is deliberately type-specific:
legacy entries with no type remain `unknown`, so this does not establish a
complete asset-classification or daily-validation system. Focused regression
tests cover registration, promotion, reinstatement, API reason, prior loading,
and binding/desk consumption. No live market fetch, deployment, promotion, or
trade was performed.

**2026-11-16 unknown-type eligibility boundary:** legacy or newly registered
strategies whose `instrument_type` is absent or `unknown` cannot register
directly at `PAPER`/`PRODUCTION`, promote from `VALIDATED` into those stages,
or reinstate into those stages. The explicit veto is
`instrument_type_unknown_research_only`; unknown entries are also excluded
from priors, account bindings, account-desk eligibility, and live-engine
promotion eligibility. Their type is not inferred from a symbol, and existing
registry rows were not changed or reclassified. A documented, reviewable
classification and requalification workflow remains open; this boundary is
not the daily-frequency strategy-validation pipeline or a complete asset gate.

**Verified:** 25 targeted tests passed across the lab source guard, equity
contract, OKX adapter, API routes, and dashboard source guards, plus 3 dynamic
route-catalogue tests; Ruff and dashboard `tsc --noEmit` and Vite build passed.
A live read-only check returned 207 eligible instruments and 59 confirmed UTC
daily bars for `XAAPL-USDT`; the current unclosed bar was excluded.

## Appendix V - ForTraders affiliate click-only tracking (2026-11-14)

The operator's ForTraders partner link can be shared through `GET
/r/fortraders`. TraderAIG validates the registry destination against the fixed
HTTPS `app.fortraders.com/trading/new-challenge` affiliate URL, records one
daily aggregate redirect request, and returns a no-store redirect. Its counter
table stores no IP address, user-agent, cookie, referrer, or visitor identity.
Link previews and automated requests can affect the count; it is not a
unique-visitor, signup, purchase, or commission measure.

`GET /fortraders/affiliate-tracking` exposes the aggregate only to the
configured primary owner with `API_ACCESS`. The Offers page builds the share URL from its configured API
origin and requires public HTTPS; set `VITE_API_URL` or `VITE_API_BASE_URL` for
that origin. PostgreSQL requires
`migrations/postgresql/2026_11_14_fortraders_affiliate_clicks.sql`; SQLite
creates the table through the normal metadata initialization.

**Verified:** 94 focused policy, affiliate, existing attribution, and
dashboard-honesty tests passed. `scripts\verify_all.ps1 -SkipSmoke` passed all
five gates: Ruff, `py_compile`, the full pytest suite (**2923 passed**),
dashboard `tsc --noEmit`, and Vite build. Live smoke was skipped; no deployment
or service restart was performed.

## Appendix W - Unverified equity, partition-aware snapshots and policy migration (row 876, 2026-11-14)

`RiskGovernor._check_daily_loss` divided by `peak_equity` without asking whether
it had ever been set. Before the first account sync it is `0`, so the absolute
limit was `0` and `daily_pnl > -0` was false for a flat account: every candidate
was vetoed with "daily loss limit reached" -- a statement about a loss that had
not happened. On the live site this rejected 247 of 250 opportunities.

The check now distinguishes the two situations. `peak_equity <= 0` is reported
as `status: uninitialized` with `limit: null`. A governor constructed for a live
execution path (`live_execution=True`: `LiveMT5Executor`'s gate and each account
desk's governor) vetoes with `daily loss limit unverified: account equity is
uninitialized`. A paper or backtest governor passes, because its fills cannot
reach a broker and hiding every setup behind a missing baseline teaches the
operator nothing. The ordinary path (`peak_equity > 0`) is unchanged.

`MarketPlane.snapshot()` now scopes its window/quote gauges to the partition it
describes; previously the shared snapshot listed no account windows but counted
them. `snapshot(include_account_scopes=True)` merges every partition, which
`/system/health` uses so a running account desk is not reported as "no market
feed". Merged quotes are keyed `scope/symbol` (the shared partition keeps the
bare symbol): two accounts can hold the same symbol at different prices, and
collapsing them would invent a quote no feed published. `GET /market/feeds`
exposes both `account_scope` and `include_account_scopes`.

Two smaller honesty repairs travel with it. A stored policy that still carries
the removed `weekly_window` key loads its remaining terms and reports
`dropped removed key(s) weekly_window` in `durability.restore_migrations` and
the log, instead of forgetting it silently. And `accounts/isolation.py` now
lists the four owner-scoped challenge routes (`GET /accounts/{id}/challenge`,
`POST .../challenge-binding`, `POST .../challenge-binding/unbind`,
`POST .../challenge-baseline`) that were already wired but missing from the
inventory.

**Verified:** focused tests passed for the governor paths
(`tests/test_risk/test_policy.py`), partition snapshots
(`tests/test_core/test_market_plane.py`), policy restore
(`tests/test_operations/test_challenge_durability.py`), and the affected
registry, isolation, MT5-adapter and HTTP surfaces (236 passed). The full
six-gate run is recorded with the commit. No live order was placed.

## Appendix X - ForTraders commission-driven promotions (row 877, 2026-11-14)

The local `ft_affiliate` tool reads the visible "Your Commissions" rows from an
operator's already-open ForTraders Chrome tab. It does not read cookies,
localStorage, hidden RSC data, or network APIs and does not persist page HTML.
It is a local operator attestation, not a ForTraders API/webhook or independent
proof from the provider. A customer qualifies only when a positive `first`
commission row matches the registered affiliate code and an operator has
explicitly mapped its Customer ID to an existing TraderAIG user.

Rules in a private TOML config select the offer and `product_id`; only products
already present in the server catalog are accepted, and the server ignores any
client-supplied duration or price. The `challenge_basic` promotion records a
zero-price grant for the catalogued 30 days from grant time, does not create a
charge, and does not grant trading authority. Collection/provisioning starts
disabled and in dry-run; `provision --apply` is an explicit operator action.
The seeded fixed ForTraders referral reward is disabled so registration events
cannot duplicate this promotion.

The API receiver is `POST /webhooks/fortraders/affiliate-entitlement`, signed
with `X-FT-Signature`, `X-FT-Timestamp`, and `X-FT-Event`; the provider key is
stored in `webhook.fortraders.signing_secret`. The idempotency ledger records
commission facts and Customer ID -> user ID mapping, never page HTML. PostgreSQL
requires
`migrations/postgresql/2026_11_14_fortraders_affiliate_entitlements.sql`;
SQLite creates the table through metadata initialization.

**Verified:** the collector/server contract was aligned; focused affiliate,
webhook, and vault tests and Ruff passed. Live Chrome selector behavior has not
been validated against a populated commission page. The full repository gate,
deployment, service restart, and scheduled `--apply` were not run.

## Appendix Y - Referral consent and email outbox (row 878, 2026-11-14)

Referral email state stays in the existing SQL source of truth. The two tables
are `referral_email_consents` (one consent/revocation state per attribution) and
`referral_email_outbox` (idempotent by `(event_key, message_type)`). The additive
PostgreSQL DDL is
`migrations/postgresql/2026_11_14_referral_email_outbox.sql`; SQLite and fresh
databases create the tables from the registered SQLAlchemy models, and the
PostgreSQL DDL is available for an explicit managed rollout.

`PUT /offers/attributions/{attribution_id}/reminder-consent` resolves the user
from `owner_scope()` and accepts only a boolean `enabled`. Enabling requires the
caller's own pending, unexpired attribution, a verified Firebase identity email,
and at least 24 hours before the attribution expires. The server looks up the
recipient; no client-supplied address is accepted or returned. One bilingual
reminder is queued 24 hours after opt-in. Consent is off by default, is audited,
and can be revoked; revocation changes a queued reminder to `cancelled`.
Approval cancels a queued reminder before queuing the bilingual congratulations.
ForTraders first-commission grants queue that same congratulations with a
commission-keyed idempotency key. A missing verified email skips the message and
returns an explicit reason without undoing an otherwise successful reward.

This is deliberately an **outbox only**. No SMTP/API sender, scheduled worker,
or delivery claim is included, so `queued` means only that the database accepted
the message. Generic provider links do not expose a click event to this system;
the timer starts when the user opts in, not when a click is inferred. Any future
sender must recheck the consent row, attribution state, and expiry immediately
before delivery. ForTraders' commission confirmation remains the local operator
attestation documented in Appendix X, not a provider-issued webhook.

**Verified:** 22 focused referral-attribution and ForTraders tests passed; the
dashboard-honesty suite passed (79); changed Python files passed Ruff; dashboard
`tsc --noEmit` and Vite production build passed. Full repository verification,
live smoke, deployment, and actual email delivery were not run.

## Appendix Z - ForTraders verified account onboarding (row 890, 2026-11-17)

The curated MT5 product catalog now includes a `program_type` label
(`tournament`, `challenge`, or `funded`) derived from its documented product
family. It remains catalog metadata, not proof of purchase, enrollment, event
fees, account stage, or trading eligibility. Provider identity can be matched
against the observed MT5 company names `For Traders`, `ForTraders`, `FT Trading`,
and `FT Trading Ltd.`.

In the Accounts wizard, selecting a supported product type changes the scan
action to **Verify & add automatically**. The API records provider provenance
(`probe` versus `user_asserted`) and refuses a selected ForTraders label when a
successful probe reports another company. The UI automatically calls the
existing idempotent approval endpoint only when the scan has a verified
ForTraders provider identity, verified credentials, a confirmed account kind,
and no classification refusal or acknowledgement requirement. Other results
remain in the review step. Registration itself still does not store credentials
or arm trading.

After verified registration, the operator may explicitly select **Save
credentials & start monitor**. This stores the submitted MT5 credentials in the
existing vault and calls the existing per-account runtime start route. The UI
reports whether the worker process is alive, not alive, or unknown; a failed
start after a successful vault write is shown as a partial completion. This
worker attaches/monitors the account but does not start the decision desk or
send trades. Live launch remains subject to the existing exact account/program
binding, sourced resolved policy, trusted baseline, account ownership,
entitlements, risk policy, strategy eligibility, reconciliation, and
Risk Governor checks. No policy, binding, baseline, or provider enrollment is
fabricated from a catalog selection.

There is no supported ForTraders API/webhook for importing account credentials
or discovering newly issued accounts. This flow therefore automates the
TraderAIG onboarding path after the user supplies MT5 account details; it is not
provider-side account synchronization.

**Verified:** 127 focused onboarding, catalog, and dashboard-honesty tests
passed; changed Python files passed Ruff; dashboard `tsc --noEmit` and Vite
production build passed. Full repository verification, live smoke, deployment,
provider-side discovery, and any trade were not run.

## Technical-indicator chart read (row 909, 2026-11-18)

The existing read-only `GET /chart/context` now includes
`context.technical_indicators`, calculated from the same MarketPlane candle
window as the chart. `technical_indicators_v1` reports Wilder RSI (14), SMA-
seeded EMA MACD (12, 26, 9), population-standard-deviation Bollinger bands
(20, 2), and Stochastic (14, 3) with a three-value simple `%D`. Periods and
last-bar timestamp accompany the values; indicators with insufficient history
and undefined ratios are explicitly `null`.

The Chart / Market Read page renders those payload-backed values in EN/AR and
identifies them as descriptive context, not a trade signal. They do not alter
the context score, strategy selection, evidence trust, risk, or execution.
Sentiment snapshots and macro-event webhooks remain external-source ingestion;
this change adds no fear/greed calculator, automatic feed connector, or
comprehensive macro-impact model.

**Verification:** `scripts\verify_all.ps1 -SkipSmoke` passed all five gates:
3121 passed / 3121 collected / 0 failed (one AnyIO deprecation warning), Ruff,
`py_compile`, dashboard `tsc --noEmit`, and Vite build. Live smoke and
deployment were not run.

## Read-only macro and sentiment evidence on Chart (row 910, 2026-11-18)

`GET /chart/external-evidence?symbol=...` is a principal-gated, read-only view
over the Evidence Plane. It returns the latest bounded macro-event records and
sentiment snapshots whose explicitly reported market tags match the selected
chart symbol (known BTC/ETH/XAU aliases only). The query orders by evidence
ingestion time descending and does not synthesize missing components. The
bilingual Chart page renders the source headline, note, URI, market tags,
`evidence_id`, and `created_at` (labelled as ingestion time), with independent
loading, empty, error, and data states. Macro and sentiment remain separated;
this view does not calculate fear/greed, interpret macro impact, feed
`MacroSchool`, change context scores, or authorize execution.

**Verification:** `scripts\verify_all.ps1 -SkipSmoke` passed all five gates:
3127 passed / 3127 collected / 0 failed (one AnyIO deprecation warning), Ruff,
`py_compile`, dashboard `tsc --noEmit`, and Vite build. Vite emitted a
large-chunk advisory. Manual browser review confirmed the card renders and
displays localized API-version guidance when its request returns HTTP 404. The
active API's `/openapi.json` omits this route,
and its process predates the current `operations/api.py`; the running service
has not loaded this change. No restart or deployment was performed because the
API is a 24/7 service. The isolated `scripts\smoke_live.ps1` passed 8/8 on
`:8010`, including the OpenAPI route-registration check, while leaving the
active service untouched. Runtime activation still needs a controlled
maintenance window; deployment was not run.
The later localized 404-guidance refinement passed Ruff, all 97 tests in
`tests/test_operations/test_dashboard_honesty.py`, dashboard `tsc --noEmit`,
and Vite build.
