"""Storage helpers that let the same models run on SQLite (zero-install dev) or PostgreSQL/PostGIS.

* DATABASE_URL starting with ``postgres`` -> real PostGIS geometry columns.
* anything else (default: SQLite file)     -> geometries stored as WKT text.
The choice is made once at import time from the DATABASE_URL environment variable.
"""
import os
from datetime import timezone

from shapely import wkt
from shapely import to_wkt
from sqlalchemy import DateTime, Text
from sqlalchemy.types import TypeDecorator

DB_IS_POSTGRES = os.getenv("DATABASE_URL", "").startswith("postgres")

if DB_IS_POSTGRES:
    from geoalchemy2 import Geometry
    from geoalchemy2.shape import from_shape, to_shape


def geometry_column(kind: str):
    return Geometry(kind, srid=4326, spatial_index=False) if DB_IS_POSTGRES else Text()


def encode(geom):
    """shapely geometry -> value to store."""
    return from_shape(geom, srid=4326) if DB_IS_POSTGRES else to_wkt(geom, rounding_precision=9, trim=True)


def decode(value):
    """stored value -> shapely geometry."""
    if isinstance(value, str):
        return wkt.loads(value)
    return to_shape(value)


class UTCDateTime(TypeDecorator):
    """Always timezone-aware UTC (SQLite drops tzinfo)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            return value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
