from flask_smorest import abort

from .extensions import db


def paginate(stmt, page, per_page, **meta_extra):
    p = db.paginate(stmt, page=page, per_page=per_page, max_per_page=100, error_out=False)
    meta = {"page": p.page, "per_page": p.per_page, "total": p.total, "pages": p.pages}
    meta.update(meta_extra)
    return {"items": p.items, "meta": meta}


def parse_csv_choice(value, allowed, field):
    if not value:
        return []
    items = [v.strip() for v in value.split(",") if v.strip()]
    bad = [v for v in items if v not in allowed]
    if bad:
        abort(422, message=f"Invalid {field}: {', '.join(bad)}. Allowed: {', '.join(allowed)}.")
    return items


def parse_bbox(value):
    if not value:
        return None
    try:
        minx, miny, maxx, maxy = [float(x) for x in value.split(",")]
    except ValueError:
        abort(422, message="bbox must be 'minx,miny,maxx,maxy' (EPSG:4326).")
    if minx >= maxx or miny >= maxy:
        abort(422, message="bbox min values must be smaller than max values.")
    return minx, miny, maxx, maxy
