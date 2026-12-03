"""PDF report for one finished scan: summary, before/after images, change map and a table of the changes.

`render_pdf(data)` is a pure function (plain dict in, PDF bytes out) so it can be tested without the web app;
`scan_report_data(scan)` builds that dict from the database.
"""
import io
import os
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Frame, Image as RLImage, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
NAVY, CYAN, INK, MUTED = colors.HexColor("#02102a"), colors.HexColor("#19d9f2"), colors.HexColor("#0f172a"), colors.HexColor("#64748b")
STATUS = {  # label, hex
    "auto_accepted": ("Auto-accepted", "#10b981"),
    "needs_review": ("Low confidence", "#f59e0b"),
    "confirmed": ("Confirmed", "#06b6d4"),
    "rejected": ("Rejected", "#94a3b8"),
}
MAX_ROWS = 60


def _fmt_area(m2):
    return f"{m2 / 1e6:.3f} sq km" if m2 >= 1e6 else f"{m2 / 1e4:.2f} ha" if m2 >= 1e4 else f"{m2:,.0f} sq m"


def _jpeg(img, max_side=1400):
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    buf.seek(0)
    return buf, img.size


def _rl_image(img, width):
    buf, (w, h) = _jpeg(img)
    return RLImage(buf, width=width, height=width * h / w)


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _change_map(img, bounds, changes):
    """The 'after' image with every change outlined and numbered (numbers match the table)."""
    base = img.convert("RGBA")
    w, h = base.size
    minx, miny, maxx, maxy = bounds
    px = lambda x, y: ((x - minx) / (maxx - minx) * w, (maxy - y) / (maxy - miny) * h)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = _font(max(14, w // 55))
    for n, c in enumerate(changes, 1):
        col = tuple(int(STATUS[c["status"]][1][i:i + 2], 16) for i in (1, 3, 5))
        pts = [px(x, y) for x, y in c["ring"]]
        d.polygon(pts, fill=col + (70,), outline=col + (255,))
        d.line(pts + [pts[0]], fill=col + (255,), width=max(2, w // 400))
    out = Image.alpha_composite(base, layer)
    d = ImageDraw.Draw(out)
    r = max(9, w // 90)
    for n, c in enumerate(changes, 1):
        cx, cy = px(*c["centroid"])
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(2, 16, 42, 235), outline=(255, 255, 255, 255), width=2)
        d.text((cx, cy), str(n), fill=(255, 255, 255, 255), font=font, anchor="mm")
    return out.convert("RGB")


def render_pdf(data):
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=INK, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=13, textColor=NAVY, spaceBefore=12, spaceAfter=5)
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10.5, textColor=MUTED)
    cap = ParagraphStyle("cap", parent=small, alignment=1, spaceBefore=2)

    changes = [c for c in data["changes"] if c["status"] != "rejected"]
    n_rejected = len(data["changes"]) - len(changes)
    counts = {k: sum(1 for c in changes if c["status"] == k) for k in ("auto_accepted", "needs_review", "confirmed")}
    total_m2 = sum(c["area_m2"] for c in changes)
    mean_conf = sum(c["confidence"] for c in changes) / len(changes) if changes else 0

    story = [Paragraph("Change Detection Report", h1),
             Paragraph(f"{data['region']} · {data['before_date']} to {data['after_date']}", ParagraphStyle("sub", parent=body, fontSize=11.5, textColor=MUTED, spaceAfter=6))]
    if data.get("simulated"):
        story.append(Table([[Paragraph("<b>Simulated detections.</b> These results come from the placeholder model, not from the trained model. "
                                       "Do not use them for decisions.", ParagraphStyle("warn", parent=body, textColor=colors.HexColor("#92400e")))]],
                           colWidths=[180 * mm], style=TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef3c7")), ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#f59e0b")),
                                                                    ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)])))
        story.append(Spacer(1, 6))

    # key numbers
    def stat(label, value):
        return [Paragraph(f"<font size=17 color='#02102a'><b>{value}</b></font>", body), Paragraph(label, small)]
    cards = Table([[stat("changes detected", len(changes)), stat("total changed area", _fmt_area(total_m2)),
                    stat("average confidence", f"{mean_conf * 100:.0f}%"), stat("low confidence", counts["needs_review"])]],
                  colWidths=[45 * mm] * 4,
                  style=TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e1")), ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#e2e8f0")),
                                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")), ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8), ("LEFTPADDING", (0, 0), (-1, -1), 9)]))
    story += [cards, Paragraph("Region and imagery", h2)]

    minx, miny, maxx, maxy = data["bounds"]
    rows = [["Region", f"{data['region']}" + (f" ({data['area_km2']:.1f} sq km)" if data.get("area_km2") else "")],
            ["Bounding box (lon/lat)", f"{minx:.4f}, {miny:.4f}  to  {maxx:.4f}, {maxy:.4f}"],
            ["Before image", f"{data['before_date']}" + (f" · cloud {data['before_cloud']:.0f}%" if data.get("before_cloud") is not None else "")],
            ["After image", f"{data['after_date']}" + (f" · cloud {data['after_cloud']:.0f}%" if data.get("after_cloud") is not None else "")],
            ["Imagery source", data.get("source", "-")], ["Model", data.get("model_version") or "-"],
            ["Analysis ID / generated", f"#{data['scan_id']} · {data['generated_at']}"]]
    story.append(Table([[Paragraph(f"<font color='#64748b'>{k}</font>", body), Paragraph(v, body)] for k, v in rows], colWidths=[48 * mm, 132 * mm],
                       style=TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#e2e8f0")), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 0)])))

    if data.get("before_img") is not None and data.get("after_img") is not None:
        story.append(Paragraph("Before and after", h2))
        pair = Table([[_rl_image(data["before_img"], 87 * mm), _rl_image(data["after_img"], 87 * mm)],
                      [Paragraph(f"Before · {data['before_date']}", cap), Paragraph(f"After · {data['after_date']}", cap)]], colWidths=[90 * mm, 90 * mm],
                     style=TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        story.append(pair)
        story.append(KeepTogether([Paragraph("Detected changes", h2), _rl_image(_change_map(data["after_img"], data["bounds"], changes), 180 * mm),
                                   Paragraph("Outlines are coloured by status. Numbers match the table below.", cap)]))
    else:
        story.append(Paragraph("The image files for this analysis are not available, so the picture sections are left out.", small))

    story.append(Paragraph("Changes", h2))
    if not changes:
        story.append(Paragraph("No changes were detected in this period.", body))
    else:
        head = ["#", "Status", "Area", "Confidence", "Location (lat, lon)"]
        trs = [head]
        for n, c in enumerate(changes[:MAX_ROWS], 1):
            lab, hexcol = STATUS[c["status"]]
            trs.append([str(n), Paragraph(f"<font color='{hexcol}'>●</font> {lab}", body), _fmt_area(c["area_m2"]), f"{c['confidence'] * 100:.0f}%",
                        f"{c['centroid'][1]:.5f}, {c['centroid'][0]:.5f}"])
        story.append(Table(trs, colWidths=[12 * mm, 44 * mm, 32 * mm, 28 * mm, 64 * mm], repeatRows=1,
                           style=TableStyle([("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                                             ("FONTSIZE", (0, 0), (-1, -1), 9), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
                                             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])))
        notes = []
        if len(changes) > MAX_ROWS:
            notes.append(f"{len(changes) - MAX_ROWS} smaller changes are not listed.")
        if n_rejected:
            notes.append(f"{n_rejected} detections were rejected by users and are excluded.")
        if notes:
            story.append(Paragraph(" ".join(notes), small))
    story += [Spacer(1, 10), Paragraph("Confidence is the model's own estimate. Items marked “Low confidence” have not been checked by a person yet.", small)]

    def page(canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 22 * mm, w, 22 * mm, stroke=0, fill=1)
        canvas.setFillColor(CYAN)
        canvas.rect(0, h - 22.8 * mm, w, 0.8 * mm, stroke=0, fill=1)
        try:
            canvas.drawImage(os.path.join(ASSETS, "logo-mark.png"), 15 * mm, h - 19.5 * mm, 16 * mm, 16 * mm, mask="auto")
        except Exception:  # noqa: BLE001 - a missing logo must never break a report
            pass
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 15)
        canvas.drawString(34 * mm, h - 12.5 * mm, "Earth")
        x = 34 * mm + canvas.stringWidth("Earth", "Helvetica-Bold", 15)
        canvas.setFillColor(CYAN)
        canvas.drawString(x, h - 12.5 * mm, "Signal")
        canvas.setFillColor(colors.HexColor("#9fb3c8"))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(34 * mm, h - 17 * mm, "Decoding Earth. Protecting Tomorrow.")
        canvas.setFont("Helvetica", 8.5)
        canvas.drawRightString(w - 15 * mm, h - 12.5 * mm, "Change Detection Report")
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(15 * mm, 9 * mm, f"EarthSignal · {data['region']} · analysis #{data['scan_id']}")
        canvas.drawRightString(w - 15 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"EarthSignal report - {data['region']}", author="EarthSignal")
    doc.addPageTemplates([PageTemplate(id="p", frames=[Frame(15 * mm, 15 * mm, 180 * mm, 297 * mm - 15 * mm - 30 * mm, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=page)])
    doc.build(story)
    return buf.getvalue()


def scan_report_data(scan):
    """Collect everything the PDF needs for one scan (database + stored images)."""
    from sqlalchemy import select

    from ..extensions import db
    from ..geo_types import decode
    from ..models import Change
    from .scans import ScanRegistrationError, resolve_image

    rows = db.session.scalars(select(Change).where(Change.scan_id == scan.id).order_by(Change.area_m2.desc())).all()
    changes = []
    for c in rows:
        poly = decode(c.geometry)
        changes.append({"id": c.id, "status": c.status, "area_m2": c.area_m2, "confidence": c.confidence,
                        "ring": list(poly.exterior.coords), "centroid": (poly.centroid.x, poly.centroid.y)})

    def load(rel):
        try:
            return Image.open(resolve_image(rel)).convert("RGB")
        except (OSError, ScanRegistrationError):
            return None

    def cloud(tiles):
        v = (tiles or {}).get("cloud_cover")
        return float(v) if isinstance(v, (int, float)) else None

    return {
        "scan_id": scan.id, "region": scan.area.name, "area_km2": scan.area.area_km2, "bounds": list(scan.bounds),
        "before_date": scan.before_date.isoformat(), "after_date": scan.after_date.isoformat(),
        "before_cloud": cloud(scan.before_tiles), "after_cloud": cloud(scan.after_tiles),
        "source": {"planetary": "Sentinel-2 L2A (Microsoft Planetary Computer)", "placeholder": "Placeholder imagery (offline)", "manual": "Images supplied manually"}.get(scan.source, scan.source),
        "model_version": scan.model_version, "simulated": scan.is_simulated,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "before_img": load(scan.before_image_path), "after_img": load(scan.after_image_path), "changes": changes,
    }
