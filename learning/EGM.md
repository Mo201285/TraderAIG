# Learning

## Overview
Learning records experience and outcomes, separates research-learning from execution-learning records, and attributes performance.

## Interface
- `learning/experience.py::ErrorType`
- `learning/experience.py::MarketSnapshot`
- `learning/experience.py::ExperienceRecord`
- `learning/experience.py::set_current_owner_provider`
- `learning/experience.py::set_default_owner_provider`
- `learning/experience.py::ExperienceLedger`
- `learning/learning_split.py::execution_learning`
- `learning/learning_split.py::attributed_to_account`
- `learning/learning_split.py::research_learning`
- `learning/learning_split.py::split`
- `learning/performance.py::PerformanceReport`
- `learning/performance.py::PerformanceAttributor`

## Invariants
- The learning split exposes distinct research and execution partitions (`learning/learning_split.py::research_learning`, `learning/learning_split.py::execution_learning`, `learning/learning_split.py::split`).
- Experience records are represented by the typed ledger record (`learning/experience.py::ExperienceRecord`).

## Side Effects
- Experience ledger operations manage recorded experience (`learning/experience.py::ExperienceLedger`).
- Performance attribution returns a report object (`learning/performance.py::PerformanceAttributor`, `learning/performance.py::PerformanceReport`).

## Verification
- Run from the repository root: `python -m pytest -q`.
