# Release images use the same commit for CI, the tag, and every build input.
IMAGE_OWNER ?= sophieships
GIT_REVISION := $(shell git rev-parse --verify HEAD 2>/dev/null)
GIT_SHA := $(shell git rev-parse --short "$(GIT_REVISION)" 2>/dev/null)
# `=` not `?=`: IMAGE_TAG is an environment variable of the compose stack (.env.example),
# so `?=` would publish under whatever tag the local stack last exported.
IMAGE_TAG = sha-$(GIT_SHA)
# `:=` not `?=`: BUILDX_BUILDER is a buildx environment variable, and a shell's
# `default` builder cannot build multi-platform.
BUILDX_BUILDER := fermplot-multiarch
REPO_URL := https://github.com/$(IMAGE_OWNER)/fermplot
BACKEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot/backend
FRONTEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot/frontend
BACKEND_CACHE := ghcr.io/$(IMAGE_OWNER)/fermplot-backend:buildcache
FRONTEND_CACHE := ghcr.io/$(IMAGE_OWNER)/fermplot-frontend:buildcache

publish-images:
	@if [ -z "$(GIT_REVISION)" ] || [ -z "$(GIT_SHA)" ]; then \
		echo "publish-images: cannot resolve HEAD; refusing to publish an image tagged 'sha-'." >&2; \
		exit 1; \
	fi
	@if [ "$(FORCE)" != "1" ]; then \
		if ! dirty="$$(git status --porcelain --untracked-files=normal)"; then \
			echo "publish-images: 'git status' failed, so the tree cannot be verified clean; refusing." >&2; \
			exit 1; \
		fi; \
		if [ -n "$$dirty" ]; then \
			echo "publish-images: refusing to publish from a dirty tree; commit or stash first (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		branch="$$(git rev-parse --abbrev-ref HEAD)"; \
		if [ "$$branch" != "main" ]; then \
			echo "publish-images: refusing to publish from '$$branch'; images ship from main (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		if ! git fetch --quiet origin main; then \
			echo "publish-images: cannot reach origin to check main is current; refusing (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		fetched_sha="$$(git rev-parse --verify FETCH_HEAD)" || { \
			echo "publish-images: could not resolve FETCH_HEAD to compare against origin/main; refusing." >&2; \
			exit 1; \
		}; \
		if [ "$(GIT_REVISION)" != "$$fetched_sha" ]; then \
			echo "publish-images: local main is not at origin/main; images must match merged code (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
	fi
	@sha="$(GIT_REVISION)"; \
	green="$$(gh run list -R "$(IMAGE_OWNER)/fermplot" --workflow ci.yml --branch main \
		--commit "$$sha" --status success --json event \
		--jq '[.[] | select(.event == "push" or .event == "workflow_dispatch")] | length')" || { \
		echo "publish-images: could not read the CI runs for $$sha; refusing." >&2; \
		exit 1; \
	}; \
	if [ "$$green" = "0" ]; then \
		green="$$(gh api "repos/$(IMAGE_OWNER)/fermplot/commits/$$sha/statuses" \
			--jq '[.[] | select(.context == "merge train" and .state == "success" and .creator.login == "github-actions[bot]")] | length')" || { \
			echo "publish-images: could not read the commit statuses of $$sha; refusing." >&2; \
			exit 1; \
		}; \
	fi; \
	if [ "$$green" = "0" ]; then \
		echo "publish-images: $$sha has no green CI run on main and no merge train status. Main coalesces runs, and a train's status is on the last commit it landed; publish a main commit that has one." >&2; \
		exit 1; \
	fi
	@# `docker login` records the registry in config.json even when the secret lives in a
	@# credential store, so this detects "never logged in" without prompting.
	@config="$${DOCKER_CONFIG:-$$HOME/.docker}/config.json"; \
	if [ -e "$$config" ] && [ ! -r "$$config" ]; then \
		echo "publish-images: $$config exists but is not readable, so the ghcr.io login cannot be checked." >&2; \
		exit 1; \
	fi; \
	if ! grep -qs '"ghcr\.io"' "$$config"; then \
		echo "publish-images: no ghcr.io entry in $$config; docker has never logged in to ghcr.io. Run:" >&2; \
		echo "  gh auth refresh -s write:packages,read:packages" >&2; \
		echo "  gh auth token | docker login ghcr.io -u $(IMAGE_OWNER) --password-stdin" >&2; \
		exit 1; \
	fi
	@# Docker Desktop's default `docker` driver refuses multi-platform builds. --bootstrap only
	@# proves the instance starts; the driver assertion catches a same-named builder left
	@# behind with the wrong driver, which otherwise fails deep inside the first build.
	@docker buildx inspect $(BUILDX_BUILDER) >/dev/null 2>&1 || \
		docker buildx create --name $(BUILDX_BUILDER) --driver docker-container >/dev/null
	@docker buildx inspect --bootstrap $(BUILDX_BUILDER) >/dev/null
	@if [ "$$(docker buildx inspect $(BUILDX_BUILDER) | awk '$$1 == "Driver:" { print $$2 }')" != "docker-container" ]; then \
		echo "publish-images: builder '$(BUILDX_BUILDER)' is not a docker-container builder; a multi-platform --push would fail mid-build." >&2; \
		echo "  It exists, so it is never re-created. Remove it and re-run: docker buildx rm $(BUILDX_BUILDER)" >&2; \
		exit 1; \
	fi
	@PUBLISH_TAG="$(IMAGE_TAG)" PUBLISH_REVISION="$(GIT_REVISION)" \
		PUBLISH_BUILDER="$(BUILDX_BUILDER)" PUBLISH_SOURCE="$(REPO_URL)" \
		scripts/ops/publish-images.sh "$(BACKEND_IMAGE)" "$(BACKEND_CACHE)" "$(FRONTEND_IMAGE)" "$(FRONTEND_CACHE)"
	@# :latest moves only after every image exists: pushing it per build left the host pulling
	@# a new backend against the previous frontend when the frontend build failed. :latest is
	@# what production pulls, so nothing that skipped a guard may claim it.
	@if [ "$(FORCE)" = "1" ] || ! dirty="$$(git status --porcelain --untracked-files=normal)" || [ -n "$$dirty" ]; then \
		echo "publish-images: leaving :latest in place. Moving it requires an unforced publish and a verified clean tree." >&2; \
	else \
		for image in $(BACKEND_IMAGE) $(FRONTEND_IMAGE); do \
			docker buildx imagetools create --tag $$image:latest $$image:$(IMAGE_TAG) || { \
				echo "publish-images: $$image:latest did not move, and any image before it in backend, frontend order is already at $(IMAGE_TAG); the deploy host would pull a mismatched set. Re-run, or point the moved tags back at the previous release." >&2; \
				exit 1; \
			}; \
		done; \
	fi
