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
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import requests
import streamlit as st
from fpdf import FPDF
from convertdate import islamic
from adhanpy.PrayerTimes import PrayerTimes
from adhanpy.calculation.CalculationMethod import CalculationMethod

HERE = Path(__file__).resolve().parent
FONT = HERE / "NotoSansMalayalam-Regular.ttf"
SHEET_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vQ5XEC9kiLUos8iiTS9sFo5vbz_gJTfoVW-0PXgCVphl32_d14yazIuwWN32-Mvn2qpjQCLJ_kNnT7J/pub?output=csv"
MONTHS = ("ജനുവരി", "ഫെബ്രുവരി", "മാർച്ച്", "ഏപ്രിൽ", "മേയ്", "ജൂൺ",
          "ജൂലൈ", "ഓഗസ്റ്റ്", "സെപ്റ്റംബർ", "ഒക്ടോബർ", "നവംബർ", "ഡിസംബർ")
PAID, PENDING = "നൽകി", "നൽകാനുണ്ട്"
NAV = ("ഡാഷ്ബോർഡ്", "സംഭാവന പട്ടിക", "സ്വീകർത്താക്കളുടെ കണക്ക്",
       "വരാനിരിക്കുന്ന ഊഴം", "റിമൈൻഡറുകൾ", "റിപ്പോർട്ടുകൾ", "അദാൻ")
REPORTS = ("മാസാന്ത സംഗ്രഹം", "മുഴുവൻ സംഭാവന രജിസ്റ്റർ", "സ്വീകർത്താക്കളുടെ കണക്ക്",
           "നൽകിയവരുടെ പട്ടിക", "കുടിശ്ശിക പട്ടിക", "വരാനിരിക്കുന്ന ഊഴം")


REPORT_ENGLISH = ("Monthly Summary", "Full Contribution Register", "Recipient Accounts",
                  "Paid Contributions", "Outstanding Contributions", "Upcoming Schedule")


def report_label(kind):
    return f"{kind} ({REPORT_ENGLISH[REPORTS.index(kind)]})"


def month_options(records):
    """Return consecutive months in chronological order, including the current month."""
    keys = {r["month"] for r in records} | {local_month()}
    first, last = min(keys), max(keys)
    year, month = map(int, first.split("-"))
    result = []
    while True:
        key = f"{year:04d}-{month:02d}"
        result.append(key)
        if key >= last:
            return result
        month += 1
        if month == 13:
            year, month = year + 1, 1


def local_month():
    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m")


def month_label(key):
    year, month = key.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"


def period_filter(records, key, title="കാലയളവ്"):
    """Select a calendar year and a month, with a full-year option."""
    years = sorted({int(r["month"][:4]) for r in records} | {int(local_month()[:4])})
    current_year, current_month = map(int, local_month().split("-"))
    st.caption(title)
    a, b = st.columns(2)
    year = a.selectbox("വർഷം", years, index=years.index(current_year), key=f"{key}_year")
    options = [0, *range(1, 13)]
    default = current_month if year == current_year else 0
    month = b.selectbox("മാസം", options, index=options.index(default),
                        format_func=lambda m: "എല്ലാ മാസങ്ങളും" if m == 0 else MONTHS[m-1],
                        key=f"{key}_month_{year}")
    start = f"{year:04d}-{month or 1:02d}"
    end = f"{year:04d}-{month or 12:02d}"
    label = f"{year} · എല്ലാ മാസങ്ങളും" if not month else month_label(start)
    return start, end, label


def recipient_summary(rows):
    return grouped(rows, "recipient")


def recipient_summary_view(rows):
    section("സ്വീകർത്താവ് തിരിച്ചുള്ള തുക (Recipient-wise Amounts)")
    cards = []
    for recipient, items in recipient_summary(rows).items():
        paid, pending = totals(items)
        name = recipient or "സ്വീകർത്താവ് രേഖപ്പെടുത്തിയിട്ടില്ല"
        cards.append(f'<div class="receipt-line"><b>{escape(name)}</b>'
                     f'<span>ലഭിച്ചത് · {money(paid)}</span>'
                     f'<small>നൽകാനുള്ളത് · {money(pending)}</small></div>')
    html_block('<div class="dashpanel">' + ("".join(cards) or "രേഖകളില്ല.") + '</div>')


def nav_label(page):
    icons = ("dashboard", "receipt_long", "account_balance_wallet", "event_upcoming",
             "notifications", "summarize", "calendar_month")
    return f":material/{icons[NAV.index(page)]}: {page}"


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
        "date": {"paymentdate", "paiddate", "datepaid", "date", "transactiondate"},
        "recipient": {"recipient", "paidto", "receivedby", "collector", "collectedby", "recipientname"},
        "phone": {"phone", "phonenumber", "phoneno", "mobile", "mobilenumber", "mobileno",
                  "whatsapp", "whatsappnumber", "contact", "contactnumber"},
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
                       "date": cell("date") if paid else "", "reference": cell("reference"),
                       "phone": cell("phone")})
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


