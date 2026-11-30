from __future__ import annotations

import csv
import io
import json


def audit_rows(report):
    rows=[]
    for entry in report.get("entries") or []:
        if entry.get("status") == "ERROR":
            rows.append({"layer":entry.get("url"),"subject":"","expected":"READABLE","actual":"ERROR","status":"ERROR","reason":entry.get("error","")})
        for check in entry.get("checks") or []:
            rows.append({"layer":entry.get("url"),"subject":check.get("subject"),"expected":check.get("expected"),"actual":check.get("actual"),"status":check.get("status"),"reason":"ACL comparison"})
    for group in report.get("groups") or []:
        rows.append({"layer":"GROUP_DIRECTORY","subject":group.get("group"),"expected":"GROUP_EXISTS","actual":group.get("status"),"status":group.get("status"),"reason":group.get("error",f"Members: {group.get('memberCount',0)}")})
    return rows


def export_json(report):
    return (json.dumps(report,indent=2,ensure_ascii=False)+"\n").encode("utf-8")


def export_csv(report):
    stream=io.StringIO(); fields=["layer","subject","expected","actual","status","reason"]
    writer=csv.DictWriter(stream,fieldnames=fields); writer.writeheader(); writer.writerows(audit_rows(report))
    return stream.getvalue().encode("utf-8-sig")


def export_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    output=io.BytesIO(); pagesize=landscape(A4)
    doc=SimpleDocTemplate(output,pagesize=pagesize,rightMargin=14*mm,leftMargin=14*mm,topMargin=13*mm,bottomMargin=13*mm,title="Nucleus ACL Audit Management Report")
    styles=getSampleStyleSheet(); styles.add(ParagraphStyle(name="Meta",parent=styles["Normal"],fontSize=8,leading=11,textColor=colors.HexColor("#52606d")))
    styles.add(ParagraphStyle(name="RightMeta",parent=styles["Meta"],alignment=TA_RIGHT))
    summary=report.get("summary") or {}; drift=report.get("drift") or {}; baseline=report.get("baselineDrift") or {}
    story=[Paragraph("Nucleus ACL Audit - Management Report",styles["Title"]),Spacer(1,3*mm)]
    story.append(Table([[Paragraph(f"Snapshot: {report.get('snapshotId','latest')}<br/>Audit time: {report.get('auditedAt','-')}<br/>Server receipt: {report.get('receivedAt','-')}",styles["Meta"]),Paragraph(f"Overall: <b>{report.get('overall','NOT_RUN')}</b><br/>Risk score: <b>{drift.get('riskScore',0)}/100</b><br/>Baseline delta: <b>{baseline.get('riskDelta','N/A')}</b>",styles["RightMeta"])]],colWidths=[125*mm,125*mm]))
    story.extend([Spacer(1,4*mm),Table([["MATCH",summary.get("match",0),"MISSING",summary.get("missing",0),"EXCESS",summary.get("excess",0),"ERRORS",summary.get("errors",0)]],colWidths=[28*mm,13*mm]*4,style=TableStyle([("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#eaf2f5")),("FONTNAME",(0,0),(-1,-1),"Helvetica-Bold"),("ALIGN",(1,0),(-1,-1),"CENTER"),("BOX",(0,0),(-1,-1),0.5,colors.HexColor("#9fb3bd")),("INNERGRID",(0,0),(-1,-1),0.25,colors.HexColor("#bdcbd1")),("FONTSIZE",(0,0),(-1,-1),8),("BOTTOMPADDING",(0,0),(-1,-1),6),("TOPPADDING",(0,0),(-1,-1),6)])),Spacer(1,5*mm)])
    rows=audit_rows(report); data=[["Layer / path","Subject","Expected","Actual","Classification","Notes"]]
    for row in rows:data.append([Paragraph(str(row[key] or "-"),styles["Meta"]) for key in ("layer","subject","expected","actual","status","reason")])
    if len(data)==1:data.append(["No ACL entries in this report","-","-","-","-","-"])
    table=Table(data,repeatRows=1,colWidths=[72*mm,40*mm,25*mm,25*mm,43*mm,50*mm])
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#173b4d")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),7),("GRID",(0,0),(-1,-1),0.3,colors.HexColor("#b9c6cc")),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f5f8f9")]),("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4),("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4)]));story.append(table)
    story.extend([Spacer(1,5*mm),Paragraph("Read-only audit output. This report does not modify Nucleus ACLs and is not an aviation safety artifact.",styles["Meta"])])
    def footer(canvas,document):
        canvas.saveState();canvas.setStrokeColor(colors.HexColor("#c7d2d8"));canvas.line(14*mm,9*mm,pagesize[0]-14*mm,9*mm);canvas.setFillColor(colors.HexColor("#687985"));canvas.setFont("Helvetica",7);canvas.drawString(14*mm,5.5*mm,"Airport Digital Twin Governance - Read-only ACL audit");canvas.drawRightString(pagesize[0]-14*mm,5.5*mm,f"Page {document.page}");canvas.restoreState()
    doc.build(story,onFirstPage=footer,onLaterPages=footer);return output.getvalue()


def export_report(report,format_name):
    format_name=format_name.lower()
    if format_name=="json":return export_json(report),"application/json","json"
    if format_name=="csv":return export_csv(report),"text/csv; charset=utf-8","csv"
    if format_name=="pdf":return export_pdf(report),"application/pdf","pdf"
    raise ValueError("Unsupported export format")
