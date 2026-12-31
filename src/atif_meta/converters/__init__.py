"""Offline trajectory converters to ATIF v2.0 (.atif.jsonl)."""

from .gecx import DEFAULT_GECX_FIELD_MAP, GecxSchemaError, convert_gecx_file

__all__ = ["DEFAULT_GECX_FIELD_MAP", "GecxSchemaError", "convert_gecx_file"]
