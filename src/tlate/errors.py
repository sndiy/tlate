"""Exception hierarchy and process exit codes.

Exit codes (stable contract, documented in docs/architecture.md):
    0  OK
    1  check failed (qa found errors, verify detected a changed file)
    2  usage error (bad arguments)
    3  input error (missing file, unsupported or malformed format)
    4  safety refusal (would overwrite, source changed, encrypted/DRM input, resource limit exceeded)
    5  optional dependency missing
    6  validation error (missing translations, broken protect tokens)
    7  budget exceeded (--budget-tokens refused without trimming)
"""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    FAILED = 1
    USAGE = 2
    INPUT = 3
    SAFETY = 4
    DEPENDENCY = 5
    VALIDATION = 6
    BUDGET = 7


class TlateError(Exception):
    exit_code: ExitCode = ExitCode.FAILED


class UsageError(TlateError):
    exit_code = ExitCode.USAGE


class InputError(TlateError):
    exit_code = ExitCode.INPUT


class UnsupportedFormatError(InputError):
    pass


class SafetyError(TlateError):
    exit_code = ExitCode.SAFETY


class OverwriteRefusedError(SafetyError):
    pass


class EncryptedInputError(SafetyError):
    pass


class ResourceLimitError(SafetyError):
    pass


class DependencyMissingError(TlateError):
    exit_code = ExitCode.DEPENDENCY


class ValidationError(TlateError):
    exit_code = ExitCode.VALIDATION


class BudgetExceededError(TlateError):
    exit_code = ExitCode.BUDGET
