"""
AI Report Generator - Natural Language to Database Reports
Converts plain English descriptions into SQL queries using Claude AI
and exports results as CSV, XLSX, PDF, or Chart Image.
"""

from flask import Blueprint, render_template, request, jsonify, session, make_response, current_app
from auth_routes import login_required
from datetime import datetime
import os, json, io, re, csv
from dotenv import load_dotenv

load_dotenv()

ai_report_bp = Blueprint('ai_report', __name__)

STORES = [
    'santacruz', 'delhi', 'pitampura', 'ahmedabad', 'surat',
    'hyderabad', 'bangalore', 'indore', 'kalaghoda', 'ludhiana',
    'chennai', 'chhatarpur'
]

# ─────────────────────────────────────────────────────────────────────────────
# Database schema context fed to Claude so it generates accurate SQL
# ─────────────────────────────────────────────────────────────────────────────
DB_SCHEMA_CONTEXT = """You are an expert MySQL data analyst for KALKI Fashion, a luxury Indian ethnic wear brand.
Database name: kalki_o2d_offline

STORE TABLES (12 stores, each is a separate table):
Tables: santacruz, delhi, pitampura, ahmedabad, surat, hyderabad, bangalore, indore, kalaghoda, ludhiana, chennai, chhatarpur

Every store table has IDENTICAL columns:
  id              INT           - Primary key
  store           VARCHAR       - Store name (matches table name)
  date            DATE          - Order/visit date
  real_date       DATE          - Actual date (may differ from date)
  card_number     VARCHAR       - Customer ID / card number
  kalki_expert    VARCHAR       - Sales associate / Kalki expert name
  stylist         VARCHAR       - Stylist assigned
  client_name     VARCHAR       - Customer full name
  client_number   VARCHAR       - Customer phone number
  email           VARCHAR       - Customer email address
  age_group       VARCHAR       - Age group (18-25, 26-35, 36-45, 46+)
  marital_status  VARCHAR       - Single / Married / Divorced
  city            VARCHAR       - Customer's city
  country         VARCHAR       - Customer's country
  head_count      INT           - Number of people in group
  sale_category   VARCHAR       - Walk-in / Appointment / Corporate / etc.
  category        VARCHAR       - Wedding / Festive / Casual / Fusion / etc.
  division        VARCHAR       - Product division / section
  purpose         VARCHAR       - Purpose of visit
  occasion        VARCHAR       - Wedding / Festival / Anniversary / Birthday etc.
  occasion_date   DATE          - Date of the occasion
  nbd_crr         VARCHAR       - 'NBD' (new customer) or 'CRR' (returning customer)
  final_status    VARCHAR       - Final outcome of visit
  status          VARCHAR       - Order status: Pending / In Progress / Completed / Cancelled / Delivered
  spoc_status     VARCHAR       - SPOC (Single Point of Contact) status
  order_type      VARCHAR       - MTO (Make to Order) / RTW (Ready to Wear)
  sgcode_1        VARCHAR       - Style/design code 1
  sgcode_2        VARCHAR       - Style/design code 2
  sgcode_3        VARCHAR       - Style/design code 3
  sgcode_4        VARCHAR       - Style/design code 4
  new_sgcode      VARCHAR       - New style code
  kalki_design_number VARCHAR   - Kalki design number
  product_value   DECIMAL(12,2) - Product price / value
  disc_amt        DECIMAL(12,2) - Discount amount
  discount_approved_by VARCHAR  - Who approved the discount
  final_amount    DECIMAL(12,2) - Final invoice amount after discount
  advance_amt     DECIMAL(12,2) - Advance payment received
  pending_amt     DECIMAL(12,2) - Remaining / pending payment
  extra_charges   DECIMAL(12,2) - Additional charges
  extra_charges_description VARCHAR - Description of extra charges
  extra_charges_amount DECIMAL(12,2) - Amount for extra charges
  courier_charges DECIMAL(12,2) - Shipping / courier cost
  return_amt      DECIMAL(12,2) - Return amount
  cn_amt_used     DECIMAL(12,2) - Credit note amount used
  order_invoice   VARCHAR       - Invoice number
  cn_ref_invoice  VARCHAR       - Credit note reference invoice
  invoice_order_converted VARCHAR - Whether invoice was converted
  edd             DATE          - Expected delivery date
  client_date     DATE          - Customer requested delivery date
  ship_date       DATE          - Actual shipment date
  tracking_no     VARCHAR       - Courier tracking number
  shipped_by      VARCHAR       - Courier company (BlueDart, Delhivery, etc.)
  rack            VARCHAR       - Rack location in store
  rack_user       VARCHAR       - Who placed item on rack
  recd_status     VARCHAR       - Received status
  receiving_date  DATE          - Date item was received at store
  alteration      VARCHAR       - Alteration status
  master          VARCHAR       - Primary tailor / master name
  master_2        VARCHAR       - Secondary tailor / master name
  alt_date        DATE          - Alteration date
  qc              VARCHAR       - Quality control status (Done / Pending / Fail)
  if_fail_remark  VARCHAR       - Remarks if QC failed
  karigar_name    VARCHAR       - Karigar (artisan) name
  karigar_amount  DECIMAL(12,2) - Payment to karigar
  petty_courier_charges DECIMAL(12,2) - Small courier charges
  cust_will_pickup BOOLEAN      - Whether customer will self-pickup
  out_for_delivery DATE         - Date sent for delivery
  mto_rts         VARCHAR       - MTO ready-to-ship status
  delivery        VARCHAR       - Delivery status
  ship_difference INT           - Difference in shipping days
  payment_verified VARCHAR      - Payment verification status
  order_form_filled VARCHAR     - Whether order form is filled
  piece_perfect   VARCHAR       - Piece perfect status
  piece_incomplete VARCHAR      - Piece incomplete status
  realter_1       VARCHAR       - Retailer 1
  realter_2       VARCHAR       - Retailer 2
  realter_3       VARCHAR       - Retailer 3
  nps_score       INT           - Net Promoter Score (0-10)
  cust_feedback   TEXT          - Customer feedback text
  cust_potential_date DATE      - Customer potential follow-up date
  called_by_crm   VARCHAR       - Whether CRM team called customer
  calling_date    DATE          - Date of CRM call
  nbd_crr         VARCHAR       - New vs Repeat classification
  client_visit    VARCHAR       - Client visit number
  new_repeat      VARCHAR       - New or Repeat customer
  count_of_visit  INT           - Total number of visits
  last_visit_date DATE          - Date of last visit
  last_store_visit VARCHAR      - Which store for last visit
  journey_stage   VARCHAR       - Customer journey stage
  pin_code        VARCHAR       - Customer pin code
  source          VARCHAR       - Source of order (Home Production / HP / Supplier / etc.)
  oc              VARCHAR       - Order channel
  flags           VARCHAR       - Order flags / notes
  advice_status   VARCHAR       - Advice status
  potential_status VARCHAR      - Potential customer status
  potential_date  DATE          - Potential follow-up date
  sangeet         VARCHAR       - Sangeet occasion product
  engagement      VARCHAR       - Engagement occasion product
  mehendi         VARCHAR       - Mehendi occasion product
  reception       VARCHAR       - Reception occasion product
  pheras          VARCHAR       - Pheras occasion product
  haldi           VARCHAR       - Haldi occasion product
  cocktail        VARCHAR       - Cocktail occasion product
  festive_pooja   VARCHAR       - Festive/Pooja occasion product
  trousseau       VARCHAR       - Trousseau product
  user_email      VARCHAR       - Staff member who entered the record
  remarks         TEXT          - General remarks
  image_link      TEXT          - Product image URL
  created_at      TIMESTAMP     - Record creation timestamp

SYSTEM TABLES:
  users (id, name, email, role, store, is_active, created_at)
    roles: admin, manager, staff, viewer
  order_comments (id, order_id, store_name, comment, user_name, user_email, tags, created_at)
  support_tickets (id, ticket_number, subject, description, status, priority, category, created_at)

IMPORTANT SQL RULES:
1. Generate ONLY SELECT queries — NEVER INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, TRUNCATE
2. Always include LIMIT (max 10000). Default to LIMIT 1000 if user doesn't specify
3. Use UNION ALL when querying multiple stores
4. When user says "all stores" or doesn't specify a store, use UNION ALL across all 12 store tables and add 'store' column
5. Add appropriate aliases for readability (e.g., product_value as "Product Value")
6. For date ranges use: WHERE date BETWEEN 'YYYY-MM-DD' AND 'YYYY-MM-DD'
7. Use COALESCE for potential NULL values in numeric columns
8. For aggregations, always use GROUP BY and ORDER BY appropriately
9. Current date reference: use CURDATE() for "today", DATE_SUB(CURDATE(), INTERVAL 30 DAY) for "last 30 days"
10. Column names are lowercase with underscores — match exactly

RESPOND IN THIS JSON FORMAT ONLY (no explanation outside JSON):
{
  "sql": "SELECT ...",
  "explanation": "One sentence describing what this report shows",
  "suggested_chart": "bar|line|pie|table",
  "x_column": "column_name_for_x_axis",
  "y_column": "column_name_for_y_axis",
  "report_title": "Human-friendly report title"
}"""


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def get_user_stores():
    """Return list of stores the current user can access."""
    user_store = session.get('store', '')
    if user_store == 'all':
        return STORES
    elif user_store in STORES:
        return [user_store]
    return []


