"""Exception types. Each maps to a distinct CLI exit code."""


class VaultError(Exception):
    """Base class for vault errors (exit code 2)."""

    exit_code = 2


class CatalogueError(VaultError):
    """The catalogue is malformed or violates the source policy."""

    exit_code = 2


class IntegrityError(VaultError):
    """A catalogued source no longer matches its recorded size or SHA-256 (exit code 3)."""

    exit_code = 3


class RestrictedError(VaultError):
    """Body text was requested from a record with fulltext_allowed false (exit code 4)."""

    exit_code = 4


class ExtractionError(VaultError):
    """A file could not be parsed by the matching extractor."""

    exit_code = 2
