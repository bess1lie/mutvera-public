"""Proofix error hierarchy."""


class ProofixError(Exception):
    """Base class for all proofix errors with actionable messages."""


class ScopeError(ProofixError):
    """The scope file is invalid or unsafe."""


class ProjectCopyError(ProofixError):
    """The authorized project could not be copied safely."""


class RunnerError(ProofixError):
    """The fixed runner could not start or complete its workflow."""


class RunnerCancelled(ProofixError):
    """The fixed runner stopped because a cancellation was requested.

    Not a failure: the managed subprocess group was terminated on purpose.
    Callers must not classify this as a timeout or as a generic error.
    """


class ExperimentError(ProofixError):
    """Experiment workspace, submission or harness failure."""
