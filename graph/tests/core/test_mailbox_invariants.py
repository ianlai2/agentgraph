"""mailbox-invariants: a Hypothesis state machine over the mailbox (design D1).

It drives the methods the workers and the steering surfaces call (`_claim`, `_apply`, `_fail_batch`,
`Control`) with a fake clock, keeps a small model of what workers hold, and checks the invariants of
the spec delta after every step. Derandomized, so CI sees the same examples every run (C22).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, seed, settings
from hypothesis import event as _event
from hypothesis import strategies as st
from hypothesis.database import DirectoryBasedExampleDatabase
from hypothesis.errors import InvalidArgument
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from agentgraph.core import Node, Orchestrator, RunResult

from .conftest import FnRunner, StepClock, act, fast_limits

SEARCH_SEED = 0  # the machine's search; every `mbx-*` mutant is killed with it (checked when it changes)


def event(label: str) -> None:
    """Record a statistic inside Hypothesis; a no-op when a rule is called directly."""
    try:
        _event(label)
    except InvalidArgument:
        pass


AGENTS = ["a", "b"]
STATUSES = {"queued", "leased", "done", "dead", "cancelled"}
TERMINAL = {"done", "dead", "cancelled"}
LIVE = {"running", "paused", "stalled", "dead_lettered"}
MAX_ATTEMPTS = 3
LEASE = 10.0
MAX_CALLS = 5  # small budgets, so the machine reaches every budget branch of `_handle` (review, item 3)
MAX_TOKENS = 250
MAX_GPU = 1.0
COSTS = {"free": {}, "tokens": {"tokens_in": 100, "tokens_out": 50}, "gpu": {"gpu_hours": 0.4}}  # per call
# Run transitions, written by hand from the spec (orchestration-core, "Operators steer runs"), not copied from
# `core/control.py` (verification of 153ff60, item 7): only a running run can be paused; resuming sets a paused
# or quiet (stalled or dead_lettered, run-ends 2.1) run running; any live run can be cancelled; steering an ended run is refused. Every other
# transition must be refused (re-verification of 9c7b703, item 3).
SPEC_ALLOWS = {"paused": {"running"}, "running": {"paused", "stalled", "dead_lettered"}, "cancelled": LIVE}


class Mailbox(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="mailbox-"))
        self.clock = StepClock()  # moves only when a rule moves it (review, risk 4)
        self.open()
        self.runs: list[str] = []
        self.held: list[tuple[str, str, list[tuple[int, int]]]] = []  # (agent, run, fence) per batch
        self.pre_crash: set[tuple[tuple[int, int], ...]] = set()  # fences taken before the last restart
        self.tokens: dict[int, int] = {}  # message id -> the highest fencing token any claim has issued
        self.terminal: dict[int, str] = {}  # message id -> terminal status first seen
        self.attempts: dict[int, int] = {}
        self.unretried: set[int] = set()  # failed with retry=False: may be dead before max attempts
        self.seen: set[int] = set()  # every message id ever stored: none may disappear
        self.ended: dict[str, str] = {}  # run id -> the status it ended in: it never changes again
        self.restarts = 0
        self.cost: dict = {}
        self.valid = True

    def open(self):
        """Open (or reopen, after a crash) the orchestrator on the same files."""

        def spend(to):  # each call costs what `invoke` chose and hands the work on, until a budget stops the run
            def run(inp, ctx):  # an invalid action still spends: the call failed, and is retried (budget risk 10)
                action = act(send=[(to, f"step {ctx.attempt}")]) if self.valid else {"send": "not a list"}
                return RunResult(action, dict(self.cost))

            return run

        nodes = [
            Node("a", FnRunner(spend("b")), "", ["a", "b", "human"], can_finish=True),
            Node("b", FnRunner(spend("a")), "", ["a", "human"]),
        ]
        limits = fast_limits(
            clock=self.clock,
            max_attempts=MAX_ATTEMPTS,
            lease_seconds=LEASE,
            retry_base=1.0,
            max_calls=MAX_CALLS,
            max_tokens=MAX_TOKENS,
            max_gpu_hours=MAX_GPU,
        )
        self.orc = Orchestrator(nodes, str(self.dir / "m.db"), limits, runs_db=str(self.dir / "runs.db"))
        self.db = self.orc.store.db
        for db in (self.db, self.orc.records.db):  # invariants, not durability: skip fsync (Windows CI was >60 s)
            db.execute("PRAGMA synchronous=OFF")

    def teardown(self):
        self.orc.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    # ---- helpers ------------------------------------------------------------
    def rows(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM messages ORDER BY id")]

    def snapshot(self) -> tuple:
        msgs = tuple(tuple(sorted(m.items())) for m in self.rows())
        arts = tuple(tuple(r) for r in self.db.execute("SELECT run_id, key, content FROM artifacts ORDER BY 1, 2"))
        runs = tuple(tuple(r) for r in self.db.execute("SELECT id, status, hops FROM runs ORDER BY id"))
        return msgs, arts, runs

    def current(self, fence) -> bool:
        """True if this worker still holds every message of its batch (status leased, same token)."""
        for mid, token in fence:
            row = self.db.execute("SELECT status, attempts FROM messages WHERE id=?", (mid,)).fetchone()
            if row["status"] != "leased" or row["attempts"] != token:
                return False
        return True

    def run_status(self, run_id: str) -> str:
        return self.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]

    # ---- steering -----------------------------------------------------------
    @initialize(entry=st.sampled_from(AGENTS))
    def first_run(self, entry):  # every example has work to claim from its first step
        self.runs.append(self.orc.control.start_run("goal", entry))

    @rule(entry=st.sampled_from(AGENTS))
    def start(self, entry):
        self.runs.append(self.orc.control.start_run("goal", entry))

    @precondition(lambda self: self.runs)
    @rule(i=st.integers(0, 9), to=st.sampled_from([*AGENTS, "human"]), sender=st.sampled_from(["human", "a"]))
    def ping(self, i, to, sender):
        run = self.runs[i % len(self.runs)]
        try:
            self.orc.control.ping(run, to, f"note {len(self.rows())}", sender=sender)
        except ValueError:
            assert self.run_status(run) not in LIVE  # only an ended run refuses a ping

    @precondition(lambda self: self.runs)
    @rule(i=st.integers(0, 9), status=st.sampled_from(["paused", "running", "cancelled"]))
    def steer(self, i, status):
        run = self.runs[i % len(self.runs)]
        before = self.run_status(run)
        try:
            self.orc.control.set_status(run, status)
        except ValueError:
            assert before not in SPEC_ALLOWS[status], f"{before} -> {status} was refused"
            assert self.run_status(run) == before
        else:
            assert before in SPEC_ALLOWS[status], f"{before} -> {status} was allowed"
            assert self.run_status(run) == status

    @rule()
    def crash_and_reopen(self):
        """The orchestrator process dies and starts again on the same database. A worker that held a batch
        may report it late, after the restart (verification of 153ff60, item 3), so the batches stay in `held`
        and `complete` or `fail` may replay them: fencing must hold across the restart, exactly once."""
        self.pre_crash |= {tuple(fence) for _, _, fence in self.held}
        self.orc.close()
        self.open()
        self.restarts += 1
        event("crash and reopen")

    @rule(agent=st.sampled_from(AGENTS), cost=st.sampled_from(sorted(COSTS)), valid=st.booleans())
    def invoke(self, agent, cost, valid):
        """A worker claims and runs a batch through `_handle`, which checks the budgets before the call."""
        rows, now = {m["id"]: m for m in self.rows()}, self.clock()
        batch = self.orc._claim(agent)
        self.check_last_attempts_are_dead(agent, rows, now)
        if not batch:
            return
        for m in batch:
            assert m["attempts"] > self.tokens.get(m["id"], 0), f"a claim reissued an old token: {m}"
            self.tokens[m["id"]] = m["attempts"]
        run = batch[0]["run_id"]
        before = dict(self.db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone())
        over = before["calls"] >= MAX_CALLS or before["tokens"] >= MAX_TOKENS or before["gpu_hours"] >= MAX_GPU
        self.cost, self.valid = COSTS[cost], valid
        asyncio.run(self.orc._handle(self.orc.nodes[agent], sorted(batch, key=lambda r: r["id"])))
        after = dict(self.db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone())
        if over:
            event("invoke: over budget, so no call")
            assert after["calls"] == before["calls"], "a call was made over budget"
            assert after["status"] == "failed"
        else:
            assert after["calls"] == before["calls"] + 1
        # Spending budgets end the run on the call that reaches them; the call budget stops the next call (above).
        spent = after["tokens"] >= MAX_TOKENS or after["gpu_hours"] >= MAX_GPU
        if spent and not over and valid and before["status"] == "running":
            assert after["status"] == "failed" and "budget" in (after["result"] or ""), after
            event(f"budget ended the run: {after['result'].split(' ')[0]}")

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 9))
    def cancel_a_held_run(self, i):
        """Cancel a run while a worker still holds a batch of it, so its later failure is stale."""
        run = self.held[i % len(self.held)][1]
        try:
            self.orc.control.set_status(run, "cancelled")
        except ValueError:
            assert self.run_status(run) not in SPEC_ALLOWS["cancelled"]  # only an ended run refuses

    @rule(seconds=st.sampled_from([0.5, 3.0, LEASE + 1]))
    def time_passes(self, seconds):
        self.clock.advance(seconds)

    # ---- workers ------------------------------------------------------------
    @rule(agent=st.sampled_from(AGENTS))
    def claim(self, agent):
        before = {m["id"]: m for m in self.rows()}
        now = self.clock()
        batch = self.orc._claim(agent)
        self.check_last_attempts_are_dead(agent, before, now)
        if not batch:
            return
        runs = {m["run_id"] for m in batch}
        assert len(runs) == 1 and {m["recipient"] for m in batch} == {agent}
        (run,) = runs
        assert self.run_status(run) == "running", "claimed a message of a run that is not running"
        for m in batch:
            old = before[m["id"]]
            ready = old["status"] == "queued" or (old["status"] == "leased" and old["lease_until"] < now)
            ready = ready and old["attempts"] < MAX_ATTEMPTS  # no claim past the last attempt (review, 1)
            assert ready, f"claimed a message that was not ready: {old}"
            assert m["attempts"] == old["attempts"] + 1
            assert m["attempts"] > self.tokens.get(m["id"], 0), f"a claim reissued an old token: {m}"
            self.tokens[m["id"]] = m["attempts"]
        self.held.append((agent, run, [(m["id"], m["attempts"]) for m in batch]))

    def check_last_attempts_are_dead(self, agent: str, before: dict[int, dict], now: float) -> None:
        """After one claim pass, an expired lease on the last attempt of a running run is dead (item 4)."""
        for mid, old in before.items():
            expired = old["status"] == "leased" and old["lease_until"] < now and old["attempts"] >= MAX_ATTEMPTS
            if expired and old["recipient"] == agent and self.run_status(old["run_id"]) == "running":
                status = self.db.execute("SELECT status FROM messages WHERE id=?", (mid,)).fetchone()[0]
                assert status == "dead", f"an expired last attempt survived a claim pass: {old}"
                event("claim: dead-lettered a last attempt")

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 9))
    def worker_stalls_and_another_reclaims(self, i):
        """A worker holds its batch past the lease (it stays in `held`, now stale); another claims."""
        agent = self.held[i % len(self.held)][0]
        self.clock.advance(LEASE + 1)
        self.claim(agent)

    @precondition(lambda self: self.held)
    @rule(
        i=st.integers(0, 9),
        sends=st.lists(st.sampled_from([*AGENTS, "human"]), max_size=3),
        artifact=st.booleans(),
    )
    def complete(self, i, sends, artifact):
        agent, run, fence = self.held.pop(i % len(self.held))
        expected = "ok" if self.current(fence) and self.run_status(run) in LIVE else None
        event(f"complete: {'current' if expected else 'stale' if self.run_status(run) in LIVE else 'run ended'}")
        if tuple(fence) in self.pre_crash:
            event(f"complete: from before a restart, {'current' if expected else 'refused'}")
        for mid, token in fence:  # exactly once: only the newest token's holder may complete
            if self.tokens.get(mid, token) > token:
                assert expected is None, f"message {mid} was reclaimed, yet token {token} still holds it"
        before = self.snapshot()
        action = act(
            send=[(t, f"from {agent}") for t in sends],  # a repeated send in one action is stored once
            artifacts={"k": f"v{len(before[0])}"} if artifact else None,
        )
        outcome, _, _ = self.orc._apply(self.orc.nodes[agent], run, fence, action)
        if expected == "ok":
            assert outcome == "ok"
            for mid, _ in fence:
                assert self.db.execute("SELECT status FROM messages WHERE id=?", (mid,)).fetchone()[0] == "done"
        else:
            assert outcome in ("lease_lost", "cancelled")
            assert self.snapshot() == before, "a refused completion changed the mailbox"

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 9), retry=st.booleans())
    def fail(self, i, retry):
        agent, run, fence = self.held.pop(i % len(self.held))
        held = {mid for mid, token in fence if self.current([(mid, token)])}
        event(f"fail: {'current' if held else 'stale'}")
        before = {m["id"]: m for m in self.rows()}
        self.orc._fail_batch(self.orc.nodes[agent], run, fence, "boom", retry=retry)
        after = {m["id"]: m for m in self.rows()}
        for mid, token in fence:
            if mid not in held:
                assert after[mid] == before[mid], "a stale failure changed a message it no longer held"
            elif not retry or token >= MAX_ATTEMPTS:
                assert after[mid]["status"] == "dead"
                if not retry:
                    self.unretried.add(mid)
            else:
                assert after[mid]["status"] == "leased" and after[mid]["lease_until"] > self.clock()

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 9))
    def fail_and_retry(self, i):
        """A worker fails with retry, the backoff passes, and its agent claims again: the next attempt."""
        agent = self.held[i % len(self.held)][0]
        self.fail(i, True)
        self.clock.advance(LEASE + 1)
        self.claim(agent)

    # ---- invariants ---------------------------------------------------------
    @invariant()
    def statuses_are_known_and_terminal_ones_never_change(self):
        for m in self.rows():
            assert m["status"] in STATUSES, m
            if m["id"] in self.terminal:
                assert m["status"] == self.terminal[m["id"]], f"message {m['id']} left {self.terminal[m['id']]}"
            elif m["status"] in TERMINAL:
                self.terminal[m["id"]] = m["status"]

    @invariant()
    def attempts_never_decrease(self):
        for m in self.rows():
            assert m["attempts"] >= self.attempts.get(m["id"], 0)
            self.attempts[m["id"]] = m["attempts"]

    @invariant()
    def dead_only_after_the_last_attempt_or_a_missing_input(self):
        for m in self.rows():
            if m["status"] == "dead":
                assert m["attempts"] >= MAX_ATTEMPTS or m["id"] in self.unretried, m

    @invariant()
    def attempts_never_pass_the_cap(self):
        for m in self.rows():
            assert m["attempts"] <= MAX_ATTEMPTS, m

    @invariant()
    def no_message_is_lost(self):
        ids = {m["id"] for m in self.rows()}
        assert self.seen <= ids, f"lost {self.seen - ids}"
        self.seen = ids

    @invariant()
    def every_message_is_in_exactly_one_valid_state(self):
        """Each status with the fields it requires (verification of 153ff60, item 4): a message that is in none
        of these is stuck, such as a queued one past the cap that no claim will ever take."""
        for m in self.rows():
            n = m["attempts"]
            valid = {
                "queued": n == 0,  # only a send queues a message, and no claim has taken it
                "leased": 1 <= n <= MAX_ATTEMPTS and m["lease_until"] > 0,  # a claim set when it expires
                "done": n >= 1 or m["recipient"] == "human",  # the human answers without a claim
                "dead": n >= 1,  # dead-lettered by a claimed call or by the claim cap
                "cancelled": True,
            }
            assert [k for k, ok in valid.items() if ok and m["status"] == k] == [m["status"]], m

    @invariant()
    def an_ended_run_stays_ended(self):
        for run in self.runs:
            st = self.run_status(run)
            if run in self.ended:
                assert st == self.ended[run], f"{run} left {self.ended[run]} for {st}"
            elif st not in LIVE:
                self.ended[run] = st

    @invariant()
    def no_run_spends_past_its_call_budget(self):
        for r in self.db.execute("SELECT calls FROM runs"):
            assert r["calls"] <= MAX_CALLS

    @invariant()
    def hops_count_the_stored_messages(self):
        for run in self.runs:
            hops = self.db.execute("SELECT hops FROM runs WHERE id=?", (run,)).fetchone()[0]
            n = self.db.execute("SELECT COUNT(*) FROM messages WHERE run_id=?", (run,)).fetchone()[0]
            assert hops == n

    @invariant()
    def a_cancelled_run_holds_no_live_messages(self):
        live = self.db.execute(
            "SELECT COUNT(*) FROM messages m JOIN runs r ON r.id=m.run_id"
            " WHERE r.status='cancelled' AND m.status IN ('queued','leased')"
        ).fetchone()[0]
        assert live == 0


# The search is pinned by a fixed seed, not `derandomize` (which forbids an example database). Speed item 2: a
# mutant run names its own example database, so the failure found on its last run is replayed first; any other
# run keeps none, so every run without one searches exactly the same way.
_examples = os.environ.get("AGENTGRAPH_EXAMPLE_DB")
seed(SEARCH_SEED)(Mailbox)
Mailbox.TestCase.settings = settings(
    max_examples=200,
    stateful_step_count=40,
    deadline=None,
    database=DirectoryBasedExampleDatabase(_examples) if _examples else None,
    suppress_health_check=[HealthCheck.too_slow],
)
TestMailboxInvariants = Mailbox.TestCase
TestMailboxInvariants.pytestmark = [pytest.mark.timeout(300)]  # type: ignore[attr-defined]  # Windows CI is slower


def test_stale_completion_after_reclaim_changes_nothing():
    """The spec's named scenario, as one explicit sequence of the same rules."""
    m = Mailbox()
    try:
        m.start("a")
        m.claim("a")
        m.time_passes(LEASE + 1)
        m.claim("a")  # reclaimed by a second worker; the first still holds the old token
        stale = m.held.pop(0)
        m.held.insert(0, stale)
        m.complete(0, ["b"], True)  # asserts the refusal and that nothing changed
        m.complete(0, ["b"], False)  # the second worker's completion succeeds
        assert [r["status"] for r in m.rows()] == ["done", "queued"]
    finally:
        m.teardown()


