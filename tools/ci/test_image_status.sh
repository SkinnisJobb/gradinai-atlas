#!/usr/bin/env bash
# test_image_status.sh: scripts/image-status.sh against a fake `docker` on PATH. No Docker needed.
# The install smoke's `upgrade` job runs the script on real released images.
#
#   bash tools/ci/test_image_status.sh
#
# Exit 0 when every case passes, 1 otherwise.
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
SB=$(mktemp -d "${TMPDIR:-/tmp}/image-status-test.XXXXXX")
trap 'rm -rf "$SB"' EXIT
fails=0
A=sha256:$(printf 'a%.0s' {1..64}) B=sha256:$(printf 'b%.0s' {1..64})

# containers: "<id> <service>|<oneoff>|<state>|<image id>|<ref>"; images: "<image id> <RepoDigests>"
cat > "$SB/docker" <<'SH'
#!/usr/bin/env bash
case "$*" in
    compose*" config --services") cat "$D/active" ;;
    compose*" config") cat "$D/config" ;;
    compose*" ps -a -q") cut -d' ' -f1 "$D/containers" ;;
    "image inspect"*) grep "^${*: -1} " "$D/images" | cut -d' ' -f2- | sed 's/$/ /' ;;
    inspect*) grep "^${*: -1} " "$D/containers" | cut -d' ' -f2- ;;
    *) echo "fake docker: $*" >&2; exit 9 ;;
esac
SH
chmod +x "$SB/docker"

config() {  # config <api image>: two services, in compose's canonical form
    printf '%s\n' 'name: atlas' 'services:' '  atlas-api:' '    environment:' '      image: not-this-one' \
        "    image: $1" '    networks:' '      data: null' '  atlas-tls:' "    image: ghcr.io/x/tls:v1@$B" \
        'volumes:' '  image:' '    image: nor-this' > "$SB/config"
}
case_() {  # case_ <label> <want exit> <want line regex>
    out=$(cd "$SB" && D="$SB" PATH="$SB:$PATH" bash "$ROOT/scripts/image-status.sh" -f x.yml 2>&1); rc=$?
    if [ "$rc" = "$2" ] && grep -qE "$3" <<< "$out"; then echo "[PASS] $1"
    else echo "[FAIL] $1: exit $rc (want $2)"; printf '%s\n' "$out"; fails=$((fails + 1)); fi
}
good() {
    config "ghcr.io/x/api:v1@$A"
    printf 'atlas-api\natlas-tls\n' > "$SB/active"
    printf '%s\n' "c1 atlas-api|False|running|i1|ghcr.io/x/api:v1@$A" "c2 atlas-tls|False|running|i2|ghcr.io/x/tls:v1@$B" > "$SB/containers"
    printf '%s\n' "i1 ghcr.io/x/api@$A" "i2 ghcr.io/x/tls@$B" > "$SB/images"
}

good; case_ "every container on its pinned digest" 0 "^ok +atlas-api +running"
good; sed -i "s/^i1 .*/i1 ghcr.io\/x\/api@$B/" "$SB/images"
case_ "the right tag on another digest differs" 1 "^DIFFERS +atlas-api"
good; config "ghcr.io/x/api:v2@$B"; case_ "new pins, old container: differs" 1 "^DIFFERS +atlas-api .*pinned ghcr.io/x/api:v2"
good; sed -i 's/^i1 .*/i1 /' "$SB/images"; case_ "an image with no digest (built here) differs" 1 "^DIFFERS +atlas-api"
good; config "atlas-api"; case_ "a service with no digest in the configuration" 1 "^UNPINNED +atlas-api"
good; sed -i '/^c2/d' "$SB/containers"; case_ "a service with no container" 1 "^MISSING +atlas-tls"
good; echo "c3 atlas-api|True|exited|i9|other" >> "$SB/containers"; case_ "a one-off container is not judged" 0 "^ok +atlas-tls"
good; rm "$SB/config"; case_ "docker compose fails" 2 "docker compose failed"

[ "$fails" = 0 ] && echo "test_image_status: ALL PASS" || { echo "test_image_status: $fails FAILED"; exit 1; }
