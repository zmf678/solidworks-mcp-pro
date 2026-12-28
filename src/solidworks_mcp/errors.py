"""Error types surfaced to the agent."""


class SolidWorksError(RuntimeError):
    """A readable, agent-facing failure from a SolidWorks operation.

    Raised instead of letting raw COM errors / stack traces escape, so the
    agent receives a structured message it can act on in the correction loop.
    """


class OperationError(SolidWorksError):
    """Machine-readable diagnostics alongside the stable error string."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str,
        target: str = "",
        side_effects: bool | None = None,
        retry_safe: bool = False,
        **detail: object,
    ):
        super().__init__(message)
        self.details = dict(
            code=code, stage=stage, target=target, side_effects=side_effects, retry_safe=retry_safe, **detail
        )
