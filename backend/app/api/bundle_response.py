"""FileResponse subclass that always unlinks prepared export archives after delivery."""

from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send


def register_prepared_bundle(request: Request, path: Path) -> None:
    """Attach a prepared archive path to request state so refusal-before-send unlinks it."""
    paths: list[Path] | None = getattr(request.state, "prepared_bundle_paths", None)
    if paths is None:
        paths = []
        request.state.prepared_bundle_paths = paths
    paths.append(path)


class PreparedBundleResponse(FileResponse):
    """Release a private artifact even when delivery is cancelled before the first byte."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope = {
            **scope,
            "extensions": {
                key: value
                for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            },
        }
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)  # noqa: ASYNC240 - one local unlink