def test_a_failure_after_the_run_is_cancelled_changes_nothing():
    """A worker fails a batch it claimed before the run was cancelled: the cancelled message stays."""
    m = Mailbox()
    try:
        m.start("a")
        m.claim("a")
        m.steer(0, "cancelled")
        m.fail(0, False)  # asserts the stale failure changed nothing
        m.statuses_are_known_and_terminal_ones_never_change()
        assert [r["status"] for r in m.rows()] == ["cancelled"]
    finally:
        m.teardown()


def test_a_message_is_dead_only_after_its_last_attempt():
    """Retried failures dead-letter on attempt MAX_ATTEMPTS, not one before (pinned: the seeded search
    may stop reaching a case when the machine's rules change)."""
    m = Mailbox()
    try:
        m.start("a")
        m.claim("a")
        for _ in range(MAX_ATTEMPTS - 1):
            m.fail_and_retry(0)  # asserts each failure before the last keeps the lease
            m.dead_only_after_the_last_attempt_or_a_missing_input()
        assert [r["attempts"] for r in m.rows()] == [MAX_ATTEMPTS]
        m.fail(0, True)
        assert [r["status"] for r in m.rows()] == ["dead"]
    finally:
        m.teardown()


def test_a_completion_from_before_a_restart_is_applied_at_most_once():
    """A worker reports a batch it claimed before the orchestrator restarted, after another worker reclaimed
    it: the old token is refused, and no claim reissues it (verification of 153ff60, item 3; pinned)."""
    m = Mailbox()
    try:
        m.start("a")
        m.claim("a")
        m.crash_and_reopen()
        m.time_passes(LEASE + 1)
        m.claim("a")  # asserts the new claim carries a token no claim has issued before
        m.attempts_never_decrease()
        m.complete(0, ["b"], False)  # the pre-crash worker: asserts it is refused and changed nothing
        m.complete(0, ["b"], False)  # the post-restart worker completes
        assert [r["status"] for r in m.rows()] == ["done", "queued"]  # its send to b is queued once
    finally:
        m.teardown()


