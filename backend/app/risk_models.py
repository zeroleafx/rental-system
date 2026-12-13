"""Compatibility exports; shared schema has one canonical mapping."""
from app.models import Alert, Inspection

__all__ = ["Alert", "Inspection"]
