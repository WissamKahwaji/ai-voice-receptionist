#!/usr/bin/env bash
# Audio simulations of whole calls against a LOCAL worker on the local test
# database: simulated callers never book into the real clinic.
#   make testdb && make simulate      (MODE=text for the cheap text run; ARGS="--samples 3")
set -euo pipefail
cd "$(dirname "$0")/.."

NAME=receptionist-sim
SCENARIOS=${SCENARIOS:-evals/simulations/voice-booking.yaml}
export SIMULATION_DATABASE_URL=${TEST_DB_URL:-postgresql://postgres:postgres@localhost:54329/app}

# Known starting state for reschedule/cancel/privacy scenarios (test DB only).
TEST_DB_URL=$SIMULATION_DATABASE_URL uv run python -m evals.simulations.fixtures

# A named worker only joins rooms dispatched to it, never real calls.
AGENT_NAME=$NAME uv run python -m agent.main dev > .simulate-worker.log 2>&1 &
WORKER=$!
trap 'kill $WORKER 2>/dev/null || true' EXIT
until grep -q "registered worker" .simulate-worker.log; do
  kill -0 $WORKER 2>/dev/null || { cat .simulate-worker.log; exit 1; }
  sleep 1
done

# caffeinate: an idle Mac sleeps mid-call (the first run froze for 6 minutes).
caffeinate -i env LK_SOURCE=skills lk agent simulate "${MODE:-audio}" --agent-name "$NAME" --scenarios "$SCENARIOS" --yes ${ARGS:-}