def validate_sql(sql: str):
    """
    Ensure the SQL is a plain SELECT — block anything destructive.
    Returns (bool, str): (is_valid, error_message)
    """
    # Strip comments
    clean = re.sub(r'--[^\n]*', '', sql)
    clean = re.sub(r'/\*.*?\*/', '', clean, flags=re.DOTALL)
    clean = clean.strip().upper()

    if not clean.startswith('SELECT'):
        return False, "Only SELECT queries are allowed."

    blocked = [
        'INSERT', 'UPDATE', 'DELETE', 'DROP', 'ALTER', 'CREATE',
        'TRUNCATE', 'EXEC', 'EXECUTE', 'CALL', 'GRANT', 'REVOKE',
        'LOAD_FILE', 'INTO OUTFILE', 'INTO DUMPFILE',
    ]
    for kw in blocked:
        if re.search(r'\b' + re.escape(kw) + r'\b', clean):
            return False, f"Keyword '{kw}' is not permitted."

    return True, "OK"


def _serialize_row(row):
    """Convert a DB row tuple to a JSON-safe list."""
    out = []
    for v in row:
        if hasattr(v, 'isoformat'):   # date / datetime / Decimal
            out.append(v.isoformat())
        elif v is None:
            out.append(None)
        else:
            out.append(v)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# AI: Generate SQL from natural language
