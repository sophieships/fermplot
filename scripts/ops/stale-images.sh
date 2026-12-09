#!/usr/bin/env bash

env_value() {
    awk -F= -v key="$1" '$1 == key { value = substr($0, length(key) + 2) } END { print value }' "${2:-$FERMPLOT_ENV_FILE}"
}

fermplot_images() {
    TZ=UTC0 docker image ls --no-trunc --digests --format '{{.Repository}} {{.Tag}} {{.ID}} {{.Digest}} {{.CreatedAt}}' \
        | awk '$1 ~ /^ghcr[.]io\/sophieships\/fermplot(\/|-)(backend|frontend)$/' \
        | LC_ALL=C sort -k5,6r -k2,2
}

container_images() {
    local ids
    ids="$(docker ps -aq)" || return
    if [ -n "$ids" ]; then
        # The configured tag can move while the container still uses its original image ID.
        printf '%s\n' "$ids" | xargs docker container inspect --format 'container {{.Config.Image}} {{.Image}}'
    fi
}

slot_image_refs() {
    local file tag live_root=""
    for file in .env.prod .env.next; do
        if [ -f "$file" ]; then
            tag="$(env_value IMAGE_TAG "$file")" || return
            [ -z "$tag" ] || printf 'tag %s\n' "$tag"
        fi
    done
    if [ -f .env.prod ]; then
        live_root="$(env_value FERMPLOT_DATA_ROOT .env.prod)" || return
    fi
    live_root="${live_root:-/srv/fermplot}"
    if [ -d "$live_root/prev" ]; then
        find "$live_root/prev" -mindepth 2 -maxdepth 2 \( -name image-tag -o -name image-digests \) \
            -exec awk '
                FILENAME ~ /\/image-tag$/ && NF { print "tag", $1 }
                FILENAME ~ /\/image-digests$/ {
                    count = split($0, digests, ",")
                    for (i = 1; i <= count; i++) print "digest", digests[i]
                }
            ' {} +
    fi
}

stale_images() {
    local images containers slots
    images="$(fermplot_images)" || return
    [ -n "$images" ] || return 0
    containers="$(container_images)" || return
    slots="$(slot_image_refs)" || return

    {
        printf '%s\n' "$containers" "$slots"
        tr , '\n' <<< "${FERMPLOT_ROLLBACK_IMAGE_DIGESTS:-}" | awk 'NF { print "digest", $1 }'
        printf '%s\n' "$images"
    } | awk '
        $1 == "container" { used_ref[$2] = used_id[$3] = 1; next }
        $1 == "tag" { kept_tag[$2] = 1; next }
        $1 == "digest" { kept_digest[$2] = 1; next }
        NF {
            if (($1 "@" $4) in kept_digest) used_id[$3] = 1
            if ($2 == "<none>") next
            if (!($2 in rank)) rank[$2] = ++releases
            if (rank[$2] > 2 && !($2 in kept_tag)) {
                ref = $1 ":" $2
                candidates[ref] = $3
            }
        }
        END {
            for (ref in candidates)
                if (!(ref in used_ref) && !(candidates[ref] in used_id)) print ref
        }
    ' | LC_ALL=C sort
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    set -euo pipefail
    cd "${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
    stale_images
fi
