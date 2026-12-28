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


def render_style():
    font_data = base64.b64encode(FONT.read_bytes()).decode("ascii") if FONT.exists() else ""
    css = """
    <style>
    @font-face{font-family:HASMalayalam;src:url(data:font/ttf;base64,FONT_DATA) format('truetype');font-display:swap}
    :root{--deep:#103b35;--green:#17634f;--gold:#ba904b;--paper:#fffefa;--cream:#f6f3eb;--line:#dce2d6;--muted:#586e62}
    [data-testid="stAppViewContainer"]{background:var(--cream);color:var(--deep)}
    [data-testid="stHeader"]{height:0;visibility:hidden}
    [data-testid="stMainBlockContainer"],.block-container{padding:0.75rem clamp(0.8rem,3vw,2.8rem) 1.5rem!important;max-width:1600px!important}
    [data-testid="stVerticalBlock"]{gap:.65rem}
    [data-testid="stMarkdownContainer"] p,[data-testid="stMarkdownContainer"] h1,
    [data-testid="stMarkdownContainer"] h2,[data-testid="stMarkdownContainer"] h3,
    [data-testid="stWidgetLabel"] p,button p,label p{font-family:HASMalayalam,'Noto Sans Malayalam','Nirmala UI',sans-serif}
    [data-testid="stRadio"] [role="radiogroup"]{display:flex;flex-wrap:wrap;gap:6px}
    [data-testid="stRadio"] [role="radiogroup"] label{background:var(--paper);border:1px solid var(--line);border-radius:11px;padding:7px 11px;margin:0;transition:background .18s,border .18s}
    [data-testid="stRadio"] [role="radiogroup"] label:has(input:checked){background:var(--deep);border-color:var(--deep);color:#fff}
    [data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p{color:#fff}
    [data-testid="stRadio"] [role="radiogroup"] label:hover{border-color:var(--gold)}
    [data-testid="stDataFrame"],[data-testid="stExpander"],[data-testid="stSelectbox"]>div,
    [data-testid="stMultiSelect"]>div{border-radius:12px}
    [data-testid="stDownloadButton"] button,[data-testid="stButton"] button{border:1px solid #a5bcaa;border-radius:10px;background:var(--paper);color:var(--deep)}
    [data-testid="stDownloadButton"] button:hover,[data-testid="stButton"] button:hover{border-color:var(--green);color:var(--green)}
    .hasbrand{display:flex;align-items:center;gap:12px;padding:2px 0 7px;border-bottom:1px solid var(--line)}
    .seal{width:45px;height:47px;display:grid;place-items:center;background:var(--deep);color:#f2d69a;
      clip-path:polygon(50% 0,66% 11%,84% 10%,91% 29%,100% 44%,92% 60%,94% 78%,76% 87%,65% 100%,50% 93%,35% 100%,24% 87%,6% 78%,8% 60%,0 44%,9% 29%,16% 10%,34% 11%)}
    .seal span{font:700 32px/1 'Traditional Arabic',serif;margin-top:-5px}
    .brandname{font:800 23px/1.1 sans-serif;letter-spacing:.08em;color:var(--deep)}
    .branddesc,.muted{font:12px/1.7 HASMalayalam,'Nirmala UI',sans-serif;color:var(--muted)}
    .hero{position:relative;overflow:hidden;isolation:isolate;padding:17px 21px;border-radius:16px;
      background:linear-gradient(110deg,#103b35,#1c6551);color:white;box-shadow:0 5px 16px #103b351a;animation:appear .4s ease}
    .hero:before{content:"";position:absolute;inset:0 0 0 auto;width:38%;z-index:-1;opacity:.22;
      background:repeating-conic-gradient(from 22.5deg at 50% 50%,transparent 0deg 22deg,#e6cc94 22deg 23deg,transparent 23deg 45deg);
      background-size:44px 44px;mask-image:linear-gradient(to right,transparent,#000)}
    .hero h1{font:700 clamp(23px,3vw,36px)/1.55 HASMalayalam,'Nirmala UI',sans-serif;margin:0;color:white}
    .hero p{font:13px/1.7 HASMalayalam,'Nirmala UI',sans-serif;color:#d8e9df;margin:0}
    .heroarch{position:absolute;right:3%;bottom:0;height:94%;width:17%;opacity:.38;z-index:-1}
    .eyebrow{font:600 11px/1.6 HASMalayalam,'Nirmala UI',sans-serif;color:#e5c987}
    .sectiontitle{font:700 21px/1.6 HASMalayalam,'Nirmala UI',sans-serif;color:var(--deep);margin:2px 0}
    .statsgrid,.recipientgrid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
    .stat,.rcard,.box{background:var(--paper);border:1px solid var(--line);border-radius:14px;box-shadow:0 3px 12px #103b3509}
    .stat,.rcard{padding:14px;animation:appear .4s both;min-width:0;transition:transform .2s}
    .stat:hover,.rcard:hover{transform:translateY(-2px)}
    .stat:nth-child(2){animation-delay:.05s}.stat:nth-child(3){animation-delay:.1s}.stat:nth-child(4){animation-delay:.15s}
    .stat .value,.rcard .value{font:700 clamp(21px,2.4vw,32px)/1.35 HASMalayalam,'Nirmala UI',sans-serif;color:var(--green);overflow-wrap:anywhere;margin:4px 0}
    .stat.gold .value{color:#936219}.stat .label,.rcard .label{font:600 12px/1.7 HASMalayalam,'Nirmala UI',sans-serif;color:var(--muted)}
    .box{padding:14px;margin:3px 0}.recipientgrid{grid-template-columns:repeat(3,minmax(0,1fr))}
    .nextgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
    .nextcard{background:#edf2e8;border:1px solid var(--line);border-radius:13px;padding:12px}
    .rcard .person{border-top:1px solid var(--line);padding:7px 0;font:12px/1.7 HASMalayalam,'Nirmala UI',sans-serif}
    .tag{display:inline-block;padding:3px 9px;border-radius:20px;background:#e0f0e6;color:var(--green);font-size:11px}
    .tag.wait{background:#fff0d1;color:#835414}
    .progress{height:10px;overflow:hidden;border-radius:20px;background:#eadfc8;margin:6px 0}
    .progress i{display:block;height:100%;border-radius:20px;background:linear-gradient(90deg,#18765d,#55a57e)}
    @keyframes appear{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:translateY(0)}}
    @media(max-width:900px){.statsgrid,.recipientgrid{grid-template-columns:repeat(2,minmax(0,1fr))}}
    @media(max-width:600px){[data-testid="stMainBlockContainer"],.block-container{padding:0.55rem .7rem 1rem!important}
      [data-testid="stVerticalBlock"]{gap:.48rem}.hero{padding:12px 14px}.seal{width:36px;height:38px}
      .seal span{font-size:26px}.brandname{font-size:19px}.stat,.rcard,.box{padding:10px}
      .statsgrid{gap:7px}.recipientgrid,.nextgrid{grid-template-columns:1fr}
      [data-testid="stRadio"] [role="radiogroup"]{gap:4px}
      [data-testid="stRadio"] [role="radiogroup"] label{padding:4px 7px;font-size:11px}
      [data-testid="stHorizontalBlock"]{flex-wrap:wrap;gap:.5rem}
      [data-testid="stHorizontalBlock"]>[data-testid="stColumn"]{min-width:min(100%,150px)!important;flex:1 1 150px!important}
    }
    @media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
    </style>"""
    st.markdown(css.replace("FONT_DATA", font_data), unsafe_allow_html=True)


