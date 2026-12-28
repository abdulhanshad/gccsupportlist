"""HAS Malayalam masjid salary support dashboard.

Run with: streamlit run gcc_web_app.py
Keep NotoSansMalayalam-Regular.ttf beside this file for printable PDFs.
"""
import base64
import csv
import io
import os
import re
from collections import defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import streamlit as st
from fpdf import FPDF

HERE = Path(__file__).resolve().parent
FONT = HERE / "NotoSansMalayalam-Regular.ttf"
SHEET_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vQ5XEC9kiLUos8iiTS9sFo5vbz_gJTfoVW-0PXgCVphl32_d14yazIuwWN32-Mvn2qpjQCLJ_kNnT7J/pub?output=csv"
MONTHS = ("ജനുവരി", "ഫെബ്രുവരി", "മാർച്ച്", "ഏപ്രിൽ", "മേയ്", "ജൂൺ",
          "ജൂലൈ", "ഓഗസ്റ്റ്", "സെപ്റ്റംബർ", "ഒക്ടോബർ", "നവംബർ", "ഡിസംബർ")
PAID, PENDING = "നൽകി", "നൽകാനുണ്ട്"
NAV = ("ഡാഷ്ബോർഡ്", "സംഭാവന പട്ടിക", "സ്വീകർത്താക്കളുടെ കണക്ക്",
       "വരാനിരിക്കുന്ന ഊഴം", "റിമൈൻഡറുകൾ", "റിപ്പോർട്ടുകൾ")
REPORTS = ("മാസാന്ത സംഗ്രഹം", "മുഴുവൻ സംഭാവന രജിസ്റ്റർ", "സ്വീകർത്താക്കളുടെ കണക്ക്",
           "നൽകിയവരുടെ പട്ടിക", "കുടിശ്ശിക പട്ടിക", "വരാനിരിക്കുന്ന ഊഴം")


def local_month():
    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m")


def month_label(key):
    year, month = key.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"


def money(value):
    # Indian digit grouping, with paise when present.
    value = round(float(value or 0), 2)
    sign = "-" if value < 0 else ""
    whole, fraction = f"{abs(value):.2f}".split(".")
    tail, head = whole[-3:], whole[:-3]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return sign + "₹" + ",".join(groups + [tail]) + (("." + fraction) if fraction != "00" else "")


def parse_amount(value):
    try:
        return float(re.sub(r"[^\d.\-]", "", str(value or "")) or 0)
    except ValueError:
        return 0.0