# ─────────────────────────────────────────────────────────────────────────────

def generate_sql_with_claude(description: str, user_stores: list) -> dict:
    """Call Claude to convert a natural-language description into SQL."""
    try:
        import anthropic
    except ImportError:
        raise ImportError(
            "The 'anthropic' package is not installed. "
            "Run: pip install anthropic"
        )

    api_key = os.getenv('ANTHROPIC_API_KEY', '').strip()
    if not api_key:
        raise ValueError(
            "ANTHROPIC_API_KEY is not set. "
            "Add it to your .env file: ANTHROPIC_API_KEY=sk-ant-..."
        )

    stores_note = (
        f"User has access to ALL 12 stores."
        if len(user_stores) == len(STORES)
        else f"User can ONLY access these stores: {', '.join(user_stores)}. "
             f"Restrict your SQL to these stores only."
    )

    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=2048,
            system=DB_SCHEMA_CONTEXT + f"\n\nSTORE ACCESS RESTRICTION: {stores_note}",
            messages=[{"role": "user", "content": description}]
        )
    except anthropic.AuthenticationError:
        raise ValueError(
            "Invalid or expired Anthropic API key. "
            "Please update ANTHROPIC_API_KEY in your .env file. "
            "Get a valid key from console.anthropic.com"
        )
    except anthropic.RateLimitError:
        raise ValueError("Anthropic API rate limit reached. Please wait a moment and try again.")
    except anthropic.APIStatusError as e:
        raise ValueError(f"Anthropic API error ({e.status_code}): {e.message}")

    raw = response.content[0].text.strip()

    # Strip markdown code fences if present (```json ... ```)
    fence_match = re.search(r'```(?:json)?\s*([\s\S]*?)```', raw, re.IGNORECASE)
    if fence_match:
        raw = fence_match.group(1).strip()

    # Use raw_decode so trailing text after the JSON object is ignored
    json_start = raw.find('{')
    if json_start != -1:
        try:
            parsed, _ = json.JSONDecoder().raw_decode(raw, json_start)
            if isinstance(parsed, dict) and 'sql' in parsed:
                return parsed
        except json.JSONDecodeError:
            pass

    # Fallback: bare SQL in code fence
    sql_match = re.search(r'```sql\s*([\s\S]*?)```', raw, re.IGNORECASE)
    if sql_match:
        return {
            "sql": sql_match.group(1).strip(),
            "explanation": "Query generated from your description.",
            "suggested_chart": "table",
            "x_column": None,
            "y_column": None,
            "report_title": "AI Report"
        }

    raise ValueError("Could not parse a valid response from AI. Please try rephrasing.")


