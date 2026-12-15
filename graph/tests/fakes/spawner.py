"""Fake CLI: starts a grandchild that sleeps, writes both pids, then never exits."""

import subprocess
import sys
import time

pidfile = sys.argv[1]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
with open(pidfile, "w") as f:
    f.write(f"{child.pid}\n")
time.sleep(120)
