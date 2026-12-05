#!/usr/bin/env bash
# Pushes the backend and frontend images of one release tag; `make publish-images` runs it
# after its checks (docs/ops/deploy-production.md (c)):
#   PUBLISH_TAG=<tag> PUBLISH_REVISION=<commit> \
#   PUBLISH_BUILDER=<buildx builder> PUBLISH_SOURCE=<repository URL> \
#   publish-images.sh <backend image> <backend cache ref> <frontend image> <frontend cache ref>
# All build contexts and Dockerfiles come from the commit export. A published tag never
# moves: the registry must confirm a tag is missing before the script builds its image.
# Add a --build-arg here for every new ARG in docker/{backend,frontend}/Dockerfile.
# A registry cache export failure is only a buildx WARNING: a twenty-minute publish means
# write access to :buildcache is gone.

set -euo pipefail

: "${PUBLISH_TAG:?}" "${PUBLISH_REVISION:?}" "${PUBLISH_BUILDER:?}"
: "${PUBLISH_SOURCE:?}"

die() {
    echo "publish-images: $*" >&2
    exit 1
}

[ "$#" -eq 4 ] || die "usage: publish-images.sh <backend image> <backend cache ref> <frontend image> <frontend cache ref>"
backend="$1"
backend_cache="$2"
frontend="$3"
frontend_cache="$4"
cd "$(dirname "$0")/../.."

# imagetools reports a tag the registry lacks as "<ref>: not found". Any other failure
# refuses: taking an unreachable registry for a missing tag would push over a release.
published() {
    local answer
    if answer="$(docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$1:$PUBLISH_TAG" 2>&1)"; then
        [[ "$answer" =~ ^sha256:[0-9a-f]{64}$ ]] \
            || die "the registry answered '$answer' for $1:$PUBLISH_TAG, which is not a digest; refusing."
        echo "$answer"
        return
    fi
    case "$answer" in
        *": not found"*) ;;
        *) die "cannot read $1:$PUBLISH_TAG from the registry, so whether it is published is unknown; refusing: $answer" ;;
    esac
}

publish() {
    local image="$1" cache="$2" digest
    shift 2
    digest="$(published "$image")"
    if [ -n "$digest" ]; then
        echo "publish-images: $image:$PUBLISH_TAG is already published as $image@$digest; kept, not rebuilt."
        return
    fi
    docker buildx build --builder "$PUBLISH_BUILDER" --platform linux/arm64,linux/amd64 --target runner \
        --tag "$image:$PUBLISH_TAG" \
        --label "org.opencontainers.image.source=$PUBLISH_SOURCE" \
        --label "org.opencontainers.image.revision=$PUBLISH_REVISION" \
        --cache-from "type=registry,ref=$cache" \
        --cache-to "type=registry,ref=$cache,mode=max" \
        --push "$@"
    digest="$(published "$image")"
    [ -n "$digest" ] || die "pushed $image:$PUBLISH_TAG, but the registry does not have it."
    echo "publish-images: pushed $image:$PUBLISH_TAG as $image@$digest."
}

export_dir="$(mktemp -d)"
trap 'rm -rf -- "${export_dir:?}"' EXIT
git archive --format=tar "$PUBLISH_REVISION" | tar -x -C "$export_dir"

publish "$backend" "$backend_cache" --file "$export_dir/docker/backend/Dockerfile" "$export_dir/backend"
publish "$frontend" "$frontend_cache" --file "$export_dir/docker/frontend/Dockerfile" \
    --build-context "golden=$export_dir/docs/contracts/fixtures/golden" \
    --build-context "nginx-config=$export_dir/docker/frontend" "$export_dir/frontend"
