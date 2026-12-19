"""Проверка геометрии STL. Пакет не зависит от Django: байты на входе, отчёт на выходе."""

from .analysis import GeometryError, Report, GeometryWarning, analyze, passed_checks, warning_text

__all__ = ["GeometryError", "Report", "GeometryWarning", "analyze", "passed_checks", "warning_text"]
