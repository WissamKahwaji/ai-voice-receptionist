# evals/

How we know the receptionist works. The checks in this folder cover whole conversations
and whole systems; turn-level and code-level checks live in `tests/`.

| Path | What it measures | Run with | Cost |
|---|---|---|---|
| `simulations/launch-thresholds.yaml` | The launch suite: task success, factuality, safety, privacy (10 scenarios) | `make eval-suite` | ~60 text-simulation turns |
| `simulations/voice-booking.yaml` | Booking by voice: numbers in groups, corrections, price and insurance | `make simulate` (audio) or `MODE=text` | audio or text turns |
| `simulations/knowledge-base.yaml` | Answers from the clinic's documents, and "I don't know" when they're silent | `SCENARIOS=... make simulate` | text turns |
| `simulations/arabic.yaml` | Arabic booking with the number in Arabic words, prices, switching mid-call | `SCENARIOS=... MODE=text make simulate` | text turns |
| `simulations/fixtures.py` | Known starting state: three patients with a future appointment, earlier runs' bookings cancelled | run by `scripts/simulate.sh` | none |
| `retrieval/` | Knowledge-base search hit rate at top 3, 25 paraphrased questions | `make eval-retrieval` | 25 embeddings |
| `report.py` | Launch-threshold table from finished simulation runs | `make eval-report RUNS="SR_..."` | none |
| `calls_report.py` | Outcome, reply latency and cost of recent real calls (read-only) | `make calls-report` | none |
| `load_test.py` | Five callers book the same time at once through the real tools | `make load-test` | none |
| `token_budget.py` | What the model reads per reply: instructions, tools, history | `make token-budget` | none |

Simulations run against a **local worker on the throwaway test database**, never the real
clinic data, and they are graded on the final database state as well as on the
transcript: a call that *sounds* booked but isn't fails.
