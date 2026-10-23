"""The domain refusal raised while preparing an experiment's study matrix."""


class ExperimentRefused(Exception):
    """A prepared-study read or freeze was refused."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
