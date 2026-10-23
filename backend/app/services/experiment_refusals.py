"""The domain refusal raised while preparing an experiment's study matrix."""

from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE


class ExperimentRefused(Refusal):
    """A prepared-study read or freeze was refused."""

    def __init__(self, code: str, kind: RefusalKind = RefusalKind.INVALID) -> None:
        super().__init__(kind, code, headers=NO_STORE)
        self.code = code
