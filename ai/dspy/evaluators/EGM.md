# DSPy Evaluators

## Overview
This package scores program predictions against labeled examples with deterministic, pure-Python metrics. `evaluation.py` applies the metric to arbitrary callable programs; `metrics.py` defines the component scores and aggregation.

## Interface
- `ai.dspy.evaluators`: `METRIC_WEIGHTS`, `MIN_CONFIDENCE_GATE`, `MIN_EDGE_RR`, `aggregate`, `score_trade`, `trading_metric`, and `evaluate_program` (`evaluators/__init__.py`).
- `score_trade(example, prediction)` returns a score, component map, hit flag, and directional flag; `trading_metric` returns its scalar score (`metrics.py`).
- `evaluate_program(program, examples, metric=trading_metric, tag="program")` returns an aggregate report with tag, failure count, and metric name (`evaluation.py`).

## Invariants
- Metric computation is deterministic and does not import DSPy (`metrics.py`).
- `evaluate_program` catches a program exception per example, records a zero-score error row, and continues the evaluation (`evaluation.py:evaluate_program`).
- Component weights are defined by `METRIC_WEIGHTS`; missing optional inputs use neutral defaults in `score_trade`.

## Side Effects
- None: evaluation operates on supplied values in memory (`metrics.py`, `evaluation.py`).

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
