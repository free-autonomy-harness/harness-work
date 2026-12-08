#!/usr/bin/env bash
# Smoke-тесты wrapper: chain policy, patch generation, docker command.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

# Интерпретатор переопределяется в CI (PYTHON_BIN=python от setup-python),
# чтобы установка зависимостей и прогон тестов шли ОДНИМ и тем же Python.
PYTHON_BIN="${PYTHON_BIN:-python3}"
"${PYTHON_BIN}" -m unittest discover -s tests -v
