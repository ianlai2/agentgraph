"""The gate probe's CLI (gate-isolation, D3). The probe itself is `agentgraph.runners.kernel_probe`
(gate wiring 1.1), the code the verifier's gate runs, so what CI records here is what the gate runs.

    uv run python scripts/gate_probe.py ROOT     # ROOT: an empty directory; runs the baseline, prints JSON
    uv run python scripts/gate_probe.py --backend podman ROOT   # the rootless podman gate (image pulled first)
    uv run python scripts/gate_probe.py --backend podman --cache DIR ROOT   # with a cache from `build_cache`
"""

from __future__ import annotations

import sys

from agentgraph.runners.kernel_probe import Verdict, main, probe

__all__ = ["Verdict", "main", "probe"]

if __name__ == "__main__":
    sys.exit(main(sys.argv))