def month_key(value):
    for fmt in ("%b-%y", "%b-%Y", "%B %Y", "%b %Y", "%Y-%m", "%Y-%m-%d",
                "%m/%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).strftime("%Y-%m")
        except ValueError:
            pass
    return ""


def normalize_sheet(content):
    rows = list(csv.reader(io.StringIO(content)))
    aliases = {
        "month": {"month", "monthyear", "period"},
        "name": {"contributor", "name", "namemalayalam", "payer", "member"},
        "amount": {"amount", "contribution"},
        "status": {"status", "paymentstatus"},
        "date": {"paymentdate", "paiddate", "datepaid"},
        "recipient": {"recipient", "paidto"},
        "reference": {"reference", "paymentreference", "transactionreference", "referenceid",
                      "transactionid", "refno", "paymentref", "receiptno", "receipt"},
    }
    for i, row in enumerate(rows[:50]):
        names = [re.sub(r"[^a-z0-9]", "", cell.lower()) for cell in row]
        cols = {key: next((j for j, name in enumerate(names) if name in options), -1)
                for key, options in aliases.items()}
        if cols["month"] >= 0 and cols["name"] >= 0:
            break
    else:
        raise ValueError("മാസവും പേരും രേഖപ്പെടുത്തിയ കോളങ്ങൾ കണ്ടെത്താനായില്ല.")
    result, active_month = [], ""
    for row in rows[i + 1:]:
        def cell(key):
            index = cols[key]
            return row[index].strip() if 0 <= index < len(row) else ""
        if cell("month"):
            active_month = month_key(cell("month"))
        name, status = cell("name"), cell("status").upper()
        if not active_month or not name or name.lower().startswith(("total", "grand total")):
            continue
        if cols["status"] >= 0 and status not in {"PAID", "PENDING", "UNPAID", "NOT PAID"}:
            continue
        paid = status == "PAID" if cols["status"] >= 0 else bool(cell("date"))
        result.append({"month": active_month, "name": name, "amount": parse_amount(cell("amount")),
                       "paid": paid, "recipient": cell("recipient"),
                       "date": cell("date") if paid else "", "reference": cell("reference")})
    if not result:
        raise ValueError("സംഭാവന രേഖകൾ കണ്ടെത്താനായില്ല.")
    return result


@st.cache_data(ttl=55, show_spinner=False)
def fetch_records(url):
    response = requests.get(url, timeout=20, headers={"Cache-Control": "no-cache"})
    response.raise_for_status()
    content = response.content.decode("utf-8-sig")
    if "<html" in content[:500].lower():
        raise ValueError("ഷീറ്റിൽനിന്ന് CSV വിവരങ്ങൾ ലഭിച്ചില്ല.")
    return normalize_sheet(content)


def totals(rows):
    received = sum(r["amount"] for r in rows if r["paid"])
    pending = sum(r["amount"] for r in rows if not r["paid"])
    return received, pending


def grouped(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return dict(sorted(groups.items()))


def make_pdf(kind, rows, filters):
    """Generate a complete, shaped Malayalam PDF using the bundled Noto font."""
    class ReportPDF(FPDF):
        def header(self):
            self.set_draw_color(189, 145, 73)
            self.line(16, 8, 194, 8)

        def footer(self):
            self.set_y(-14)
            self.set_font("NotoML", size=8)
            self.set_text_color(76, 96, 88)
            self.cell(0, 6, f"HAS · {self.page_no()}", align="C")

    pdf = ReportPDF()
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_font("NotoML", fname=str(FONT))
    pdf.set_text_shaping(True)
    pdf.set_margins(16, 14, 16)
    pdf.add_page()
    def write(height, text, fill=False):
        pdf.set_x(16)
        pdf.multi_cell(178, height, text, fill=fill)
    pdf.set_text_color(16, 59, 53)
    pdf.set_font("NotoML", size=19)
    write(10, "HAS · മസ്ജിദ് ശമ്പള സഹായം")
    pdf.set_font("NotoML", size=14)
    write(8, kind)
    pdf.set_draw_color(189, 145, 73)
    pdf.line(16, pdf.get_y() + 2, 194, pdf.get_y() + 2)
    pdf.ln(6)
    pdf.set_font("NotoML", size=9)
    pdf.set_text_color(76, 96, 88)
    for line in filters:
        write(5.5, line)
    received, pending = totals(rows)
    write(6, f"രേഖകൾ {len(rows)} · ലഭിച്ചത് {money(received)} · നൽകാനുള്ളത് {money(pending)}")
    pdf.ln(3)

    def heading(text):
        if pdf.get_y() > 245:
            pdf.add_page()
        pdf.set_fill_color(229, 241, 232)
        pdf.set_text_color(16, 59, 53)
        pdf.set_font("NotoML", size=12)
        write(8, text, fill=True)

    def entry(r):
        if pdf.get_y() > 247:
            pdf.add_page()
        pdf.set_text_color(29, 50, 43)
        pdf.set_font("NotoML", size=10)
        write(6, f'{r["name"]} · {money(r["amount"])} · {PAID if r["paid"] else PENDING}')
        pdf.set_font("NotoML", size=9)
        pdf.set_text_color(76, 96, 88)
        details = [month_label(r["month"]), "സ്വീകർത്താവ് · " + (r["recipient"] or "രേഖപ്പെടുത്തിയിട്ടില്ല")]
        if r["date"]:
            details.append("തീയതി · " + r["date"])
        if r["reference"]:
            details.append("റഫറൻസ് · " + r["reference"])
        write(5.5, " | ".join(details))
        pdf.ln(2)

    if kind == REPORTS[0]:
        for month, items in grouped(rows, "month").items():
            heading(month_label(month))
            a, b = totals(items)
            pdf.set_font("NotoML", size=10)
            write(6, f"ലഭിച്ചത് {money(a)} · നൽകാനുള്ളത് {money(b)} · രേഖകൾ {len(items)}")
            pdf.ln(3)
            for item in sorted(items, key=lambda r: r["name"]):
                entry(item)
    elif kind == REPORTS[2]:
        for recipient, items in grouped(rows, "recipient").items():
            heading(recipient or "സ്വീകർത്താവ് രേഖപ്പെടുത്തിയിട്ടില്ല")
            a, b = totals(items)
            pdf.set_font("NotoML", size=10)
            write(6, f"ലഭിച്ചത് {money(a)} · നൽകാനുള്ളത് {money(b)}")
            for item in items:
                entry(item)
    else:
        for item in sorted(rows, key=lambda r: (r["month"], r["name"])):
            entry(item)
    return bytes(pdf.output())


THEME_CSS = '@font-face {\n  font-family: HASMalayalam;\n  src: url(data:font/ttf;base64,FONT_DATA) format("truetype");\n  font-display: swap;\n}\n:root {\n  --navy:#182c52;\n  --blue:#315ba5;\n  --blue-soft:#e9effb;\n  --ink:#203252;\n  --muted:#586b84;\n  --paper:#fff;\n  --canvas:#f3f6fb;\n  --line:#dce4f0;\n  --copper:#a86d32;\n  --copper-soft:#fff1df;\n}\n[data-testid="stAppViewContainer"] {background:var(--canvas);color:var(--ink)}\nheader[data-testid="stHeader"] {height:0;min-height:0;overflow:hidden;background:transparent}\n[data-testid="stMainBlockContainer"],.block-container {\n  max-width:1420px!important;\n  padding:1rem clamp(1rem,3vw,2.75rem) 2rem!important;\n}\n[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"],\n.block-container > [data-testid="stVerticalBlock"] {gap:.8rem}\n[data-testid="stWidgetLabel"] p,[data-testid="stMarkdownContainer"] p,\n[data-testid="stSelectbox"] label,button p {\n  font-family:HASMalayalam,"Noto Sans Malayalam","Nirmala UI",sans-serif;\n}\n.masthead {\n  position:relative;overflow:hidden;display:flex;align-items:center;gap:17px;\n  border-radius:19px;padding:20px 24px;color:white;\n  background:linear-gradient(112deg,#17284c 0%,#223e70 66%,#315b91 100%);\n  border:1px solid #415a84;box-shadow:0 7px 22px #17284c20;\n}\n.masthead .pattern {\n  position:absolute;right:0;top:0;width:35%;height:100%;opacity:.34;pointer-events:none;\n}\n.masthead::after {\n  content:"";position:absolute;right:0;top:0;bottom:0;width:34%;pointer-events:none;\n  background-image:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'64\' height=\'64\' viewBox=\'0 0 64 64\'%3E%3Cg fill=\'none\' stroke=\'%23eac489\' stroke-width=\'1\'%3E%3Cpath d=\'M32 3 39 20 57 7 44 25 61 32 44 39 57 57 39 44 32 61 25 44 7 57 20 39 3 32 20 25 7 7 25 20Z\'/%3E%3Cpath d=\'M0 0 32 3 64 0 61 32 64 64 32 61 0 64 3 32Z\'/%3E%3C/g%3E%3C/svg%3E");\n  background-size:64px 64px;opacity:.24;mask-image:linear-gradient(to right,transparent,#000 55%);\n}\n.emblem {\n  position:relative;flex:none;width:61px;height:61px;display:grid;place-items:center;\n  color:#f5d49b;background:#243e67;border:1px solid #d3a65d;\n  clip-path:polygon(50% 0,65% 10%,82% 9%,91% 27%,100% 40%,93% 56%,94% 74%,78% 84%,68% 98%,50% 94%,32% 98%,22% 84%,6% 74%,7% 56%,0 40%,10% 27%,18% 9%,36% 10%);\n  font:700 40px/1 "Traditional Arabic",serif;\n}\n.mastcopy {position:relative;min-width:0}\n.mastcopy .kicker {font:700 12px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:#f1cf94}\n.mastcopy h1 {\n  font:700 clamp(23px,3vw,36px)/1.5 HASMalayalam,"Nirmala UI",sans-serif;\n  color:white;margin:0;padding:0;\n}\n.mastcopy p {font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif;color:#dbe7f7;margin:0}\n.sectiontitle {\n  font:700 clamp(19px,2.1vw,27px)/1.55 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);margin:6px 0 1px;\n}\n.muted {font:13px/1.65 HASMalayalam,"Noto Sans Malayalam","Nirmala UI",sans-serif;color:var(--muted)}\n.statsgrid {\n  display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;\n}\n.stat,.rcard,.box,.roster,.nextcard {\n  background:var(--paper);border:1px solid var(--line);border-radius:15px;\n  box-shadow:0 3px 12px #182c520a;min-width:0;\n}\n.stat {\n  position:relative;overflow:hidden;padding:16px 15px 13px;\n  border-top:3px solid var(--blue);transition:box-shadow .18s,transform .18s;\n}\n.stat:nth-child(2){border-top-color:#278575}\n.stat.gold {border-top-color:#bd813c;background:#fffaf3}\n.stat:nth-child(4){border-top-color:#7182b0}\n.stat:hover,.rcard:hover {box-shadow:0 8px 20px #182c5218;transform:translateY(-2px)}\n.label {\n  font:600 13px/1.65 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted);\n}\n.value {\n  font:700 clamp(24px,2.8vw,37px)/1.3 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);letter-spacing:-.035em;margin:5px 0;overflow-wrap:anywhere;\n}\n.stat.gold .value {color:#94571f}\n.rcard {padding:17px;transition:box-shadow .18s,transform .18s}\n.rcard .value {font-size:clamp(22px,2.4vw,32px);color:var(--blue)}\n.recipientgrid,.nextgrid {\n  display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;\n}\n.rcard .person {border-top:1px solid var(--line);padding:9px 0;font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif}\n.box {padding:14px}\n.dashgrid {\n  display:grid;grid-template-columns:minmax(0,1.65fr) minmax(230px,1fr);\n  gap:14px;align-items:start;\n}\n.dashpanel {\n  background:var(--paper);border:1px solid var(--line);border-radius:15px;\n  padding:16px;box-shadow:0 3px 12px #182c520a;min-width:0;\n}\n.dashpanel h2 {\n  font:700 18px/1.6 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);margin:0 0 8px;\n}\n.donutrow {display:flex;align-items:center;gap:15px;flex-wrap:wrap}\n.donut {\n  width:100px;height:100px;border-radius:50%;display:grid;place-items:center;flex:none;\n}\n.donutinside {\n  width:75px;height:75px;border-radius:50%;background:white;display:grid;place-items:center;\n  font:700 23px/1 HASMalayalam,"Nirmala UI",sans-serif;color:var(--navy);\n}\n.legendline {\n  display:flex;align-items:center;gap:8px;padding:5px 0;\n  font:13px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted);\n}\n.legenddot {width:10px;height:10px;display:inline-block;border-radius:50%;background:#315ba5}\n.legenddot.wait {background:#d59b53}\n.progress {height:9px;overflow:hidden;border-radius:20px;background:#e4eaf5;margin:8px 0 2px}\n.progress i {display:block;height:100%;border-radius:20px;background:linear-gradient(90deg,#315ba5,#65a7bb)}\n.nextcard {padding:13px 15px;border-left:3px solid #698ac5;background:#f9fbff}\n.roster {padding:8px 16px}\n.rosterrow {\n  display:flex;align-items:center;gap:11px;padding:11px 0;\n  border-bottom:1px solid var(--line);\n}\n.rosterrow:last-child {border-bottom:0}\n.initial {\n  width:37px;height:37px;border-radius:12px;background:var(--blue-soft);color:var(--blue);\n  display:grid;place-items:center;flex:none;font:700 18px/1 HASMalayalam,"Nirmala UI",sans-serif;\n}\n.rostername {flex:1;min-width:0;overflow-wrap:anywhere;font:700 14px/1.6 HASMalayalam,"Nirmala UI",sans-serif}\n.tag {\n  display:inline-block;border-radius:20px;padding:4px 9px;font:600 11px/1.6 HASMalayalam,"Nirmala UI",sans-serif;\n  background:#e4f3ee;color:#23684e;white-space:nowrap;\n}\n.tag.wait {background:var(--copper-soft);color:#885523}\n[data-testid="stSelectbox"] [data-baseweb="select"] > div,\n[data-testid="stMultiSelect"] [data-baseweb="select"] > div,\n[data-testid="stTextInput"] input {\n  border-radius:11px!important;background:#fff!important;border-color:var(--line)!important;\n}\n[data-testid="stDownloadButton"] button {\n  border-radius:11px;background:var(--blue);color:#fff;border:1px solid var(--blue);\n}\n[data-testid="stDownloadButton"] button:hover {background:var(--navy);color:white}\n[data-testid="stDataFrame"],[data-testid="stExpander"] {border-radius:12px;overflow:hidden}\n@media(max-width:960px) {\n  .recipientgrid {grid-template-columns:repeat(2,minmax(0,1fr))}\n}\n@media(max-width:600px) {\n  [data-testid="stMainBlockContainer"],.block-container {padding:.65rem .75rem 1.25rem!important}\n  .masthead {padding:14px 13px;gap:10px;border-radius:15px}\n  .emblem {width:44px;height:44px;font-size:29px}\n  .mastcopy h1 {font-size:19px;line-height:1.5}\n  .mastcopy p,.mastcopy .longbrand {display:none}\n  .masthead::after {width:24%;opacity:.13}\n  .masthead .pattern {width:27%;opacity:.2}\n  .statsgrid {gap:8px;grid-template-columns:repeat(2,minmax(0,1fr))}\n  .stat {padding:10px 11px}\n  .value {font-size:24px}\n  .label,.muted {font-size:12px}\n  .recipientgrid,.nextgrid {grid-template-columns:1fr}\n  .roster {padding:5px 10px}\n  .dashgrid {grid-template-columns:1fr;gap:9px}\n  .dashpanel {padding:12px}\n  .donut {width:66px;height:66px}\n  .donutinside {width:48px;height:48px;font-size:17px}\n  .donutrow {gap:10px}\n  [data-testid="stHorizontalBlock"] {flex-wrap:wrap;gap:.5rem}\n  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {\n    flex:1 1 100%!important;min-width:100%!important;\n  }\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n'


def render_style():
    font_data = base64.b64encode(FONT.read_bytes()).decode("ascii") if FONT.exists() else ""
    st.html("<style>" + THEME_CSS.replace("FONT_DATA", font_data) + "</style>")


def html_block(value):
    st.html(value)


def masthead():
    html_block(
        '<header class="masthead">'
        '<svg class="pattern" viewBox="0 0 240 100" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">'
        '<defs><pattern id="stars" width="60" height="60" patternUnits="userSpaceOnUse">'
        '<g fill="none" stroke="#e8c187" stroke-width="1">'
        '<path d="M30 2 37 19 55 5 43 23 58 30 43 37 55 55 37 43 30 58 23 43 5 55 17 37 2 30 17 23 5 5 23 19Z"/>'
        '<path d="M0 0 30 2 60 0 58 30 60 60 30 58 0 60 2 30Z"/></g>'
        '</pattern></defs><rect width="240" height="100" fill="url(#stars)"/></svg>'
        '<div class="emblem" aria-label="HAS അറബി ചിഹ്നം">هـ</div>'
        '<div class="mastcopy"><div class="kicker">HAS<span class="longbrand"> · ഹിദായത്തുല്‍ അനാം സംഘം</span></div>'
        '<h1>മസ്ജിദ് ശമ്പള സഹായം</h1><p>മാസാന്ത സംഭാവനയും സഹായ വിതരണവും</p></div></header>'
    )


def overview_panels(rows):
    received, pending = totals(rows)
    paid_count = sum(r["paid"] for r in rows)
    pct = round(100 * paid_count / len(rows)) if rows else 0
    people = []
    for i, r in enumerate(sorted(rows, key=lambda r: not r["paid"]), 1):
        status = PAID if r["paid"] else PENDING
        people.append(
            '<div class="rosterrow">'
            f'<span class="initial">{i:02d}</span>'
            f'<div class="rostername">{escape(r["name"])}<div class="muted">{money(r["amount"])}</div></div>'
            f'<span class="tag {"" if r["paid"] else "wait"}">{status}</span></div>'
        )
    roster = "".join(people) or '<div class="muted">ഈ മാസത്തിൽ രേഖകളില്ല.</div>'
    html_block(
        '<div class="dashgrid"><section class="dashpanel"><h2>സംഭാവന നൽകേണ്ടവർ</h2>'
        + roster + '</section><section class="dashpanel"><h2>പേയ്മെന്റ് പുരോഗതി</h2>'
        '<div class="donutrow">'
        f'<div class="donut" style="background:conic-gradient(#315ba5 {pct}%,#e4eaf5 0)">'
        f'<div class="donutinside">{pct}%</div></div>'
        '<div><div class="legendline"><i class="legenddot"></i>'
        f'{PAID} · {paid_count}</div><div class="legendline"><i class="legenddot wait"></i>'
        f'{PENDING} · {len(rows)-paid_count}</div></div></div>'
        f'<div class="muted">ലഭിച്ചത് · {money(received)}</div>'
        f'<div class="muted">നൽകാനുള്ളത് · {money(pending)}</div></section></div>'
    )


def section(title, caption=""):
    html_block(f'<div class="sectiontitle">{escape(title)}</div>'
               + (f'<div class="muted">{escape(caption)}</div>' if caption else ""))


def stat_cards(items):
    html_block('<div class="statsgrid">' + "".join(
        f'<div class="stat {"gold" if gold else ""}"><div class="label">{escape(title)}</div>'
        f'<div class="value">{escape(str(value))}</div><div class="muted">{escape(note)}</div></div>'
        for title, value, note, gold in items) + '</div>')


def recipient_cards(rows):
    groups = grouped([r for r in rows if r["recipient"]], "recipient")
    if not groups:
        st.info("സ്വീകർത്താവിനെ രേഖപ്പെടുത്തിയിട്ടില്ല.")
        return
    cards = []
    for name, items in groups.items():
        received, pending = totals(items)
        sources = "".join(
            f'<div class="person"><b>{escape(r["name"])}</b> · {money(r["amount"])}'
            f' · {PAID if r["paid"] else PENDING} · {month_label(r["month"])}'
            + (f' · റഫറൻസ് {escape(r["reference"])}' if r["reference"] else "") + '</div>'
            for r in items)
        cards.append(f'<div class="rcard"><div class="label">{escape(name)}</div>'
                     f'<div class="value">{money(received)}</div><div class="muted">ലഭിച്ചതായി രേഖപ്പെടുത്തിയ തുക</div>'
                     f'<div class="muted">നൽകാനുള്ളത് · {money(pending)}</div>{sources}</div>')
    html_block('<div class="recipientgrid">' + "".join(cards) + '</div>')


def table(rows):
    if not rows:
        st.info("ഈ കാലയളവിൽ രേഖകളില്ല.")
        return
    data = [{"മാസം": month_label(r["month"]), "സംഭാവന നൽകിയ വ്യക്തി": r["name"],
             "തുക": money(r["amount"]), "നില": PAID if r["paid"] else PENDING,
             "സ്വീകർത്താവ്": r["recipient"] or "—", "തീയതി": r["date"] or "—",
             "റഫറൻസ്": r["reference"] or "—"} for r in rows]
    st.dataframe(data, hide_index=True, width="stretch")


def report_builder(records):
    section("റിപ്പോർട്ട് തയ്യാറാക്കുക", "ആവശ്യമായ വിവരങ്ങൾ തിരഞ്ഞെടുത്ത് പൂർണ്ണമായ PDF തയ്യാറാക്കുക.")
    kind = st.selectbox("റിപ്പോർട്ടിന്റെ ഇനം", REPORTS)
    months = sorted({r["month"] for r in records})
    if not months:
        st.info("റിപ്പോർട്ടിനുള്ള രേഖകളില്ല.")
        return
    a, b = st.columns(2)
    start = a.selectbox("ആരംഭ മാസം", months, format_func=month_label)
    end = b.selectbox("അവസാന മാസം", [m for m in months if m >= start],
                      index=len([m for m in months if m >= start]) - 1, format_func=month_label)
    statuses = st.multiselect("പേയ്മെന്റ് നില", [PAID, PENDING], default=[PAID, PENDING])
    in_period = [r for r in records if start <= r["month"] <= end]
    people = sorted({r["name"] for r in in_period})
    recipients = sorted({r["recipient"] for r in in_period if r["recipient"]})
    chosen_people = st.multiselect("സംഭാവന നൽകിയവർ · എല്ലാം വേണമെങ്കിൽ ഒഴിച്ചിടുക", people)
    chosen_recipients = st.multiselect("സ്വീകർത്താക്കൾ · എല്ലാം വേണമെങ്കിൽ ഒഴിച്ചിടുക", recipients)
    rows = [r for r in in_period if (PAID if r["paid"] else PENDING) in statuses
            and (not chosen_people or r["name"] in chosen_people)
            and (not chosen_recipients or r["recipient"] in chosen_recipients)]
    if kind == REPORTS[3]:
        rows = [r for r in rows if r["paid"]]
    elif kind == REPORTS[4]:
        rows = [r for r in rows if not r["paid"]]
    elif kind == REPORTS[5]:
        rows = [r for r in rows if r["month"] > local_month()]
    received, pending = totals(rows)
    stat_cards([("രേഖകൾ", len(rows), "തിരഞ്ഞെടുത്തവ", False),
                ("ലഭിച്ച തുക", money(received), "നൽകിയവ", False),
                ("നൽകാനുള്ളത്", money(pending), "കുടിശ്ശിക", True),
                ("മാസങ്ങൾ", len({r["month"] for r in rows}), "റിപ്പോർട്ടിൽ", False)])
    if not rows:
        st.info("ഈ ഫിൽട്ടറുകൾക്ക് രേഖകളില്ല.")
        return
    filters = [f"കാലയളവ് · {month_label(start)} മുതൽ {month_label(end)} വരെ",
               "നില · " + (", ".join(statuses) or "ഒന്നുമില്ല"),
               "സംഭാവന നൽകിയവർ · " + (", ".join(chosen_people) or "എല്ലാവരും"),
               "സ്വീകർത്താക്കൾ · " + (", ".join(chosen_recipients) or "എല്ലാവരും")]
    if FONT.exists():
        st.download_button("PDF ഡൗൺലോഡ് ചെയ്യുക", make_pdf(kind, rows, filters),
                           file_name="HAS-report.pdf", mime="application/pdf",
                           width="stretch")
        st.caption("PDF തുറന്ന് പ്രിന്റ് ചെയ്യാം. തിരഞ്ഞെടുത്ത എല്ലാ രേഖകളും PDF-ൽ ഉൾപ്പെടും.")
    else:
        st.error("PDF ഫോണ്ട് ഫയൽ ലഭ്യമല്ല. NotoSansMalayalam-Regular.ttf ആപ്പിനൊപ്പം ചേർക്കുക.")
    with st.expander("റിപ്പോർട്ട് പ്രിവ്യൂ", expanded=True):
        table(rows)


@st.fragment(run_every="60s")
def dashboard():
    masthead()
    try:
        records = fetch_records(os.getenv("GCC_SHEET_URL", SHEET_URL))
    except requests.HTTPError as exc:
        st.error(f"ഷീറ്റ് ലഭ്യമല്ല. പ്രതികരണ കോഡ് {exc.response.status_code}.")
        return
    except requests.RequestException:
        st.error("ഗൂഗിൾ ഷീറ്റുമായി ബന്ധിപ്പിക്കാനായില്ല. അടുത്ത മിനിറ്റിൽ വീണ്ടും ശ്രമിക്കും.")
        return
    except (UnicodeError, ValueError) as exc:
        st.error(str(exc))
        return

    nav_col, period_col = st.columns([2, 1])
    page = nav_col.selectbox("വിഭാഗം", NAV, key="has_page_v2")
    months = sorted({local_month()} | {r["month"] for r in records}, reverse=True)
    if page in (NAV[0], NAV[1], NAV[2], NAV[4]):
        selected = period_col.selectbox("മാസം തിരഞ്ഞെടുക്കുക", months, index=months.index(local_month()),
                                        format_func=month_label, key="has_month_v2")
    else:
        selected = local_month()
        period_col.caption("ലൈവ് രേഖകൾ · ഓരോ മിനിറ്റിലും പുതുക്കുന്നു")
    rows = [r for r in records if r["month"] == selected]
    received, pending = totals(rows)
    paid_count = sum(r["paid"] for r in rows)

    if page == NAV[0]:
        section("മാസത്തെ സ്ഥിതി", month_label(selected))
        stat_cards([("സംഭാവന നൽകേണ്ടവർ", len(rows), month_label(selected), False),
                    ("ലഭിച്ച തുക", money(received), "നൽകിയ സംഭാവന", False),
                    ("നൽകാനുള്ള തുക", money(pending), "കുടിശ്ശിക", True),
                    ("നൽകിയവർ", f"{paid_count}/{len(rows)}", "പേയ്മെന്റ് നില", False)])
        overview_panels(rows)
        section("സ്വീകർത്താക്കളുടെ കണക്ക്", "ഈ മാസത്തെ തുകയും സംഭാവനയുടെ ഉറവിടവും.")
        recipient_cards(rows)
        future = grouped([r for r in records if r["month"] > local_month()], "month")
        section("വരാനിരിക്കുന്ന ഊഴങ്ങൾ", "അടുത്ത മൂന്ന് മാസങ്ങൾ")
        if future:
            cards = []
            for month, items in list(future.items())[:3]:
                names = " · ".join(escape(r["name"]) for r in items)
                cards.append(f'<div class="nextcard"><div class="label">{month_label(month)}</div>'
                             f'<div>{names}</div></div>')
            html_block('<div class="nextgrid">' + "".join(cards) + '</div>')
        else:
            st.info("വരാനിരിക്കുന്ന മാസങ്ങളുടെ രേഖകളില്ല.")
    elif page == NAV[1]:
        section("മാസാന്ത സംഭാവന പട്ടിക", month_label(selected))
        table(rows)
    elif page == NAV[2]:
        section("സ്വീകർത്താക്കളുടെ കണക്ക്", "ലഭിച്ച തുകയും നൽകിയ വ്യക്തിയും റഫറൻസും.")
        scope = st.radio("കാലയളവ്", ("തിരഞ്ഞെടുത്ത മാസം", "എല്ലാ മാസങ്ങളും"), horizontal=True)
        scope_rows = records if scope == "എല്ലാ മാസങ്ങളും" else rows
        search = st.text_input("സ്വീകർത്താവിന്റെയോ സംഭാവന നൽകിയ വ്യക്തിയുടെയോ പേര് തിരയുക")
        filtered = [r for r in scope_rows if not search or search.casefold() in
                    (r["recipient"] + " " + r["name"]).casefold()]
        recipient_cards(filtered)
        with st.expander("സ്വീകർത്താവ് രേഖപ്പെടുത്താത്തവ"):
            table([r for r in filtered if not r["recipient"]])
    elif page == NAV[3]:
        section("വരാനിരിക്കുന്ന ഊഴങ്ങൾ", "അടുത്ത മാസങ്ങളിൽ സംഭാവന നൽകേണ്ടവർ.")
        future = [r for r in records if r["month"] > local_month()]
        for month, items in grouped(future, "month").items():
            with st.expander(month_label(month)):
                table(items)
        if not future:
            st.info("വരാനിരിക്കുന്ന മാസങ്ങളുടെ രേഖകളില്ല.")
    elif page == NAV[4]:
        section("റിമൈൻഡറുകൾ", "സന്ദേശത്തിന്റെ പ്രിവ്യൂ മാത്രം. സ്വയമേവ അയയ്ക്കുന്നില്ല.")
        pending_rows = [r for r in rows if not r["paid"]]
        for r in pending_rows:
            with st.expander(r["name"]):
                st.write(f'ഹായ് {r["name"]}, {month_label(selected)} മാസത്തെ HAS മസ്ജിദ് ശമ്പള സഹായ '
                         f'സംഭാവനയായ {money(r["amount"])} നൽകാൻ ഓർമ്മിപ്പിക്കുന്നു. നന്ദി.')
        if not pending_rows:
            st.info("ഈ മാസത്തിൽ നൽകാനുള്ള രേഖകളില്ല.")
    else:
        report_builder(records)


st.set_page_config(page_title="HAS മസ്ജിദ് ശമ്പള സഹായം", page_icon="🕌", layout="wide",
                   initial_sidebar_state="collapsed")
render_style()
dashboard()
