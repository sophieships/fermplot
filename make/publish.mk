# Release images: `make publish-images` builds and pushes the backend and frontend images.
IMAGE_OWNER ?= sophieships
GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null)
# Spelled out, not piped: a failing `git status` must read as unknown, not clean.
# Under FORCE=1 this parse-time value is the only dirty signal.
GIT_DIRTY := $(shell s="$$(git status --porcelain --untracked-files=normal 2>/dev/null)" || echo unknown; [ -z "$$s" ] || echo dirty)
# `=` not `?=`: IMAGE_TAG is an environment variable of the compose stack (.env.example),
# so `?=` would publish under whatever tag the local stack last exported.
IMAGE_TAG = sha-$(GIT_SHA)$(if $(GIT_DIRTY),-$(GIT_DIRTY))
# `:=` not `?=`: BUILDX_BUILDER is a buildx environment variable, and a shell's
# `default` builder cannot build multi-platform.
BUILDX_BUILDER := fermplot-multiarch
# NEXT_PUBLIC_* values are compiled into the client bundle, so they must be build args (#491).
# .env.publish is sourced in the recipe shell, not `-include`d: an include overrides the
# assignments above it, so a stray IMAGE_TAG line in it would redirect the push.
# PUBLISH_ENV_VARS is the single list; scripts/check-next-public-args.sh checks it against
# the Dockerfile ARGs and .env.publish.example.
PUBLISH_ENV_FILE ?= .env.publish
PUBLISH_ENV_VARS := NEXT_PUBLIC_API_URL NEXT_PUBLIC_AUTH_MODE NEXT_PUBLIC_DOCS_URL
REPO_URL := https://github.com/$(IMAGE_OWNER)/fermplot
BACKEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-backend
FRONTEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-frontend

publish-images:
	@if [ -z "$(GIT_SHA)" ]; then \
		echo "publish-images: cannot resolve HEAD; refusing to publish an image tagged 'sha-'." >&2; \
		exit 1; \
	fi
	@if [ ! -r "./$(PUBLISH_ENV_FILE)" ]; then \
		echo "publish-images: cannot read $(PUBLISH_ENV_FILE), so every NEXT_PUBLIC_* build arg below would be blank and the image would ship the in-app defaults. Run:" >&2; \
		echo "  cp .env.publish.example $(PUBLISH_ENV_FILE)   # then set the production values" >&2; \
		exit 1; \
	fi
	@if LC_ALL=C grep -q "$$(printf '\r')" "./$(PUBLISH_ENV_FILE)"; then \
		echo "publish-images: $(PUBLISH_ENV_FILE) has CRLF line endings, so every value would carry a trailing carriage return. Convert it to LF." >&2; \
		exit 1; \
	fi
	@# unset first so the file, not the calling shell, answers for every name. `|| exit 1`:
	@# the shell returns non-zero from `.` on a syntax error but continues to the next command.
	@unset $(PUBLISH_ENV_VARS); \
	set -a; . "./$(PUBLISH_ENV_FILE)" || exit 1; set +a; \
	for v in $(PUBLISH_ENV_VARS); do \
		eval "value=\$${$$v+set}"; \
		[ "$$value" = set ] || { \
			echo "publish-images: $(PUBLISH_ENV_FILE) has no line for $$v, so the published bundle would compile in whatever the source defaults to. Copy its line from .env.publish.example and decide the value (blank is a decision)." >&2; \
			exit 1; \
		}; \
	done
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
		head_sha="$$(git rev-parse HEAD)" && fetched_sha="$$(git rev-parse FETCH_HEAD)" || { \
			echo "publish-images: could not resolve HEAD or FETCH_HEAD to compare against origin/main; refusing." >&2; \
			exit 1; \
		}; \
		if [ "$$head_sha" != "$$fetched_sha" ]; then \
			echo "publish-images: local main is not at origin/main; images must match merged code (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
	fi
	@# Outside the FORCE block: FORCE=1 exists for a dirty tree, which has no commit to look up.
	@if [ -z "$$(git status --porcelain --untracked-files=normal)" ]; then \
		sha="$$(git rev-parse HEAD)" || exit 1; \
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
		fi; \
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
	@# Sourced again: every recipe line gets a fresh shell. Bare `--build-arg NAME` reads NAME
	@# from the environment and buildx says nothing when it is unset (the ARG default wins).
	@unset $(PUBLISH_ENV_VARS); \
	set -a; . "./$(PUBLISH_ENV_FILE)" || exit 1; set +a; \
	PUBLISH_TAG="$(IMAGE_TAG)" PUBLISH_REVISION="$(GIT_SHA)" PUBLISH_DIRTY="$(GIT_DIRTY)" \
		PUBLISH_BUILDER="$(BUILDX_BUILDER)" PUBLISH_SOURCE="$(REPO_URL)" \
		scripts/ops/publish-images.sh $(BACKEND_IMAGE) $(FRONTEND_IMAGE) \
		$(foreach v,$(PUBLISH_ENV_VARS),--build-arg $(v) )
	@# :latest moves only after every image exists: pushing it per build left the host pulling
	@# a new backend against the previous frontend when the frontend build failed. :latest is
	@# what production pulls, so nothing that skipped a guard may claim it.
	@if [ -n "$(GIT_DIRTY)" ] || [ "$(FORCE)" = "1" ]; then \
		echo "publish-images: pushed $(IMAGE_TAG); deliberately NOT moving :latest, because a forced build, or one whose tree could not be verified clean, must not become what the deploy host pulls." >&2; \
		echo "  To move it anyway, per image: docker buildx imagetools create --tag <image>:latest <image>:$(IMAGE_TAG)" >&2; \
	else \
		for image in $(BACKEND_IMAGE) $(FRONTEND_IMAGE); do \
			docker buildx imagetools create --tag $$image:latest $$image:$(IMAGE_TAG) || { \
				echo "publish-images: $$image:latest did not move, and any image before it in backend, frontend order is already at $(IMAGE_TAG); the deploy host would pull a mismatched set. Re-run, or point the moved tags back at the previous release." >&2; \
				exit 1; \
			}; \
		done; \
	fi
