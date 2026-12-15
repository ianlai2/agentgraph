#!/usr/bin/env bash
# Build the deploy image, check /healthz, and check it stops cleanly on SIGTERM. Run from graph/.
#   scripts/docker_smoke.sh                 # CI (ubuntu job) and normal machines
#   BUILD_CA=/path/ca.crt scripts/docker_smoke.sh
#       behind a TLS-intercepting proxy (Corrections C4): builds from a copy of deploy/Dockerfile
#       that trusts BUILD_CA for the pip step only; the committed Dockerfile is unchanged.
set -euo pipefail
cd "$(dirname "$0")/.."
tag=agentgraph-smoke
dockerfile=deploy/Dockerfile
extra=()
if [ -n "${BUILD_CA:-}" ]; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  cp "$BUILD_CA" "$tmp/ca.crt"
  sed 's#^RUN pip install --no-cache-dir .#COPY --from=ca ca.crt /tmp/proxy-ca.crt\nRUN PIP_CERT=/tmp/proxy-ca.crt pip install --no-cache-dir . \&\& rm /tmp/proxy-ca.crt#' \
    deploy/Dockerfile > "$tmp/Dockerfile"
  grep -q proxy-ca "$tmp/Dockerfile" || { echo "docker_smoke: pip line not found in deploy/Dockerfile" >&2; exit 1; }
  dockerfile="$tmp/Dockerfile"
  extra=(--build-context "ca=$tmp")
fi
docker build -q -f "$dockerfile" "${extra[@]}" -t "$tag" . >/dev/null
token=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')  # serve refuses 0.0.0.0 without one
cid=$(docker run -d -e MONITOR_TOKEN="$token" -p 127.0.0.1::8080 "$tag")
cleanup() { docker rm -f "$cid" >/dev/null 2>&1 || true; }
trap 'cleanup; rm -rf "${tmp:-/nonexistent}"' EXIT
port=$(docker port "$cid" 8080/tcp | head -1 | sed 's/.*://')
ok=""
for _ in $(seq 1 30); do
  if [ "$(curl -sf "http://127.0.0.1:$port/healthz" || true)" = ok ]; then ok=1; break; fi
  sleep 1
done
[ -n "$ok" ] || { docker logs "$cid"; echo "docker_smoke: /healthz never answered" >&2; exit 1; }
echo "healthz: ok"
docker exec "$cid" graph status --json | grep -qx '\[\]' && echo "graph CLI in image: ok"
docker stop -t 10 "$cid" >/dev/null
code=$(docker inspect --format '{{.State.ExitCode}}' "$cid")
docker logs "$cid" 2>&1 | tail -1 | grep -qx stopped || { docker logs "$cid"; echo "docker_smoke: no clean stop" >&2; exit 1; }
[ "$code" = 0 ] || { echo "docker_smoke: exit $code after SIGTERM" >&2; exit 1; }
echo "SIGTERM: stopped, exit 0"
