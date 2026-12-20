"""Проверка геометрии STL и операции редактора. Пакет не зависит от Django: байты на входе, отчёт или байты на выходе."""

from .analysis import GeometryError, Report, GeometryWarning, analyze, passed_checks, warning_text
from .operations import CUTTER_IS_BASE, OperationError, place_component, place_model

__all__ = [
    "GeometryError",
    "Report",
    "GeometryWarning",
    "analyze",
    "passed_checks",
    "warning_text",
    "CUTTER_IS_BASE",
    "OperationError",
    "place_component",
    "place_model",
]
