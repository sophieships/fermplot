# .github/workflows/publish-images.yml builds and pushes the release images.
PUBLISH_REPO := sophieships/fermplot
PUBLISH_SHA ?=

publish-images:
	@sha="$(PUBLISH_SHA)"; \
	if [ -z "$$sha" ]; then \
		sha="$$(gh api "repos/$(PUBLISH_REPO)/commits/main" --jq .sha)" || { \
			echo "publish-images: cannot read main's head from GitHub; refusing." >&2; \
			exit 1; \
		}; \
	fi; \
	echo "publish-images: dispatching the publish workflow for $$sha"; \
	gh workflow run publish-images.yml -R "$(PUBLISH_REPO)" --ref main -f sha="$$sha"
