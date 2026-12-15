"""Fake CLI: prints `n` MiB to stdout, starting with A and ending with Z, with invalid UTF-8 inside."""

import sys

n = int(sys.argv[1])
out = sys.stdout.buffer
out.write(b"A")
chunk = b"x" * 1023 + b"\xff"
for _ in range(n * 1024):
    out.write(chunk)
out.write(b"Z")
out.flush()
