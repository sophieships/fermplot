#!/usr/bin/env bash
set -euo pipefail

box="fermplot-clean-clone-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-$$}"
dind_image="docker:29.1-dind@sha256:3a33fc81fa4d38360f490f5b900e9846f725db45bb1d9b1fe02d849bd42a5cf2"
playwright_image="mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579"
compose=(docker compose -f docker-compose.base.yml -f docker-compose.dev.yml)

in_clone() {
  docker exec --workdir /root/fermplot "$box" "$@"
}

cleanup() {
  docker rm --force --volumes "$box" >/dev/null 2>&1 || true
}

show_logs() {
  in_clone "${compose[@]}" ps --all || true
  in_clone "${compose[@]}" logs --no-color --tail 200 || true
}

trap cleanup EXIT

# --privileged is what a nested Docker daemon needs on a runc-only host. The box gets no
# bind mount, no host socket and no host environment; see the workflow for what this
# does not isolate.
docker run --detach --privileged --name "$box" "$dind_image" >/dev/null
for _ in $(seq 60); do
  docker exec "$box" docker info >/dev/null 2>&1 && break
  sleep 2
done
docker exec "$box" docker info --format 'Fresh daemon {{.ServerVersion}}: {{.Images}} images'

docker exec "$box" mkdir /root/fermplot
git archive --format=tar HEAD | docker exec --interactive "$box" tar -x -C /root/fermplot
in_clone sh -c 'ls -A; test ! -e .env'

if ! in_clone "${compose[@]}" up -d --build; then
  show_logs
  exit 1
fi

if ! in_clone docker run --rm \
  --network container:fermplot-frontend \
  --volume /root/fermplot/.github/clean-clone:/check:ro \
  "$playwright_image" \
  sh -c 'cd /tmp && npm install --no-save --no-audit --no-fund --loglevel=error playwright-core@1.65.1 && cp /check/draws-a-page.cjs . && node draws-a-page.cjs'; then
  show_logs
  exit 1
fi
