#!/usr/bin/env python3
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sx(x): return 500 + x * 1.35
def sy(y): return 430 - y * 1.15


def render():
    data = json.loads((ROOT / "config" / "airport.json").read_text())
    parts = ['''<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="720" viewBox="0 0 1000 720">
<rect width="1000" height="720" fill="#07111f"/>
<style>text{font-family:Arial,sans-serif;fill:#dce9f6}.label{font-size:14px;font-weight:700}.small{font-size:11px}.gate{fill:#17364f;stroke:#4b9bc2;stroke-width:2}.aircraft{fill:#e8eef5;stroke:#8bb8d8}.road{fill:#202a35}.line{stroke:#f7c948;stroke-width:3;stroke-dasharray:18 14}</style>
<text x="40" y="45" font-size="26" font-weight="700">Formosa International Airport — Digital Twin Demo</text>
<text x="40" y="70" class="small">Fictional OpenUSD apron scene · not operational data</text>''']
    parts.append(f'<rect x="{sx(-450)}" y="{sy(-237.5)}" width="{900*1.35}" height="{45*1.15}" rx="5" class="road"/>')
    parts.append(f'<line x1="{sx(-430)}" y1="{sy(-260)}" x2="{sx(430)}" y2="{sy(-260)}" class="line"/>')
    parts.append(f'<rect x="{sx(-350)}" y="{sy(-83)}" width="{700*1.35}" height="{24*1.15}" rx="8" class="road"/>')
    parts.append(f'<line x1="{sx(-340)}" y1="{sy(-95)}" x2="{sx(340)}" y2="{sy(-95)}" class="line"/>')
    parts.append(f'<rect x="{sx(-130)}" y="{sy(102.5)}" width="{260*1.35}" height="{45*1.15}" rx="8" fill="#284e70" stroke="#62add0" stroke-width="2"/>')
    parts.append(f'<text x="{sx(-38)}" y="{sy(78)}" class="label">TERMINAL</text>')
    for gate in data["gates"]:
        x, y, _ = gate["position"]
        parts.append(f'<rect x="{sx(x-18)}" y="{sy(y+22)}" width="{36*1.35}" height="{45*1.15}" rx="5" class="gate"/>')
        parts.append(f'<line x1="{sx(x)}" y1="{sy(y-3)}" x2="{sx(x)}" y2="{sy(-95)}" stroke="#786f44" stroke-width="3"/>')
        parts.append(f'<text x="{sx(x)-10}" y="{sy(y+8)}" class="label">{gate["name"]}</text>')
    for flight, gate in zip(data["aircraft"], data["gates"]):
        x, y, _ = gate["position"]
        cy = sy(y-20)
        parts.append(f'<g transform="translate({sx(x)},{cy})"><ellipse cx="0" cy="0" rx="8" ry="28" class="aircraft"/><path d="M -35 2 L 35 2 L 7 -7 L -7 -7 Z" class="aircraft"/><path d="M -15 23 L 15 23 L 5 17 L -5 17 Z" class="aircraft"/></g>')
        parts.append(f'<text x="{sx(x)-18}" y="{cy+45}" class="small">{flight["flight"]}</text>')
    parts.append('<g transform="translate(40,620)"><rect width="920" height="70" rx="8" fill="#0e2135"/><text x="20" y="27" class="label">Demo scope</text><text x="20" y="50" class="small">1 terminal · 4 gates · 4 aircraft · taxiway conflict detection · turnaround scenarios · OpenUSD layers</text></g></svg>')
    out = ROOT / "results" / "airport_preview.svg"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(parts))
    print(out)


if __name__ == "__main__": render()
