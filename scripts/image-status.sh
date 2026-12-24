#!/usr/bin/env bash
# image-status.sh: do the running containers run the images the configuration pins?
#
# For an install that runs released images (deploy/oss/release.yml). Run from deploy/oss/, with
# the options every other `docker compose` command of the install takes:
#
#   ../../scripts/image-status.sh [-f FILE]... [--env-file FILE]...
#
# Every container of the install is compared with the image its service has in the rendered
# compose configuration, by DIGEST: the digest pinned there (the ATLAS_IMAGE_* lines) must be one
# the container's own image was pulled by. A tag is never enough. One line per service:
#
#   ok        the container's image has the pinned digest
#   DIFFERS   it runs another image: the pins changed and `up -d` has not run since, or the
#             service was built here
#   UNPINNED  the configuration names no digest for it (release.yml is not in use)
#   MISSING   a service of the active profiles has no container
#
# It reads and changes nothing else. Health is another question: `docker compose ps -a`.
# Exit 0 when every line is ok, 1 when one is not, 2 when docker compose cannot answer.

set -euo pipefail

case "${1:-}" in -h|--help) sed -n '2,22p' "$0"; exit 0 ;; esac
command -v docker >/dev/null || { echo "image-status: docker is not on PATH" >&2; exit 2; }
DC=(docker compose "$@")

# Every profile, so that a container of an optional service is compared too.
config=$("${DC[@]}" --profile '*' config) && active=$("${DC[@]}" config --services) \
    && containers=$("${DC[@]}" --profile '*' ps -a -q) \
    || { echo "image-status: docker compose failed (its message is above)" >&2; exit 2; }

# `docker compose config` prints one canonical form: services at two spaces, their keys at four.
pins=$(awk '
    /^[^ #]/          { inside = ($1 == "services:") }
    inside && /^  [^ ]/ { name = $1; sub(/:$/, "", name) }
    inside && /^    image: / { print name, $2 }' <<< "$config")

rc=0
seen=" "
row() { printf '%-9s %-16s %-9s %s\n' "$@"; }
for cid in $containers; do
    IFS='|' read -r svc oneoff state image ref < <(docker inspect -f \
        '{{index .Config.Labels "com.docker.compose.service"}}|{{index .Config.Labels "com.docker.compose.oneoff"}}|{{.State.Status}}|{{.Image}}|{{.Config.Image}}' "$cid")
    [ "$oneoff" != True ] || continue
    seen+="$svc "
    pin=$(awk -v s="$svc" '$1 == s { print $2 }' <<< "$pins")
    digest=${pin##*@}
    if [ "$digest" = "$pin" ]; then row UNPINNED "$svc" "$state" "runs $ref"; rc=1; continue; fi
    has=$(docker image inspect -f '{{range .RepoDigests}}{{.}} {{end}}' "$image" 2>/dev/null || true)
    case " $has" in
        *"@$digest "*) row ok "$svc" "$state" "$pin" ;;
        *) row DIFFERS "$svc" "$state" "pinned $pin, runs $ref"; rc=1 ;;
    esac
done
for svc in $active; do
    case "$seen" in *" $svc "*) ;; *) row MISSING "$svc" - "no container"; rc=1 ;; esac
done
exit "$rc"