def whatsapp_number(value):
    raw = str(value or "").strip()
    if re.fullmatch(r"\d+\.0", raw):
        raw = raw[:-2]
    digits = re.sub(r"[^0-9]", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
    elif len(digits) == 10 and not raw.startswith("+"):
        digits = os.getenv("GCC_DEFAULT_COUNTRY_CODE", "91").strip("+ ") + digits
    elif len(digits) == 11 and digits.startswith("0"):
        digits = os.getenv("GCC_DEFAULT_COUNTRY_CODE", "91").strip("+ ") + digits[1:]
    return digits if re.fullmatch(r"[1-9][0-9]{7,14}", digits) else ""


def reminder_text(row):
    return (f'السلام عليكم ورحمة الله وبركاته 🕊️🕌🌙\n\n'
            f'പ്രിയ {row["name"]}, സുഖമായിരിക്കുമെന്ന് കരുതുന്നു. 🌙\n'
            f'{month_label(row["month"])} മാസത്തെ ജിസിസി സപ്പോർട്ട് ലിസ്റ്റിൽ '
            f'താങ്കളുടെ സംഭാവനയായ {money(row["amount"])} നൽകേണ്ട സമയമായിരിക്കുന്നു. '
            f'സൗകര്യപ്രദമായപ്പോൾ നൽകണമെന്ന് സ്നേഹപൂർവം ഓർമ്മിപ്പിക്കുന്നു.\n\n'
            f'اللَّهُ താങ്കളുടെ സഹായം സ്വീകരിക്കട്ടെ. جَزَاكَ اللَّهُ خَيْرًا 🤲\nHAS')


def whatsapp_link(number, row):
    return "https://wa.me/" + number + "?" + urlencode({"text": reminder_text(row)})


def make_pdf(kind, rows, filters):
    """Create a paginated Malayalam report with repeatable column headings."""
    from fpdf.enums import MethodReturnValue

    class ReportPDF(FPDF):
        def header(self):
            self.set_fill_color(24, 44, 82)
            self.rect(16, 10, 178, 32, style="F")
            self.set_fill_color(189, 145, 73)
            self.rect(16, 41, 178, 1, style="F")
            self.image(str(HERE / "has_icon.png"), x=19, y=15, w=16, h=16)
            self.set_text_color(255, 255, 255)
            self.set_font("NotoML", size=12)
            self.set_xy(38, 13)
            self.cell(152, 9, "HAS · ജിസിസി സപ്പോർട്ട് ലിസ്റ്റ്")
            self.set_font("NotoML", size=8)
            self.set_xy(38, 24)
            self.multi_cell(152, 5, report_label(kind))
            self.set_y(46)

        def footer(self):
            self.set_y(-15)
            self.set_draw_color(205, 216, 233)
            self.line(16, self.get_y(), 194, self.get_y())
            self.set_font("NotoML", size=8)
            self.set_text_color(65, 85, 120)
            self.cell(0, 8, f"HAS · പേജ് (Page) {self.page_no()}", align="C")

    pdf = ReportPDF()
    pdf.set_margins(16, 10, 16)
    pdf.set_auto_page_break(True, margin=19)
    pdf.add_font("NotoML", fname=str(FONT))
    pdf.set_text_shaping(True)
    pdf.add_page()
    pdf.set_font("NotoML", size=9)
    pdf.set_text_color(65, 85, 120)
    for line in filters:
        pdf.set_x(16)
        pdf.multi_cell(178, 5.5, line)
    received, pending = totals(rows)
    pdf.ln(2)
    pdf.set_fill_color(233, 239, 251)
    pdf.set_text_color(24, 44, 82)
    pdf.set_font("NotoML", size=10)
    pdf.set_x(16)
    pdf.multi_cell(178, 8, f"രേഖകൾ {len(rows)}   ·   ലഭിച്ചത് {money(received)}   ·   നൽകാനുള്ളത് {money(pending)}", fill=True)
    pdf.ln(4)
    pdf.set_auto_page_break(False)
    widths = (43, 25, 23, 43, 44)
    labels = ("വ്യക്തി / മാസം\nPerson / Month", "തുക\nAmount", "നില\nStatus",
              "സ്വീകർത്താവ്\nRecipient", "തീയതി / റഫറൻസ്\nDate / Ref.")

    def column_header():
        y = pdf.get_y()
        pdf.set_fill_color(38, 63, 112)
        pdf.rect(16, y, 178, 12, style="F")
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("NotoML", size=7)
        x = 16
        for w, label in zip(widths, labels):
            pdf.set_xy(x + 2, y + 1)
            pdf.multi_cell(w - 4, 4.5, label)
            x += w
        pdf.set_xy(16, y + 12)

    def new_page():
        pdf.add_page()
        column_header()

    def group_heading(label, items):
        if pdf.get_y() > 240:
            pdf.add_page()
        a, b = totals(items)
        pdf.set_text_color(24, 44, 82)
        pdf.set_fill_color(233, 239, 251)
        pdf.set_font("NotoML", size=10)
        pdf.set_x(16)
        pdf.multi_cell(178, 7, label, fill=True)
        pdf.set_font("NotoML", size=8)
        pdf.set_text_color(65, 85, 120)
        pdf.set_x(16)
        pdf.multi_cell(178, 6, f"ലഭിച്ചത് {money(a)} · നൽകാനുള്ളത് {money(b)}")
        pdf.ln(2)
        column_header()

    def entry(r, index):
        details = "തീയതി · " + (r["date"] or "രേഖപ്പെടുത്തിയിട്ടില്ല")
        if r["reference"]:
            details += "\nറഫറൻസ് · " + r["reference"]
        values = (r["name"] + "\n" + month_label(r["month"]), money(r["amount"]),
                  PAID if r["paid"] else PENDING,
                  r["recipient"] or "രേഖപ്പെടുത്തിയിട്ടില്ല", details)
        pdf.set_font("NotoML", size=8.5)
        heights = []
        for w, value in zip(widths, values):
            pdf.set_xy(18, 45)
            heights.append(pdf.multi_cell(w - 4, 5, value, dry_run=True, output=MethodReturnValue.HEIGHT))
        height = max(heights) + 4
        # Restore the row position after measuring text.
        y = row_y[0]
        if y + height > 275:
            new_page()
            y = pdf.get_y()
        pdf.set_fill_color(*( (245, 248, 253) if index % 2 == 0 else (255, 255, 255) ))
        pdf.rect(16, y, 178, height, style="F")
        x = 16
        for col, (w, value) in enumerate(zip(widths, values)):
            pdf.set_text_color(*( (35, 104, 78) if col == 2 and r["paid"] else
                                  (136, 85, 35) if col == 2 else (32, 50, 82) ))
            pdf.set_xy(x + 2, y + 2)
            pdf.multi_cell(w - 4, 5, value)
            x += w
        pdf.set_draw_color(220, 228, 240)
        pdf.line(16, y + height, 194, y + height)
        pdf.set_xy(16, y + height)
        row_y[0] = pdf.get_y()

    def entries(items):
        for i, item in enumerate(items):
            row_y[0] = pdf.get_y()
            entry(item, i)

    row_y = [pdf.get_y()]
    def recipient_totals():
        if pdf.get_y() > 225:
            pdf.add_page()
        pdf.set_font("NotoML", size=10)
        pdf.set_text_color(24, 44, 82)
        pdf.set_x(16)
        pdf.multi_cell(178, 7, "സ്വീകർത്താവ് തിരിച്ചുള്ള തുക (Recipient-wise Amounts)", fill=False)
        for recipient, items in recipient_summary(rows).items():
            if pdf.get_y() > 253:
                pdf.add_page()
                pdf.set_font("NotoML", size=10)
                pdf.set_text_color(24, 44, 82)
                pdf.set_x(16)
                pdf.multi_cell(178, 7, "സ്വീകർത്താവ് തിരിച്ചുള്ള തുക (Recipient-wise Amounts)")
            paid, pending = totals(items)
            name = recipient or "സ്വീകർത്താവ് രേഖപ്പെടുത്തിയിട്ടില്ല"
            pdf.set_font("NotoML", size=9)
            pdf.set_text_color(32, 50, 82)
            pdf.set_x(16)
            pdf.multi_cell(178, 6, f"{name}  ·  ലഭിച്ചത് {money(paid)}  ·  നൽകാനുള്ളത് {money(pending)}")
        pdf.ln(4)
        pdf.set_font("NotoML", size=10)
        pdf.set_text_color(24, 44, 82)
        pdf.set_x(16)
        pdf.multi_cell(178, 7, "വിശദമായ രജിസ്റ്റർ (Detailed Register)")
        pdf.ln(1)

    recipient_totals()
    if kind == REPORTS[0]:
        for month, items in grouped(rows, "month").items():
            group_heading(month_label(month) + " (" + datetime.strptime(month, "%Y-%m").strftime("%B %Y") + ")", items)
            entries(sorted(items, key=lambda r: r["name"]))
            pdf.ln(4)
    elif kind == REPORTS[2]:
        for recipient, items in grouped(rows, "recipient").items():
            group_heading("സ്വീകർത്താവ് (Recipient) · " + (recipient or "രേഖപ്പെടുത്തിയിട്ടില്ല"), items)
            entries(items)
            pdf.ln(4)
    else:
        column_header()
        entries(sorted(rows, key=lambda r: (r["month"], r["name"])))
    return bytes(pdf.output())


THEME_CSS = '@font-face {\n  font-family: HASMalayalam;\n  src: url(data:font/ttf;base64,FONT_DATA) format("truetype");\n  font-display: swap;\n}\n:root {\n  --navy:#182c52;\n  --blue:#315ba5;\n  --blue-soft:#e9effb;\n  --ink:#203252;\n  --muted:#586b84;\n  --paper:#fff;\n  --canvas:#f3f6fb;\n  --line:#dce4f0;\n  --copper:#a86d32;\n  --copper-soft:#fff1df;\n}\n[data-testid="stAppViewContainer"] {background:var(--canvas);color:var(--ink)}\nheader[data-testid="stHeader"] {height:0;min-height:0;overflow:hidden;background:transparent}\n[data-testid="stMainBlockContainer"],.block-container {\n  max-width:1420px!important;\n  padding:1rem clamp(1rem,3vw,2.75rem) 2rem!important;\n}\n[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"],\n.block-container > [data-testid="stVerticalBlock"] {gap:.8rem}\n[data-testid="stWidgetLabel"] p,[data-testid="stMarkdownContainer"] p,\n[data-testid="stSelectbox"] label,button p {\n  font-family:HASMalayalam,"Noto Sans Malayalam","Nirmala UI",sans-serif;\n}\n.masthead {\n  position:relative;overflow:hidden;display:flex;align-items:center;gap:17px;\n  border-radius:19px;padding:20px 24px;color:white;\n  background:linear-gradient(112deg,#17284c 0%,#223e70 66%,#315b91 100%);\n  border:1px solid #415a84;box-shadow:0 7px 22px #17284c20;\n}\n.masthead .pattern {\n  position:absolute;right:0;top:0;width:35%;height:100%;opacity:.34;pointer-events:none;\n}\n.masthead::after {\n  content:"";position:absolute;right:0;top:0;bottom:0;width:34%;pointer-events:none;\n  background-image:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'64\' height=\'64\' viewBox=\'0 0 64 64\'%3E%3Cg fill=\'none\' stroke=\'%23eac489\' stroke-width=\'1\'%3E%3Cpath d=\'M32 3 39 20 57 7 44 25 61 32 44 39 57 57 39 44 32 61 25 44 7 57 20 39 3 32 20 25 7 7 25 20Z\'/%3E%3Cpath d=\'M0 0 32 3 64 0 61 32 64 64 32 61 0 64 3 32Z\'/%3E%3C/g%3E%3C/svg%3E");\n  background-size:64px 64px;opacity:.24;mask-image:linear-gradient(to right,transparent,#000 55%);\n}\n.emblem {\n  position:relative;flex:none;width:61px;height:61px;display:grid;place-items:center;\n  color:#f5d49b;background:#243e67;border:1px solid #d3a65d;\n  clip-path:polygon(50% 0,65% 10%,82% 9%,91% 27%,100% 40%,93% 56%,94% 74%,78% 84%,68% 98%,50% 94%,32% 98%,22% 84%,6% 74%,7% 56%,0 40%,10% 27%,18% 9%,36% 10%);\n  font:700 40px/1 "Traditional Arabic",serif;\n}\n.mastcopy {position:relative;min-width:0}\n.mastcopy .kicker {font:700 12px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:#f1cf94}\n.mastcopy h1 {\n  font:700 clamp(23px,3vw,36px)/1.5 HASMalayalam,"Nirmala UI",sans-serif;\n  color:white;margin:0;padding:0;\n}\n.mastcopy p {font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif;color:#dbe7f7;margin:0}\n.sectiontitle {\n  font:700 clamp(19px,2.1vw,27px)/1.55 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);margin:6px 0 1px;\n}\n.muted {font:13px/1.65 HASMalayalam,"Noto Sans Malayalam","Nirmala UI",sans-serif;color:var(--muted)}\n.statsgrid {\n  display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;\n}\n.stat,.rcard,.box,.roster,.nextcard {\n  background:var(--paper);border:1px solid var(--line);border-radius:15px;\n  box-shadow:0 3px 12px #182c520a;min-width:0;\n}\n.stat {\n  position:relative;overflow:hidden;padding:16px 15px 13px;\n  border-top:3px solid var(--blue);transition:box-shadow .18s,transform .18s;\n}\n.stat,.rcard {position:relative;overflow:hidden}\n.stat-head {display:flex;align-items:flex-start;justify-content:space-between;gap:7px}\n.tile-emblem {\n  flex:none;width:34px;height:34px;display:inline-grid;place-items:center;\n  background:#e9effb;color:#315ba5;\n  clip-path:polygon(50% 0,65% 10%,83% 8%,91% 27%,100% 40%,93% 57%,94% 75%,78% 86%,66% 100%,50% 93%,34% 100%,22% 86%,6% 75%,7% 57%,0 40%,9% 27%,17% 8%,35% 10%);\n}\n.tile-emblem svg {width:19px;height:19px}\n.tile-emblem:before {\n  content:"";display:block;width:19px;height:19px;background:currentColor;\n  -webkit-mask:var(--emblem) center/contain no-repeat;\n  mask:var(--emblem) center/contain no-repeat;\n}\n.gold .tile-emblem {background:#fff0d8;color:#925b20}\n.sectiontitle {display:flex;align-items:center;gap:9px}\n.sectiontitle .tile-emblem {width:25px;height:25px;background:#fff1df;color:#a86d32}\n.sectiontitle .tile-emblem svg {width:15px;height:15px}\n.sectiontitle .tile-emblem:before {width:15px;height:15px}\n.stat:after,.rcard:after {\n  content:"";position:absolute;right:-16px;bottom:-19px;width:57px;height:57px;pointer-events:none;\n  background:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 64 64\'%3E%3Cpath fill=\'none\' stroke=\'%23b58a4f\' stroke-width=\'1.2\' d=\'M32 2 39 20 57 7 44 25 61 32 44 39 57 57 39 44 32 62 25 44 7 57 20 39 2 32 20 25 7 7 25 20Z\'/%3E%3C/svg%3E") center/contain;\n  opacity:.23;\n}\n.stat:nth-child(2){border-top-color:#278575}\n.stat.gold {border-top-color:#bd813c;background:#fffaf3}\n.stat:nth-child(4){border-top-color:#7182b0}\n.stat:hover,.rcard:hover {box-shadow:0 8px 20px #182c5218;transform:translateY(-2px)}\n.label {\n  font:600 13px/1.65 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted);\n}\n.value {\n  font:700 clamp(24px,2.8vw,37px)/1.3 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);letter-spacing:-.035em;margin:5px 0;overflow-wrap:anywhere;\n}\n.stat.gold .value {color:#94571f}\n.rcard {padding:17px;transition:box-shadow .18s,transform .18s}\n.rcard .value {font-size:clamp(22px,2.4vw,32px);color:var(--blue)}\n.recipientgrid,.nextgrid {\n  display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;\n}\n.rcard .person {border-top:1px solid var(--line);padding:9px 0;font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif}\n.box {padding:14px}\n.dashgrid {\n  display:grid;grid-template-columns:minmax(0,1.65fr) minmax(230px,1fr);\n  gap:14px;align-items:start;\n}\n.dashpanel {\n  background:var(--paper);border:1px solid var(--line);border-radius:15px;\n  padding:16px;box-shadow:0 3px 12px #182c520a;min-width:0;\n}\n.dashpanel h2 {\n  font:700 18px/1.6 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--navy);margin:0 0 8px;\n}\n.donutrow {display:flex;align-items:center;gap:15px;flex-wrap:wrap}\n.donut {\n  width:100px;height:100px;border-radius:50%;display:grid;place-items:center;flex:none;\n}\n.donutinside {\n  width:75px;height:75px;border-radius:50%;background:white;display:grid;place-items:center;\n  font:700 23px/1 HASMalayalam,"Nirmala UI",sans-serif;color:var(--navy);\n}\n.legendline {\n  display:flex;align-items:center;gap:8px;padding:5px 0;\n  font:13px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted);\n}\n.legenddot {width:10px;height:10px;display:inline-block;border-radius:50%;background:#315ba5}\n.legenddot.wait {background:#d59b53}\n.progress {height:9px;overflow:hidden;border-radius:20px;background:#e4eaf5;margin:8px 0 2px}\n.progress i {display:block;height:100%;border-radius:20px;background:linear-gradient(90deg,#315ba5,#65a7bb)}\n.nextcard {padding:13px 15px;border-left:3px solid #698ac5;background:#f9fbff}\n.schedule-grid {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}\n.schedule-card,.reminder-card {\n  position:relative;background:#fff;border:1px solid var(--line);border-radius:15px;\n  padding:14px 16px;box-shadow:0 3px 12px #182c520a;min-width:0;\n}\n.schedule-card {border-top:3px solid #bd813c}\n.schedule-head {display:flex;align-items:center;gap:9px;color:var(--navy);font-weight:700}\n.schedule-person {\n  display:flex;align-items:baseline;justify-content:space-between;gap:8px;\n  padding:8px 0;border-bottom:1px solid var(--line);font-size:13px;overflow-wrap:anywhere;\n}\n.schedule-person span,.schedule-total {color:var(--muted);white-space:nowrap}\n.schedule-total {font-size:12px;padding-top:8px}\n.reminder-card {border-left:3px solid var(--copper)}\n.reminder-card p {margin:8px 0 0;font:14px/1.8 HASMalayalam,"Nirmala UI",sans-serif;color:var(--ink)}\n.roster {padding:8px 16px}\n.rosterrow {\n  display:flex;align-items:center;gap:11px;padding:11px 0;\n  border-bottom:1px solid var(--line);\n}\n.rosterrow:last-child {border-bottom:0}\n.initial {\n  width:37px;height:37px;border-radius:12px;background:var(--blue-soft);color:var(--blue);\n  display:grid;place-items:center;flex:none;font:700 18px/1 HASMalayalam,"Nirmala UI",sans-serif;\n}\n.rostername {flex:1;min-width:0;overflow-wrap:anywhere;font:700 14px/1.6 HASMalayalam,"Nirmala UI",sans-serif}\n.tag {\n  display:inline-block;border-radius:20px;padding:4px 9px;font:600 11px/1.6 HASMalayalam,"Nirmala UI",sans-serif;\n  background:#e4f3ee;color:#23684e;white-space:nowrap;\n}\n.tag.wait {background:var(--copper-soft);color:#885523}\n[data-testid="stSelectbox"] [data-baseweb="select"] > div,\n[data-testid="stMultiSelect"] [data-baseweb="select"] > div,\n[data-testid="stTextInput"] input {\n  border-radius:11px!important;background:#fff!important;border-color:var(--line)!important;\n}\n[data-testid="stDownloadButton"] button {\n  border-radius:11px;background:var(--blue);color:#fff;border:1px solid var(--blue);\n}\n[data-testid="stDownloadButton"] button:hover {background:var(--navy);color:white}\n[data-testid="stDataFrame"],[data-testid="stExpander"] {border-radius:12px;overflow:hidden}\n.st-key-has_top_menu {\n  background:#fff;border:1px solid var(--line);border-radius:15px;\n  padding:5px 7px;box-shadow:0 3px 12px #182c520a;\n}\n.st-key-has_top_menu button {\n  border:1px solid transparent!important;border-radius:9px!important;\n  background:transparent!important;color:var(--ink)!important;\n  font-family:HASMalayalam,"Noto Sans Malayalam","Nirmala UI",sans-serif!important;\n  white-space:nowrap;min-height:36px;transition:background .18s,color .18s;\n}\n.st-key-has_top_menu button:hover {background:var(--blue-soft)!important;color:var(--blue)!important}\n.st-key-has_top_menu button[aria-pressed="true"],\n.st-key-has_top_menu button[aria-checked="true"],\n.st-key-has_top_menu button[data-selected="true"],\n.st-key-has_top_menu button[kind="pillsActive"],\n.st-key-has_top_menu button[data-testid="stBaseButton-pillsActive"] {\n  background:var(--navy)!important;color:white!important;border-color:var(--navy)!important;\n}\n.st-key-has_top_menu button[aria-checked="true"] p,\n.st-key-has_top_menu button[aria-checked="true"] [data-testid="stIconMaterial"] {color:#fff!important}\n.ledger-frame {\n  border:1px solid var(--line);border-radius:15px;overflow:hidden;\n  background:var(--paper);box-shadow:0 3px 12px #182c520a;\n}\n.ledger {\n  width:100%;border-collapse:collapse;font:14px/1.65 HASMalayalam,"Nirmala UI",sans-serif;\n  color:var(--ink);table-layout:auto;\n}\n.ledger th {\n  text-align:left;padding:11px 13px;background:var(--navy);color:#fff;\n  font-size:12px;font-weight:600;vertical-align:middle;\n}\n.ledger td {padding:10px 13px;border-top:1px solid var(--line);vertical-align:middle;overflow-wrap:anywhere}\n.ledger tbody tr:nth-child(even) {background:#f5f8fd}\n.ledger tbody tr:hover {background:#eaf1fc}\n.ledger-person {display:flex;align-items:center;gap:9px;min-width:115px}\n.ledger-index {\n  width:31px;height:31px;border-radius:9px;background:var(--blue-soft);color:var(--blue);\n  display:grid;place-items:center;flex:none;font:700 12px/1 HASMalayalam,sans-serif;\n}\n.ledger-person b {display:block;color:var(--navy)}\n.ledger-person small,.ledger-detail {font-size:12px;color:var(--muted)}\n.ledger-amount {font-weight:700;color:var(--navy);white-space:nowrap}\n.report-cover {\n  position:relative;overflow:hidden;border-radius:16px;padding:17px 20px;\n  background:linear-gradient(110deg,#182c52,#315b91);color:white;\n  border:1px solid #415a84;box-shadow:0 5px 15px #182c521c;\n}\n.report-cover:after {\n  content:"";position:absolute;right:-18px;top:-46px;width:135px;height:135px;\n  border:1px solid #eac48966;border-radius:50%;box-shadow:0 0 0 16px #eac48918,0 0 0 32px #eac48910;\n  pointer-events:none;\n}\n.report-cover .report-kicker {color:#f0cf96;font:700 12px/1.6 HASMalayalam,"Nirmala UI",sans-serif}\n.report-cover h2 {color:white;font:700 23px/1.6 HASMalayalam,"Nirmala UI",sans-serif;margin:0}\n.report-cover p {color:#dce8fa;font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif;margin:0}\n.report-preview {\n  border-left:3px solid var(--copper);padding:10px 14px;background:#fffaf3;border-radius:9px;\n  font:600 13px/1.7 HASMalayalam,"Nirmala UI",sans-serif;color:var(--ink);\n}\n.st-key-report_filters {\n  background:#fff;border:1px solid var(--line)!important;border-radius:16px!important;\n  box-shadow:0 3px 12px #182c520a;\n}\n[data-tag] {background:var(--blue-soft)!important;color:var(--navy)!important;border-radius:8px!important}\n[data-tag] button {color:var(--navy)!important;background:transparent!important}\n[data-testid="stDownloadButton"] button {background:var(--blue);color:white;border-color:var(--blue)}\n[data-testid="stDownloadButton"] button:hover {background:var(--navy);color:white}\n@media(max-width:960px) {\n  .recipientgrid {grid-template-columns:repeat(2,minmax(0,1fr))}\n  .schedule-grid {grid-template-columns:repeat(2,minmax(0,1fr))}\n}\n@media(max-width:600px) {\n  [data-testid="stMainBlockContainer"],.block-container {padding:.65rem .75rem 1.25rem!important}\n  .masthead {padding:14px 13px;gap:10px;border-radius:15px}\n  .emblem {width:44px;height:44px;font-size:29px}\n  .mastcopy h1 {font-size:19px;line-height:1.5}\n  .mastcopy p,.mastcopy .longbrand {display:none}\n  .masthead::after {width:24%;opacity:.13}\n  .masthead .pattern {width:27%;opacity:.2}\n  .statsgrid {gap:8px;grid-template-columns:repeat(2,minmax(0,1fr))}\n  .stat {padding:10px 11px}\n  .value {font-size:24px}\n  .label,.muted {font-size:12px}\n  .recipientgrid,.nextgrid,.schedule-grid {grid-template-columns:1fr}\n  .roster {padding:5px 10px}\n  .dashgrid {grid-template-columns:1fr;gap:9px}\n  .dashpanel {padding:12px}\n  .donut {width:66px;height:66px}\n  .donutinside {width:48px;height:48px;font-size:17px}\n  .donutrow {gap:10px}\n  .ledger-frame {border:0;background:transparent;box-shadow:none;overflow:visible}\n  .ledger,.ledger tbody,.ledger tr,.ledger td {display:block;width:100%}\n  .ledger thead {position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}\n  .ledger tbody tr {\n    margin:0 0 10px;background:#fff!important;border:1px solid var(--line);\n    border-radius:13px;overflow:hidden;box-shadow:0 2px 8px #182c5209;padding:4px 11px;\n  }\n  .ledger td {padding:6px 0;border-top:1px solid #e7edf5;white-space:normal}\n  .ledger td:first-child {border:0;padding:8px 0}\n  .ledger td:not(:first-child) {display:flex;align-items:baseline;justify-content:space-between;gap:8px}\n  .ledger td:not(:first-child):before {\n    content:attr(data-label);font-size:11px;color:var(--muted);font-weight:600;flex:none;\n  }\n  .report-cover {padding:12px 14px}\n  .report-cover h2 {font-size:19px}\n  [data-testid="stHorizontalBlock"] {flex-wrap:wrap;gap:.5rem}\n  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {\n    flex:1 1 100%!important;min-width:100%!important;\n  }\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n\n.brand-strip {display:flex;align-items:center;gap:10px;padding:2px 2px 5px;color:var(--navy)}\n.brand-strip .emblem {width:42px;height:42px;font-size:28px}\n.brand-name {font:700 16px/1.5 HASMalayalam,"Nirmala UI",sans-serif}\n.brand-sub {font:12px/1.5 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted)}\n.page-cover {\n position:relative;overflow:hidden;display:flex;align-items:center;gap:14px;\n padding:15px 20px;border-radius:16px;background:linear-gradient(110deg,#182c52,#294b7c);\n border:1px solid #405a82;color:#fff;box-shadow:0 4px 15px #182c521c;\n}\n.page-cover:after {\n content:"";position:absolute;right:0;top:0;bottom:0;width:32%;pointer-events:none;\n background-image:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'64\' height=\'64\' viewBox=\'0 0 64 64\'%3E%3Cpath fill=\'none\' stroke=\'%23eac489\' stroke-width=\'1\' d=\'M32 3 39 20 57 7 44 25 61 32 44 39 57 57 39 44 32 61 25 44 7 57 20 39 3 32 20 25 7 7 25 20Z\'/%3E%3C/svg%3E");\n opacity:.3;mask-image:linear-gradient(to right,transparent,#000 50%);\n}\n.cover-icon .tile-emblem {width:46px;height:46px;background:#38547e;color:#f4ce90}\n.cover-icon .tile-emblem:before {width:24px;height:24px}\n.cover-copy {position:relative;min-width:0;z-index:1}\n.cover-copy h1 {font:700 clamp(20px,2.4vw,30px)/1.5 HASMalayalam,"Nirmala UI",sans-serif;color:#fff;margin:0}\n.cover-copy p {font:13px/1.7 HASMalayalam,"Nirmala UI",sans-serif;color:#e0eafb;margin:0}\n.cover-kicker {font:700 11px/1.5 HASMalayalam,"Nirmala UI",sans-serif;color:#f1cf94}\n.period-chip {display:inline-block;padding:4px 10px;border:1px solid #d9e2f0;border-radius:20px;background:#e9effb;color:#263f70;font:600 12px/1.6 HASMalayalam,sans-serif}\n[data-testid="stAppViewContainer"],[data-testid="stMain"] {color-scheme:light}\n[data-testid="stSelectbox"] [data-baseweb="select"] > div,\n[data-testid="stMultiSelect"] [data-baseweb="select"] > div,\n[data-testid="stTextInput"] input,[data-testid="stNumberInput"] input,\n[data-testid="stDateInput"] input {background:#fff!important;color:#203252!important;border-color:#b8c8df!important}\n[data-baseweb="select"] input,[data-baseweb="select"] span,\n[data-testid="stTextInput"] input,[data-testid="stWidgetLabel"] p,\n[data-testid="stCheckbox"] label p {color:#203252!important}\n[data-baseweb="select"] input::placeholder,[data-testid="stTextInput"] input::placeholder {color:#586b84!important;opacity:1}\n[data-baseweb="popover"],[data-baseweb="menu"],[role="listbox"] {background:#fff!important;color:#203252!important;color-scheme:light}\n[role="option"] {background:#fff!important;color:#203252!important}\n[role="option"]:hover,[role="option"][aria-selected="true"] {background:#e1eafa!important;color:#182c52!important}\n[data-testid="stCheckbox"] label {color:#203252!important}\ninput[type="checkbox"] {accent-color:#315ba5}\n[role="checkbox"] {border-color:#607ba8!important}\n[role="checkbox"][aria-checked="true"] {background:#315ba5!important;color:white!important}\n[data-testid="stLinkButton"] a {background:#17634f!important;color:white!important;border:1px solid #17634f!important;border-radius:10px}\n[data-testid="stLinkButton"] a p {color:white!important}\n@keyframes has-reveal {from {opacity:.78;transform:translateY(5px)} to {opacity:1;transform:translateY(0)}}\n@keyframes has-progress {from {transform:scaleX(.05)} to {transform:scaleX(1)}}\n.stat,.rcard,.schedule-card,.reminder-card,.ledger-frame,.dashpanel,.page-cover {\n animation:has-reveal .38s ease-out both;\n}\n.stat:nth-child(2),.rcard:nth-child(2),.schedule-card:nth-child(2) {animation-delay:.045s}\n.stat:nth-child(3),.rcard:nth-child(3),.schedule-card:nth-child(3) {animation-delay:.09s}\n.stat:nth-child(4) {animation-delay:.13s}\n.progress i {transform-origin:left;animation:has-progress .65s ease-out both}\n@media(max-width:600px) {\n .brand-strip .emblem {width:34px;height:34px;font-size:23px}\n .brand-name {font-size:14px}\n .page-cover {padding:11px 12px;gap:9px;border-radius:13px}\n .cover-icon .tile-emblem {width:34px;height:34px}\n .cover-icon .tile-emblem:before {width:18px;height:18px}\n .cover-copy h1 {font-size:19px}\n .cover-copy p {font-size:12px}\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n.strip-name {font:700 16px/1.4 HASMalayalam,"Nirmala UI",sans-serif;color:var(--navy)}\n.strip-caption {font:12px/1.5 HASMalayalam,"Nirmala UI",sans-serif;color:var(--muted)}\n.period-chip .tile-emblem {width:18px;height:18px;vertical-align:middle;margin-right:6px}\n.period-chip .tile-emblem:before {width:11px;height:11px}\n.reminder-copy {padding:9px 0;color:var(--ink);font:14px/1.8 HASMalayalam,"Nirmala UI",sans-serif}\n[class*="st-key-reminder_card_"] {background:#fff;border-color:var(--line)!important;border-radius:15px!important}\n/* Keep widgets legible on dark operating systems and in portal menus. */\n:root,html,body {color-scheme:light!important}\n[data-testid="stApp"],[data-testid="stAppViewContainer"],[data-testid="stMain"] {\n color-scheme:light!important;background-color:#f3f6fb;color:#203252;\n}\n[data-testid="stRadio"] label,[data-testid="stRadio"] label p,\n[data-testid="stRadio"] [role="radiogroup"],[data-testid="stCheckbox"] label,\n[data-testid="stCheckbox"] label p {color:#203252!important}\n[data-testid="stRadio"] label > div:first-child,\n[data-testid="stCheckbox"] label > div:first-child {\n background:#fff!important;border-color:#607ba8!important;\n}\n[data-testid="stRadio"] label:has(input:checked) > div:first-child,\n[data-testid="stCheckbox"] label:has(input:checked) > div:first-child {\n background:#315ba5!important;border-color:#315ba5!important;\n}\n[data-baseweb="select"],[data-baseweb="popover"],[data-baseweb="menu"],\n[role="listbox"],[role="option"] {color-scheme:light!important;color:#203252!important}\n[data-baseweb="select"] > div,[data-baseweb="select"] input {\n background-color:#fff!important;color:#203252!important;\n}\n[data-baseweb="select"] [data-tag] {background:#dce7fa!important;color:#203252!important}\n[data-baseweb="select"] [data-tag] * {color:#203252!important}\n[role="option"] * {color:inherit!important}\n[data-testid="stLinkButton"] a,[data-testid="stDownloadButton"] button {\n background:linear-gradient(110deg,#243f74,#315ba5)!important;\n border:1px solid #315ba5!important;color:#fff!important;border-radius:11px!important;\n box-shadow:0 3px 9px #182c5220;\n transition:box-shadow .2s ease,transform .2s ease;\n}\n[data-testid="stLinkButton"] a *,[data-testid="stDownloadButton"] button * {color:#fff!important}\n[data-testid="stLinkButton"] a:hover,[data-testid="stDownloadButton"] button:hover {\n box-shadow:0 5px 13px #182c5230;transform:translateY(-1px);\n}\n.stat {background:linear-gradient(135deg,#fff 25%,#edf3ff 100%)}\n.stat.gold {background:linear-gradient(135deg,#fffaf3,#ffedcf)}\n.stat:nth-child(2) {background:linear-gradient(135deg,#fff,#e5f4ee)}\n.stat:nth-child(4) {background:linear-gradient(135deg,#fff,#eaeafb)}\n.dashpanel,.rcard,.schedule-card {background:linear-gradient(145deg,#fff 45%,#f2f6ff)}\n.receipt-heading {margin-top:13px;border-top:1px solid #dce4f0;padding-top:10px;\n color:#182c52;font-weight:700;font-size:14px}\n.receipt-line {padding:7px 0;border-bottom:1px solid #e2e9f3;font-size:13px;color:#203252}\n.receipt-line b,.receipt-line span,.receipt-line small {display:block}\n.receipt-line span,.receipt-line small {color:#586b84}\n.reminder-copy {white-space:pre-line;direction:plaintext}\n@keyframes has-fade-in {from {opacity:.88} to {opacity:1}}\n[data-testid="stMainBlockContainer"] {animation:has-fade-in .32s ease-out}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n.dashboard-main {\n display:grid;grid-template-columns:minmax(0,1.12fr) minmax(0,.9fr) minmax(0,1fr);\n gap:12px;align-items:stretch;\n}\n.main-tile {min-width:0;padding:13px 15px}\n.main-tile h2 {display:flex;align-items:center;gap:8px;font-size:17px;margin:0 0 9px}\n.main-tile h2 .tile-emblem {width:28px;height:28px}\n.main-tile h2 .tile-emblem:before {width:16px;height:16px}\n.main-tile .rosterrow {padding:6px 0;gap:7px}\n.main-tile .initial {width:27px;height:27px;border-radius:8px;font-size:12px}\n.main-tile .rostername {font-size:13px}\n.main-tile .tag {padding:3px 6px;font-size:10px}\n.main-tile .receipt-line:first-of-type {padding-top:2px}\n.main-tile .donut {width:76px;height:76px}\n.main-tile .donutinside {width:56px;height:56px;font-size:18px}\n.tile-more summary {cursor:pointer;color:#315ba5;font-size:12px;font-weight:600;padding:7px 0}\n.tile-more summary:focus-visible {outline:2px solid #315ba5;outline-offset:2px}\n@media(max-width:900px) {\n .dashboard-main {grid-template-columns:repeat(2,minmax(0,1fr))}\n .dashboard-main .main-tile:last-child {grid-column:1 / -1}\n}\n@media(max-width:600px) {\n .dashboard-main {grid-template-columns:1fr;gap:8px}\n .dashboard-main .main-tile:last-child {grid-column:auto}\n .main-tile {padding:10px 12px}\n .main-tile h2 {font-size:16px;margin-bottom:6px}\n}\n.outstanding-scroll {max-height:300px;overflow-y:auto;overscroll-behavior:contain;padding-right:4px}\n.outstanding-scroll .rosterrow {padding:7px 0}\n.outstanding-scroll .rostername {font-size:13px}\n.outstanding-scroll .muted {font-size:12px}\n@media(max-width:600px) {\n .outstanding-scroll {max-height:245px}\n}\n/* Persistent navigation */\n.st-key-has_navigation_shell {\n position:sticky!important;top:0;z-index:1000;\n background:#f3f6fb!important;overflow:visible!important;\n padding:5px 0 8px!important;gap:6px!important;\n box-shadow:0 5px 10px #182c520a;\n}\n.st-key-has_navigation_shell [data-testid="stVerticalBlock"] {overflow:visible!important}\n.cover-english,.heading-english {\n display:block;font:500 12px/1.5 HASMalayalam,"Nirmala UI",sans-serif;\n letter-spacing:0;\n}\n.cover-english {color:#c9daf5;margin-top:1px;font-size:14px}\n.heading-english {color:#586b84;font-size:11px}\n.sectiontitle > span,.main-tile h2 > span:not(.tile-emblem) {min-width:0}\n.main-tile h2 {align-items:center}\n@media print {\n .st-key-has_navigation_shell {position:static!important;box-shadow:none!important}\n}\n/* Streamlit wraps each element in a short layout wrapper. Let the sticky\n   navigation participate in the full page layout instead of that wrapper. */\n[data-testid="stLayoutWrapper"]:has(> .st-key-has_navigation_shell) {\n display:contents!important;\n}\n\n/* Navigation remains at the top on every screen. */\n.st-key-has_top_menu button[aria-checked="true"],\n.st-key-has_top_menu button[aria-pressed="true"],\n.st-key-has_top_menu button[data-testid="stBaseButton-pillsActive"],\n.st-key-has_top_menu button[kind="pillsActive"] {\n background:#e3edfc!important;color:#244775!important;border-color:#b9cdec!important;\n}\n.st-key-has_top_menu button[aria-checked="true"] *,\n.st-key-has_top_menu button[aria-pressed="true"] * {color:#244775!important}\n.brand-logo {width:44px;height:44px;flex:none;border-radius:13px;box-shadow:0 3px 9px #182c5222}\n.dashboard-main .main-tile {\n position:relative;overflow:hidden;border:1px solid #d2dff1;border-top:3px solid #7696c7;\n background:linear-gradient(145deg,#fff 32%,#edf4ff 100%);\n box-shadow:0 5px 16px #203d7210;\n}\n.dashboard-main .main-tile:nth-child(2) {\n border-top-color:#76a89b;background:linear-gradient(145deg,#fff 32%,#eaf6f1 100%);\n}\n.dashboard-main .main-tile:nth-child(3) {\n border-top-color:#c6a16a;background:linear-gradient(145deg,#fff 32%,#fff4e2 100%);\n}\n.main-tile:after {\n content:"";position:absolute;right:-20px;top:-23px;width:78px;height:78px;\n border:1px solid #b7925040;border-radius:50%;box-shadow:0 0 0 9px #b7925010,0 0 0 18px #b792500a;\n pointer-events:none;\n}\n.due-count,.due-month {display:inline-block;border-radius:20px;padding:3px 8px;font:600 10px/1.5 HASMalayalam,sans-serif}\n.due-count {margin-left:6px;background:#e7eefb;color:#315482;vertical-align:middle}\n.due-months {display:flex;flex-wrap:wrap;gap:4px;margin:5px 0}\n.due-month.current {background:#fff0d8;color:#8a4c08;border:1px solid #f0c78c}\n.due-month.past {background:#fde8e8;color:#9e3030;border:1px solid #efb7b7}\n.due-month.future {background:#e6efff;color:#315482;border:1px solid #c4d7f4}\n.chart-legend {display:flex;flex-wrap:wrap;gap:14px;margin-bottom:12px;color:#435977;font-size:13px}\n.chart-legend span {display:flex;align-items:center;gap:6px}\n.chart-scroll {overflow-x:auto}\n.chart-bars {display:flex;align-items:end;gap:8px;min-width:460px;padding:8px 4px}\n.chart-column {flex:1;min-width:32px;text-align:center;font-size:10px;color:#435977}\n.bar-pair {height:130px;display:flex;align-items:end;justify-content:center;gap:3px;border-bottom:1px solid #c9d7e8;margin-bottom:5px}\n.bar-pair i {width:34%;border-radius:5px 5px 0 0;transform-origin:bottom;animation:bar-grow .55s ease-out both}\n.bar-paid {background:linear-gradient(#719bd9,#315ba5)}\n.bar-due {background:linear-gradient(#edc183,#ba803b)}\n@keyframes bar-grow {from {transform:scaleY(.05)} to {transform:scaleY(1)}}\n.month-summary-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:9px}\n.month-summary {display:flex;flex-direction:column;gap:4px;background:#fff;border:1px solid #dce4f0;\n border-radius:12px;padding:11px;font-size:12px;color:#435977}\n.month-summary b {color:#182c52}\n@media(max-width:767px) {\n .st-key-has_navigation_shell {padding:3px 0 5px!important}\n .st-key-has_top_menu {\n  position:static!important;width:100%!important;max-width:100%!important;\n  padding:4px!important;margin:0!important;border-radius:11px!important;\n  background:#fff!important;box-shadow:0 2px 8px #182c5210!important;\n }\n .st-key-has_top_menu [role="radiogroup"] {\n  display:flex!important;flex-wrap:nowrap!important;justify-content:flex-start!important;\n  gap:4px!important;overflow-x:auto!important;scrollbar-width:thin;width:100%!important;\n }\n .st-key-has_top_menu button {\n  flex:0 0 auto!important;min-width:max-content!important;width:auto!important;\n  min-height:36px!important;padding:5px 9px!important;white-space:nowrap!important;\n }\n .st-key-has_top_menu button p {font-size:12px!important;white-space:nowrap!important}\n .brand-logo {width:36px;height:36px;border-radius:10px}\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n.brand-loading {display:flex;align-items:center;gap:12px;padding:12px 15px;border-radius:14px;\n background:linear-gradient(110deg,#fff,#e6efff);color:#244775;font-weight:700}\n.brand-loading small {display:block;font-weight:500;color:#586b84}\n.brand-loading .brand-logo {animation:brand-breathe 1.3s ease-in-out infinite}\n@keyframes brand-breathe {50% {opacity:.65;transform:scale(.97)}}\n.rcard,.schedule-card,.reminder-card,.month-summary {animation:has-reveal .32s ease-out both}\n.st-key-has_top_menu button {transition:background .18s ease,border-color .18s ease!important}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n.st-key-has_top_menu button[aria-checked="true"] p,\n.st-key-has_top_menu button[aria-checked="true"] [data-testid="stIconMaterial"],\n.st-key-has_top_menu button[aria-checked="true"] span,\n.st-key-has_top_menu button[data-selected="true"] p,\n.st-key-has_top_menu button[data-selected="true"] [data-testid="stIconMaterial"] {\n color:#244775!important;\n}\n@media(max-width:767px) {\n .st-key-has_top_menu [role="radiogroup"] {scrollbar-width:thin;scrollbar-color:#b9cdec transparent}\n}\n/* Selected tabs */\n.st-key-has_top_menu button[aria-checked="true"],\n.st-key-has_top_menu button[data-selected="true"],\n.st-key-has_top_menu button[aria-pressed="true"] {\n background:#cbdcf5!important;border-color:#89a9d8!important;color:#173e72!important;\n box-shadow:inset 0 -2px 0 #88a9db;\n}\n.st-key-has_top_menu button[aria-checked="true"] p,\n.st-key-has_top_menu button[aria-checked="true"] span,\n.st-key-has_top_menu button[aria-checked="true"] [data-testid="stIconMaterial"] {\n color:#173e72!important;\n}\n/* Malayalam calendar cards */\n.calendar-heading {\n font:700 17px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:#182c52;\n padding:3px 0;\n}\n.calendar-grid {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}\n.calendar-card {\n border:1px solid #d3e0f1;border-radius:16px;padding:14px 16px;min-width:0;\n background:linear-gradient(135deg,#fff 35%,#eaf2ff);box-shadow:0 4px 12px #182c5210;\n animation:has-reveal .38s ease-out both;\n}\n.calendar-card:nth-child(2) {background:linear-gradient(135deg,#fff 35%,#e7f3ed);border-color:#c9e2d5}\n.calendar-card:nth-child(3) {background:linear-gradient(135deg,#fff 35%,#fff0da);border-color:#ebd6b4}\n.calendar-title {display:flex;align-items:center;gap:8px;font:700 14px/1.5 HASMalayalam,sans-serif;color:#203252}\n.calendar-title small {display:block;color:#586b84;font-size:11px;font-weight:500}\n.calendar-card strong {display:block;margin:8px 0 2px;font:700 clamp(17px,2vw,24px)/1.5 HASMalayalam,sans-serif;color:#182c52}\n.calendar-card .muted {font-size:11px}\n/* Monthly breakdown */\n.month-summary-grid {grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}\n.month-summary {\n position:relative;overflow:hidden;border:1px solid #d2dff1;border-top:3px solid #799bc9;\n border-radius:15px;padding:13px 15px;background:linear-gradient(140deg,#fff 35%,#edf4ff);\n box-shadow:0 4px 12px #182c5210;gap:6px;\n font:500 12px/1.6 HASMalayalam,"Nirmala UI",sans-serif;color:#435977;\n}\n.month-summary:nth-child(3n+2) {border-top-color:#81ad9b;background:linear-gradient(140deg,#fff 35%,#eaf5ef)}\n.month-summary:nth-child(3n+3) {border-top-color:#c6a16a;background:linear-gradient(140deg,#fff 35%,#fff2df)}\n.month-summary b {font-size:16px;border-bottom:1px solid #dce4f0;padding-bottom:5px;color:#182c52}\n.month-summary:after {\n content:"";position:absolute;right:-24px;top:-28px;width:65px;height:65px;border-radius:50%;\n border:1px solid #bc98584d;box-shadow:0 0 0 8px #bc985810;pointer-events:none;\n}\n@media(max-width:700px) {\n .calendar-grid {grid-template-columns:1fr;gap:8px}\n .calendar-card {padding:10px 12px}\n .calendar-card strong {margin:4px 0 0}\n .month-summary-grid {grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}\n .month-summary {padding:9px;font-size:11px}\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n.calendar-grid {grid-template-columns:minmax(0,1fr) minmax(0,1.35fr);align-items:stretch}\n.calendar-card:nth-child(2),.calendar-card.hijri-card {\n background:linear-gradient(135deg,#fff 35%,#e7f3ed);border-color:#c9e2d5;\n}\n.friday-badge {display:inline-block;padding:3px 10px;border-radius:20px;background:#fff0d8;\n color:#805015;font-size:12px;vertical-align:middle}\n.daily-dhikr {margin-top:10px;padding:9px 11px;border-radius:11px;background:#ffffffa8;\n border:1px solid #cfe2d7;color:#234d40}\n.daily-dhikr.friday {background:#fff4de;border-color:#dfbe83;color:#714710}\n.daily-dhikr b,.daily-dhikr small {display:block;font-size:12px}\n.arabic-dhikr {font:500 23px/1.8 "Noto Naskh Arabic","Traditional Arabic",serif;text-align:right}\n.daily-dhikr a {color:inherit;text-decoration:underline}\n@media(max-width:700px) {.calendar-grid {grid-template-columns:1fr}}\n/* Coordinated page headers and selected navigation */\n.page-cover-1 {background:linear-gradient(110deg,#182c52,#315b91)}\n.page-cover-2 {background:linear-gradient(110deg,#182c52,#315b91)}\n.page-cover-3 {background:linear-gradient(110deg,#253757,#536a94)}\n.page-cover-4 {background:linear-gradient(110deg,#213b46,#34766b)}\n.page-cover-5 {background:linear-gradient(110deg,#282e58,#4d5792)}\n.page-cover-6 {background:linear-gradient(110deg,#183b38,#367467)}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(1) {--tab-tint:#cbdcf5;--tab-edge:#89a9d8}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(2) {--tab-tint:#d4e3f7;--tab-edge:#91acd3}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(3) {--tab-tint:#d3e2fa;--tab-edge:#83a5d6}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(4) {--tab-tint:#dce4f2;--tab-edge:#9aaecd}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(5) {--tab-tint:#d2e9e3;--tab-edge:#85b6a6}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(6) {--tab-tint:#e0e1f5;--tab-edge:#a6a9d7}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(7) {--tab-tint:#d2e8dd;--tab-edge:#8cb7a2}\n.st-key-has_top_menu [role="radiogroup"] > button[aria-checked="true"] {\n background-color:var(--tab-tint,#cbdcf5)!important;\n background-image:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'32\' height=\'32\' viewBox=\'0 0 32 32\'%3E%3Cpath fill=\'none\' stroke=\'%2394a9c4\' stroke-opacity=\'.32\' d=\'M16 2l4 9 10 5-10 4-4 10-4-10-10-4 10-5z\'/%3E%3C/svg%3E"),\n  linear-gradient(130deg,#ffffffa0,var(--tab-tint,#cbdcf5))!important;\n background-position:right center,center!important;border-color:var(--tab-edge,#89a9d8)!important;\n}\n.prayer-board {\n border:1px solid #c9ded5;border-radius:16px;padding:14px;\n background:linear-gradient(140deg,#fff 30%,#e9f4ef);box-shadow:0 4px 14px #182c5210;\n animation:has-reveal .38s ease-out both;\n}\n.next-prayer {display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:12px;\n background:linear-gradient(110deg,#dceee4,#f3f8ef);border:1px solid #bbd8c7;color:#234d40}\n.next-prayer b,.next-prayer small {display:block}\n.next-prayer b {font-size:19px}\n.next-prayer small {font-size:11px}\n.prayer-times {display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;margin:10px 0}\n.prayer-time {display:flex;flex-direction:column;gap:3px;background:#fff;border:1px solid #d7e5dd;\n border-radius:10px;padding:9px;color:#203252;font-size:13px}\n.prayer-time span {color:#476458;font-weight:600}\n@media(max-width:600px) {\n .prayer-times {grid-template-columns:repeat(2,minmax(0,1fr))}\n .prayer-board {padding:10px}\n}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n/* Dashboard calendar pair and blue reminder theme */\n.dashboard-calendars {grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:12px}\n.dashboard-calendars .hijri-card {\n background:linear-gradient(135deg,#fff 30%,#e6efff);border-color:#c5d7ef;\n}\n.page-cover-4 {background:linear-gradient(110deg,#182c52,#315b91)}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(5) {--tab-tint:#d3e2fa;--tab-edge:#83a5d6}\n.prayer-board {background:linear-gradient(140deg,#fff 30%,#e7efff);border-color:#c5d7ef}\n.next-prayer {background:linear-gradient(110deg,#d9e7fb,#f0f5ff);border-color:#b6cceb;color:#203b66}\n.prayer-time {border-color:#d2e0f3}\n.prayer-time span {color:#355784}\n.daily-dhikr {background:linear-gradient(135deg,#fff,#e8f0ff);border-color:#c5d7ef;color:#203b66}\n.daily-dhikr.friday {background:#fff4de;border-color:#dfbe83;color:#714710}\n@media(max-width:700px) {.dashboard-calendars {grid-template-columns:1fr}}\n/* Daily guide cards */\n.page-cover-6 {background:linear-gradient(110deg,#182c52,#315b91)}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(7) {--tab-tint:#d3e2fa;--tab-edge:#83a5d6}\n.prayer-board {position:relative;overflow:hidden;padding:16px}\n.prayer-time {\n position:relative;overflow:hidden;align-items:flex-start;gap:5px;padding:12px;\n background:linear-gradient(145deg,#fff 35%,#edf4ff);border:1px solid #c5d7ef;\n border-radius:14px;box-shadow:0 3px 8px #203b6610;\n animation:has-reveal .4s ease-out both;\n transition:transform .18s ease,box-shadow .18s ease;\n}\n.prayer-time:hover {transform:translateY(-2px);box-shadow:0 5px 14px #203b6620}\n.prayer-time:after,.daily-dhikr:after {\n content:"";position:absolute;pointer-events:none;width:66px;height:66px;\n right:-29px;top:-27px;border:1px solid #8ca9d26b;border-radius:50%;\n box-shadow:0 0 0 7px #89a7d219,0 0 0 14px #89a7d20c;\n}\n.prayer-time .tile-emblem,.dhikr-label .tile-emblem {width:32px;height:32px}\n.prayer-time .tile-emblem:before,.dhikr-label .tile-emblem:before {width:17px;height:17px}\n.prayer-time b {font-size:15px;color:#203b66}\n.prayer-time span:not(.tile-emblem) {font-size:16px;font-variant-numeric:tabular-nums}\n.prayer-time.is-next {border-color:#729bd4;background:linear-gradient(140deg,#e3edff,#cbdcf5)}\n.prayer-time small {color:#315b91;font-size:11px;font-weight:700}\n.daily-dhikr {\n position:relative;overflow:hidden;padding:16px;border-radius:16px;\n box-shadow:0 4px 12px #203b6612;animation:has-reveal .4s ease-out both;\n}\n.dhikr-label {display:flex;align-items:center;gap:9px}\n.arabic-dhikr {\n margin:10px 0;padding:8px 12px;border-radius:10px;background:#ffffffa6;\n color:#203b66;line-height:1.9;\n}\n.daily-dhikr small {line-height:1.8}\n/* Local clock and animated values */\n.local-clock {\n display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;\n padding:12px;margin-bottom:10px;border:1px solid #c5d7ef;border-radius:14px;\n background:linear-gradient(120deg,#edf4ff,#dce8fc);color:#203b66;\n}\n.local-clock b,.local-clock small {display:block}\n.local-clock small {font-size:11px;color:#48658a}\n.has-flip-clock {display:flex;align-items:center;gap:3px;font-variant-numeric:tabular-nums}\n.flip-digit {\n display:inline-grid;place-items:center;position:relative;isolation:isolate;\n width:clamp(22px,4vw,36px);height:clamp(34px,5vw,48px);border-radius:6px;\n background:linear-gradient(to bottom,#315b91 0%,#315b91 49%,#203b66 50%,#182c52 100%);\n color:#fff;font:700 clamp(20px,3vw,30px)/1 system-ui,sans-serif;\n box-shadow:0 2px 4px #182c5230;transform-origin:center;\n}\n.clock-separator {font-weight:700;color:#315b91}\n.count-up {font-variant-numeric:tabular-nums}\n.dashboard-main {grid-template-columns:minmax(0,1.08fr) minmax(0,1fr) minmax(0,.94fr)}\n.dashboard-main .main-tile:nth-child(2),.dashboard-main .main-tile:nth-child(3) {\n border-top-color:#7696c7;background:linear-gradient(145deg,#fff 32%,#edf4ff 100%);\n}\n.receipts-section {border-top:1px solid #d2dff1;margin-top:12px;padding-top:12px}\n.summary-metric {\n display:grid;grid-template-columns:28px minmax(0,1fr);align-items:center;gap:3px 8px;\n padding:9px 0;border-bottom:1px solid #dce6f5;color:#203b66;\n}\n.summary-metric:last-child {border-bottom:0}\n.dashboard-main .main-tile > h2 {\n position:relative;z-index:1;display:flex;align-items:center;gap:9px;\n margin:0 0 12px;padding:10px 12px;border-radius:10px;\n background:linear-gradient(110deg,#182c52,#315b91);color:#fff;\n box-shadow:0 3px 8px #203b6620;\n}\n.dashboard-main .main-tile > h2 .tile-emblem {background:#e4edff;color:#315b91}\n.dashboard-main .main-tile > h2 .heading-english {display:block;color:#d0e0f8}\n/* Shared section headings */\n.sectiontitle,.dhikr-label {\n position:relative;display:flex;align-items:center;gap:9px;\n padding:9px 13px;border-radius:10px;\n background:linear-gradient(110deg,#182c52,#315b91);color:#fff;\n box-shadow:0 3px 8px #203b6620;\n}\n.sectiontitle {margin:6px 0 4px;font-size:clamp(17px,1.8vw,23px)}\n.sectiontitle .tile-emblem,.dhikr-label .tile-emblem {background:#e4edff;color:#315b91}\n.sectiontitle .heading-english {color:#d0e0f8}\n.dhikr-label {padding:7px 10px;margin:-2px -2px 8px}\n.dhikr-label b {color:#fff;font-size:14px}\n.summary-metric .tile-emblem {width:28px;height:28px}\n.summary-metric .tile-emblem:before {width:15px;height:15px}\n.summary-metric b,.summary-metric small {display:block}\n.summary-metric b {font-size:13px;line-height:1.6}\n.summary-metric small {font-size:10px;color:#526b8d}\n.summary-metric strong {grid-column:2;font-size:clamp(20px,2.1vw,28px);line-height:1.3;overflow-wrap:anywhere}\n.prayer-times {grid-template-columns:repeat(6,minmax(0,1fr))}\n.sunrise-time {background:linear-gradient(145deg,#fffaf0,#fff2da);border-color:#e4c892}\n.sunrise-time small {color:#805015}\n@media(max-width:900px) {\n .dashboard-main {grid-template-columns:repeat(2,minmax(0,1fr))}\n .prayer-times {grid-template-columns:repeat(3,minmax(0,1fr))}\n}\n@media(max-width:600px) {\n .dashboard-main {grid-template-columns:1fr}\n .prayer-times {grid-template-columns:repeat(2,minmax(0,1fr))}\n}\n.date-clock-card {\n display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;\n padding:14px 16px;border:1px solid #c5d7ef;border-radius:16px;\n background:linear-gradient(125deg,#fff 25%,#e7efff);color:#203b66;\n box-shadow:0 4px 12px #203b6612;animation:has-reveal .35s ease-out both;\n}\n.date-pair {display:flex;align-items:center;gap:18px;flex-wrap:wrap}\n.date-entry,.date-clock {display:flex;align-items:center;gap:8px}\n.date-entry small,.date-clock small {display:block;color:#48658a;font-size:11px}\n.date-entry b,.date-clock b {font-size:14px}\n.date-entry .tile-emblem {width:30px;height:30px}\n.date-clock {border-left:1px solid #c5d7ef;padding-left:14px;flex-wrap:wrap}\n.clock-period {font-size:11px;font-weight:700;color:#315b91;margin-left:3px}\n.date-clock-card .flip-digit {width:24px;height:34px;font-size:20px}\n.prayer-times {gap:6px;margin:8px 0}\n.prayer-time {padding:7px 9px;gap:2px;border-radius:10px}\n.prayer-time .tile-emblem {width:22px;height:22px}\n.prayer-time .tile-emblem:before {width:13px;height:13px}\n.prayer-time b,.prayer-time span:not(.tile-emblem) {font-size:13px}\n.page-cover-5 {background:linear-gradient(110deg,#182c52,#315b91)}\n.st-key-has_top_menu [role="radiogroup"] > button:nth-child(6) {--tab-tint:#d3e2fa;--tab-edge:#83a5d6}\n.report-cover {background:linear-gradient(110deg,#182c52,#315b91);border-color:#415a84}\n.report-preview {border-color:#729bd4;background:#edf4ff;color:#203b66}\n[data-testid="stMain"],[data-testid="stAppViewContainer"] {scroll-behavior:auto!important}\n@media(max-width:700px) {\n .date-clock-card {padding:10px 12px;gap:9px}\n .date-pair {gap:9px;flex-direction:column;align-items:flex-start}\n .date-clock {border-left:0;border-top:1px solid #c5d7ef;padding:8px 0 0;width:100%;justify-content:space-between}\n}\n@media(max-width:600px) {.prayer-board,.daily-dhikr {padding:10px}.prayer-time {padding:9px}}\n@media(prefers-reduced-motion:reduce) {* {transition:none!important;animation:none!important}}\n'


def render_style():
    font_data = base64.b64encode(FONT.read_bytes()).decode("ascii") if FONT.exists() else ""
    st.html("<style>" + THEME_CSS.replace("FONT_DATA", font_data) + icon_css() + "</style>")


def html_block(value):
    st.html(value)


def animated_number(value, display=None):
    """Keep the final value readable even when animation is unavailable."""
    final = str(value) if display is None else str(display)
    return (f'<span class="count-up" data-value="{float(value)}" '
            f'data-final="{escape(final, quote=True)}">{escape(final)}</span>')


def interface_runtime(page_index):
    script = r"""
<script>
(() => {
  const page = PAGE_INDEX;
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const top = () => {
    const elements = new Set([document.scrollingElement, ...document.querySelectorAll(
      '[data-testid="stMain"], [data-testid="stAppViewContainer"], section.main')]);
    let parent = document.querySelector('.page-cover');
    while (parent) { elements.add(parent); parent = parent.parentElement; }
    elements.forEach(el => { if (el) el.scrollTo({top:0,left:0,behavior:'instant'}); });
    window.scrollTo({top:0,left:0,behavior:'instant'});
  };
  if (window.__hasPage !== page) {
    window.__hasPage = page;
    requestAnimationFrame(() => { top(); requestAnimationFrame(top); });
    setTimeout(top, 100);
  }
  if (window.__hasRuntime) { window.__hasRuntime.scan(); return; }
  const seen = new WeakSet();
  const animate = el => {
    if (seen.has(el)) return;
    seen.add(el);
    const target = Number(el.dataset.value), final = el.dataset.final;
    if (reduced || !Number.isFinite(target)) { el.textContent = final; return; }
    const start = performance.now();
    const frame = now => {
      if (!el.isConnected) return;
      const p = Math.min(1, (now - start) / 850);
      const n = target * (1 - Math.pow(1 - p, 3));
      const formatted = new Intl.NumberFormat('en-IN', {
        maximumFractionDigits: Number.isInteger(target) ? 0 : 2
      }).format(n);
      el.textContent = p === 1 ? final : final.replace(/[0-9][0-9,]*(?:[.][0-9]+)?/, formatted);
      if (p < 1) requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  };
  const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
    entries.forEach(entry => { if (entry.isIntersecting) {
      animate(entry.target); observer.unobserve(entry.target);
    }});
  }, {threshold: 0.1}) : null;
  let lastBanner = document.querySelector('.page-cover')?.className;
  let navigationPending = false;
  document.addEventListener('click', event => {
    const button = event.target.closest?.('.st-key-has_top_menu button');
    if (!button) return;
    navigationPending = true;
    top();
    requestAnimationFrame(top);
  }, true);
  const scan = () => {
    const banner = document.querySelector('.page-cover')?.className;
    if (banner && banner !== lastBanner) {
      lastBanner = banner;
      navigationPending = false;
      top();
      requestAnimationFrame(top);
      setTimeout(top, 100);
    } else if (navigationPending) {
      top();
      navigationPending = false;
    }
    document.querySelectorAll('.count-up').forEach(el => {
      if (!seen.has(el)) { if (observer) observer.observe(el); else animate(el); }
    });
    updateClock();
  };
  const formatter = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true
  });
  function updateClock() {
    const clocks = document.querySelectorAll('.has-flip-clock');
    if (!clocks.length) return;
    const parts = Object.fromEntries(formatter.formatToParts(new Date()).map(p => [p.type, p.value]));
    const digits = parts.hour.padStart(2, '0') + parts.minute + parts.second;
    clocks.forEach(clock => {
      const period = clock.querySelector('.clock-period');
      const label = parts.dayPeriod?.toUpperCase() === 'PM' ? 'PM' : 'AM';
      if (period && period.textContent !== label) period.textContent = label;
      clock.querySelectorAll('.flip-digit').forEach((el, i) => {
      if (el.textContent === digits[i]) return;
      el.textContent = digits[i];
      if (!reduced && el.animate) el.animate(
        [{transform:'rotateX(-70deg)',opacity:.55},{transform:'rotateX(0)',opacity:1}],
        {duration:260,easing:'ease-out'});
      });
    });
  }
  window.__hasRuntime = {scan};
  let queued = false;
  new MutationObserver(() => {
    if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; scan(); }); }
  }).observe(document.body, {childList:true, subtree:true});
  setInterval(updateClock, 1000);
  scan();
})();
</script>
"""
    st.html(script.replace("PAGE_INDEX", str(int(page_index))), unsafe_allow_javascript=True)


def masthead():
    image = base64.b64encode((HERE / "has_icon.png").read_bytes()).decode("ascii")
    html_block(
        '<header class="brand-strip">'
        f'<img class="brand-logo" src="data:image/png;base64,{image}" alt="HAS മുദ്ര">'
        '<div><div class="strip-name">HAS</div><div class="strip-caption">ജിസിസി സഹായ പദ്ധതി · GCC Support Initiative</div></div></header>'
    )


def loading_brand():
    image = base64.b64encode((HERE / "has_icon.png").read_bytes()).decode("ascii")
    html_block(f'<div class="brand-loading"><img class="brand-logo" src="data:image/png;base64,{image}" alt="">'
               '<span>HAS · വിവരങ്ങൾ പുതുക്കുന്നു… <small>Loading contributions</small></span></div>')


def page_banner(page):
    titles = ("ജിസിസി സപ്പോർട്ട് ലിസ്റ്റ്", "മാസാന്ത സംഭാവന പട്ടിക",
              "സ്വീകർത്താക്കളുടെ കണക്ക്", "വരാനിരിക്കുന്ന ഊഴങ്ങൾ",
              "സംഭാവന റിമൈൻഡറുകൾ", "കമ്മിറ്റി റിപ്പോർട്ടുകൾ", "അദാൻ")
    descriptions = ("മാസാന്ത സംഭാവനകളും സഹായ വിതരണവും ഒരിടത്ത്.",
                    "സംഭാവന നൽകിയവരും തുകയും പേയ്മെന്റ് നിലയും.",
                    "ഓരോ സ്വീകർത്താവിന്റെയും തുകയും സംഭാവനയുടെ ഉറവിടവും.",
                    "അടുത്ത മാസങ്ങളിൽ സംഭാവന നൽകേണ്ട വ്യക്തികൾ.",
                    "നൽകാനുള്ളവർക്കുള്ള സന്ദേശവും വാട്ട്സ്ആപ്പ് ലിങ്കും.",
                    "കാലയളവും വ്യക്തികളും തിരഞ്ഞെടുത്ത് പ്രിന്റിനുള്ള റിപ്പോർട്ട് തയ്യാറാക്കുക.",
                    "നമസ്കാര സമയങ്ങൾ · ഇന്നത്തെ തീയതികൾ · ദൈനംദിന ദിക്റ്")
    english = ("GCC Support List", "Monthly Contributions", "Recipient Accounts",
               "Upcoming Schedule", "Contribution Reminders", "Committee Reports", "Prayer Times · Dates · Dhikr")
    icons = ("mosque", "people", "wallet", "calendar", "clock", "report", "mosque")
    i = NAV.index(page)
    html_block(f'<section class="page-cover page-cover-{i}"><div class="cover-icon">{ornament(icons[i])}</div>'
               f'<div class="cover-copy"><div class="cover-kicker">HAS · സഹായ പദ്ധതി</div>'
               f'<h1>{titles[i]}<span class="cover-english">{english[i]}</span></h1>'
               f'<p>{descriptions[i]}</p></div></section>' )


def overview_panels(rows, outstanding):
    received, pending = totals(rows)
    paid_rows = [r for r in rows if r["paid"]]
    pct = round(100 * len(paid_rows) / len(rows)) if rows else 0

    def compact_list(items, empty, limit=3):
        if not items:
            return f'<div class="muted">{empty}</div>'
        visible = "".join(items[:limit])
        if len(items) > limit:
            visible += (f'<details class="tile-more"><summary>കൂടുതൽ ({len(items)-limit})</summary>'
                        + "".join(items[limit:]) + '</details>')
        return visible

    people = []
    groups = grouped(outstanding, "name")
    for name, items in sorted(groups.items(), key=lambda pair: max(r["month"] for r in pair[1]), reverse=True):
        months = sorted({r["month"] for r in items}, reverse=True)
        count = len(months)
        badge = f"{count} മാസം ({count} {'month' if count == 1 else 'months'})"
        chips = "".join(
            f'<span class="due-month {"current" if m == local_month() else "past" if m < local_month() else "future"}">'
            f'{month_label(m)}</span>' for m in months
        )
        people.append(
            '<div class="rosterrow"><div class="rostername">'
            f'{escape(name)}<span class="due-count">{badge}</span>'
            f'<div class="due-months">{chips}</div>'
            f'<div class="muted">{animated_number(sum(r["amount"] for r in items), money(sum(r["amount"] for r in items)))}</div></div></div>'
        )
    roster = ("<div class=\"outstanding-scroll\">" + "".join(people) + "</div>") if people else (
        '<div class="muted">ഇന്നുവരെ കുടിശ്ശികയില്ല.</div>')
    receipt_items = [
        '<div class="receipt-line">'
        f'<b>{escape(r["recipient"] or "സ്വീകർത്താവ് രേഖപ്പെടുത്തിയിട്ടില്ല")}</b>'
        f'<span>{money(r["amount"])} · {escape(r["date"] or "തീയതി രേഖപ്പെടുത്തിയിട്ടില്ല")}</span>'
        f'<small>സംഭാവന · {escape(r["name"])}</small></div>'
        for r in paid_rows
    ]
    receipts = compact_list(receipt_items, "ലഭിച്ച പേയ്മെന്റുകൾ രേഖപ്പെടുത്തിയിട്ടില്ല.")
    metrics = (
        ("people", "സംഭാവന നൽകേണ്ടവർ", "Contributors Due", len({r["name"] for r in outstanding}), None),
        ("wallet", "ലഭിച്ച തുക", "Amount Received", received, money(received)),
        ("clock", "നൽകാനുള്ള തുക", "Amount Outstanding", sum(r["amount"] for r in outstanding), money(sum(r["amount"] for r in outstanding))),
        ("check", "ഈ മാസത്തെ സംഭാവന നൽകിയവർ", "This Month’s Contributors Paid", len({r["name"] for r in paid_rows}), None),
    )
    metric_rows = "".join(
        f'<div class="summary-metric">{ornament(icon)}<div><b>{label}</b><small>{english}</small></div>'
        f'<strong>{animated_number(value, display)}</strong></div>'
        for icon, label, english, value, display in metrics
    )
    html_block(
        '<div class="dashboard-main">'
        + '<section class="dashpanel main-tile">' + tile_heading("people", "സംഭാവന നൽകേണ്ടവർ", "Contributors Due")
        + '<div class="muted">തിരഞ്ഞെടുത്ത കാലയളവ് വരെയുള്ള കുടിശ്ശിക</div>' + roster + '</section>'
        + '<section class="dashpanel main-tile">' + tile_heading("check", "പേയ്മെന്റ് പുരോഗതി", "Payment Progress")
        + '<div class="donutrow">'
        + f'<div class="donut" style="background:conic-gradient(#315ba5 {pct}%,#e4eaf5 0)">'
        + f'<div class="donutinside">{animated_number(pct, str(pct) + "%")}</div></div>'
        + '<div><div class="legendline"><i class="legenddot"></i>'
        + f'{PAID} · {animated_number(len(paid_rows))}</div><div class="legendline"><i class="legenddot wait"></i>'
        + f'{PENDING} · {animated_number(len(rows)-len(paid_rows))}</div></div></div>'
        + f'<div class="muted">ലഭിച്ചത് · {animated_number(received, money(received))}</div>'
        + f'<div class="muted">നൽകാനുള്ളത് · {animated_number(pending, money(pending))}</div>'
        + '<div class="receipts-section">' + tile_heading("wallet", "പണം സ്വീകരിച്ചവർ", "Payment Recipients")
        + receipts + '</div></section>'
        + '<section class="dashpanel main-tile summary-tile">' + tile_heading("report", "മാസാന്ത സംഗ്രഹം", "Monthly Summary")
        + metric_rows + '</section></div>'
    )



HIJRI_MONTHS = ("മുഹർറം", "സഫർ", "റബീഉൽ അവ്വൽ", "റബീഉൽ ആഖിർ", "ജുമാദൽ ഊലാ",
                "ജുമാദൽ ആഖിറ", "റജബ്", "ശഅ്ബാൻ", "റമദാൻ", "ശവ്വാൽ", "ദുൽഖഅ്ദ", "ദുൽഹിജ്ജ")
WEEKDAYS = ("തിങ്കൾ", "ചൊവ്വ", "ബുധൻ", "വ്യാഴം", "വെള്ളി", "ശനി", "ഞായർ")
KERALA_ZONE = ZoneInfo("Asia/Kolkata")
VADAKARA = (11.608495, 75.5917092)
PRAYERS = (("fajr", "സുബ്ഹ്"), ("dhuhr", "ളുഹ്ർ"), ("asr", "അസർ"),
           ("maghrib", "മഗ്‌രിബ്"), ("isha", "ഇശാ"))
DAILY_DHIKR = (
    ("سُبْحَانَ اللَّهِ وَبِحَمْدِهِ، سُبْحَانَ اللَّهِ الْعَظِيمِ", "അല്ലാഹു പരിശുദ്ധനാണ്, അവനാണ് സ്തുതി. മഹാനായ അല്ലാഹു പരിശുദ്ധനാണ്."),
    ("سُبْحَانَ اللَّهِ وَالْحَمْدُ لِلَّهِ وَلَا إِلَٰهَ إِلَّا اللَّهُ وَاللَّهُ أَكْبَرُ", "അല്ലാഹു പരിശുദ്ധനാണ്. സ്തുതി അല്ലാഹുവിനാണ്. അവനല്ലാതെ ആരാധനയ്ക്ക് അർഹനില്ല. അല്ലാഹു ഏറ്റവും വലിയവൻ."),
    ("أَسْتَغْفِرُ اللَّهَ وَأَتُوبُ إِلَيْهِ", "ഞാൻ അല്ലാഹുവിനോട് പാപമോചനം തേടുകയും അവനിലേക്ക് പശ്ചാത്തപിച്ചു മടങ്ങുകയും ചെയ്യുന്നു."),
    ("لَا إِلَٰهَ إِلَّا أَنْتَ سُبْحَانَكَ إِنِّي كُنْتُ مِنَ الظَّالِمِينَ", "നീയല്ലാതെ ആരാധനയ്ക്ക് അർഹനില്ല. നീ പരിശുദ്ധനാണ്. തീർച്ചയായും ഞാൻ അക്രമികളിൽ പെട്ടവനായിരുന്നു."),
    ("لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ الْعَلِيِّ الْعَظِيمِ", "ഉന്നതനും മഹാനുമായ അല്ലാഹുവിന്റെ സഹായമില്ലാതെ ശക്തിയില്ല."),
    ("الْحَمْدُ لِلَّهِ رَبِّ الْعَالَمِينَ، الرَّحْمَٰنِ الرَّحِيمِ", "ലോകങ്ങളുടെ രക്ഷിതാവായ അല്ലാഹുവിനാണ് സ്തുതി. അവൻ പരമകാരുണികനും കരുണാനിധിയുമാണ്."),
)


def dashboard_calendars():
    now = datetime.now(KERALA_ZONE)
    today = now.date()
    hy, hm, hd = islamic.from_gregorian(today.year, today.month, today.day)
    badge = '<span class="friday-badge">ജുമുഅ · വെള്ളിയാഴ്ച</span>' if today.weekday() == 4 else ""
    digits = now.strftime("%I%M%S")
    clock_digits = "".join(
        ('<span class="clock-separator">:</span>' if i in (2, 4) else '')
        + f'<span class="flip-digit">{digit}</span>' for i, digit in enumerate(digits)
    )
    html_block(
        '<article class="date-clock-card"><div class="date-pair">'
        '<div class="date-entry">' + ornament("calendar") +
        f'<div><small>ഇംഗ്ലീഷ് തീയതി</small><b>{WEEKDAYS[today.weekday()]} · {today.day} {MONTHS[today.month-1]} {today.year}</b></div></div>'
        '<div class="date-entry">' + ornament("mosque") +
        f'<div><small>ഹിജ്റ തീയതി</small><b>{hd} {HIJRI_MONTHS[hm-1]} {hy}</b>{badge}</div></div></div>'
        '<div class="date-clock"><div><small>പ്രാദേശിക സമയം</small><b>വടകര · IST</b></div>'
        f'<div class="has-flip-clock" aria-label="പ്രാദേശിക സമയം">{clock_digits}'
        f'<span class="clock-period">{now.strftime("%p")}</span></div></div></article>'
    )


def daily_dhikr():
    today = datetime.now(KERALA_ZONE).date()
    friday = today.weekday() == 4
    if friday:
        dhikr = "اللَّهُمَّ صَلِّ وَسَلِّمْ عَلَى نَبِيِّنَا مُحَمَّدٍ"
        meaning = "നബി മുഹമ്മദ് ﷺ യുടെ മേൽ സ്വലാത്തും സലാമും ചൊല്ലാം."
        label = "വെള്ളിയാഴ്ചയുടെ പ്രത്യേക ഓർമ്മപ്പെടുത്തൽ"
    else:
        dhikr, meaning = DAILY_DHIKR[today.toordinal() % len(DAILY_DHIKR)]
        label = "ഇന്നത്തെ ദിക്റ്"
    reference = ('<a href="https://sunnah.com/abudawud:1047" target="_blank" rel="noopener">'
                 'അബൂദാവൂദ് 1047</a>') if friday else ""
    section("ദൈനംദിന ദിക്റ്", "ഓരോ ദിവസവും മാറുന്ന ഓർമ്മപ്പെടുത്തൽ.")
    html_block(f'<div class="daily-dhikr {"friday" if friday else ""}">'
               f'<div class="dhikr-label">{ornament("book")}<b>{label}</b></div>'
               f'<div class="arabic-dhikr" lang="ar" dir="rtl">{dhikr}</div>'
               f'<small>{meaning} {reference}</small></div>')


def prayer_times(day):
    return PrayerTimes(VADAKARA, datetime.combine(day, datetime.min.time()),
                       CalculationMethod.KARACHI, time_zone=KERALA_ZONE)


def prayer_schedule(day):
    times = prayer_times(day)
    return [(name, getattr(times, key)) for key, name in PRAYERS]


def prayer_board():
    now = datetime.now(KERALA_ZONE)
    times = prayer_times(now.date())
    schedule = [(name, getattr(times, key)) for key, name in PRAYERS]
    upcoming = next(((name, t, False) for name, t in schedule if t > now), None)
    if upcoming is None:
        name, t = prayer_schedule((now + timedelta(days=1)).date())[0]
        upcoming = (name, t, True)
    name, time, tomorrow = upcoming
    prayer_icons = ("dawn", "sun", "sunset", "moon", "moon")
    prayer_items = [
        f'<div class="prayer-time {"is-next" if n == name and not tomorrow else ""}">'
        f'{ornament(prayer_icons[i])}<b>{escape(n)}</b><span>{t.strftime("%I:%M %p")}</span>'
        + ('<small>അടുത്തത്</small>' if n == name and not tomorrow else '') + '</div>'
        for i, (n, t) in enumerate(schedule)
    ]
    sunrise = (f'<div class="prayer-time sunrise-time">{ornament("sun")}<b>സൂര്യോദയം</b>'
               f'<span>{times.sunrise.strftime("%I:%M %p")}</span><small>Sunrise</small></div>')
    items = "".join(prayer_items[:1] + [sunrise] + prayer_items[1:])
    day_label = "നാളെ" if tomorrow else "ഇന്ന്"
    section("നമസ്കാര സമയം", "വടകര · കോഴിക്കോട് · കേരളം")
    html_block('<div class="prayer-board"><div class="next-prayer">'
               + ornament("mosque") + '<div><small>അടുത്ത നമസ്കാരം</small>'
               f'<b>{escape(name)} · {time.strftime("%I:%M %p")}</b>'
               f'<small>{day_label}</small></div></div><div class="prayer-times">{items}</div>'
               '<div class="muted">കരാച്ചി 18° · ശാഫിഈ അസർ · കണക്കാക്കിയ സമയം. '
               'പള്ളിയിലെ ജമാഅത്ത് സമയം പ്രാദേശികമായി പരിശോധിക്കുക.</div></div>')


def monthly_breakdown(records, end):
    months = sorted({r["month"] for r in records if r["month"] <= end}, reverse=True)
    lines = []
    for month in months:
        items = [r for r in records if r["month"] == month]
        paid, _ = totals(items)
        due = [r for r in records if not r["paid"] and r["month"] <= month]
        lines.append(f'<div class="month-summary"><b>{month_label(month)}</b>'
                     f'<span>സംഭാവന നൽകേണ്ടവർ · {animated_number(len({r["name"] for r in due}))}</span>'
                     f'<span>ലഭിച്ച തുക · {animated_number(paid, money(paid))}</span>'
                     f'<span>നൽകാനുള്ള തുക · {animated_number(sum(r["amount"] for r in due), money(sum(r["amount"] for r in due)))}</span>'
                     f'<span>നൽകിയവർ · {animated_number(len({r["name"] for r in items if r["paid"]}))}</span></div>')
    if lines:
        section("മാസാന്ത കണക്ക്", "ഷീറ്റിലെ നിലവിലെ നില പ്രകാരം ഓരോ മാസവും വരെയുള്ള കുടിശ്ശിക.")
        html_block('<div class="month-summary-grid">' + "".join(lines) + '</div>')


def icon_paths():
    return {
        "star": '<path d="M12 2l2.8 5.2L20.5 4l-3.2 5.7L22 12l-4.7 2.3 3.2 5.7-5.7-3.2L12 22l-2.8-5.2L3.5 20l3.2-5.7L2 12l4.7-2.3L3.5 4l5.7 3.2z"/>',
        "people": '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M16 5a3 3 0 0 1 0 6m2 3a5 5 0 0 1 3 5"/>',
        "wallet": '<rect x="3" y="5" width="18" height="15" rx="3"/><path d="M3 8V6a3 3 0 0 1 3-3h12m3 9h-6v4h6"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/>',
        "check": '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
        "calendar": '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v5m10-5v5M3 10h18m-13 5h3m3 0h3"/>',
        "mosque": '<path d="M3 21h18M6 21v-8h12v8M7 13c0-4 3-5 5-8 2 3 5 4 5 8M12 5V2m-2 19v-4q2-3 4 0v4"/>',
        "report": '<path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7"/>',
        "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/>',
        "dawn": '<path d="M2 18h20M6 16a6 6 0 0 1 12 0M12 4v4M4 9l3 3m13-3-3 3"/>',
        "sunset": '<path d="M2 18h20M6 16a6 6 0 0 1 12 0M12 4v5m-3-3 3 3 3-3"/>',
        "moon": '<path d="M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11zM17 3v4m-2-2h4"/>',
        "book": '<path d="M12 7c-3-3-7-3-10-2v13c4-1 7-1 10 2 3-3 6-3 10-2V5c-3-1-7-1-10 2zm0 0v13"/>',
    }


def icon_css():
    rules = []
    for kind, path in icon_paths().items():
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               'stroke="black" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'
               + path + '</svg>')
        rules.append('.emblem-' + kind + '{--emblem:url("data:image/svg+xml,' + quote(svg, safe="") + '")}')
    return "".join(rules)