def test_an_expired_last_attempt_is_dead_after_one_claim_pass():
    """Every worker dies holding the batch: after the last lease expires, one claim pass dead-letters it,
    so no message is left in a state no claim will ever take (verification of 153ff60, item 4; pinned)."""
    m = Mailbox()
    try:
        m.start("a")
        m.claim("a")
        for _ in range(MAX_ATTEMPTS - 1):
            m.worker_stalls_and_another_reclaims(0)
        m.time_passes(LEASE + 1)
        m.claim("a")  # asserts the expired last attempt is dead after this pass
        m.every_message_is_in_exactly_one_valid_state()
        assert [(r["status"], r["attempts"]) for r in m.rows()][-1] == ("dead", MAX_ATTEMPTS)
    finally:
        m.teardown()


def test_the_call_budget_stops_the_next_call():
    """Free, valid calls hand the work back and forth until the call budget is used up: the next claimed
    batch is not called, and the run fails (pinned, C40: the search found this only by chance)."""
    m = Mailbox()
    try:
        m.start("a")
        for n in range(MAX_CALLS + 1):
            m.invoke("ab"[n % 2], "free", True)  # asserts no call is made over budget
        assert m.db.execute("SELECT calls, status FROM runs").fetchall()[-1][:] == (MAX_CALLS, "failed")
    finally:
        m.teardown()


def test_a_spending_budget_is_checked_before_the_call():
    """Calls that fail still spend: once the token budget is used up by failed calls, the retry is not
    called, and the run fails (pinned, C40)."""
    m = Mailbox()
    try:
        m.start("a")
        for _ in range(3):  # 150 tokens a call against 250: the third claim finds the budget spent
            m.invoke("a", "tokens", False)  # asserts no call is made over budget
            m.time_passes(3.0)  # past the retry's backoff
        run = m.db.execute("SELECT calls, tokens, status FROM runs").fetchone()
        assert tuple(run) == (2, 300, "failed")
    finally:
        m.teardown()


def test_a_paused_run_cannot_be_paused_again():
    """Only the spec's transitions succeed (re-verification of 9c7b703, item 3; pinned, C40)."""
    m = Mailbox()
    try:
        m.start("a")
        m.steer(0, "paused")
        m.steer(0, "paused")  # asserts the refusal, and that a success would be outside the spec's table
        m.steer(0, "running")
        assert m.run_status(m.runs[0]) == "running"
    finally:
        m.teardown()
