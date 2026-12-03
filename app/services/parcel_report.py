"""PDF table of farms (parcels) for insurers. English labels only: reportlab's built-in fonts have no Arabic shaping."""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

TRIAGE_COLOR = {"green": "#22c55e", "yellow": "#eab308", "red": "#ef4444"}
TRIAGE_TEXT = {"green": "No review needed", "yellow": "Spot check", "red": "Needs review"}


def _pct(v):
    return "—" if v is None else f"{round(v * 100)}%"


def build_pdf(summary, parcels_fc):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"EarthSignal parcels {summary.get('analysis_id')}")
    st = getSampleStyleSheet()
    periods = summary.get("periods") or {}
    story = [Paragraph("EarthSignal — farm change report", st["Title"]),
             Paragraph(f"Analysis {summary.get('analysis_id')} · {summary.get('aoi_id') or ''}<br/>"
                       f"Before: {periods.get('before')} &nbsp; After: {periods.get('after')}<br/>"
                       f"Model: {(summary.get('model') or {}).get('version')}", st["Normal"])]
    if summary.get("synthetic_demo"):
        story += [Spacer(1, 4), Paragraph("<b>DEMO DATA — not a real analysis.</b>", st["Normal"])]
    valid = (summary.get("aoi") or {}).get("valid_pct")
    if valid is not None and valid < 0.7:
        story += [Spacer(1, 4), Paragraph(f"<b>Warning:</b> only {round(valid * 100)}% of the area was clear of clouds in both dates.", st["Normal"])]
    story.append(Spacer(1, 8))
    rows = [["Parcel", "Changed", "Confidence", "Clear pixels", "Area (ha)", "Result"]]
    colors_row = []
    feats = sorted(parcels_fc["features"], key=lambda f: -(f["properties"].get("change_pct") or 0))
    for i, f in enumerate(feats, start=1):
        p = f["properties"]
        rows.append([str(p.get("parcel_id", i)), _pct(p.get("change_pct")), _pct(p.get("confidence")), _pct(p.get("valid_pct")),
                     f"{(p.get('area_m2') or 0) / 10000:.1f}", TRIAGE_TEXT.get(p.get("triage"), p.get("triage") or "—")])
        colors_row.append((i, p.get("triage")))
    t = Table(rows, repeatRows=1, colWidths=[30 * mm, 26 * mm, 28 * mm, 28 * mm, 26 * mm, 38 * mm])
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b5f6e")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
             ("FONTSIZE", (0, 0), (-1, -1), 9), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
             ("ALIGN", (1, 0), (4, -1), "RIGHT")]
    for i, tri in colors_row:
        if tri in TRIAGE_COLOR:
            style.append(("TEXTCOLOR", (5, i), (5, i), colors.HexColor(TRIAGE_COLOR[tri])))
    t.setStyle(TableStyle(style))
    story.append(t)
    story += [Spacer(1, 8), Paragraph("Confidence = expected share of correctly classified pixels in the parcel. "
                                      "'—' means no confidence was available.", st["Italic"])]
    doc.build(story)
    return buf.getvalue()