def ornament(kind="star"):
    kind = kind if kind in icon_paths() else "star"
    return f'<span class="tile-emblem emblem-{kind}" aria-hidden="true"></span>'


SECTION_ENGLISH = {
    "സ്വീകർത്താക്കളുടെ കണക്ക്": "Recipient Accounts",
    "വരാനിരിക്കുന്ന ഊഴങ്ങൾ": "Upcoming Schedule",
    "നൽകാനുള്ളവർ": "Outstanding Contributions",
    "റിപ്പോർട്ട് ക്രമീകരണം (Report Settings)": "Report Settings",
    "സ്വീകർത്താവ് തിരിച്ചുള്ള തുക (Recipient-wise Amounts)": "Recipient-wise Amounts",
    "മാസാന്ത ശേഖരണം": "Monthly Collection",
    "മാസാന്ത കണക്ക്": "Monthly Breakdown",
    "നമസ്കാര സമയം": "Prayer Times",
    "ദൈനംദിന ദിക്റ്": "Daily Dhikr",
}


def section(title, caption=""):
    english = SECTION_ENGLISH.get(title, "")
    clean_title = title.split(" (")[0] if english else title
    translation = f'<span class="heading-english">{escape(english)}</span>' if english else ""
    html_block(f'<div class="sectiontitle">{ornament()}<span>{escape(clean_title)}{translation}</span></div>'
               + (f'<div class="muted">{escape(caption)}</div>' if caption else ""))


