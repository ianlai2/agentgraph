"""check_proofs [--root DIR] [--json]: run TLC and Dafny over DIR/proofs and give one verdict.

proved, failed or unreviewed; exit 0 only for proved. The rules are docs/proof-verification-spec.md's and
live in agentgraph.runners.proofs, the same code the prover node runs on a handed-off commit.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentgraph.runners.proofs import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