def html_block(value):
    st.markdown(value, unsafe_allow_html=True)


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

    html_block('<div class="hasbrand"><div class="seal" aria-label="അറബി അക്ഷരം"><span>هـ</span></div>'
               '<div><div class="brandname">HAS</div><div class="branddesc">മസ്ജിദ് ശമ്പള സഹായ പദ്ധതി</div></div></div>')
    page = st.radio("വിഭാഗം", NAV, horizontal=True, label_visibility="collapsed", key="has_nav")
    months = sorted({local_month()} | {r["month"] for r in records}, reverse=True)
    if page in (NAV[0], NAV[1], NAV[2], NAV[4]):
        selected = st.selectbox("മാസം തിരഞ്ഞെടുക്കുക", months, format_func=month_label, key="has_month")
    else:
        selected = local_month()
    rows = [r for r in records if r["month"] == selected]
    received, pending = totals(rows)
    paid_count = sum(r["paid"] for r in rows)

    if page == NAV[0]:
        html_block('<div class="hero"><svg class="heroarch" viewBox="0 0 120 100" fill="none" '
                   'stroke="#efd5a0" stroke-width="1.5" aria-hidden="true">'
                   '<path d="M8 100V52C8 30 35 20 60 3c25 17 52 27 52 49v48'
                   'M17 100V54c0-19 22-28 43-44 21 16 43 25 43 44v46'
                   'M32 100V67h56v33M37 67c0-13 12-20 23-30 11 10 23 17 23 30"/>'
                   '</svg><div class="eyebrow">HAS · മാസാന്ത സഹായം</div>'
                   '<h1>മസ്ജിദ് ശമ്പള സഹായം</h1><p>സംഭാവനകളും സഹായ വിതരണവും ഒരിടത്ത്.</p></div>')
        stat_cards([("സംഭാവന നൽകേണ്ടവർ", len(rows), month_label(selected), False),
                    ("ലഭിച്ച തുക", money(received), "നൽകിയ സംഭാവന", False),
                    ("നൽകാനുള്ള തുക", money(pending), "കുടിശ്ശിക", True),
                    ("നൽകിയവർ", f"{paid_count}/{len(rows)}", "പേയ്മെന്റ് നില", False)])
        pct = round(100 * paid_count / len(rows)) if rows else 0
        html_block(f'<div class="box"><div class="muted">പേയ്മെന്റ് പുരോഗതി · {pct}%</div>'
                   f'<div class="progress"><i style="width:{pct}%"></i></div></div>')
        section("തിരഞ്ഞെടുത്ത മാസത്തെ ഊഴം", month_label(selected))
        table(rows)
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
