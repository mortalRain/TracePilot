class NotFound(Exception):
    """Requested resource is unavailable in the TracePilot scope."""


class IdempotencyConflict(Exception):
    """An existing key refers to a different request."""


class LeaseLost(Exception):
    """This execution no longer holds a valid database lease."""


class TelemetryUnavailable(Exception):
    """The requested read-only adapter is not implemented."""
