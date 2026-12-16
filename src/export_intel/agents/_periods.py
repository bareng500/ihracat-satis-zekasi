"""Ajanların karşılaştırma dönemlerini hesaplamak için tarih yardımcıları."""

from __future__ import annotations

from datetime import date, timedelta

from export_intel.schemas import AnalysisParams


def shift_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:  # 29 Şubat
        return value.replace(year=value.year + years, day=28)


def previous_period(params: AnalysisParams) -> tuple[date, date]:
    """Analiz dönemiyle aynı uzunluktaki bir önceki dönem."""
    length = (params.end_date - params.start_date).days + 1
    previous_end = params.start_date - timedelta(days=1)
    return previous_end - timedelta(days=length - 1), previous_end


def same_period_last_year(params: AnalysisParams) -> tuple[date, date]:
    return shift_years(params.start_date, -1), shift_years(params.end_date, -1)


def comparison_context(params: AnalysisParams) -> str:
    prev_start, prev_end = previous_period(params)
    ly_start, ly_end = same_period_last_year(params)
    return (
        f"- Önceki eşdeğer dönem: {prev_start.isoformat()} → {prev_end.isoformat()}\n"
        f"- Geçen yılın aynı dönemi: {ly_start.isoformat()} → {ly_end.isoformat()}"
    )
