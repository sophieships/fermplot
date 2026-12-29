"""FileResponse subclass that always unlinks prepared export archives after delivery."""

from pathlib import Path

from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send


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
