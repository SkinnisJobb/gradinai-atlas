#!/usr/bin/env bash
# test_settings_dir.sh: the install's scripts follow ATLAS_ENV_FILE and ATLAS_SECRETS_DIR, so an
# install can keep its settings outside the checkout (operations.md, section 11). Real openssl, no
# Docker; the install smoke's `settings-dir` job runs the stack that way.
#
#   bash tools/ci/test_settings_dir.sh
#
# Exit 0 when every case passes, 1 otherwise.
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
SB=$(mktemp -d "${TMPDIR:-/tmp}/settings-dir-test.XXXXXX")
trap 'rm -rf "$SB"' EXIT
fails=0
ok() {  # ok <label> <command...>
    local label=$1; shift
    if "$@"; then echo "[PASS] $label"; else echo "[FAIL] $label"; cat "$SB/out"; fails=$((fails + 1)); fi
}
run() { (cd "$SB/work" && env "$@") > "$SB/out" 2>&1; RC=$?; }  # from an empty stand-in for deploy/oss/
fresh() { rm -rf "$SB/work" "$SB/own"; mkdir "$SB/work" "$SB/own"; printf 'ATLAS_PUBLIC_HOST=own.example.com\nATLAS_PUBLIC_URL=https://own.example.com\n' > "$SB/own/atlas.env"; }
untouched() { [ -z "$(ls -A "$SB/work")" ]; }
named() { openssl x509 -noout -ext subjectAltName -in "$1/tls/server.crt" | grep -q 'DNS:own.example.com'; }
SECRETS="$ROOT/scripts/init-secrets.sh"

fresh; run ATLAS_ENV_FILE="$SB/own/atlas.env" ATLAS_SECRETS_DIR="$SB/own/keys" bash "$SECRETS"
ok "both variables: every secret in the directory named" test -s "$SB/own/keys/db_url" -a "$RC" = 0
ok "... the certificate names the host of that settings file" named "$SB/own/keys"
ok "... and nothing in the working directory" untouched

fresh; echo "ATLAS_SECRETS_DIR=\"$SB/own/my keys\"  # a comment" >> "$SB/own/atlas.env"
run ATLAS_ENV_FILE="$SB/own/atlas.env" bash "$SECRETS"
ok "ATLAS_SECRETS_DIR as a line of the settings file (quoted, with a space)" test -s "$SB/own/my keys/tls/server.key" -a "$RC" = 0
ok "... and nothing in the working directory" untouched

fresh; echo 'ATLAS_SECRETS_DIR=${HOME}/keys' >> "$SB/own/atlas.env"
run ATLAS_ENV_FILE="$SB/own/atlas.env" bash "$SECRETS"
ok "a value only compose could expand is refused" test "$RC" = 1
fresh; run ATLAS_ENV_FILE="$SB/own/typo.env" bash "$SECRETS"
ok "an ATLAS_ENV_FILE that does not exist is refused" test "$RC" = 1
ok "... before anything is written" untouched

fresh; git init -q "$SB/own"; run ATLAS_ENV_FILE="$SB/own/atlas.env" ATLAS_SECRETS_DIR="$SB/own/secrets" bash "$SECRETS"
ok "a private repository that does not ignore the directory: refused" test "$RC" = 1 -a ! -e "$SB/own/secrets"
echo 'secrets/' > "$SB/own/.gitignore"; run ATLAS_ENV_FILE="$SB/own/atlas.env" ATLAS_SECRETS_DIR="$SB/own/secrets" bash "$SECRETS"
ok "... and accepted once .gitignore has it" test -s "$SB/own/secrets/token_pepper" -a "$RC" = 0

fresh; cp "$SB/own/atlas.env" "$SB/work/.env"; run bash "$SECRETS"
ok "neither variable: ./.env and ./secrets/, as before" test -s "$SB/work/secrets/db_url" -a "$RC" = 0
ok "... with the host of ./.env" named "$SB/work/secrets"

PY=python3; "$PY" -c "" 2>/dev/null || PY=python   # Windows has a python3 that only prints a hint
fresh; run ATLAS_ENV_FILE="$SB/own/atlas.env" "$PY" "$ROOT/scripts/render-gateway.py" --out "$SB/own/gateway.yaml"
ok "render-gateway.py reads ATLAS_ENV_FILE" grep -q own.example.com "$SB/own/gateway.yaml"

[ "$fails" = 0 ] && echo "test_settings_dir: ALL PASS" || { echo "test_settings_dir: $fails FAILED"; exit 1; }