# ─────────────────────────────────────────────────────────────────────────────
# Report generators
# ─────────────────────────────────────────────────────────────────────────────

def _generate_xlsx(columns, rows, title="Report"):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side, GradientFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise ImportError("Run: pip install openpyxl")

    wb = Workbook()
    ws = wb.active
    ws.title = "Report"

    BRAND_DARK = "1A1A2E"
    BRAND_MID  = "16213E"
    BRAND_ACCENT = "E94560"
    ROW_ALT    = "F5F7FA"

    # ── Title row ─────────────────────────────────────────────
    col_count = len(columns)
    last_col  = get_column_letter(col_count)
    ws.merge_cells(f"A1:{last_col}1")
    title_cell = ws["A1"]
    title_cell.value = title
    title_cell.font  = Font(name="Calibri", bold=True, size=16, color="FFFFFF")
    title_cell.fill  = PatternFill("solid", fgColor=BRAND_DARK)
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30

    # ── Metadata row ──────────────────────────────────────────
    ws.merge_cells(f"A2:{last_col}2")
    meta_cell = ws["A2"]
    meta_cell.value = f"Generated: {datetime.now().strftime('%d %b %Y  %I:%M %p')}   |   Records: {len(rows)}"
    meta_cell.font  = Font(name="Calibri", size=9, color="AAAAAA")
    meta_cell.fill  = PatternFill("solid", fgColor=BRAND_MID)
    meta_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 18

    # ── Header row ────────────────────────────────────────────
    thin = Side(style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for col_idx, col_name in enumerate(columns, 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.value = col_name.replace("_", " ").title()
        cell.font  = Font(name="Calibri", bold=True, size=10, color="FFFFFF")
        cell.fill  = PatternFill("solid", fgColor=BRAND_ACCENT)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[3].height = 22

    # ── Data rows ─────────────────────────────────────────────
    for row_idx, row in enumerate(rows, 4):
        fill_color = "FFFFFF" if (row_idx % 2 == 0) else ROW_ALT
        for col_idx, val in enumerate(row, 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            # Convert date-like strings back for Excel
            if isinstance(val, str) and re.match(r'^\d{4}-\d{2}-\d{2}', val):
                try:
                    cell.value = datetime.fromisoformat(val)
                    cell.number_format = "DD-MMM-YYYY"
                except Exception:
                    cell.value = val
            else:
                cell.value = val
            cell.font   = Font(name="Calibri", size=9)
            cell.fill   = PatternFill("solid", fgColor=fill_color)
            cell.border = border
            cell.alignment = Alignment(vertical="center")

    # ── Auto-fit column widths ────────────────────────────────
    for col_idx, col_name in enumerate(columns, 1):
        col_letter = get_column_letter(col_idx)
        header_len = len(col_name.replace("_", " ").title())
        max_data   = max(
            (len(str(rows[r][col_idx - 1])) for r in range(min(50, len(rows))) if rows[r][col_idx - 1] is not None),
            default=8
        )
        ws.column_dimensions[col_letter].width = min(max(header_len, max_data) + 4, 50)

    # ── Freeze header ─────────────────────────────────────────
    ws.freeze_panes = "A4"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def _generate_pdf(columns, rows, title="Report"):
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        from reportlab.lib.units import inch, cm
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
    except ImportError:
        raise ImportError("Run: pip install reportlab")

    output = io.BytesIO()
    page_size = landscape(A4) if len(columns) > 7 else A4
    doc = SimpleDocTemplate(
        output, pagesize=page_size,
        rightMargin=1.5*cm, leftMargin=1.5*cm,
        topMargin=1.5*cm, bottomMargin=1.5*cm
    )

    styles = getSampleStyleSheet()
    elements = []

    DARK  = colors.HexColor("#1A1A2E")
    ACCENT = colors.HexColor("#E94560")

    title_style = ParagraphStyle(
        "ReportTitle", parent=styles["Title"],
        fontSize=18, textColor=DARK, spaceAfter=6, alignment=TA_CENTER,
        fontName="Helvetica-Bold"
    )
    sub_style = ParagraphStyle(
        "ReportSub", parent=styles["Normal"],
        fontSize=9, textColor=colors.grey, spaceAfter=14, alignment=TA_CENTER
    )

    elements.append(Paragraph(title, title_style))
    elements.append(Paragraph(
        f"Generated: {datetime.now().strftime('%d %b %Y  %I:%M %p')}  |  Total Records: {len(rows):,}",
        sub_style
    ))

    # Build table (cap at 2000 rows for PDF readability)
    display_rows = rows[:2000]
    header = [col.replace("_", " ").title() for col in columns]

    def fmt(v):
        if v is None:
            return ""
        if hasattr(v, 'isoformat'):
            return v.strftime("%d-%b-%Y") if hasattr(v, 'date') else str(v)
        return str(v)

    table_data = [header] + [[fmt(v) for v in row] for row in display_rows]

    # Estimate column widths
    avail_w = (page_size[0] - 3*cm) / len(columns)
    col_widths = [min(avail_w, 5*cm)] * len(columns)

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        # Header
        ("BACKGROUND",   (0, 0), (-1, 0), ACCENT),
        ("TEXTCOLOR",    (0, 0), (-1, 0), colors.white),
        ("FONTNAME",     (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",     (0, 0), (-1, 0), 8),
        ("ALIGN",        (0, 0), (-1, 0), "CENTER"),
        ("BOTTOMPADDING",(0, 0), (-1, 0), 6),
        ("TOPPADDING",   (0, 0), (-1, 0), 6),
        # Data rows
        ("FONTNAME",     (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE",     (0, 1), (-1, -1), 7),
        ("ALIGN",        (0, 1), (-1, -1), "CENTER"),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")]),
        ("GRID",         (0, 0), (-1, -1), 0.4, colors.HexColor("#DDDDDD")),
        ("TOPPADDING",   (0, 1), (-1, -1), 3),
        ("BOTTOMPADDING",(0, 1), (-1, -1), 3),
    ]))

    elements.append(t)

    if len(rows) > 2000:
        elements.append(Spacer(1, 0.3*cm))
        elements.append(Paragraph(
            f"* PDF limited to first 2,000 rows. Download XLSX for all {len(rows):,} records.",
            ParagraphStyle("Note", parent=styles["Normal"], fontSize=8, textColor=colors.grey)
        ))

    doc.build(elements)
    output.seek(0)
    return output


def _generate_chart_image(columns, rows, chart_type="bar", x_col=None, y_col=None, title="Chart"):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.ticker as mticker
        from matplotlib.patches import FancyBboxPatch
    except ImportError:
        raise ImportError("Run: pip install matplotlib")

    PALETTE = ["#1A1A2E", "#E94560", "#0F3460", "#533483", "#2B2D42",
               "#8D99AE", "#FF6B6B", "#4ECDC4", "#FFE66D", "#A8DADC"]

    fig, ax = plt.subplots(figsize=(14, 7), dpi=150)
    fig.patch.set_facecolor("#F8F9FA")
    ax.set_facecolor("#FFFFFF")

    col_lower = [c.lower() for c in columns]

    def find_col_idx(name, fallback=0):
        if name and name.lower() in col_lower:
            return col_lower.index(name.lower())
        return fallback

    x_idx = find_col_idx(x_col, 0)
    # For y: find first numeric column different from x
    y_idx = find_col_idx(y_col)
    if y_idx == x_idx:
        for i, col in enumerate(columns):
            if i != x_idx:
                sample = [r[i] for r in rows[:10] if r[i] is not None]
                if any(isinstance(v, (int, float)) for v in sample):
                    y_idx = i
                    break

    max_pts = 30 if chart_type == "pie" else 50
    display = rows[:max_pts]

    x_data = [str(r[x_idx]) if r[x_idx] is not None else "N/A" for r in display]
    y_data = []
    for r in display:
        try:
            y_data.append(float(r[y_idx]) if r[y_idx] is not None else 0.0)
        except (TypeError, ValueError):
            y_data.append(0.0)

    if chart_type == "bar":
        bars = ax.bar(range(len(x_data)), y_data, color=PALETTE[0], edgecolor="white", linewidth=0.5)
        ax.set_xticks(range(len(x_data)))
        ax.set_xticklabels(x_data, rotation=40, ha="right", fontsize=8)
        for bar, val in zip(bars, y_data):
            if val > 0:
                ax.text(bar.get_x() + bar.get_width() / 2,
                        bar.get_height() + max(y_data) * 0.01,
                        f"{val:,.0f}", ha="center", va="bottom", fontsize=7, color="#333")

    elif chart_type == "line":
        ax.plot(range(len(x_data)), y_data, color=PALETTE[0], linewidth=2.5,
                marker="o", markersize=5, markerfacecolor=PALETTE[1])
        ax.fill_between(range(len(x_data)), y_data, alpha=0.12, color=PALETTE[0])
        ax.set_xticks(range(len(x_data)))
        ax.set_xticklabels(x_data, rotation=40, ha="right", fontsize=8)

    elif chart_type == "pie":
        # Collapse tail into "Other" for readability
        if len(x_data) > 10:
            other = sum(y_data[10:])
            x_data = x_data[:10] + ["Other"]
            y_data = y_data[:10] + [other]
        wedge_colors = (PALETTE * 5)[:len(x_data)]
        wedges, texts, autotexts = ax.pie(
            y_data, labels=x_data, autopct="%1.1f%%",
            colors=wedge_colors, startangle=140,
            pctdistance=0.82, labeldistance=1.08
        )
        for t in texts:
            t.set_fontsize(8)
        for at in autotexts:
            at.set_fontsize(7)
            at.set_color("white")
            at.set_fontweight("bold")

    else:  # scatter
        ax.scatter(range(len(x_data)), y_data, c=PALETTE[0], s=60, alpha=0.8, edgecolors="white")
        ax.set_xticks(range(len(x_data)))
        ax.set_xticklabels(x_data, rotation=40, ha="right", fontsize=8)

    # Styling
    ax.set_title(title, fontsize=14, fontweight="bold", color="#1A1A2E", pad=16)
    if chart_type != "pie":
        ax.set_xlabel(columns[x_idx].replace("_", " ").title(), fontsize=10, labelpad=8)
        ax.set_ylabel(columns[y_idx].replace("_", " ").title(), fontsize=10, labelpad=8)
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.grid(axis="y", alpha=0.3, linestyle="--")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    # Footer note
    fig.text(
        0.98, 0.01,
        f"KALKI Fashion  |  Generated {datetime.now().strftime('%d %b %Y')}",
        ha="right", va="bottom", fontsize=7, color="#AAAAAA"
    )

    plt.tight_layout(rect=[0, 0.03, 1, 1])
    buf = io.BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf


# ─────────────────────────────────────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────────────────────────────────────

@ai_report_bp.route('/ai-report')
@login_required
def ai_report_page():
    user_name  = session.get('name', 'User')
    user_role  = session.get('role', 'staff')
    user_store = session.get('store', '')
    stores     = get_user_stores()
    return render_template(
        'ai_report.html',
        user_name=user_name,
        user_role=user_role,
        user_store=user_store,
        stores=stores
    )


@ai_report_bp.route('/ai-report/generate-sql', methods=['POST'])
@login_required
def generate_sql_route():
    """Step 1: Convert natural-language description → SQL + metadata."""
    data = request.get_json() or {}
    description = data.get('description', '').strip()
    if not description:
        return jsonify({'success': False, 'error': 'Please describe the report you want.'}), 400

    stores = get_user_stores()
    if not stores:
        return jsonify({'success': False, 'error': 'No store access. Contact admin.'}), 403

    try:
        result = generate_sql_with_claude(description, stores)
        return jsonify({'success': True, **result})

    except ImportError as e:
        return jsonify({'success': False,
                        'error': str(e),
                        'install_hint': 'pip install anthropic'})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)})
    except Exception as e:
        return jsonify({'success': False, 'error': f'AI error: {str(e)}'})


@ai_report_bp.route('/ai-report/preview', methods=['POST'])
@login_required
def preview_report():
    """Step 2: Execute SQL, return first 100 rows as JSON for table preview."""
    data = request.get_json() or {}
    sql  = data.get('sql', '').strip()
    if not sql:
        return jsonify({'success': False, 'error': 'SQL query is required.'}), 400

    valid, err = validate_sql(sql)
    if not valid:
        return jsonify({'success': False, 'error': err}), 400

    # Cap preview at 100 rows
    preview_sql = re.sub(r'\bLIMIT\s+\d+\b', 'LIMIT 100', sql, flags=re.IGNORECASE)
    if 'LIMIT' not in preview_sql.upper():
        preview_sql = preview_sql.rstrip(';') + ' LIMIT 100'

    try:
        db = current_app.config['get_db']()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed.'}), 500

        cursor = db.cursor()
        cursor.execute(preview_sql)
        columns = [d[0] for d in cursor.description]
        rows    = [_serialize_row(r) for r in cursor.fetchall()]
        db.close()

        return jsonify({'success': True, 'columns': columns, 'rows': rows, 'count': len(rows)})

    except Exception as e:
        return jsonify({'success': False, 'error': f'Query error: {str(e)}'}), 400


@ai_report_bp.route('/ai-report/download', methods=['POST'])
@login_required
def download_report():
    """Step 3: Execute SQL and return the report file in the chosen format."""
    data       = request.get_json() or {}
    sql        = data.get('sql', '').strip()
    fmt        = data.get('format', 'csv').lower()
    title      = data.get('title', 'AI Report')
    chart_type = data.get('chart_type', 'bar')
    x_col      = data.get('x_column')
    y_col      = data.get('y_column')

    if not sql:
        return jsonify({'success': False, 'error': 'SQL query is required.'}), 400

    valid, err = validate_sql(sql)
    if not valid:
        return jsonify({'success': False, 'error': err}), 400

    # Enforce row cap for download
    MAX_ROWS = 10000
    dl_sql = re.sub(r'\bLIMIT\s+\d+\b', f'LIMIT {MAX_ROWS}', sql, flags=re.IGNORECASE)
    if 'LIMIT' not in dl_sql.upper():
        dl_sql = dl_sql.rstrip(';') + f' LIMIT {MAX_ROWS}'

    try:
        db = current_app.config['get_db']()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed.'}), 500

        cursor = db.cursor()
        cursor.execute(dl_sql)
        columns = [d[0] for d in cursor.description]
        rows    = cursor.fetchall()
        db.close()

    except Exception as e:
        return jsonify({'success': False, 'error': f'Query error: {str(e)}'}), 400

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    try:
        if fmt == 'csv':
            buf = io.StringIO()
            w   = csv.writer(buf)
            w.writerow(columns)
            w.writerows([[v.isoformat() if hasattr(v, 'isoformat') else v for v in r] for r in rows])
            resp = make_response(buf.getvalue())
            resp.headers['Content-Type']        = 'text/csv; charset=utf-8'
            resp.headers['Content-Disposition'] = f'attachment; filename="report_{ts}.csv"'
            return resp

        elif fmt == 'xlsx':
            buf = _generate_xlsx(columns, rows, title)
            resp = make_response(buf.read())
            resp.headers['Content-Type']        = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            resp.headers['Content-Disposition'] = f'attachment; filename="report_{ts}.xlsx"'
            return resp

        elif fmt == 'pdf':
            buf = _generate_pdf(columns, rows, title)
            resp = make_response(buf.read())
            resp.headers['Content-Type']        = 'application/pdf'
            resp.headers['Content-Disposition'] = f'attachment; filename="report_{ts}.pdf"'
            return resp

        elif fmt in ('png', 'image', 'chart'):
            # For chart: serialize rows so they're usable
            rows_s = [_serialize_row(r) for r in rows]
            buf = _generate_chart_image(columns, rows_s, chart_type, x_col, y_col, title)
            resp = make_response(buf.read())
            resp.headers['Content-Type']        = 'image/png'
            resp.headers['Content-Disposition'] = f'attachment; filename="chart_{ts}.png"'
            return resp

        else:
            return jsonify({'success': False, 'error': f'Unknown format: {fmt}'}), 400

    except ImportError as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': f'Report generation failed: {str(e)}'}), 500
