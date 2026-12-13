"""usage: dogfood_evidence.py <db-dir> <run-id> <drive-log> <out.json> [kind]
Builds the 8.3 evidence from the served mailbox, with verify_graph's own evidence() and checks()."""
import json, sqlite3, sys, types
from pathlib import Path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[5] / "graph" / "scripts"))
import verify_graph as vg  # noqa: E402

dbdir, run_id, log, out = sys.argv[1:5]
kind = sys.argv[5] if len(sys.argv) > 5 else "real"
def con(p):
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True); c.row_factory = sqlite3.Row; return c
orc = types.SimpleNamespace(store=types.SimpleNamespace(db=con(Path(dbdir) / "mailbox.db")),
                            records=types.SimpleNamespace(db=con(Path(dbdir) / "runs.db")))
run = vg.evidence(orc, run_id, seconds=0.0, timed_out="timeout after" in Path(log).read_text())
ts = [e["ts"] for e in run["trace"]]
run["seconds"] = round(ts[-1] - ts[0], 1) if ts else 0.0
doc = {"schema": 1, "kind": kind, **vg.doctor(), "driver": "graph serve / start / status (see commands)",
       "commands": [l for l in Path(log).read_text().splitlines() if l.startswith("$ ")],
       "run": run, "tests": None,
       "human_questions": [{"question": a["content"], "from": a["sender"], "answered_by": None} for a in run["asks"]]}
doc["checks"] = vg.checks(doc)
Path(out).write_text(json.dumps(doc, indent=1, default=str) + "\n")
print(run["outcome"], run["calls"], "calls", run["tokens"], "tokens", [(c["name"], c["ok"]) for c in doc["checks"]])