def tile_heading(icon, malayalam, english):
    return (f'<h2>{ornament(icon)}<span>{escape(malayalam)}'
            f'<small class="heading-english">{escape(english)}</small></span></h2>')


STAT_ENGLISH = {
    "സംഭാവന നൽകേണ്ടവർ": "Contributors Due",
    "ഈ മാസത്തെ സംഭാവന നൽകിയവർ": "This Month’s Contributors Paid",
    "ലഭിച്ച തുക": "Amount Received",
    "നൽകാനുള്ള തുക": "Amount Outstanding",
    "നൽകിയവർ": "Contributors Paid",
    "രേഖകൾ": "Records", "നൽകാനുള്ളത്": "Outstanding", "മാസങ്ങൾ": "Months",
}


def stat_cards(items):
    icons = {"സംഭാവന നൽകേണ്ടവർ": "people", "ഈ മാസത്തെ സംഭാവന നൽകിയവർ": "check", "ലഭിച്ച തുക": "wallet",
             "നൽകാനുള്ള തുക": "clock", "നൽകിയവർ": "check", "രേഖകൾ": "report",
             "നൽകാനുള്ളത്": "clock", "മാസങ്ങൾ": "calendar"}
    html_block('<div class="statsgrid">' + "".join(
        f'<div class="stat {"gold" if gold else ""}"><div class="stat-head">'
        f'<div class="label">{escape(title)}<span class="heading-english">{escape(STAT_ENGLISH.get(title, ""))}</span></div>{ornament(icons.get(title, "star"))}</div>' 
        f'<div class="value">{animated_number(float(str(value).replace("₹", "").replace(",", "")), value)}</div><div class="muted">{escape(note)}</div></div>'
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
        cards.append(f'<div class="rcard"><div class="stat-head"><div class="label">{escape(name)}</div>'
                     f'{ornament("mosque")}</div>'
                     f'<div class="value">{animated_number(received, money(received))}</div><div class="muted">ലഭിച്ചതായി രേഖപ്പെടുത്തിയ തുക</div>'
                     f'<div class="muted">നൽകാനുള്ളത് · {animated_number(pending, money(pending))}</div>{sources}</div>')
    html_block('<div class="recipientgrid">' + "".join(cards) + '</div>')


def schedule_cards(months):
    if not months:
        st.info("വരാനിരിക്കുന്ന മാസങ്ങളുടെ രേഖകളില്ല.")
        return
    cards = []
    for month, items in months.items():
        people = "".join(
            f'<div class="schedule-person"><b>{escape(r["name"])}</b>'
            f'<span>{money(r["amount"])}</span></div>' for r in items
        )
        cards.append(
            f'<article class="schedule-card"><div class="schedule-head">'
            f'{ornament("calendar")}<b>{month_label(month)}</b></div>{people}'
            f'<div class="schedule-total">ആകെ · {animated_number(sum(r["amount"] for r in items), money(sum(r["amount"] for r in items)))}</div></article>'
        )
    html_block('<div class="schedule-grid">' + "".join(cards) + '</div>')


def table(rows, bilingual=False):
    if not rows:
        st.info("ഈ കാലയളവിൽ രേഖകളില്ല.")
        return
    body = []
    for i, r in enumerate(rows, 1):
        status = PAID if r["paid"] else PENDING
        details = []
        if r["date"]:
            details.append("തീയതി · " + escape(r["date"]))
        if r["reference"]:
            details.append("റഫറൻസ് · " + escape(r["reference"]))
        body.append(
            '<tr><td data-label="വ്യക്തി"><div class="ledger-person">'
            f'<span class="ledger-index">{i:02d}</span><div><b>{escape(r["name"])}</b>'
            f'<small>{month_label(r["month"])}</small></div></div></td>'
            f'<td data-label="തുക" class="ledger-amount">{money(r["amount"])}</td>'
            f'<td data-label="നില"><span class="tag {"" if r["paid"] else "wait"}">{status}</span></td>'
            f'<td data-label="സ്വീകർത്താവ്">{escape(r["recipient"]) or "—"}</td>'
            '<td data-label="തീയതി / റഫറൻസ്" class="ledger-detail">'
            + ("<br>".join(details) or "—") + '</td></tr>'
        )
    headings = ("സംഭാവന നൽകിയ വ്യക്തി", "തുക", "നില", "സ്വീകർത്താവ്", "തീയതി / റഫറൻസ്")
    english = ("Contributor", "Amount", "Status", "Recipient", "Date / Reference")
    headers = "".join(
        '<th scope="col">' + escape(label) +
        (f'<br><small>{escape(english[i])}</small>' if bilingual else "") + '</th>'
        for i, label in enumerate(headings)
    )
    html_block('<div class="ledger-frame"><table class="ledger"><thead><tr>' + headers +
               '</tr></thead><tbody>' + "".join(body) + '</tbody></table></div>')



def report_builder(records):
    with st.container(border=True, key="report_filters"):
        section("റിപ്പോർട്ട് ക്രമീകരണം (Report Settings)")
        kind = st.selectbox("റിപ്പോർട്ടിന്റെ ഇനം", REPORTS, format_func=report_label)
        start, end, period_name = period_filter(records, "report_period")
        statuses = st.multiselect("പേയ്മെന്റ് നില", [PAID, PENDING], default=[PAID, PENDING], placeholder="നില തിരഞ്ഞെടുക്കുക")
        in_period = [r for r in records if start <= r["month"] <= end]
        people = sorted({r["name"] for r in in_period})
        recipients = sorted({r["recipient"] for r in in_period if r["recipient"]})
        chosen_people = st.multiselect("സംഭാവന നൽകിയവർ · എല്ലാം വേണമെങ്കിൽ ഒഴിച്ചിടുക", people, placeholder="പേര് തിരഞ്ഞെടുക്കുക")
        chosen_recipients = st.multiselect("സ്വീകർത്താക്കൾ · എല്ലാം വേണമെങ്കിൽ ഒഴിച്ചിടുക", recipients, placeholder="സ്വീകർത്താവിനെ തിരഞ്ഞെടുക്കുക")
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
    filters = [f"കാലയളവ് · {period_name}",
               "നില · " + (", ".join(statuses) or "ഒന്നുമില്ല"),
               "സംഭാവന നൽകിയവർ · " + (", ".join(chosen_people) or "എല്ലാവരും"),
               "സ്വീകർത്താക്കൾ · " + (", ".join(chosen_recipients) or "എല്ലാവരും")]
    if FONT.exists():
        st.download_button("പ്രിന്റിനുള്ള PDF ഡൗൺലോഡ് ചെയ്യുക", make_pdf(kind, rows, filters),
                           file_name="HAS-report.pdf", mime="application/pdf",
                           width="stretch", type="primary", icon=":material/picture_as_pdf:")
        st.caption("PDF തുറന്ന് പ്രിന്റ് ചെയ്യാം. തിരഞ്ഞെടുത്ത എല്ലാ രേഖകളും PDF-ൽ ഉൾപ്പെടും.")
    else:
        st.error("PDF ഫോണ്ട് ഫയൽ ലഭ്യമല്ല. NotoSansMalayalam-Regular.ttf ആപ്പിനൊപ്പം ചേർക്കുക.")
    recipient_summary_view(rows)
    with st.expander("റിപ്പോർട്ട് പ്രിവ്യൂ (Report Preview)", expanded=True):
        html_block(f'<div class="report-preview">{escape(report_label(kind))}<br>'
                   f'{escape(period_name)} · {len(rows)} രേഖകൾ</div>')
        table(rows, bilingual=True)


@st.fragment(run_every="60s")
def dashboard():
    with st.container(key="has_navigation_shell"):
        masthead()
        with st.container(key="has_top_menu"):
            page = st.pills("വിഭാഗം", NAV, default=NAV[0], selection_mode="single",
                            required=True, format_func=nav_label, label_visibility="collapsed",
                            key="has_page_v3", width="stretch", wrap=False)
    interface_runtime(NAV.index(page))
    page_banner(page)
    if page == NAV[0]:
        dashboard_calendars()
    if page == NAV[6]:
        dashboard_calendars()
        prayer_board()
        daily_dhikr()
        return
    loading = st.empty()
    with loading.container():
        loading_brand()
    try:
        records = fetch_records(os.getenv("GCC_SHEET_URL", SHEET_URL))
    except requests.HTTPError as exc:
        loading.empty()
        st.error(f"ഷീറ്റ് ലഭ്യമല്ല. പ്രതികരണ കോഡ് {exc.response.status_code}.")
        return
    except requests.RequestException:
        loading.empty()
        st.error("ഗൂഗിൾ ഷീറ്റുമായി ബന്ധിപ്പിക്കാനായില്ല. അടുത്ത മിനിറ്റിൽ വീണ്ടും ശ്രമിക്കും.")
        return
    except (UnicodeError, ValueError) as exc:
        loading.empty()
        st.error(str(exc))
        return

    loading.empty()
    if page in (NAV[1], NAV[2]):
        start, end, period_name = period_filter(records, "dashboard_period")
        rows = [r for r in records if start <= r["month"] <= end]
    elif page == NAV[0]:
        start = end = local_month()
        period_name = month_label(end)
        rows = [r for r in records if r["month"] == end]
    else:
        rows, period_name = [], month_label(local_month())
    received, pending = totals(rows)
    paid_count = sum(r["paid"] for r in rows)

    if page == NAV[0]:
        cutoff = min(end, local_month()) if end[:4] == local_month()[:4] else end
        outstanding = [r for r in records if not r["paid"] and r["month"] <= cutoff]
        overview_panels(rows, outstanding)
        monthly_breakdown(records, end)
        section("സ്വീകർത്താക്കളുടെ കണക്ക്", "തിരഞ്ഞെടുത്ത കാലയളവിലെ തുകയും സംഭാവനയുടെ ഉറവിടവും.")
        recipient_cards(rows)
        future = grouped([r for r in records if r["month"] > local_month()], "month")
        section("വരാനിരിക്കുന്ന ഊഴങ്ങൾ", "അടുത്ത മൂന്ന് മാസങ്ങൾ")
        if future:
            schedule_cards(dict(list(future.items())[:3]))
        else:
            st.info("വരാനിരിക്കുന്ന മാസങ്ങളുടെ രേഖകളില്ല.")
    elif page == NAV[1]:
        html_block(f'<div class="period-chip">{ornament("calendar")}{escape(period_name)}</div>')
        table(rows, bilingual=True)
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
        schedule_cards(grouped(future, "month"))
    elif page == NAV[4]:
        section("നൽകാനുള്ളവർ", "ഇന്നുവരെയുള്ള കുടിശ്ശിക · ഏറ്റവും പുതിയ മാസം ആദ്യം. വാട്ട്സ്ആപ്പിൽ സന്ദേശം പരിശോധിച്ച ശേഷം അയയ്ക്കാം.")
        pending_rows = sorted((r for r in records if not r["paid"] and r["month"] <= local_month()),
                              key=lambda r: (r["month"], r["name"]), reverse=True)
        for i, r in enumerate(pending_rows):
            with st.container(border=True, key=f"reminder_card_{i}"):
                html_block(f'<div class="schedule-head">{ornament("clock")}<b>{escape(r["name"])}</b>'
                           f'<span class="tag wait">{money(r["amount"])}</span></div>'
                           f'<div class="muted">മാസം · {month_label(r["month"])}</div>' 
                           f'<div class="reminder-copy">{escape(reminder_text(r))}</div>')
                number = whatsapp_number(r["phone"])
                if not number:
                    entered = st.text_input("വാട്ട്സ്ആപ്പ് നമ്പർ · രാജ്യ കോഡ് ഉൾപ്പെടെ",
                                            placeholder="+91…", key=f"reminder_phone_{r['month']}_{i}")
                    number = whatsapp_number(entered)
                    if not entered:
                        st.caption("ഷീറ്റിലെ ഫോൺ നമ്പർ കോളത്തിൽ നമ്പർ ചേർക്കാം, അല്ലെങ്കിൽ ഇവിടെ നൽകാം.")
                if number:
                    st.link_button("വാട്ട്സ്ആപ്പിൽ ഓർമ്മിപ്പിക്കുക", whatsapp_link(number, r),
                                   icon=":material/chat:", width="stretch")
                elif entered:
                    st.warning("രാജ്യ കോഡ് ഉൾപ്പെടുന്ന ശരിയായ നമ്പർ നൽകുക.")
        if not pending_rows:
            st.info("ഈ മാസത്തിൽ നൽകാനുള്ള രേഖകളില്ല.")
    else:
        report_builder(records)


st.set_page_config(page_title="ജിസിസി സപ്പോർട്ട് ലിസ്റ്റ് · HAS", page_icon=str(HERE / "has_icon.png"), layout="wide",
                   initial_sidebar_state="collapsed")
st.logo(str(HERE / "has_logo.svg"), icon_image=str(HERE / "has_icon.png"))
render_style()
dashboard()
