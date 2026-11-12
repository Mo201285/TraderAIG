# Tools

## Overview
The operator console provides a dependency-free bilingual command surface for system status and operational actions.

## Interface
- `tools/tradraig.py::ROOT`
- `tools/tradraig.py::DASH_DIR`
- `tools/tradraig.py::LOG_DIR`
- `tools/tradraig.py::OLLAMA_EXE`
- `tools/tradraig.py::OLLAMA_MODELS_DIR`
- `tools/tradraig.py::API_PORT`
- `tools/tradraig.py::DASH_PORT`
- `tools/tradraig.py::OLLAMA_PORT`
- `tools/tradraig.py::GATE_ENV`
- `tools/tradraig.py::LM_ENVS`
- `tools/tradraig.py::BOARD_FEEDS`
- `tools/tradraig.py::I18N`
- `tools/tradraig.py::user_env`
- `tools/tradraig.py::env`
- `tools/tradraig.py::port_listening`
- `tools/tradraig.py::http_json`
- `tools/tradraig.py::service_headers`
- `tools/tradraig.py::http_post_json`
- `tools/tradraig.py::feed_probe`
- `tools/tradraig.py::dir_size_gb`
- `tools/tradraig.py::free_ram_gb`
- `tools/tradraig.py::pid_on_port`
- `tools/tradraig.py::snapshot`
- `tools/tradraig.py::render_status`

## Invariants
- The console routes HTTP interactions through its request helper (`tools/tradraig.py::http_json`).
- Environment access and command behavior are centralized in the console module (`tools/tradraig.py::user_env`, `tools/tradraig.py::env`).

## Side Effects
- Console commands issue HTTP requests to the configured API (`tools/tradraig.py::http_json`).

## Verification
- Run from the repository root: `python -m pytest -q`.
