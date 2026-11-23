#!/usr/bin/env bash
# Pushes the backend and frontend images of one release tag; `make publish-images` runs it
# after its checks (docs/ops/deploy-production.md (c)):
#   PUBLISH_TAG=<tag> PUBLISH_REVISION=<commit> PUBLISH_DIRTY=[dirty|unknown] \
#   PUBLISH_BUILDER=<buildx builder> PUBLISH_SOURCE=<repository URL> \
#   publish-images.sh <backend image> <frontend image> [--build-arg NAME ...]
# A published tag never moves: an image whose tag the registry has is kept, a missing one
# is built and pushed, and each prints its digest. It refuses when the registry gives any
# other answer, and when the tag of a tree that is not clean already exists. The frontend's
# bare --build-arg NAME flags read NAME from the environment, which the caller sets from
# .env.publish alone.
# Add a --build-arg here for every new ARG in docker/{backend,frontend}/Dockerfile that is
# not a NEXT_PUBLIC_* name. A registry cache export failure is only a buildx WARNING: a
# twenty-minute publish means write access to :buildcache is gone.

set -euo pipefail

: "${PUBLISH_TAG:?}" "${PUBLISH_REVISION:?}" "${PUBLISH_DIRTY?}" "${PUBLISH_BUILDER:?}"
: "${PUBLISH_SOURCE:?}"

die() {
    echo "publish-images: $*" >&2
    exit 1
}

[ "$#" -ge 2 ] || die "usage: publish-images.sh <backend image> <frontend image> [--build-arg NAME ...]"
backend="$1"
frontend="$2"
shift 2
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
    local image="$1" digest
    shift
    digest="$(published "$image")"
    if [ -n "$digest" ] && [ -n "$PUBLISH_DIRTY" ]; then
        die "$image:$PUBLISH_TAG is already published, and a tree that is not clean may build something else under that tag. Commit, then publish the commit."
    fi
    if [ -n "$digest" ]; then
        echo "publish-images: $image:$PUBLISH_TAG is already published as $image@$digest; kept, not rebuilt."
        return
    fi
    docker buildx build --builder "$PUBLISH_BUILDER" --platform linux/arm64,linux/amd64 --target runner \
        --tag "$image:$PUBLISH_TAG" \
        --label "org.opencontainers.image.source=$PUBLISH_SOURCE" \
        --label "org.opencontainers.image.revision=$PUBLISH_REVISION" \
        --cache-from "type=registry,ref=$image:buildcache" \
        --cache-to "type=registry,ref=$image:buildcache,mode=max" \
        --push "$@"
    digest="$(published "$image")"
    [ -n "$digest" ] || die "pushed $image:$PUBLISH_TAG, but the registry does not have it."
    echo "publish-images: pushed $image:$PUBLISH_TAG as $image@$digest."
}

publish "$backend" --file docker/backend/Dockerfile ./backend
publish "$frontend" --file docker/frontend/Dockerfile \
    --build-context golden=docs/contracts/fixtures/golden "$@" ./frontend
