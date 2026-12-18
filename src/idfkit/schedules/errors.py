"""Exceptions raised by schedule evaluation.

They live in their own module so the type-specific evaluators (``file``, ``week`` ...) can raise
them without importing [evaluate][idfkit.schedules.evaluate], which imports those evaluators. They
are re-exported from ``idfkit.schedules`` and ``idfkit.schedules.evaluate``.
"""

from __future__ import annotations

__all__ = [
    "MalformedScheduleError",
    "ScheduleEvaluationError",
    "ScheduleReferenceError",
    "UnsupportedScheduleType",
]


class ScheduleEvaluationError(Exception):
    """Base exception for schedule evaluation errors."""


class UnsupportedScheduleType(ScheduleEvaluationError):
    """Raised when a schedule type is not supported."""


class ScheduleReferenceError(ScheduleEvaluationError):
    """Raised when a referenced schedule cannot be found."""


class MalformedScheduleError(ScheduleEvaluationError):
    """Raised when a schedule has invalid syntax or data that EnergyPlus would refuse."""
