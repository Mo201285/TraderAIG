# Strategy Lab

## Overview
Implements the research-side strategy lifecycle: typed contracts, deterministic feature and variant generation, replay and validation, durable registries and research/user-intake bridges. Registry stages are research state; production activation and authority remain governed by the enclosing API/ReviewLoop.

## Interface
- `research.strategy_lab.contracts`: `StrategyDefinition`, `StrategyVariant`, `ExperimentRun`, `TradeObservation`, `ValidationReport`, `StrategyRegistryEntry`, `StrategyFamily`, `PromotionStage`, and related enums and data contracts.
- `research.strategy_lab.features.extract_features`, `market_spec.required_features`, `market_spec.required_market_data`, and `market_spec.market_provenance` define feature extraction and input requirements/provenance.
- `research.strategy_lab.genome.default_grid`, `generate_variants`, `matrix_variants`, `models.build_variant`, and `models.variant_hash` define deterministic candidate construction; `ReplayEngine` and `StrategyRunner.run` process candle/feature series.
- `ValidationLab.evaluate`, `aggregate_observations`, `rank_strategies`, and `bootstrap_survivability` provide validation and ranking.
- `StrategyRegistry` exposes `register`, `promote`, `demote`, `reinstate`, `attach_validation`, `attach_live_performance`, `get`, and `list`.
- `ResearchStrategyCompiler.compile` and `ResearchStrategyBridge.compile_and_register` compile evidence-backed research packages into lab candidates; `run_research_validation` provides their validation path.
- `StrategyFactory.compile` builds from `StrategySpec`; `FactorySpecStore` journals builds. `VetEngine`, `IntakeBoard`, and `run_user_test` implement user-strategy intake, vetting, and testing.
- Additional data interfaces include `PriorProvider`, `FeatureStore`, `ObservationRecorder`, `StrategyAssetLayer`, and `feed_registry_from_ledger`.
- `learning_proposals.build_learning_proposals` creates read-only draft `StrategySpec` artifacts from positive, sufficiently sampled OOS session/regime buckets. It requires an MT5 run with modeled costs and a passing source-strategy validation; drafts are not registered and must be freshly validated.

## Invariants
- `StrategyRegistry.promote` advances one stage at a time; reaching `VALIDATED` requires a passing `ValidationReport`. `demote` moves an entry to `QUARANTINED`, and `reinstate` requires a passing report and a previously promoted stage.
- `ResearchStrategyCompiler.compile` refuses a package without a `package_id`, title, or cited evidence IDs; unsupported families, timeframes, and model choices fail closed. It uses the supplied package lineage and does not itself resolve evidence IDs. Generated variants are bounded by `max_variants` (default `MAX_VARIANTS`).
- `ResearchStrategyBridge.register` records package/evidence provenance and registers compiled candidates at `RESEARCH`; `run_research_validation` can move a passing candidate only to `CANDIDATE`. Further stages use the governed ReviewLoop path. `StrategyFactory.compile` records defaults as assumptions and is pure with respect to registries and market data.
- `VetEngine.vet` and `run_user_test` use the supported strategy vocabulary and validation machinery; a user proposal is not a production shortcut. `PromotionStage`/`StrategyRegistry` stages are not trade permission.

## Side Effects
- `StrategyRegistry._save`, `FactorySpecStore._save`, `ResearchBindingStore`, and `FeatureStore` write local files when configured with a path. `ObservationRecorder.export_jsonl` and `load_jsonl` access the caller-supplied path.
- `run_research_validation` writes a feature manifest under `data_dir`, saves observations to a JSONL file there, and loads/saves a `StrategyRegistry` file. `StrategyRegistry` mutators record history and save configured registry state; bridge registration and intake-board updates persist their corresponding records.
- `feed_registry_from_ledger` reads executed-performance rows and attaches them through `StrategyRegistry.attach_live_performance`; this updates metadata/history, not the promotion stage.
- Learning proposals consume only the latest lab observation corpus and run summary. Their MT5 validation offset is computed as `source_start_pos + source_count`, so the requested validation segment cannot overlap the source segment. Because MT5 bar offsets run backward from the present, this segment is older than the source window, not a forward holdout. Proposals do not mutate the registry, create orders, or grant authorization; absent source/cost/validation evidence yields no draft.
- Replay, feature extraction, compilation, and validation consume supplied research data; this package does not itself place live orders.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
