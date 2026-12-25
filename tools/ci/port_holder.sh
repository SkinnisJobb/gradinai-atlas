#!/usr/bin/env bash
# port_holder.sh PORT: what holds a TCP port on this runner, for the log of a failed `up`.
# Diagnosis only: it changes nothing, and the caller exits with the failure it already had.
port=${1:?usage: port_holder.sh PORT}
echo "=== \`up\` failed. Listeners on :$port on this runner (none: the port was not the cause):"
sudo ss -ltnp "sport = :$port" || true
echo "=== every container on this runner:"
docker ps -a || true
