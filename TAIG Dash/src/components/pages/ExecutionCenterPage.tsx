import { useEffect, useState } from "react";
import type { DeviceOrders, DevicePositions, DeviceResult, DeviceRoundTrips, DeviceTruth } from "../../lib/api";
import type { Language } from "../../types";
import { Card, PageHeader, SectionLabel, StateChip, Btn, Tab, ff, isRtl } from "../ui/shared";
import { EmptyState, ErrorState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";

/*
 * TRUTH CHAIN VIEW — Phase 3, Item 4 (READ-ONLY / DRILL-DOWN / COMPARE ONLY).
 *
 * Two data sources, kept visually distinct and each labelled with source +
 * timestamp; never mixed, never presented as one feed:
 *  (A) LIVE CLOUD — GET /execution/truth, /execution/reconciliation,
 *      /execution/venue-score on the cloud backend. Verified 2026-11-27:
 *      /execution/truth reads the cloud backend's IN-PROCESS caller state
 *      (operations/api.py line 12491), not the device DB, so on the cloud it
 *      returns LIVE-but-EMPTY (0 orders, 0 positions, 0 trips). It is also
 *      NOT scoped per account: one global caller state for every account.
 *  (B) DEVICE — live per-account device-DB figures from the §3.3 read proxy
 *      (GET /device/accounts/{account_id}/truth|round-trips|orders|positions),
 *      source "device-db", each call labelled with as_of. When the device
 *      cannot be reached the proxy answers 503 with the last-known payload
 *      and a STALE flag; an empty cache answers with no data, never as zero trips.
 *
 * KNOWN GAPS (labelled in the view, never hidden):
 *  (a) SWAP GAP — trip #12 is flagged live (net_mismatch: stored swap 0.0,
 *      net_db 20.11) though its exit deal carries swap -5.1; the builder
 *      formula `net = gross - fees - swap` subtracts a SIGNED swap, so a
 *      rebuild would give 25.21, not the true 15.01 (ledger path adds signed
 *      swap: profit + commission + swap). True total approx -88.29, not the
 *      DB -83.19 (live totals from the proxy).
 *  (b) stop_price is NEVER persisted — every order read so far has null:
 *      persist_order() hard-codes "stop_price": None though normalize_order()
 *      reads it. SL/TP are sent to the venue but the DB can never prove them
 *      per order. The live null/total count is shown in the gaps card.
 *
 * READ-PROXY CONTRACT — LIVE since 2026-11-27 ~17:30 EET on the cloud API:
 * the cloud backend reads the device DB read-only via the §3.3 proxy;
 * device-unreachable is 503 (unified), and the view calls the proxy live
 * per selected account (see the device state in the component below).
 *  GET /device/accounts/{account_id}/round-trips
 *      -> { ok, source: "device", account_id, account_login, venue, as_of,
 *          round_trips: [{ trip_number, symbol, side, strategy_id, quantity,
 *          entry_price, exit_price, opened_at, closed_at, gross_pnl, fees,
 *          swap, net_db, net_true, net_mismatch, exit_deal_id, exit_deal_ref }],
 *          totals: { round_trips, total_realized_db, total_realized_true },
 *          abstentions }
 *      The proxy returns the SIGNED swap per trip as stored on the exit deal,
 *      and BOTH net figures (net_db as stored, net_true = profit + commission
 *      + swap) until the builder sign fix lands; it flags trips whose stored
 *      net disagrees with the deal-level recomputation (trip #12 today).
 *  GET /device/accounts/{account_id}/orders
 *      -> { ok, source: "device", account_id, as_of, orders: [{ order_id,
 *          symbol, side, order_type, status, requested_qty, filled_qty,
 *          limit_price, stop_price (null today — see gap (b)), avg_fill_price,
 *          fee_amount, strategy_id, candidate_id, risk_decision_id,
 *          venue_order_ref, submitted_at, filled_at, created_at }], count }
 *  GET /device/accounts/{account_id}/positions
 *      -> { ok, source: "device", account_id, as_of, positions: [{ position_id,
 *          symbol, side, volume, entry_price, current_price, sl, tp, status,
 *          strategy_id, unrealized_pnl, realized_pnl, swap, opened_at }], open_count }
 *  GET /device/accounts/{account_id}/truth
 *      -> the six-link chain in one call: { links: { intention, order, fill,
 *          position, close, real_pnl } } each { count, source: "device-db", as_of }
 *          + totals, so the view never has to join calls to prove one trip.
 *      All four routes: GET only, no writes, no engine control, no consent,
 *      paginated (limit, default 50), and they answer 503 with
 *      device_unreachable when the device cannot be reached, so the view
 *      calls the proxy live per selected account and falls back to the
 *      last-known payload with STALE. An empty cache answers with no data,
 *      never as zero trips — nothing is copied by hand into a live feed.
 */

const UI: Record<string, Record<string, string>> = {
  en: {
    pipelineLabel: "Execution Pipeline",
    lifecycleLabel: "Order Lifecycle",
    orderStatusLabel: "Order statuses",
    fillRatioLabel: "Fill Ratio",
    rejectionsLabel: "Rejections",
    pipelineIntent: "Intent",
    pipelineOrder: "Order",
    pipelineAck: "Acknowledgement",
    pipelineFill: "Fill",
    pipelinePosition: "Position",
    pipelineClose: "Close",
    pipelinePnl: "Real PnL",
    intentsHint: "orders seen",
    ordersHint: "queued",
    acksHint: "accepted by venue",
    fillsHint: "filled",
    positionsHint: "open now",
    closesHint: "closed cycles",
    pnlHint: "realized",
    avgSlippageLabel: "Avg Slippage",
    avgLatencyLabel: "Avg Latency",
    feesLabel: "Avg Fees",
    realizedPnlLabel: "Realized PnL",
    unrealizedPnlLabel: "Unrealized PnL",
    totalVolumeLabel: "Total Volume",
    accountLabel: "Account",
    brokerLabel: "Broker",
    serverLabel: "Server",
    loginLabel: "Login",
    currencyLabel: "Currency",
    balanceLabel: "Balance",
    equityLabel: "Equity",
    venuesLabel: "Venues",
    metricsTitle: "Execution Truth Metrics",
    ordersTitle: "Orders",
    positionsTitle: "Positions",
    learningTitle: "Execution Learning",
    orderIdLabel: "Order",
    symbolLabel: "Symbol",
    directionLabel: "Direction",
    volumeLabel: "Volume",
    statusLabel: "Status",
    venueLabel: "Venue",
    ticketLabel: "Ticket",
    strategyLabel: "Strategy",
    decisionLabel: "Decision",
    slippageLabel: "Slippage",
    priceLabel: "Price",
    createdAtLabel: "Created",
    positionIdLabel: "Position",
    entryLabel: "Entry",
    currentLabel: "Current",
    unrealizedLabel: "Unrealized",
    realizedLabel: "Realized",
    openTimeLabel: "Opened",
    winsLabel: "Wins",
    lossesLabel: "Losses",
    trackLabel: "Track",
    storageLabel: "Storage",
    winRateLabel: "Win Rate",
    learningNoneHint:
      "No filled ledger records yet — execution learning appears the moment the runtime closes one.",
    emptyOrdersTitle: "No orders",
    emptyOrdersHint:
      "The execution plane reports only the orders the canonical state holds; none are invented here.",
    emptyPositionsTitle: "No positions",
    emptyPositionsHint:
      "The execution plane reports only the positions the canonical state holds; none are invented here.",
    loadingExec: "Reading the execution plane…",
    emptyTitle: "Nothing to report",
    emptyHint:
      "The execution truth plane reports only what the live server holds; no invented order, position or fill is shown.",
    errorTitle: "Execution plane unreachable",
    errorHint: "The execution read could not be reached; nothing is rendered in its place.",
    updatedLabel: "Read",
    sourceLabel: "SOURCE",
    authority:
      "Read-only surface of the Execution Truth Plane: intent → order → acknowledgement → fill → position → close → real PnL. Every figure derives from a registered route and it is not a trade authority.",
    readOnlyTag: "READ-ONLY",
    overviewLabel: "Overview",
    ordersTab: "Orders",
    positionsTab: "Positions",
    learningTab: "Learning",
    reconciliationTab: "Reconciliation",
    reconTitle: "Account Reconciliation",
    reconSubtitle: "Canonical positions vs venue-reported positions",
    reconAttempted: "Checks Run",
    reconLastResult: "Last Result",
    reconMismatches: "Mismatches",
    reconResultOk: "OK",
    reconResultDrift: "DRIFT",
    reconResultNone: "—",
    reconClean: "No divergence recorded in the last reconciliation pass.",
    reconNever:
      "No reconciliation has run yet — a live or paper loop records this the moment it verifies positions against the venue. This reads as 'not yet checked', not 'clean'.",
    reconCheckedLabel: "CHECKED",
    reconType: "Type",
    reconPosition: "Position",
    reconSymbol: "Symbol",
    reconLocal: "Local",
    reconRemote: "Venue",
    reconTypeMissingRemote: "Closed at venue (intent still open)",
    reconTypeMissingLocal: "Held at venue (no matching intent)",
    reconTypePriceVolume: "Volume / entry divergence",
    reconTypeOther: "Divergence",
    reconView: "View ledger",
    venuesTab: "Venues",
    venueScoreTitle: "Venue scorecard",
    venueHint:
      "Advisory scorecard over the canonical orders' venue attribution — fill quality, slippage and reliability per venue. Evidence, not a switch: the venue gate stays the operator's call.",
    venuesRecommendedLabel: "Recommended",
    venuesMinSamplesLabel: "Min samples",
    venuesMethodLabel: "Method",
    venuesWeightsLabel: "Weights",
    venuesUnattributedLabel: "Unattributed orders",
    venuesAccountBrokerLabel: "Account broker",
    venueOrdersLabel: "Orders",
    venueTerminalLabel: "Terminal",
    venueFilledLabel: "Filled",
    venuePartialLabel: "Partial",
    venueRejectedLabel: "Rejected",
    venueCancelledLabel: "Cancelled",
    venueRejectRateLabel: "Reject rate",
    venueAvgCommissionLabel: "Avg commission",
    venueSamplesLabel: "Samples",
    venueBasisLabel: "Basis",
    venueComponentsLabel: "Components",
    venueTierStrong: "Strong",
    venueTierFair: "Fair",
    venueTierWeak: "Weak",
    venueTierUnproven: "Unproven",
    venueReadOnly: "ADVISORY",
    recommendedNone: "None yet — no venue has enough terminal orders.",
    loadingVenues: "Reading the venue scorecard…",
    emptyVenuesTitle: "No venues configured",
    emptyVenuesHint:
      "The scorecard always surfaces the MT5 and CEX rails; none are reported yet.",
    errorVenuesTitle: "Venue scorecard unreachable",
    errorVenuesHint: "The surface reads /execution/venue-score and it could not be reached.",
    partnersTab: "Partners",
    partnersTitle: "Partner network",
    partnersHint:
      "Registered provider integrations and the order venues they account for, read from /partner-network. A venue's state is derived from real execution (the S5 scorecard), never asserted; an attestation records onboarding, never a trade permission.",
    partnersRegistered: "Registered",
    partnersAttested: "Attested",
    partnersPending: "Pending",
    partnersVenues: "Venues",
    partnersVenuesAccounted: "Venues accounted",
    partnersCoverage: "Coverage",
    partnersProvider: "Provider",
    partnersType: "Type",
    partnersSupported: "Supported venues",
    partnersRegistry: "Registry",
    partnersAttestation: "Attestation",
    partnersVenue: "Venue",
    partnersState: "State",
    partnersExecuting: "executed",
    partnersUnattributed: "unattributed",
    partnersPendingAttest: "pending attestation",
    partnersAccounting: "accounting partner",
    partnersEmpty: "No partner integrations registered yet",
    partnersEmptyHint: "Reads /partner-network; nothing is registered yet.",
    partnersError: "Partner network unreachable",
    partnersErrorHint: "The surface reads /partner-network and it could not be reached.",
    truthTab: "Truth Chain",
    truthTitle: "Execution Truth Chain",
    truthSubtitle: "One account, one model: intention → order → fill → position → close → real PnL. The live cloud state and the live device feed (read proxy) are shown side by side — never mixed; when the device cannot be reached the last-known payload is shown with STALE.",
    accountSwitcherLabel: "Trading account",
    liveCloudTitle: "Live cloud — /execution/truth",
    liveCloudHint: "Reads the cloud backend's in-process caller state (api.py:12491), not the device DB.",
    notScopedLabel: "Not scoped per account — the same global caller state is shown for whichever account is selected.",
    lastKnownTitle: "Device — read proxy",
    lastKnownHint: "Live per-account device DB via the §3.3 read proxy. LIVE when the device answers; STALE with the last-known payload when it does not.",
    staleTag: "STALE",
    liveTag: "LIVE",
    chainLinkIntention: "Intention",
    chainLinkOrder: "Order",
    chainLinkFill: "Fill",
    chainLinkPosition: "Position",
    chainLinkClose: "Close",
    chainLinkPnl: "Real P/L",
    liveValueLabel: "Live cloud",
    knownValueLabel: "Last-known",
    tripsLabel: "Closed trips",
    totalDbLabel: "Total realized (DB)",
    totalTrueLabel: "Total realized (true)",
    abstentionsLabel: "Abstentions",
    lastTripLabel: "Last closed trip",
    compareTitle: "Cross-account comparison",
    compareHint: "Same fields for every account. Live cloud trips are the one global caller state, shown for every account; device trips and realised PnL come from the read proxy per account — a failed read shows —, never 0.",
    drillTitle: "Trip drill-down — verified trips",
    drillHint: "Live trips from the device read proxy, newest first — every returned trip, with net mismatches flagged STALE.",
    gapsTitle: "Known gaps — labelled, not hidden",
    swapGapTitle: "Swap gap",
    swapGapBody: "The builder formula net = gross − fees − swap subtracts a signed swap, so a rebuild of a stale trip gives the wrong net; the ledger path adds signed swap correctly (profit + commission + swap = true net). The flagged live trip is shown below with its stored net, true net and exit deal.",
    stopGapTitle: "stop_price never persisted",
    stopGapBody: "persist_order() hard-codes stop_price as None even though normalize_order() reads it. SL/TP are sent to the venue with the order, but the DB can never prove them per order. Any SL distance shown from the DB is inferred, not proven.",
    proxyTitle: "Device read proxy — LIVE",
    proxyBody: "The cloud backend reads the device DB read-only via the §3.3 read proxy (contract in the file header). Device-unreachable answers 503 with the last-known payload and a stale flag; an empty cache answers with no data, never as zero trips — nothing is copied by hand into a live feed.",
    exitPathsLabel: "Exit paths (verified lifecycle)",
    exitPathsBody: "Venue SL · venue TP · time-stop · TP2 partial (50%) · manual terminal close · worker close route · tournament-window end (new positions only). No strategy-exit-signal close exists. Reconciliation is detection-only; the governor has no force-close authority over an open position.",
    noVerifiedTrips: "No verified trips for this account — monitoring only.",
    notRecorded: "Not recorded",
    asOfLabel: "As of",
    dealLabel: "Exit deal",
    dbNetLabel: "DB net",
    trueNetLabel: "True net",
    rebuildLabel: "A rebuild would give",
    reconKnownLabel: "Reconciliation (cloud)",
    ordersSeenLabel: "Orders seen",
    dealsSeenLabel: "Deals seen",
  },
  ar: {
    pipelineLabel: "مسار التنفيذ",
    lifecycleLabel: "دورة الأمر",
    orderStatusLabel: "حالات الأمر",
    fillRatioLabel: "نسبة التنفيذ",
    rejectionsLabel: "الرفوضات",
    pipelineIntent: "نية",
    pipelineOrder: "أمر",
    pipelineAck: "إقرار",
    pipelineFill: "تنفيذ",
    pipelinePosition: "مركز",
    pipelineClose: "إغلاق",
    pipelinePnl: "ربح حقيقي",
    intentsHint: "أوامر وردت",
    ordersHint: "في الطابور",
    acksHint: "قبلتها الجهة",
    fillsHint: "نُفّذت",
    positionsHint: "مفتوحة الآن",
    closesHint: "دورات مغلقة",
    pnlHint: "محقّق",
    avgSlippageLabel: "متوسط الانزلاق",
    avgLatencyLabel: "متوسط الكمون",
    feesLabel: "متوسط الرسوم",
    realizedPnlLabel: "الربح المحقق",
    unrealizedPnlLabel: "الربح غير المحقق",
    totalVolumeLabel: "الحجم الكلي",
    accountLabel: "الحساب",
    brokerLabel: "الوسيط",
    serverLabel: "الخادم",
    loginLabel: "الدخول",
    currencyLabel: "العملة",
    balanceLabel: "الرصيد",
    equityLabel: "الإنصاف",
    venuesLabel: "الجهات",
    metricsTitle: "مقاييس حقيقة التنفيذ",
    ordersTitle: "الأوامر",
    positionsTitle: "المراكز",
    learningTitle: "تعلم التنفيذ",
    orderIdLabel: "الأمر",
    symbolLabel: "الرمز",
    directionLabel: "الاتجاه",
    volumeLabel: "الحجم",
    statusLabel: "الحالة",
    venueLabel: "الجهة",
    ticketLabel: "التذكرة",
    strategyLabel: "الاستراتيجية",
    decisionLabel: "القرار",
    slippageLabel: "الانزلاق",
    priceLabel: "السعر",
    createdAtLabel: "أُنشئ",
    positionIdLabel: "المركز",
    entryLabel: "الدخول",
    currentLabel: "الحالي",
    unrealizedLabel: "غير محقق",
    realizedLabel: "محقق",
    openTimeLabel: "فُتح",
    winsLabel: "انتصارات",
    lossesLabel: "خسائر",
    trackLabel: "المسار",
    storageLabel: "التخزين",
    winRateLabel: "نسبة الفوز",
    learningNoneHint:
      "لا سجلات منفَّذة بعد — يظهر تعلم التنفيذ لحظة إغلاق التشغيل لدورة واحدة.",
    emptyOrdersTitle: "لا أوامر",
    emptyOrdersHint:
      "مستوى التنفيذ يبلّغ بأوامر الحالة الأساسية فقط؛ لا شيء مُخترَع هنا.",
    emptyPositionsTitle: "لا مراكز",
    emptyPositionsHint:
      "مستوى التنفيذ يبلّغ بمراكز الحالة الأساسية فقط؛ لا شيء مُخترَع هنا.",
    loadingExec: "جارٍ قراءة مستوى التنفيذ…",
    emptyTitle: "لا شيء يُبلَّغ عنه",
    emptyHint:
      "حقيقة التنفيذ لا تُبلّغ إلا بما يحمله الخادم الحي؛ ولا يُعرض أي أمر أو مركز أو تعبئة مُختلقة.",
    errorTitle: "تعذّر الوصول إلى مستوى التنفيذ",
    errorHint: "تعذّر بلوغ قراءة التنفيذ؛ ولا يُعرض شيء بدلًا منها.",
    updatedLabel: "قراءة",
    sourceLabel: "المصدر",
    authority:
      "سطح للقراءة فقط لحقيقة التنفيذ: نية ← أمر ← إقرار ← تعبئة ← مركز ← إغلاق ← ربح حقيقي. كل رقم مشتق من مسار مسجَّل وليس سلطة تداول.",
    readOnlyTag: "قراءة فقط",
    overviewLabel: "نظرة عامة",
    ordersTab: "الأوامر",
    positionsTab: "المراكز",
    learningTab: "التعلم",
    reconciliationTab: "المطابقة",
    reconTitle: "مطابقة الحساب",
    reconSubtitle: "المراكز الأساسية مقابل مراكز الجهة المُبلَّغ عنها",
    reconAttempted: "عدد الفحوص",
    reconLastResult: "آخر نتيجة",
    reconMismatches: "الانحرافات",
    reconResultOk: "مطابق",
    reconResultDrift: "انحراف",
    reconResultNone: "—",
    reconClean: "لا انحراف مسجّل في آخر دورة مطابقة.",
    reconNever:
      "لم تُجرَ أي مطابقة بعد — تسجّلها حلقة حيّة أو ورقية لحظة التحقق من المراكز مقابل الجهة. تُقرأ كـ«لم يُفحص بعد» وليس كـ«نظيف».",
    reconCheckedLabel: "المفحوص",
    reconType: "النوع",
    reconPosition: "المركز",
    reconSymbol: "الرمز",
    reconLocal: "المحلي",
    reconRemote: "الجهة",
    reconTypeMissingRemote: "مغلق لدى الجهة (القصد ما زال مفتوحاً)",
    reconTypeMissingLocal: "محتجز لدى الجهة (بلا قصد مطابق)",
    reconTypePriceVolume: "انحراف الحجم / الدخول",
    reconTypeOther: "انحراف",
    reconView: "عرض السجل",
    venuesTab: "الجهات",
    venueScoreTitle: "بطاقة تقييم الجهات",
    venueHint:
      "بطاقة استشارية على نسبة الأوامر الأساسية إلى الجهات — جودة التنفيذ والانزلاق والموثوقية لكل جهة. إنها دليل لا مفتاح تبديل: بوابة الجهة تبقى قرار المشغّل.",
    venuesRecommendedLabel: "الموصى بها",
    venuesMinSamplesLabel: "أدنى عدد عيّنات",
    venuesMethodLabel: "الطريقة",
    venuesWeightsLabel: "الأوزان",
    venuesUnattributedLabel: "أوامر بلا جهة",
    venuesAccountBrokerLabel: "وسيط الحساب",
    venueOrdersLabel: "الأوامر",
    venueTerminalLabel: "منتهية",
    venueFilledLabel: "منفَّذة",
    venuePartialLabel: "جزئية",
    venueRejectedLabel: "مرفوضة",
    venueCancelledLabel: "ملغاة",
    venueRejectRateLabel: "نسبة الرفض",
    venueAvgCommissionLabel: "متوسط العمولة",
    venueSamplesLabel: "العيّنات",
    venueBasisLabel: "الأساس",
    venueComponentsLabel: "المكوّنات",
    venueTierStrong: "قوية",
    venueTierFair: "مقبولة",
    venueTierWeak: "ضعيفة",
    venueTierUnproven: "غير مُثبتة",
    venueReadOnly: "استشاري",
    recommendedNone: "لا شيء بعد — لا تملك أي جهة أوامر منتهية كافية.",
    loadingVenues: "جارٍ قراءة بطاقة الجهات…",
    emptyVenuesTitle: "لا جهات مُهيّأة",
    emptyVenuesHint:
      "البطاقة تعرض دائماً مساري MT5 وCEX؛ لا شيء مُبلَّغ بعد.",
    errorVenuesTitle: "بطاقة الجهات غير متاحة",
    errorVenuesHint: "السطح يقرأ /execution/venue-score ويتعذر الوصول إليه.",
    partnersTab: "المزوّدون",
    partnersTitle: "شبكة المزوّدين",
    partnersHint:
      "تكاملات المزوّدين المسجّلة وجهات التنفيذ التي تُحسب لهم، مقروءة من /partner-network. حالة الجهة تُشتق من تنفيذ فعلي (بطاقة S5)، ولا تُفترض؛ والإثبات يسجّل الإلحاق، وليس إذن تداول.",
    partnersRegistered: "مسجّل",
    partnersAttested: "مُثبت",
    partnersPending: "معلّق",
    partnersVenues: "الجهات",
    partnersVenuesAccounted: "جهات محسوبة",
    partnersCoverage: "التغطية",
    partnersProvider: "المزوّد",
    partnersType: "النوع",
    partnersSupported: "الجهات المدعومة",
    partnersRegistry: "السجل",
    partnersAttestation: "الإثبات",
    partnersVenue: "الجهة",
    partnersState: "الحالة",
    partnersExecuting: "نفّذت",
    partnersUnattributed: "غير منسوب",
    partnersPendingAttest: "بانتظار الإثبات",
    partnersAccounting: "المزوّد المحسوب",
    partnersEmpty: "لا تكاملات مزوّدين مسجّلة بعد",
    partnersEmptyHint: "يقرأ /partner-network؛ لا شيء مسجّل بعد.",
    partnersError: "شبكة المزوّدين غير متاحة",
    partnersErrorHint: "السطح يقرأ /partner-network ويتعذر الوصول إليه.",
    truthTab: "سلسلة الحقيقة",
    truthTitle: "سلسلة حقيقة التنفيذ",
    truthSubtitle: "حساب واحد بنموذج واحد: نية ← أمر ← تعبئة ← مركز ← إغلاق ← ربح/خسارة حقيقي. الحالة الحية السحابية والتغذية الحية من الجهاز (وكيل القراءة) تُعرضان جنباً إلى جنب — ولا تُخلطان أبداً؛ وعند تعذّر الوصول إلى الجهاز تُعرض آخر حمولة معروفة بوسم STALE.",
    accountSwitcherLabel: "حساب التداول",
    liveCloudTitle: "السحابة الحية — /execution/truth",
    liveCloudHint: "يقرأ حالة المتصل داخل عملية الخلفية السحابية (api.py:12491)، لا قاعدة الجهاز.",
    notScopedLabel: "ليس مخصصاً لكل حساب — حالة المتصل العامة نفسها تُعرض لأي حساب يُختار.",
    lastKnownTitle: "الجهاز — وكيل القراءة",
    lastKnownHint: "قاعدة الجهاز الحية لكل حساب عبر وكيل القراءة §3.3. مباشرة عند استجابة الجهاز؛ وقديمة مع آخر حمولة معروفة عند تعذّر الوصول إليه.",
    staleTag: "STALE — قديمة",
    liveTag: "مباشر",
    chainLinkIntention: "نية",
    chainLinkOrder: "أمر",
    chainLinkFill: "تعبئة",
    chainLinkPosition: "مركز",
    chainLinkClose: "إغلاق",
    chainLinkPnl: "ربح حقيقي",
    liveValueLabel: "السحابة الحية",
    knownValueLabel: "آخر معروف",
    tripsLabel: "الرحلات المغلقة",
    totalDbLabel: "الإجمالي المحقق (قاعدة البيانات)",
    totalTrueLabel: "الإجمالي المحقق (الحقيقي)",
    abstentionsLabel: "الامتناعات",
    lastTripLabel: "آخر رحلة مغلقة",
    compareTitle: "مقارنة بين الحسابات",
    compareHint: "الحقول نفسها لكل حساب. رحلات السحابة الحية هي حالة المتصل العامة الواحدة وتُعرض لكل حساب؛ ورحلات الجهاز والربح المحقق تأتيان من وكيل القراءة لكل حساب — والقراءة الفاشلة تُعرض — وليس 0 أبداً.",
    drillTitle: "تفصيل الرحلات — الرحلات الموثقة",
    drillHint: "رحلات حية من وكيل قراءة الجهاز، الأحدث أولاً — كل رحلة مُرجَعة، مع وسم عدم تطابق الصافي بـ STALE.",
    gapsTitle: "فجوات معروفة — معلنة لا مخفية",
    swapGapTitle: "فجوة المقايضة",
    swapGapBody: "وصيغة الباني «الصافي = الإجمالي − الرسوم − المقايضة» تطرح مقايضة موقَّعة، فإعادة بناء رحلة قديمة تعطي صافياً خاطئاً؛ ومسار الدفتر يجمع المقايضة بإشارتها صحيحاً (الربح + العمولة + المقايضة = الصافي الحقيقي). والرحلة الحية المُعلَّمة أدناه تعرض صافيها المخزَّن وصافيها الحقيقي وصفقة خروجها.",
    stopGapTitle: "stop_price لا يُحفَظ أبداً",
    stopGapBody: "دالة persist_order() تكتب stop_price قيمة None مكتوباً في الكود رغم أن normalize_order() تقرأه. وقف الخسارة وجني الربح يُرسَلان إلى الجهة مع الأمر، لكن قاعدة البيانات لا تستطيع إثباتهما لكل أمر. وأي مسافة وقف تُعرض من قاعدة البيانات مستنتَجة لا مثبتة.",
    proxyTitle: "وكيل قراءة الجهاز — مباشر",
    proxyBody: "تقرأ الخلفية السحابية قاعدة الجهاز قراءةً فقط عبر وكيل القراءة §3.3 (العقد في ترويسة الملف). وعند تعذّر الوصول إلى الجهاز يرد 503 مع آخر حمولة معروفة ووسم قديم؛ والذاكرة الفارغة ترد بلا بيانات، وليس بصفر رحلات أبداً — ولا شيء يُنسَخ يدوياً إلى تغذية حية.",
    exitPathsLabel: "مسارات الخروج (دورة الحياة الموثقة)",
    exitPathsBody: "وقف خسارة في الجهة · جني ربح في الجهة · وقف زمني · جزئي TP2 (50%) · إغلاق يدوي في الطرفية · مسار إغلاق العامل · انتهاء نافذة البطولة (للمراكز الجديدة فقط). لا يوجد إغلاق بإشارة خروج استراتيجية. والمصالحة كشف فقط؛ والحاكم بلا سلطة إغلاق قسري لمركز مفتوح.",
    noVerifiedTrips: "لا رحلات موثقة لهذا الحساب — مراقبة فقط.",
    notRecorded: "غير مسجَّل",
    asOfLabel: "حتى",
    dealLabel: "صفقة الخروج",
    dbNetLabel: "صافي قاعدة البيانات",
    trueNetLabel: "الصافي الحقيقي",
    rebuildLabel: "إعادة البناء ستعطي",
    reconKnownLabel: "المصالحة (السحابة)",
    ordersSeenLabel: "أوامر وردت",
    dealsSeenLabel: "صفقات",
  },
};

const fmtSource = (source: string) =>
  source === "live"
    ? "/execution/truth · /account/orders · /account/positions"
    : source;

const statusColor = (status: string): string =>
  status === "filled" ? "#22c55e"
  : status === "partial" ? "#f59e0b"
  : status === "rejected" || status === "cancelled" || status === "expired" ? "#ef4444"
  : "#3b82f6";

// Device figures used to live here as a hardcoded snapshot constant; they now
// come from the §3.3 read proxy per selected account (device state in the
// component below). Nothing in this file hardcodes a trip, total or count.

// Fallback account registry (logins only) used ONLY when /accounts is not live.
// Live rows from GET /accounts always win when source === "live".
const KNOWN_ACCOUNTS = [
  { login: "1556265", venue: "For Traders · FTTrading-Server", program: "December Clash" },
  { login: "1848210", venue: "For Traders · FTTrading-Server", program: "December Clash" },
];

export default function ExecutionCenterPage({ lang, accountLogin, embedded }: { lang: Language; accountLogin?: string; embedded?: boolean }) {
  const [tab, setTab] = useState("overview");
  const [version, setVersion] = useState(0);
  const [selectedLogin, setSelectedLogin] = useState(accountLogin ?? "1556265");
  useEffect(() => { if (accountLogin) setSelectedLogin(accountLogin); }, [accountLogin]);
  const [expandedTrip, setExpandedTrip] = useState<number | null>(null);
  // Device read-proxy state — one DeviceResult per call, per selected account.
  // Null = not fetched (account list not live); data null = device unreachable
  // with an empty cache (never rendered as zero trips).
  const [deviceTruth, setDeviceTruth] = useState<DeviceResult<DeviceTruth> | null>(null);
  const [deviceTrips, setDeviceTrips] = useState<DeviceResult<DeviceRoundTrips> | null>(null);
  const [deviceOrders, setDeviceOrders] = useState<DeviceResult<DeviceOrders> | null>(null);
  const [devicePositions, setDevicePositions] = useState<DeviceResult<DevicePositions> | null>(null);
  const [deviceLoading, setDeviceLoading] = useState(false);
  const [deviceTripsByAccount, setDeviceTripsByAccount] = useState<Record<string, DeviceResult<DeviceRoundTrips>> | null>(null);
  const rtl = isRtl(lang);
  const t = UI[lang];
  const { data, source } = useData(() => api.getExecutionTruth(), version);
  const recon = useData(() => api.getReconciliation(), version);
  const venueScore = useData(() => api.getVenueScore(), version);
  const partnerNet = useData(() => api.getPartnerNetwork(), version);
  const partnerAtt = useData(() => api.getPartnerAttestations(), version);
  const partnerPolicy = useData(() => api.getPartnerPolicy(), version);
  const accounts = useData(() => api.getAccounts(), version);
  const live = source === "live";
  const lc = live ? data?.lifecycle : undefined;
  const mt = live ? data?.metrics : undefined;
  const orders = live ? (data?.orders ?? []) : [];
  const positions = live ? (data?.positions ?? []) : [];
  const learning = live ? data?.learning : null;
  const accountRows = accounts.source === "live" ? (accounts.data ?? []) : [];
  const switcherAccounts = accountRows.length > 0
    ? accountRows.map((a) => ({ login: a.venue_login, venue: `${a.provider || a.venue} · ${a.venue_server}`, program: a.program || "—" }))
    : KNOWN_ACCOUNTS;
  const selected = switcherAccounts.find((a) => a.login === selectedLogin) ?? switcherAccounts[0];
  // Device read proxy, per selected account (and per switcher account for the
  // comparison table). Skipped while the account list is not live; a 503 from
  // the proxy arrives as a stale last-known payload, an empty cache as data null.
  useEffect(() => {
    const row = accountRows.find((a) => a.venue_login === selectedLogin);
    if (!row || accounts.source !== "live") {
      setDeviceTruth(null);
      setDeviceTrips(null);
      setDeviceOrders(null);
      setDevicePositions(null);
      setDeviceTripsByAccount(null);
      setDeviceLoading(false);
      return;
    }
    let cancelled = false;
    setDeviceLoading(true);
    void Promise.all([
      api.getDeviceTruth(row.account_id),
      api.getDeviceRoundTrips(row.account_id, 50),
      api.getDeviceOrders(row.account_id, 50),
      api.getDevicePositions(row.account_id),
    ]).then(([truth, trips, orders, positions]) => {
      if (cancelled) return;
      setDeviceTruth(truth);
      setDeviceTrips(trips);
      setDeviceOrders(orders);
      setDevicePositions(positions);
      setDeviceLoading(false);
    });
    void Promise.all(
      accountRows.map(async (a) => [a.account_id, await api.getDeviceRoundTrips(a.account_id, 50)] as const),
    ).then((entries) => {
      if (cancelled) return;
      setDeviceTripsByAccount(Object.fromEntries(entries));
    });
    return () => {
      cancelled = true;
    };
  }, [selectedLogin, version, accounts.source]);
  // No device data although the account list is live (so the proxy was really
  // attempted): render "device unreachable — no last-known data", never zeros.
  // While signed out the account list is not live, so these stay false and the
  // tab shows the empty pattern ("—") with no device claim at all.
  const deviceTruthMissing = !deviceLoading && accounts.source === "live" && deviceTruth?.data == null;
  const deviceTripsMissing = !deviceLoading && accounts.source === "live" && deviceTrips?.data == null;

  const num1 = (x: unknown): string => Number(x ?? 0).toFixed(1);
  const num2 = (x: unknown): string => Number(x ?? 0).toFixed(2);
  const fmtVolume = (x: unknown): string => String(Number(x ?? 0));
  const fmtPct = (x: unknown): string => `${(Number(x ?? 0) * 100).toFixed(0)}%`;
  const fmtPlanet = (x: unknown): string => (x == null ? "—" : num1(x));
  const fmtAt = (ts: number | undefined): string =>
    ts ? new Date(ts * 1000).toISOString().slice(0, 16).replace("T", " ") : "—";
  const dirUp = (d: string): string => d.toUpperCase();
  const ticketOf = (o: { venue_order_ref?: string }): string => o.venue_order_ref || "—";
  const field = (v: unknown): string => (v == null || v === "" ? "—" : String(v));

  const tabs = lang === "en"
    ? [
        { id: "overview", label: t.overviewLabel },
        { id: "truth", label: t.truthTab },
        { id: "orders", label: t.ordersTab },
        { id: "positions", label: t.positionsTab },
        { id: "learning", label: t.learningTab },
        { id: "venues", label: t.venuesTab },
        { id: "partners", label: t.partnersTab },
        { id: "reconciliation", label: t.reconciliationTab },
      ]
    : [
        { id: "overview", label: t.overviewLabel },
        { id: "truth", label: t.truthTab },
        { id: "orders", label: t.ordersTab },
        { id: "positions", label: t.positionsTab },
        { id: "learning", label: t.learningTab },
        { id: "venues", label: t.venuesTab },
        { id: "partners", label: t.partnersTab },
        { id: "reconciliation", label: t.reconciliationTab },
      ];

  // §7 lifecycle: intent → order → acknowledgement → fill → position → close
  // → real PnL; every tile dips a payload field and an empty store shows "—".
  const pipeline = [
    { label: t.pipelineIntent, value: lc ? String(lc.intents) : "—", hint: t.intentsHint, color: "#3b82f6" },
    { label: t.pipelineOrder, value: lc ? String(lc.pending) : "—", hint: t.ordersHint, color: "#3b82f6" },
    { label: t.pipelineAck, value: lc ? String(lc.submitted) : "—", hint: t.acksHint, color: "#3b82f6" },
    { label: t.pipelineFill, value: lc ? String(lc.filled) : "—", hint: t.fillsHint, color: "#22c55e" },
    { label: t.pipelinePosition, value: lc ? String(lc.positions_open) : "—", hint: t.positionsHint, color: "#22c55e" },
    { label: t.pipelineClose, value: lc ? (lc.positions_closed == null ? "—" : String(lc.positions_closed)) : "—", hint: t.closesHint, color: "#f59e0b" },
    { label: t.pipelinePnl, value: mt ? fmtPlanet(mt.realized_pnl) : "—", hint: t.pnlHint, color: mt && (mt.realized_pnl ?? 0) < 0 ? "#ef4444" : "#22c55e" },
  ];

  const metrics = live
    ? [
        { label: t.fillRatioLabel, value: lc ? fmtPct(lc.fill_ratio) : "—", sub: "filled / terminal", color: lc && lc.fill_ratio >= 0.8 ? "#22c55e" : "#f59e0b" },
        { label: t.rejectionsLabel, value: lc ? String(lc.rejections) : "—", sub: "/execution/truth", color: lc && lc.rejections > 0 ? "#ef4444" : "#22c55e" },
        { label: t.avgSlippageLabel, value: fmtPlanet(mt?.avg_slippage), sub: "filled orders", color: "#f59e0b" },
        { label: t.avgLatencyLabel, value: mt?.avg_latency_ms == null ? "—" : `${num1(mt.avg_latency_ms)} ms`, sub: "ledger delay", color: "#3b82f6" },
        { label: t.feesLabel, value: fmtPlanet(mt?.fees), sub: "avg per fill", color: "#6b7280" },
        { label: t.realizedPnlLabel, value: fmtPlanet(mt?.realized_pnl), sub: t.pnlHint, color: (mt?.realized_pnl ?? 0) < 0 ? "#ef4444" : "#22c55e" },
        { label: t.unrealizedPnlLabel, value: fmtPlanet(mt?.unrealized_pnl), sub: "/execution/truth", color: (mt?.unrealized_pnl ?? 0) < 0 ? "#ef4444" : "#22c55e" },
        { label: t.totalVolumeLabel, value: mt ? fmtVolume(mt.total_volume) : "—", sub: "lots", color: "#6b7280" },
      ]
    : [];

  return (
    <div>
      {!embedded && (
      <PageHeader
        title={rtl ? "مركز التنفيذ" : "Execution Center"}
        subtitle={
          rtl
            ? "حقيقة التنفيذ: نية ← أمر ← إقرار ← تعبئة ← مركز ← إغلاق ← ربح حقيقي."
            : "The Execution Truth Plane: intent → order → acknowledgement → fill → position → close → real PnL."
        }
        lang={lang}
      />
      )}

      {/* Unified account model — one switcher for the whole view */}
      {!embedded && (
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginBottom: "0.75rem" }}>
        <span style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.accountSwitcherLabel}:</span>
        {switcherAccounts.map((a) => (
          <button
            key={a.login}
            type="button"
            onClick={() => setSelectedLogin(a.login)}
            style={{
              fontFamily: "var(--font-mono)", fontSize: "0.72rem", padding: "0.35rem 0.7rem",
              borderRadius: 999, cursor: "pointer",
              border: selectedLogin === a.login ? "1px solid #c9a227" : "1px solid var(--border)",
              background: selectedLogin === a.login ? "rgba(201,162,39,0.12)" : "transparent",
              color: "var(--foreground)", fontWeight: selectedLogin === a.login ? 700 : 400,
            }}
          >
            {a.login} · {a.program}
          </button>
        ))}
        <span style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
          {accounts.source === "live" ? `/accounts · ${t.liveTag}` : `${t.staleTag} · ${rtl ? "حسابات معروفة" : "known accounts"}`}
        </span>
      </div>
      )}

      <Tab tabs={tabs} active={tab} onChange={setTab} lang={lang} />

      {tab === "overview" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          {/* §7 lifecycle pipeline */}
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
              <SectionLabel lang={lang}>{t.pipelineLabel}</SectionLabel>
              <StateChip label={live ? (rtl ? "مباشر" : "LIVE") : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
            </div>
            <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 6 }}>
              {t.lifecycleLabel}
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
              {pipeline.map((p) => (
                <div
                  key={p.label}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    padding: "0.7rem",
                    display: "flex",
                    flexDirection: "column",
                    gap: 6,
                  }}
                >
                  <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>
                    {p.label}
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.15rem", fontWeight: 600, color: p.color }}>
                    {p.value}
                  </div>
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                    {p.hint}
                  </div>
                </div>
              ))}
            </div>
          </Card>

          {/* Execution truth metrics */}
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
              <SectionLabel lang={lang}>{t.metricsTitle}</SectionLabel>
              <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {live ? t.readOnlyTag : fmtSource(source)}
              </div>
            </div>
            {source === "loading" ? (
              <LoadingState label={t.loadingExec} lang={lang} />
            ) : source !== "live" ? (
              <ErrorState title={t.errorTitle} hint={t.errorHint} lang={lang} />
            ) : orders.length === 0 && positions.length === 0 && !(learning && learning.count > 0) ? (
              <div style={{ marginTop: 10 }}>
                <EmptyState title={t.emptyTitle} hint={t.emptyHint} lang={lang} />
              </div>
            ) : (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                {metrics.map((m) => (
                  <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>
                      {m.label}
                    </div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.05rem", fontWeight: 600, color: m.color }}>
                      {m.value}
                    </div>
                    <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {m.sub}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>

          {/* Account + venues */}
          <Card>
            <SectionLabel lang={lang}>{t.accountLabel}</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
              {[
                { label: t.brokerLabel, value: live ? field(data?.account.broker) : "—" },
                { label: t.serverLabel, value: live ? field(data?.account.server) : "—" },
                { label: t.loginLabel, value: live ? String(data?.account.login ?? 0) : "—" },
                { label: t.currencyLabel, value: live ? field(data?.account.currency) : "—" },
                { label: t.balanceLabel, value: live ? num2(data?.account.balance) : "—" },
                { label: t.equityLabel, value: live ? num2(data?.account.equity) : "—" },
              ].map((a) => (
                <div key={a.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>
                    {a.label}
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "1rem", fontWeight: 600 }}>
                    {a.value}
                  </div>
                </div>
              ))}
            </div>
            <div style={{ marginTop: 10, fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
              {t.venuesLabel}: {live ? (data?.venues.length ? data.venues.join(" · ") : "—") : fmtSource(source)}
            </div>
          </Card>

          {/* Reconciliation summary — links the divergence ledger into the overview */}
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
              <SectionLabel lang={lang}>{t.reconTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <StateChip
                  label={
                    recon.source !== "live" ? (recon.source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN"))
                    : (recon.data?.attempted ?? 0) === 0 ? (rtl ? "لم يُفحص" : "NOT CHECKED")
                    : (recon.data?.last_ok ?? false) ? (rtl ? "مطابق" : "MATCHED") : (rtl ? "انحراف" : "DRIFT")
                  }
                  color={
                    recon.source !== "live" ? "#f59e0b"
                    : (recon.data?.attempted ?? 0) === 0 ? "#6b7280"
                    : (recon.data?.last_ok ?? false) ? "#22c55e" : "#ef4444"
                  }
                />
                <Btn variant="ghost" onClick={() => setTab("reconciliation")}>↗ {t.reconView}</Btn>
              </div>
            </div>
            {recon.source === "loading" ? (
              <div style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{t.loadingExec}</div>
            ) : recon.source !== "live" ? (
              <div style={{ fontSize: "0.76rem", color: "#f59e0b", fontFamily: ff(lang) }}>{t.reconNever}</div>
            ) : (recon.data?.attempted ?? 0) === 0 ? (
              <div style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{t.reconNever}</div>
            ) : (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem" }}>
                {[
                  { label: t.reconAttempted, value: String(recon.data?.attempted ?? 0), color: "#3b82f6" },
                  { label: t.reconMismatches, value: String(recon.data?.mismatch_count ?? 0), color: (recon.data?.mismatch_count ?? 0) > 0 ? "#ef4444" : "#22c55e" },
                  { label: t.updatedLabel, value: recon.data?.last_at ? fmtAt(recon.data.last_at) : "—", color: "#6b7280" },
                ].map((m) => (
                  <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.05rem", fontWeight: 600, color: m.color }}>{m.value}</div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "truth" && (() => {
        const device = deviceTruth?.data ?? null;
        const liveLinks = [
          { label: t.chainLinkIntention, live: lc ? String(lc.intents) : "—", known: device ? String(device.links.intention.count) : "—", meta: device ? device.links.intention.as_of : "" },
          { label: t.chainLinkOrder, live: lc ? String(lc.submitted ?? lc.pending) : "—", known: device ? String(device.links.order.count) : "—", meta: device ? device.links.order.as_of : "" },
          { label: t.chainLinkFill, live: lc ? String(lc.filled) : "—", known: device ? String(device.links.fill.count) : "—", meta: device ? device.links.fill.as_of : "" },
          { label: t.chainLinkPosition, live: lc ? String(lc.positions_open) : "—", known: device ? `${device.links.position.count} · ${device.links.position.open ?? 0} open` : "—", meta: device ? device.links.position.as_of : "" },
          { label: t.chainLinkClose, live: lc && lc.positions_closed != null ? String(lc.positions_closed) : "—", known: device ? String(device.links.close.count) : "—", meta: device ? device.links.close.as_of : "" },
          { label: t.chainLinkPnl, live: mt && mt.realized_pnl != null ? fmtPlanet(mt.realized_pnl) : "—", known: device ? `${device.totals.total_realized_db ?? "—"} DB / ≈${device.totals.total_realized_true ?? "—"}` : "—", meta: device ? device.links.real_pnl.as_of : "" },
        ];
        // Live trips from the device read proxy, newest first; every returned trip.
        const drillTrips = (deviceTrips?.data?.round_trips ?? [])
          .slice()
          .sort((a, b) => b.trip_number - a.trip_number)
          .map((tr) => ({
            id: tr.trip_number,
            symbol: tr.symbol,
            strategy: tr.strategy_id ?? "—",
            direction: tr.side,
            entry: tr.entry_price,
            exit: tr.exit_price,
            dbNet: tr.net_db,
            trueNet: tr.net_true,
            swap: tr.swap,
            exitDeal: tr.exit_deal_ref,
            mismatch: tr.net_mismatch,
          }));
        const liveTripList = deviceTrips?.data?.round_trips ?? [];
        const latestTrip = liveTripList[0];
        const swapGapTrip = liveTripList.find((tr) => tr.net_mismatch);
        const deviceOrderList = deviceOrders?.data?.orders ?? [];
        const stopNullCount = deviceOrderList.filter((o) => o.stop_price === null).length;
        const deviceOrderCount = deviceOrders?.data?.count ?? deviceOrderList.length;
        return (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div style={{ fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.truthSubtitle}</div>

            {/* Six links — live cloud value vs device value, per selected account */}
            <Card>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
                <SectionLabel lang={lang}>{t.truthTitle} — {selected?.login ?? "—"}</SectionLabel>
                <StateChip label={live ? t.liveTag : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
                <StateChip label={device ? (deviceTruth?.stale ? t.staleTag : t.liveTag) : rtl ? "الجهاز غير متاح" : "DEVICE DOWN"} color={device ? (deviceTruth?.stale ? "#c9a227" : "#22c55e") : "#f59e0b"} />
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                {liveLinks.map((l) => (
                  <div key={l.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{l.label}</div>
                    <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {t.liveValueLabel}: <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.95rem", fontWeight: 600, color: "#3b82f6" }}>{l.live}</span>
                    </div>
                    <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {lang === "ar" ? "الجهاز" : "Device"}: <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.95rem", fontWeight: 600, color: "#c9a227" }}>{l.known}</span>{device ? <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.62rem", color: deviceTruth?.stale ? "#c9a227" : "#22c55e" }}> {deviceTruth?.stale ? t.staleTag : t.liveTag}{l.meta ? ` · ${l.meta}` : ""}</span> : null}
                    </div>
                  </div>
                ))}
              </div>
              {deviceTruthMissing && (
                <div style={{ marginTop: 10, fontSize: "0.76rem", fontFamily: ff(lang), color: "#f59e0b" }}>{lang === "ar" ? "تعذّر الوصول إلى الجهاز — لا توجد بيانات أخيرة معروفة" : "Device unreachable — no last-known data"}</div>
              )}
              <div style={{ marginTop: 8, fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.notScopedLabel}</div>
            </Card>

            {/* (A) Live cloud — live-but-empty, labelled as such */}
            <Card style={{ border: "1px solid rgba(34,197,94,0.35)" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
                <SectionLabel lang={lang}>{t.liveCloudTitle}</SectionLabel>
                <StateChip label={live ? t.liveTag : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
              </div>
              <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.liveCloudHint}</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                {[
                  { label: t.ordersTitle, value: live ? String(orders.length) : "—", color: "#3b82f6" },
                  { label: t.positionsTitle, value: live ? String(positions.length) : "—", color: "#3b82f6" },
                  { label: t.tripsLabel, value: live && lc && lc.positions_closed != null ? String(lc.positions_closed) : live ? "0" : "—", color: "#3b82f6" },
                  { label: t.reconAttempted, value: recon.source === "live" ? String(recon.data?.attempted ?? 0) : "—", color: "#6b7280" },
                  { label: t.asOfLabel, value: live ? fmtAt(data?.generated_at) : "—", color: "#6b7280" },
                ].map((m) => (
                  <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.05rem", fontWeight: 600, color: m.color }}>{m.value}</div>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 8, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {t.sourceLabelLive}: /execution/truth · /execution/reconciliation · /execution/venue-score
              </div>
            </Card>

            {/* (B) Last-known snapshot — device DB, STALE flag, never a live feed */}
            <Card style={{ border: "1px solid rgba(201,162,39,0.55)", background: "rgba(201,162,39,0.05)" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 8 }}>
                <SectionLabel lang={lang}>{t.lastKnownTitle}</SectionLabel>
                <StateChip
                  label={deviceTrips?.data == null ? (rtl ? "الجهاز غير متاح" : "DEVICE DOWN") : deviceTrips.stale ? t.staleTag : t.liveTag}
                  color={deviceTrips?.data == null ? "#f59e0b" : deviceTrips.stale ? "#c9a227" : "#22c55e"}
                />
              </div>
              <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.lastKnownHint}</div>
              {deviceTripsMissing && (
                <div style={{ marginTop: 6, fontSize: "0.76rem", fontFamily: ff(lang), color: "#f59e0b" }}>{lang === "ar" ? "تعذّر الوصول إلى الجهاز — لا توجد بيانات أخيرة معروفة" : "Device unreachable — no last-known data"}</div>
              )}
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                {[
                  { label: t.tripsLabel, value: deviceTrips?.data ? String(deviceTrips.data.totals.round_trips) : "—", color: "#0c2d4d" },
                  { label: t.totalDbLabel, value: deviceTrips?.data ? String(deviceTrips.data.totals.total_realized_db ?? "—") : "—", color: "#ef4444" },
                  { label: t.totalTrueLabel, value: deviceTrips?.data ? `≈${deviceTrips.data.totals.total_realized_true ?? "—"}` : "—", color: "#ef4444" },
                  { label: t.abstentionsLabel, value: deviceTrips?.data ? String(deviceTrips.data.abstentions) : "—", color: "#3b82f6" },
                  { label: t.lastTripLabel, value: latestTrip ? `#${latestTrip.trip_number} · ${latestTrip.net_true ?? "—"}` : "—", color: "#6b7280" },
                  { label: t.reconKnownLabel, value: recon.source === "live" ? `${recon.data?.attempted ?? 0} · ${(recon.data?.last_ok ?? false) ? "OK" : "DRIFT"}` : "—", color: "#22c55e" },
                ].map((m) => (
                  <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.05rem", fontWeight: 600, color: m.color }}>{m.value}</div>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 8, fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                {latestTrip ? `${t.lastTripLabel}: #${latestTrip.trip_number} · ${latestTrip.symbol} ${latestTrip.strategy_id ?? "—"} ${latestTrip.side.toUpperCase()} ${latestTrip.entry_price ?? "—"} → ${latestTrip.exit_price ?? "—"} · ${t.trueNetLabel} ${latestTrip.net_true ?? "—"}` : `${t.lastTripLabel}: —`}
              </div>
              <div style={{ marginTop: 6, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {t.sourceLabel}: device-db via §3.3 read proxy · {t.asOfLabel} {deviceTrips?.asOf ?? deviceTrips?.data?.as_of ?? "—"} · {t.positionsTitle} {rtl ? "مفتوحة" : "open"}: {devicePositions?.data != null ? String(devicePositions.data.open_count) : "—"} · {t.reconKnownLabel}: {recon.source === "live" ? String(recon.data?.attempted ?? 0) : "—"}
              </div>
            </Card>

            {/* Trip drill-down — live trips from the device read proxy */}
            <Card>
              <SectionLabel lang={lang}>{t.drillTitle}</SectionLabel>
              <div style={{ marginTop: 6, fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.drillHint}</div>
              {deviceTripsMissing && (
                <div style={{ marginTop: 6, fontSize: "0.76rem", fontFamily: ff(lang), color: "#f59e0b" }}>{lang === "ar" ? "تعذّر الوصول إلى الجهاز — لا توجد بيانات أخيرة معروفة" : "Device unreachable — no last-known data"}</div>
              )}
              {deviceTrips?.data != null && drillTrips.length === 0 && (
                <div style={{ marginTop: 6, fontSize: "0.76rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.noVerifiedTrips}</div>
              )}
              <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem", marginTop: 10 }}>
                {drillTrips.map((tr) => (
                  <div key={tr.id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.82rem", fontWeight: 600 }}>#{tr.id} · {tr.symbol}</span>
                      <StateChip label={tr.strategy} color="#3b82f6" />
                      <StateChip label={dirUp(tr.direction)} color="#3b82f6" />
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.8rem", fontWeight: 600, color: (tr.dbNet ?? 0) < 0 ? "#ef4444" : "#22c55e" }}>{t.dbNetLabel}: {tr.dbNet}</span>
                      {tr.mismatch && <StateChip label={t.staleTag} color="#c9a227" />}
                      <span style={{ marginInlineStart: "auto" }}>
                        <Btn variant="ghost" onClick={() => setExpandedTrip(expandedTrip === tr.id ? null : tr.id)}>
                          {expandedTrip === tr.id ? "−" : "+"} {rtl ? "تفصيل" : "Detail"}
                        </Btn>
                      </span>
                    </div>
                    {expandedTrip === tr.id && (
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: 6, fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        <span>{t.entryLabel}: {tr.entry}</span>
                        <span>{t.currentLabel}: {tr.exit}</span>
                        <span>{t.dbNetLabel}: {tr.dbNet}</span>
                        <span>{t.trueNetLabel}: {tr.trueNet}</span>
                        {tr.swap != null && tr.swap !== 0 && <span>swap: {tr.swap}</span>}
                        {tr.exitDeal && <span>{t.dealLabel}: {tr.exitDeal}</span>}
                        {tr.mismatch && <span>{t.rebuildLabel}: {num2((tr.dbNet ?? 0) - ((tr.trueNet ?? 0) - (tr.dbNet ?? 0)))}</span>}
                        <span>{t.sourceLabel}: device-db · {deviceTrips?.asOf ?? deviceTrips?.data?.as_of ?? "—"}</span>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </Card>

            {/* Known gaps — labelled, never hidden */}
            <Card>
              <SectionLabel lang={lang}>{t.gapsTitle}</SectionLabel>
              <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem", marginTop: 10 }}>
                <div style={{ border: "1px solid rgba(201,162,39,0.55)", background: "rgba(201,162,39,0.05)", borderRadius: 8, padding: "0.7rem" }}>
                  <div style={{ fontSize: "0.78rem", fontWeight: 700, fontFamily: ff(lang), color: "#c9a227" }}>{t.swapGapTitle}{swapGapTrip ? (lang === "ar" ? ` — الرحلة #${swapGapTrip.trip_number}` : ` — trip #${swapGapTrip.trip_number}`) : ""}</div>
                  <div style={{ marginTop: 4, fontSize: "0.76rem", fontFamily: ff(lang), color: "var(--foreground)" }}>{t.swapGapBody}</div>
                  {swapGapTrip ? (
                    <div style={{ marginTop: 4, fontSize: "0.76rem", fontFamily: "var(--font-mono)" }}>{t.dealLabel}: {swapGapTrip.exit_deal_ref} · {t.dbNetLabel}: {swapGapTrip.net_db} · {t.trueNetLabel}: {swapGapTrip.net_true} · swap (exit deal): {num2((swapGapTrip.net_true ?? 0) - (swapGapTrip.net_db ?? 0))}</div>
                  ) : deviceTrips?.data != null ? (
                    <div style={{ marginTop: 4, fontSize: "0.76rem", fontFamily: ff(lang) }}>{lang === "ar" ? "لا يوجد عدم تطابق في الصافي بين الرحلات الحية." : "No net mismatch in the live trips."}</div>
                  ) : null}
                </div>
                <div style={{ border: "1px solid rgba(239,68,68,0.4)", background: "rgba(239,68,68,0.05)", borderRadius: 8, padding: "0.7rem" }}>
                  <div style={{ fontSize: "0.78rem", fontWeight: 700, fontFamily: ff(lang), color: "#ef4444" }}>{t.stopGapTitle} — {deviceOrders?.data != null ? `${stopNullCount}/${deviceOrderCount}` : "—"}</div>
                  <div style={{ marginTop: 4, fontSize: "0.76rem", fontFamily: ff(lang), color: "var(--foreground)" }}>{t.stopGapBody}</div>
                </div>
              </div>
            </Card>

            {/* Cross-account comparison — unified model, same fields per account */}
            <Card>
              <SectionLabel lang={lang}>{t.compareTitle}</SectionLabel>
              <div style={{ marginTop: 6, fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.compareHint}</div>
              <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: "0.5rem", overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontFamily: "var(--font-mono)", fontSize: "0.68rem" }}>
                  <thead>
                    <tr style={{ color: "var(--muted-foreground)", borderBottom: "1px solid var(--border)" }}>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{t.loginLabel}</th>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{t.venueLabel}</th>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "البرنامج" : "Program"}</th>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "رحلات حية" : "Live trips"}</th>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{t.tripsLabel} ({lang === "ar" ? "الجهاز" : "Device"})</th>
                      <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{t.realizedPnlLabel}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {switcherAccounts.map((a) => {
                      const cloudRow = accountRows.find((r) => r.venue_login === a.login);
                      const dev = cloudRow ? deviceTripsByAccount?.[cloudRow.account_id] : undefined;
                      const devTrips = dev?.data ?? null;
                      return (
                        <tr key={a.login} style={{ borderBottom: "1px solid var(--border)", background: a.login === selectedLogin ? "rgba(201,162,39,0.06)" : "transparent" }}>
                          <td style={{ padding: "4px 8px", fontWeight: 600 }}>{a.login}</td>
                          <td style={{ padding: "4px 8px" }}>{a.venue}</td>
                          <td style={{ padding: "4px 8px" }}>{a.program}</td>
                          <td style={{ padding: "4px 8px" }}>{live ? String(lc?.positions_closed ?? 0) : "—"}</td>
                          <td style={{ padding: "4px 8px" }}>{devTrips ? String(devTrips.totals.round_trips) : "—"}</td>
                          <td style={{ padding: "4px 8px" }}>{devTrips ? `${devTrips.totals.total_realized_db ?? "—"} DB / ≈${devTrips.totals.total_realized_true ?? "—"}` : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>

            {/* Read proxy + verified exit paths */}
            <Card>
              <SectionLabel lang={lang}>{t.proxyTitle}</SectionLabel>
              <div style={{ marginTop: 6, fontSize: "0.76rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.proxyBody}</div>
              <div style={{ marginTop: 10, fontSize: "0.76rem", fontFamily: ff(lang) }}>
                <span style={{ fontWeight: 700, color: "#0c2d4d" }}>{t.exitPathsLabel}: </span>
                <span style={{ color: "var(--muted-foreground)" }}>{t.exitPathsBody}</span>
              </div>
            </Card>
          </div>
        );
      })()}

      {tab === "orders" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          <SectionLabel lang={lang}>{t.ordersTitle}</SectionLabel>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {live ? `${orders.length} ${rtl ? "أمر حيّ" : "live orders"} · /execution/truth` : fmtSource(source)}
            </span>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <StateChip label={live ? (rtl ? "مباشر" : "LIVE") : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
              <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {t.updatedLabel}</Btn>
            </div>
          </div>
          {source === "loading" ? (
            <LoadingState label={t.loadingExec} lang={lang} />
          ) : source !== "live" ? (
            <ErrorState title={t.errorTitle} hint={t.errorHint} lang={lang} />
          ) : orders.length === 0 ? (
            <Card style={{ padding: "1rem" }}>
              <EmptyState title={t.emptyOrdersTitle} hint={t.emptyOrdersHint} lang={lang} />
            </Card>
          ) : (
            orders.map((o) => (
              <Card key={o.order_id} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{o.order_id.slice(0, 14)}</span>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.78rem", fontWeight: 600 }}>{o.symbol}</span>
                  <StateChip label={dirUp(o.direction)} color="#3b82f6" />
                  <StateChip label={o.status} color={statusColor(o.status)} />
                  <span style={{ marginInlineStart: "auto", fontFamily: "var(--font-mono)", fontSize: "0.65rem", color: "var(--muted-foreground)" }}>{fmtAt(o.created_at)}</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 6, fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                  <span>{t.volumeLabel}: {fmtVolume(o.volume)}</span>
                  <span>{t.priceLabel}: {o.filled_price ?? o.price ?? "—"}</span>
                  <span>{t.ticketLabel}: {ticketOf(o)}</span>
                  <span>{t.venueLabel}: {field(o.venue)}</span>
                  <span>{t.strategyLabel}: {field(o.strategy_id)}</span>
                  <span>{t.decisionLabel}: {field(o.risk_decision_id)}</span>
                  <span>{t.slippageLabel}: {num2(o.slippage)}</span>
                  <span>{t.statusLabel}: {o.status}</span>
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "positions" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          <SectionLabel lang={lang}>{t.positionsTitle}</SectionLabel>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {live ? `${positions.length} ${rtl ? "مركز حيّ" : "live positions"} · /execution/truth` : fmtSource(source)}
            </span>
            <StateChip label={live ? (rtl ? "مباشر" : "LIVE") : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
          </div>
          {source === "loading" ? (
            <LoadingState label={t.loadingExec} lang={lang} />
          ) : source !== "live" ? (
            <ErrorState title={t.errorTitle} hint={t.errorHint} lang={lang} />
          ) : positions.length === 0 ? (
            <Card style={{ padding: "1rem" }}>
              <EmptyState title={t.emptyPositionsTitle} hint={t.emptyPositionsHint} lang={lang} />
            </Card>
          ) : (
            positions.map((p) => (
              <Card key={p.position_id} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{p.position_id.slice(0, 14)}</span>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.78rem", fontWeight: 600 }}>{p.symbol}</span>
                  <StateChip label={dirUp(p.direction)} color="#3b82f6" />
                  <StateChip label={p.status} color="#22c55e" />
                  <span style={{ marginInlineStart: "auto", fontFamily: "var(--font-mono)", fontSize: "0.65rem", color: "var(--muted-foreground)" }}>{fmtAt(p.open_time)}</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 6, fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                  <span>{t.volumeLabel}: {fmtVolume(p.volume)}</span>
                  <span>{t.entryLabel}: {num2(p.entry_price)}</span>
                  <span>{t.currentLabel}: {num2(p.current_price)}</span>
                  <span>{t.unrealizedLabel}: {num2(p.unrealized_pnl)}</span>
                  <span>{t.realizedLabel}: {num2(p.realized_pnl)}</span>
                  <span>{t.venueLabel}: {field(p.venue)}</span>
                  <span>{t.strategyLabel}: {field(p.strategy_id)}</span>
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "learning" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {live
                ? t.learningNoneHint
                : fmtSource(source)}
            </span>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <StateChip label={live ? (rtl ? "مباشر" : "LIVE") : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={live ? "#22c55e" : "#f59e0b"} />
              <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {t.updatedLabel}</Btn>
            </div>
          </div>
          {source === "loading" ? (
            <LoadingState label={t.loadingExec} lang={lang} />
          ) : source !== "live" ? (
            <ErrorState title={t.errorTitle} hint={t.errorHint} lang={lang} />
          ) : !learning || learning.count === 0 ? (
            <Card style={{ padding: "1rem" }}>
              <EmptyState title={t.learningTitle} hint={t.learningNoneHint} lang={lang} />
            </Card>
          ) : (
            <>
              <Card>
                <SectionLabel lang={lang}>{t.learningTitle}</SectionLabel>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                  {[
                    { label: t.winRateLabel, value: `${fmtPct(learning.win_rate)}`, sub: t.winsLabel },
                    { label: t.realizedPnlLabel, value: num2(learning.net_pnl), sub: t.pnlHint },
                    { label: t.avgSlippageLabel, value: num2(learning.avg_slippage), sub: "ledger" },
                    { label: t.avgLatencyLabel, value: `${num1(learning.avg_delay_ms)} ms`, sub: "ledger" },
                    { label: t.feesLabel, value: num2(learning.avg_fees), sub: "avg per fill" },
                    { label: t.pipelineClose, value: String(learning.count ?? 0), sub: t.closesHint },
                  ].map((m) => (
                    <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                      <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>
                        {m.label}
                      </div>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: "1rem", fontWeight: 600 }}>{m.value}</div>
                      <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{m.sub}</div>
                    </div>
                  ))}
                </div>
              </Card>
              <Card>
                <div style={{ display: "flex", fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", gap: 14, flexWrap: "wrap" }}>
                  <span>{t.trackLabel}: {learning.track}</span>
                  <span>{t.storageLabel}: {learning.storage}</span>
                  <span>{t.winsLabel}: {learning.wins} / {t.lossesLabel}: {learning.losses}</span>
                </div>
              </Card>
              </>
            )}
            {partnerPolicy.data && (
              <Card>
                <SectionLabel lang={lang}>{rtl ? "عقد الإقرار" : "Attestation policy"}</SectionLabel>
                <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
                  <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{partnerPolicy.data.policy.attestation_meaning}</div>
                  <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{partnerPolicy.data.policy.not_an_authority}</div>
                  <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{partnerPolicy.data.policy.evidence_note}</div>
                </div>
              </Card>
            )}
            <Card>
              <SectionLabel lang={lang}>{rtl ? "سجّل الإقرارات" : "Attestations"}</SectionLabel>
              {partnerAtt.source === "loading" ? (
                <LoadingState label={t.loadingVenues} lang={lang} />
              ) : !partnerAtt.data?.length ? (
                <EmptyState title={t.partnersEmpty} hint={rtl ? "لا توجد إقرارات بعد" : "No attestations recorded"} lang={lang} />
              ) : (
                <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: "0.5rem", overflowX: "auto" }}>
                  <table style={{ width: "100%", borderCollapse: "collapse", fontFamily: "var(--font-mono)", fontSize: "0.68rem" }}>
                    <thead>
                      <tr style={{ color: "var(--muted-foreground)", borderBottom: "1px solid var(--border)" }}>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "المزوّد" : "provider_id"}</th>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "الاسم" : "name"}</th>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "النوع" : "type"}</th>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "الحالة" : "status"}</th>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "مقرّر" : "attested_by"}</th>
                        <th style={{ padding: "4px 8px", textAlign: rtl ? "right" : "left", whiteSpace: "nowrap" }}>{rtl ? "التاريخ" : "attested_at"}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {partnerAtt.data.map((a) => (
                        <tr key={a.provider_id} style={{ borderBottom: "1px solid var(--border)" }}>
                          <td style={{ padding: "4px 8px" }}>{a.provider_id}</td>
                          <td style={{ padding: "4px 8px" }}>{a.provider_name}</td>
                          <td style={{ padding: "4px 8px" }}>{a.provider_type}</td>
                          <td style={{ padding: "4px 8px" }}>{a.status}</td>
                          <td style={{ padding: "4px 8px" }}>{a.attested_by}</td>
                          <td style={{ padding: "4px 8px" }}>{a.attested_at.replace("T", " ").replace("Z", "").slice(0, 16)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
        </div>
      )}

      {tab === "reconciliation" && (() => {
        const rSource = recon.source;
        const rLive = rSource === "live";
        const r = rLive ? recon.data : undefined;
        const rows = r?.mismatches ?? [];
        const typeLabel = (ty: string): string =>
          ty === "missing_remote" ? t.reconTypeMissingRemote
          : ty === "missing_local" ? t.reconTypeMissingLocal
          : ty === "price_volume_mismatch" ? t.reconTypePriceVolume
          : t.reconTypeOther;
        return (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {rLive ? `/execution/reconciliation · ${t.reconSubtitle}` : rSource}
              </span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <StateChip label={rLive ? (rtl ? "مباشر" : "LIVE") : rSource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={rLive ? "#22c55e" : "#f59e0b"} />
                <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {t.updatedLabel}</Btn>
              </div>
            </div>
            {rSource === "loading" ? (
              <LoadingState label={t.loadingExec} lang={lang} />
            ) : !rLive ? (
              <ErrorState title={t.errorTitle} hint={t.errorHint} lang={lang} />
            ) : (r?.attempted ?? 0) === 0 ? (
              <Card style={{ padding: "1rem" }}>
                <EmptyState title={t.reconTitle} hint={t.reconNever} lang={lang} />
              </Card>
            ) : (
              <>
                <Card>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 10 }}>
                    <SectionLabel lang={lang}>{t.reconTitle}</SectionLabel>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.65rem", color: "var(--muted-foreground)" }}>{t.reconCheckedLabel}: {r?.checked}</span>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem" }}>
                    {[
                      { label: t.reconAttempted, value: String(r?.attempted ?? 0), color: "#3b82f6" },
                      { label: t.reconLastResult, value: r?.last_ok == null ? t.reconResultNone : r.last_ok ? t.reconResultOk : t.reconResultDrift, color: r?.last_ok == null ? "#6b7280" : r.last_ok ? "#22c55e" : "#ef4444" },
                      { label: t.reconMismatches, value: String(r?.mismatch_count ?? 0), color: (r?.mismatch_count ?? 0) > 0 ? "#ef4444" : "#22c55e" },
                      { label: t.updatedLabel, value: r?.last_at ? fmtAt(r.last_at) : "—", color: "#6b7280" },
                    ].map((m) => (
                      <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                        <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.05rem", fontWeight: 600, color: m.color }}>{m.value}</div>
                      </div>
                    ))}
                  </div>
                </Card>

                {(r?.mismatch_count ?? 0) === 0 ? (
                  <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 14px", borderRadius: 6, background: "rgba(34,197,94,0.05)", border: "1px solid rgba(34,197,94,0.18)" }}>
                    <div style={{ width: 6, height: 6, borderRadius: "50%", background: "#22c55e", flexShrink: 0 }} />
                    <span style={{ fontSize: "0.82rem", fontFamily: ff(lang), flex: 1 }}>{t.reconClean}</span>
                    <StateChip label={rtl ? "مطابق" : "MATCHED"} color="#22c55e" />
                  </div>
                ) : (
                  rows.map((mm, i) => (
                    <Card key={`${mm.type}-${mm.position_id}-${i}`} style={{ border: "1px solid rgba(239,68,68,0.4)", background: "rgba(239,68,68,0.05)" }}>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center", marginBottom: 8 }}>
                        <StateChip label={typeLabel(mm.type)} color="#ef4444" />
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{mm.position_id.slice(0, 14)}</span>
                        {mm.symbol ? <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.78rem", fontWeight: 600 }}>{mm.symbol}</span> : null}
                      </div>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 14, fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        <span>{t.reconType}: {mm.type}</span>
                        {mm.local ? <span>{t.reconLocal}: vol {num2(mm.local.vol)} · entry {num2(mm.local.ep)}</span> : null}
                        {mm.remote ? <span>{t.reconRemote}: vol {num2(mm.remote.vol)} · entry {num2(mm.remote.ep)}</span> : null}
                      </div>
                    </Card>
                  ))
                )}
              </>
            )}
          </div>
        );
      })()}

      {tab === "venues" && (() => {
        const vs = venueScore.data;
        const vSrc = venueScore.source;
        const vLive = vSrc === "live";
        const rows = vLive ? (vs?.venues ?? []) : [];
        const tierLabel = (ty: string): string =>
          ty === "strong" ? t.venueTierStrong
          : ty === "fair" ? t.venueTierFair
          : ty === "weak" ? t.venueTierWeak
          : t.venueTierUnproven;
        const tierColor = (ty: string): string =>
          ty === "strong" ? "#22c55e"
          : ty === "fair" ? "#f59e0b"
          : ty === "weak" ? "#ef4444"
          : "#6b7280";
        return (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {vLive ? `/execution/venue-score · ${t.venueReadOnly}` : vSrc}
              </span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <StateChip label={vLive ? (rtl ? "مباشر" : "LIVE") : vSrc === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={vLive ? "#22c55e" : "#f59e0b"} />
                <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {t.updatedLabel}</Btn>
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
              {t.venueHint}
            </div>
            {vSrc === "loading" ? (
              <LoadingState label={t.loadingVenues} lang={lang} />
            ) : !vLive ? (
              <ErrorState title={t.errorVenuesTitle} hint={t.errorVenuesHint} lang={lang} />
            ) : rows.length === 0 ? (
              <Card style={{ padding: "1rem" }}>
                <EmptyState title={t.emptyVenuesTitle} hint={t.emptyVenuesHint} lang={lang} />
              </Card>
            ) : (
              <>
                <Card>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: "0.6rem" }}>
                    {[
                      { label: t.venuesRecommendedLabel, value: vs?.recommended ? String(vs.recommended) : t.recommendedNone, color: vs?.recommended ? "#22c55e" : "#6b7280" },
                      { label: t.venuesMinSamplesLabel, value: String(vs?.min_samples ?? 0), color: "#3b82f6" },
                      { label: t.venuesMethodLabel, value: field(vs?.method), color: "#6b7280" },
                      { label: t.venuesUnattributedLabel, value: String(vs?.unattributed_orders ?? 0), color: (vs?.unattributed_orders ?? 0) > 0 ? "#f59e0b" : "#6b7280" },
                      { label: t.venuesAccountBrokerLabel, value: field(vs?.account_broker), color: "#6b7280" },
                    ].map((m) => (
                      <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                        <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.92rem", fontWeight: 600, color: m.color, overflowWrap: "anywhere" }}>{m.value}</div>
                      </div>
                    ))}
                  </div>
                  {vs && Object.keys(vs.weights).length > 0 && (
                    <div style={{ marginTop: 10, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {t.venuesWeightsLabel}: {Object.entries(vs.weights).map(([k, w]) => `${k}=${w}`).join("  ·  ")}
                    </div>
                  )}
                  {vs?.recommendation_basis && (
                    <div style={{ marginTop: 6, fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {vs.recommendation_basis}
                    </div>
                  )}
                </Card>

                {rows.map((v) => (
                  <Card key={v.venue}>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center", marginBottom: 8 }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.82rem", fontWeight: 600 }}>{field(v.venue)}</span>
                      <StateChip label={tierLabel(v.tier)} color={tierColor(v.tier)} />
                      {vs?.recommended === v.venue ? <StateChip label={t.venuesRecommendedLabel} color="#22c55e" /> : null}
                      <span style={{ marginInlineStart: "auto", fontFamily: "var(--font-mono)", fontSize: "0.8rem", fontWeight: 600, color: tierColor(v.tier) }}>
                        {v.scored ? num2(v.score) : "—"}
                      </span>
                      <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.venueSamplesLabel}: {v.samples}
                      </span>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: 6, fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      <span>{t.venueOrdersLabel}: {v.metrics.orders}</span>
                      <span>{t.venueTerminalLabel}: {v.metrics.terminal}</span>
                      <span>{t.venueFilledLabel}: {v.metrics.filled}</span>
                      <span>{t.venuePartialLabel}: {v.metrics.partial}</span>
                      <span>{t.venueRejectedLabel}: {v.metrics.rejected}</span>
                      <span>{t.venueCancelledLabel}: {v.metrics.cancelled}</span>
                      <span>{t.fillRatioLabel}: {fmtPct(v.metrics.fill_ratio)}</span>
                      <span>{t.venueRejectRateLabel}: {fmtPct(v.metrics.reject_rate)}</span>
                      <span>{t.totalVolumeLabel}: {fmtVolume(v.metrics.total_volume)}</span>
                      <span>{t.avgSlippageLabel}: {v.metrics.avg_slippage == null ? "—" : num2(v.metrics.avg_slippage)}</span>
                      <span>{t.venueAvgCommissionLabel}: {v.metrics.avg_commission == null ? "—" : num2(v.metrics.avg_commission)}</span>
                    </div>
                    {v.components && (
                      <div style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 14, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        <span style={{ textTransform: "uppercase", letterSpacing: "0.05em" }}>{t.venueComponentsLabel}:</span>
                        {Object.entries(v.components).map(([k, val]) => <span key={k}>{k}={num2(val)}</span>)}
                      </div>
                    )}
                    <div style={{ marginTop: 6, fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {t.venueBasisLabel}: {v.basis}
                    </div>
                  </Card>
                ))}

                <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)", borderLeft: "3px solid #f59e0b", borderRight: "none", paddingInlineStart: 8 }}>
                  {vs?.note}
                </div>
              </>
            )}
          </div>
        );
      })()}

      {tab === "partners" && (() => {
        const p = partnerNet.data;
        const pLive = partnerNet.source === "live";
        const stateColor = (s: string) =>
          s === "accounted" ? "#22c55e" : s === "pending_attestation" ? "#f59e0b" : "#6b7280";
        const stateLabel = (s: string) =>
          s === "accounted" ? (rtl ? "محسوب" : "accounted")
            : s === "pending_attestation" ? t.partnersPendingAttest
            : t.partnersUnattributed;
        const attColor = (s: string) =>
          s === "attested" ? "#22c55e" : s === "pending" ? "#f59e0b" : "#6b7280";
        return (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {pLive ? "/partner-network" : partnerNet.source}
              </span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <StateChip label={pLive ? (rtl ? "مباشر" : "LIVE") : partnerNet.source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")} color={pLive ? "#22c55e" : "#f59e0b"} />
                <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {t.updatedLabel}</Btn>
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
              {t.partnersHint}
            </div>
            {partnerNet.source === "loading" ? (
              <LoadingState label={t.loadingVenues} lang={lang} />
            ) : !pLive || !p ? (
              <ErrorState title={t.partnersError} hint={t.partnersErrorHint} lang={lang} />
            ) : (
              <>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: "0.6rem" }}>
                  {[
                    { label: t.partnersRegistered, value: String(p.coverage.registered_partners), color: "#3b82f6" },
                    { label: t.partnersAttested, value: String(p.coverage.attested_partners), color: "#22c55e" },
                    { label: t.partnersPending, value: String(p.coverage.pending_attestations), color: "#f59e0b" },
                    { label: t.partnersVenues, value: String(p.coverage.venues), color: "#3b82f6" },
                    { label: t.partnersVenuesAccounted, value: String(p.coverage.venues_accounted), color: "#22c55e" },
                  ].map((m) => (
                    <div key={m.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                      <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{m.label}</div>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.92rem", fontWeight: 600, color: m.color }}>{m.value}</div>
                    </div>
                  ))}
                </div>

                <Card>
                  <SectionLabel lang={lang}>{t.partnersTitle}</SectionLabel>
                  {p.partners.length === 0 ? (
                    <EmptyState title={t.partnersEmpty} hint={t.partnersEmptyHint} lang={lang} />
                  ) : (
                    <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                      {p.partners.map((row) => (
                        <div key={row.provider_id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem" }}>
                          <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.82rem", fontWeight: 600 }}>{row.name || row.provider_id}</span>
                            <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{row.provider_id}</span>
                            <StateChip label={row.attestation_status} color={attColor(row.attestation_status)} />
                            <StateChip label={row.registry_status} color="#3b82f6" />
                          </div>
                          <div style={{ marginTop: 6, display: "flex", flexWrap: "wrap", gap: 14, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                            <span>{t.partnersType}: {row.provider_type}</span>
                            <span>{t.partnersSupported}: {row.supported_venues.length ? row.supported_venues.join(", ") : "—"}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>

                <Card>
                  <SectionLabel lang={lang}>{t.partnersVenues}</SectionLabel>
                  {p.venues.length === 0 ? (
                    <EmptyState title={t.emptyVenuesTitle} hint={t.emptyVenuesHint} lang={lang} />
                  ) : (
                    <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                      {p.venues.map((v) => (
                        <div key={v.venue} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem" }}>
                          <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.82rem", fontWeight: 600 }}>{v.venue}</span>
                            <StateChip label={stateLabel(v.state)} color={stateColor(v.state)} />
                            {v.executed && <StateChip label={t.partnersExecuting} color="#3b82f6" />}
                          </div>
                          <div style={{ marginTop: 6, display: "flex", flexWrap: "wrap", gap: 14, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                            {v.partners.length === 0 ? <span>—</span> : v.partners.map((pp) => (
                              <span key={pp.provider_id}>{t.partnersAccounting}: {pp.name || pp.provider_id} · {pp.attestation_status}</span>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>

                {p.note && (
                  <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)", borderLeft: rtl ? "none" : "3px solid #f59e0b", borderRight: rtl ? "3px solid #f59e0b" : "none", paddingInlineStart: 8 }}>
                    {p.note}
                  </div>
                )}
              </>
            )}
          </div>
        );
      })()}

      <p style={{ margin: "0.75rem 0 0", fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--muted-foreground)", textAlign: rtl ? "right" : "left", opacity: 0.6 }}>
        {t.sourceLabel}: {source} · {t.authority}      </p>
    </div>
  );
}