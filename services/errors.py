"""Custom exceptions for Project Nexus AI."""


class NexusError(Exception):
    """Base application error."""


class PermissionDenied(NexusError):
    """Raised when an actor lacks permission for an action or project."""


class ValidationError(NexusError):
    """Raised on invalid input, schema, or constraint violation."""


class NotFound(NexusError):
    """Raised when a requested record does not exist."""


class ConflictError(NexusError):
    """Raised on duplicate or conflicting record state."""


class InvalidTransition(NexusError):
    """Raised on disallowed project or task state transition."""


class DatabaseUnavailable(NexusError):
    """Raised when the configured database cannot be reached."""
