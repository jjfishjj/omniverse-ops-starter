"""Hash-verifiable maintenance evidence exports."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
from datetime import datetime, timezone


EVENT_PREFIXES = ("AGENT_FLEET_CORDONED", "AGENT_FLEET_DRAIN_STARTED", "AGENT_FLEET_UNCORDONED",
                  "AGENT_FLEET_JOB_TRANSFERRED", "AGENT_FLEET_DRAIN_COMPLETED", "MAINTENANCE_WINDOW_",
                  "MAINTENANCE_EVIDENCE_")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def build_evidence(ledger, fleet, windows, window_id=None):
    ledger_result = ledger.list()
    records = [record for record in reversed(ledger_result["records"])
               if str(record.get("event", "")).startswith(EVENT_PREFIXES)]
    if window_id:
        records = [record for record in records if record.get("subject") == window_id or record.get("details", {}).get("windowId") == window_id]
    summary = {
        "cordon": sum(record["event"] == "AGENT_FLEET_CORDONED" for record in records),
        "drain": sum(record["event"] == "AGENT_FLEET_DRAIN_STARTED" for record in records),
        "transfers": sum(record["event"] == "AGENT_FLEET_JOB_TRANSFERRED" for record in records),
        "completed": sum(record["event"] == "AGENT_FLEET_DRAIN_COMPLETED" for record in records),
        "uncordon": sum(record["event"] == "AGENT_FLEET_UNCORDONED" for record in records),
        "windowEvents": sum(record["event"].startswith("MAINTENANCE_WINDOW_") for record in records),
    }
    body = {
        "version": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "scope": window_id or "all-maintenance",
        "ledgerIntegrity": ledger_result["integrity"],
        "summary": summary,
        "fleet": [{"agentId": item["agentId"], "site": item["site"], "health": item["health"],
                    "schedulingState": item["schedulingState"], "attestationStatus": item.get("attestationStatus")}
                   for item in fleet.get("agents", [])],
        "windows": windows,
        "records": records,
    }
    digest = hashlib.sha256(_canonical(body)).hexdigest()
    signing_secret = os.getenv("AIRPORT_SIGNING_SECRET", "airport-demo-signing-key").encode()
    body["packageSha256"] = digest
    body["packageSignature"] = hmac.new(signing_secret, digest.encode(), hashlib.sha256).hexdigest()
    return body


def export_json(evidence):
    return (json.dumps(evidence, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def export_csv(evidence):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["sequence", "at", "event", "actor", "subject", "hash", "previousHash"])
    for record in evidence.get("records", []):
        writer.writerow([record.get("sequence"), record.get("at"), record.get("event"), record.get("actor"),
                         record.get("subject"), record.get("hash"), record.get("previousHash")])
    return stream.getvalue().encode("utf-8-sig")


def export_pdf(evidence):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    output = io.BytesIO()
    pagesize = landscape(A4)
    doc = SimpleDocTemplate(output, pagesize=pagesize, rightMargin=12 * mm, leftMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="Agent Maintenance Evidence Pack")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="EvidenceMeta", parent=styles["Normal"], fontSize=8, leading=11,
                              textColor=colors.HexColor("#52606d")))
    story = [Paragraph("RTX / Omniverse Agent Maintenance Evidence Pack", styles["Title"]), Spacer(1, 3 * mm)]
    summary = evidence.get("summary", {})
    story.append(Paragraph(f"Scope: {evidence.get('scope')}<br/>Generated: {evidence.get('generatedAt')}<br/>"
                           f"Ledger: {'VERIFIED' if evidence.get('ledgerIntegrity', {}).get('ok') else 'INTEGRITY ERROR'}<br/>"
                           f"Package SHA-256: {evidence.get('packageSha256')}", styles["EvidenceMeta"]))
    story.append(Spacer(1, 4 * mm))
    story.append(Table([["CORDON", summary.get("cordon", 0), "DRAIN", summary.get("drain", 0),
                         "TRANSFER", summary.get("transfers", 0), "COMPLETE", summary.get("completed", 0),
                         "UNCORDON", summary.get("uncordon", 0)]],
                       colWidths=[23 * mm, 14 * mm] * 5,
                       style=TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eaf2f5")),
                                         ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                                         ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                                         ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#b9c6cc")),
                                         ("FONTSIZE", (0, 0), (-1, -1), 8),
                                         ("TOPPADDING", (0, 0), (-1, -1), 6),
                                         ("BOTTOMPADDING", (0, 0), (-1, -1), 6)])))
    story.append(Spacer(1, 5 * mm))
    rows = [["Seq", "UTC time", "Event", "Actor", "Subject", "Hash"]]
    for record in evidence.get("records", []):
        rows.append([str(record.get("sequence", "-")), str(record.get("at", "-")), str(record.get("event", "-")),
                     str(record.get("actor", "-")), str(record.get("subject", "-")), str(record.get("hash", "-"))[:18] + "…"])
    if len(rows) == 1:
        rows.append(["-", "-", "No maintenance events", "-", "-", "-"])
    table = Table(rows, repeatRows=1, colWidths=[12 * mm, 43 * mm, 47 * mm, 34 * mm, 47 * mm, 38 * mm])
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#173b4d")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                               ("FONTSIZE", (0, 0), (-1, -1), 7),
                               ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#b9c6cc")),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8f9")]),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(table)
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph("Hash-chained governance evidence. Export does not modify Agent or Nucleus state. This is a demo governance artifact, not an aviation safety record.", styles["EvidenceMeta"]))
    doc.build(story)
    return output.getvalue()


def export_evidence(evidence, format_name):
    format_name = str(format_name).lower()
    if format_name == "json":
        return export_json(evidence), "application/json", "json"
    if format_name == "csv":
        return export_csv(evidence), "text/csv; charset=utf-8", "csv"
    if format_name == "pdf":
        return export_pdf(evidence), "application/pdf", "pdf"
    raise ValueError("Unsupported evidence format")
