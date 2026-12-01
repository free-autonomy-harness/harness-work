#!/usr/bin/env bash
# Wrapper: запускает model chain + subagent monitor.
# Аргументы: BASE WORKSPACE OUT PROMPT TARGET ISSUE BASE_SHA [VERIFY_JSON]
set -euo pipefail

BASE="${1:?base checkout}"
WORKSPACE="${2:?workspace}"
OUT="${3:?out dir}"
PROMPT="${4:?prompt file}"
TARGET="${5:?target alias}"
ISSUE="${6:?issue number}"
BASE_SHA="${7:?base sha}"
VERIFY_JSON="${8:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Start subagent monitor in background (if NVIDIA_API_KEY available)
MONITOR_PID=""
if [[ -n "${NVIDIA_API_KEY:-}" ]]; then
    echo "[run_agent] Starting subagent monitor..."
    python3 "${SCRIPT_DIR}/subagent_monitor.py" \
        --workspace "${WORKSPACE}" \
        --api-key "${NVIDIA_API_KEY}" \
        --model "${HERMES_SUBAGENT_MODEL:-nvidia/nemotron-3-ultra-550b-a55b}" \
        --poll-interval 0.5 \
        --timeout 120 \
        --stats-file "${OUT}/subagents.json" &
    MONITOR_PID=$!
    echo "[run_agent] Subagent monitor started (PID: ${MONITOR_PID})"
else
    echo "[run_agent] NVIDIA_API_KEY not set, subagent monitor disabled"
fi

# Cleanup function
cleanup() {
    if [[ -n "${MONITOR_PID}" ]]; then
        # Check if process exists before attempting to kill
        if kill -0 "${MONITOR_PID}" 2>/dev/null; then
            echo "[run_agent] Stopping subagent monitor (PID: ${MONITOR_PID})"
            kill -TERM "${MONITOR_PID}" 2>/dev/null
            sleep 1
            if kill -0 "${MONITOR_PID}" 2>/dev/null; then
                echo "[run_agent] Monitor still alive, sending SIGKILL"
                kill -KILL "${MONITOR_PID}" 2>/dev/null
            fi
            wait "${MONITOR_PID}" 2>/dev/null
        fi
    fi
}
trap cleanup EXIT INT TERM

# Run the model chain
python3 "${SCRIPT_DIR}/run_chain.py" \
  --chain "${SCRIPT_DIR}/model_chain.json" \
  --prompt "${PROMPT}" \
  --base "${BASE}" \
  --workspace "${WORKSPACE}" \
  --out "${OUT}" \
  --target "${TARGET}" \
  --issue "${ISSUE}" \
  --base-sha "${BASE_SHA}" \
  --image "${HERMES_IMAGE:-nousresearch/hermes-agent@sha256:ef0650d523ee1b5ab32c779acabc446d9936869a9932591553688a62bcf0c42f}" \
  --disabled-routes "${DISABLED_ROUTES:-}" \
  --verify-json "${VERIFY_JSON}"

# Monitor will be stopped by trap on EXIT
