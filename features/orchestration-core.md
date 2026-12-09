# orchestration-core

| Feature | Code | Tests | Requirement |
|---|---|---|---|
| Edges and finish rights checked on every action and at load | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_edges.py` | Edges restrict who may message whom |
| Leases with heartbeat and fencing on (id, attempts) | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_leases.py` | Messages are leased, and a lease is renewed while work continues |
| Exponential backoff, then dead letter | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_retry.py` | Failed work is retried with backoff and then dead-lettered |
| Agents declare the artifacts they need; sends without them are refused, calls without them never happen, and the missing input is never retried | `graph/agentgraph/core/orchestrator.py`, `graph/agentgraph/runners/handoff.py` | `graph/tests/core/test_preconditions.py`, `graph/tests/runners/test_toy_graph.py` | An agent is never woken without the input it needs |
| Hop, call, token and GPU-hour budgets | `graph/agentgraph/core/orchestrator.py`, `graph/agentgraph/core/types.py` | `graph/tests/core/test_budgets.py`, `graph/tests/runners/test_job.py::test_gpu_budget_reached_mid_job_kills_it` | Runs stop at their budgets |
| Watchdog marks quiet runs stalled | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_stall.py` | Quiet runs are reported as stalled |
| Idempotent sends and de-duplicated questions | `graph/agentgraph/core/control.py` | `graph/tests/core/test_idempotency.py` | Repeated sends do not duplicate work |
| Ping, pause, resume, cancel; answers close questions; unknown agents refused | `graph/agentgraph/core/control.py`, `graph/agentgraph/console/server.py` | `graph/tests/core/test_control.py`, `graph/tests/core/test_human_gate.py`, `graph/tests/test_console_api.py` | Humans can steer a run |
| Output arriving after a cancel is discarded | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_cancel.py` | Cancelling discards in-flight output |
| One run record per invocation, in a separate `runs.db` | `graph/agentgraph/core/records.py` | `graph/tests/core/test_run_records.py` | Every runner invocation is recorded |
| Same-vendor verifier refused unless overridden; role from the runner | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_vendor_gate.py`, `graph/tests/runners/test_handoff.py::test_the_vendor_gate_takes_the_role_from_the_runner` | Verifiers use a different vendor from implementers |
| Phone notifications for questions and run outcomes | `graph/agentgraph/notify.py` | `graph/tests/test_notify.py` | Humans can steer a run |
| Only the runner that produces an artifact may write it (`produces`) | `graph/agentgraph/core/orchestrator.py`, `graph/agentgraph/runners/handoff.py` | `graph/tests/core/test_reserved_artifacts.py` | Only the producer may write a reserved artifact |
| `ping` checks the recipient's stored inputs; a steer answers only its recipient's questions | `graph/agentgraph/core/control.py`, `graph/agentgraph/core/store.py` | `graph/tests/core/test_preconditions.py::test_a_ping_to_a_node_whose_input_is_missing_is_refused`, `graph/tests/core/test_preconditions.py::test_a_steer_answers_only_the_agent_it_is_sent_to` | Steers respect declared inputs and answer only their recipient |
| `final` needs a passing verdict on the current handoff when the graph has a verifier | `graph/agentgraph/core/orchestrator.py` | `graph/tests/core/test_final_gate.py` | A run with a verifier ends only on a passing verdict |
