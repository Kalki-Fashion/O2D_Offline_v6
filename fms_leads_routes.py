# fms_leads_routes.py - FMS Lead Management Routes for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app, make_response
import mysql.connector
from datetime import datetime, date, timedelta
import csv
import io
import os
from auth_routes import login_required

# Google Sheets imports (same service account as the rest of the app)
try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
    GSHEETS_AVAILABLE = True
except ImportError:
    GSHEETS_AVAILABLE = False

FMS_SHEET_ID   = '1aJ7-qlZDrVTEaMCKGRqxDBAJ3syaEl627AH3LJxEmkQ'
FMS_SHEET_SCOPES = ['https://www.googleapis.com/auth/spreadsheets.readonly']
SERVICE_ACCOUNT_FILE = 'credentials.json'   # same file the rest of app uses

fms_leads_bp = Blueprint('fms_leads', __name__)

# DB pool reference for background scheduler jobs (set via init_fms_autosync)
_fms_db_pool = None

STORES_LIST = [
    'santacruz', 'delhi', 'pitampura', 'ahmedabad', 'surat',
    'hyderabad', 'bangalore', 'indore', 'kalaghoda', 'ludhiana',
    'chennai', 'chhatarpur'
]

# All editable DB columns (excluding id, timestamp_col, imported_from, created_at, updated_at)
FMS_COLUMNS = [
    'date', 'lead_date', 'leads_owner', 'lead_source', 'store', 'name', 'phone',
    'email_address', 'main_source', 'city', 'looking_for', 'assigned_to_crm',
    'channel', 'calling_date', 'occasion_date', 'sent_by', 'runo_calling_count',
    'response_summary', 'connected_at', 'appointment_date', 'remarks',
    'assigned_stylist', 'attended_by', 'reminder_sent', 'visit_done',
    'purchase_made', 'bill_value', 'outcome_notes', 'next_followup_date',
    'dob', 'invoice_number', 'invoice_date', 'weeks', 'last_user',
    'admin_user', 'login_user', 'super_user', 'recording_url',
    'complete_conversation', 'improvements', 'rating', 'customer_interested', 'month',
    'spoc_status'
]

DATE_FIELDS = {
    'date', 'lead_date', 'calling_date', 'occasion_date', 'appointment_date',
    'next_followup_date', 'dob', 'invoice_date'
}
INT_FIELDS = {'runo_calling_count', 'weeks', 'rating'}
FLOAT_FIELDS = {'bill_value'}


def get_db():
    return current_app.config['get_db']()


def ensure_table(cursor):
    """Create fms_leads table if it does not exist."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fms_leads (
            id                  INT AUTO_INCREMENT PRIMARY KEY,
            timestamp_col       DATETIME DEFAULT CURRENT_TIMESTAMP,
            date                DATE DEFAULT NULL,
            lead_date           DATE,
            leads_owner         VARCHAR(100),
            lead_source         VARCHAR(100),
            store               VARCHAR(50),
            name                VARCHAR(150),
            phone               VARCHAR(30),
            email_address       VARCHAR(150),
            main_source         VARCHAR(100),
            city                VARCHAR(100),
            looking_for         VARCHAR(255),
            assigned_to_crm     VARCHAR(100),
            channel             VARCHAR(30),
            calling_date        DATE,
            occasion_date       DATE,
            sent_by             VARCHAR(100),
            runo_calling_count  INT DEFAULT 0,
            response_summary    VARCHAR(50),
            connected_at        VARCHAR(100),
            appointment_date    DATE,
            remarks             TEXT,
            assigned_stylist    VARCHAR(150),
            attended_by         VARCHAR(100),
            reminder_sent       VARCHAR(5),
            visit_done          VARCHAR(5),
            purchase_made       VARCHAR(5),
            bill_value          DECIMAL(14,2),
            outcome_notes       TEXT,
            next_followup_date  DATE,
            dob                 DATE,
            invoice_number      VARCHAR(100),
            invoice_date        DATE,
            weeks               INT,
            last_user           VARCHAR(100),
            admin_user          VARCHAR(100),
            login_user          VARCHAR(100),
            super_user          VARCHAR(100),
            recording_url       TEXT,
            complete_conversation TEXT,
            improvements        TEXT,
            rating              INT,
            customer_interested VARCHAR(5),
            month               VARCHAR(20),
            spoc_status         VARCHAR(50) DEFAULT NULL,
            imported_from       VARCHAR(50) DEFAULT NULL,
            created_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at          DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)


def _parse_date(val_str):
    """Try multiple date formats, return date object or None."""
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%Y/%m/%d', '%d-%b-%Y', '%b-%d-%Y'):
        try:
            return datetime.strptime(val_str[:10], fmt).date()
        except Exception:
            pass
    return None


def _dup_key(name, phone, dt):
    """Return a normalised (phone, name, date_str) tuple for duplicate detection."""
    ph = str(phone or '').strip().replace(' ', '').replace('-', '').replace('+', '')
    nm = str(name or '').strip().lower()
    if isinstance(dt, (date, datetime)):
        ds = dt.strftime('%Y-%m-%d')
    else:
        ds = str(dt or '').strip()[:10]
    return (ph, nm, ds)


def _load_existing_dup_keys(db_conn):
    """Load all (phone, name, date) combinations already in fms_leads for duplicate detection."""
    cur = db_conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT name, phone, `date` FROM fms_leads")
        keys = set()
        for r in cur.fetchall():
            keys.add(_dup_key(r['name'], r['phone'], r['date']))
        return keys
    finally:
        cur.close()


def _serialize_row(row):
    """Convert date/datetime values to ISO strings for JSON."""
    for k, v in list(row.items()):
        if isinstance(v, (date, datetime)):
            row[k] = v.isoformat() if v else None
        elif v is None:
            row[k] = None
    return row


# ─────────────────────────────────────────────────────────────
# MAIN PAGE
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app')
@login_required
def fms_leads_page():
    user_store = session.get('store', '')
    user_name  = session.get('name', session.get('user', 'User'))
    user_role  = session.get('role', '')

    if user_role not in ('admin', 'manager', 'crm_manager'):
        return redirect(url_for('fms_leads.sc_leads_page'))

    db = get_db()
    if not db:
        flash('Database connection failed', 'error')
        return redirect('/')

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        db.commit()

        cursor.execute("SELECT COUNT(*) AS c FROM fms_leads")
        total_leads = cursor.fetchone()['c']

        cursor.execute("SELECT COUNT(*) AS c FROM fms_leads WHERE customer_interested = 'Y'")
        total_interested = cursor.fetchone()['c']

        cursor.execute("SELECT COUNT(*) AS c FROM fms_leads WHERE purchase_made = 'Y'")
        total_purchased = cursor.fetchone()['c']

        cursor.execute("SELECT COALESCE(SUM(bill_value), 0) AS v FROM fms_leads WHERE purchase_made = 'Y'")
        total_value = float(cursor.fetchone()['v'] or 0)

        cursor.close()
    finally:
        db.close()

    return render_template(
        'fms_leads.html',
        user_store=user_store,
        user_name=user_name,
        user_role=user_role,
        total_leads=total_leads,
        total_interested=total_interested,
        total_purchased=total_purchased,
        total_value=total_value,
        stores_list=STORES_LIST,
    )


# ─────────────────────────────────────────────────────────────
# API: PAGINATED DATA
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/data')
@login_required
def fms_leads_data():
    page            = max(1, int(request.args.get('page', 1)))
    per_page        = min(200, max(10, int(request.args.get('per_page', 50))))
    search          = request.args.get('search', '').strip()
    store_filter    = request.args.get('store', '').strip()
    month_filter    = request.args.get('month', '').strip()
    resp_filter     = request.args.get('response', '').strip()
    owner_filter    = request.args.get('owner', '').strip()
    source_filter   = request.args.get('source', '').strip()
    crm_filter      = request.args.get('assigned_crm', '').strip()
    date_from       = request.args.get('date_from', '').strip()
    date_to         = request.args.get('date_to', '').strip()
    spoc_filter     = request.args.get('spoc_status', '').strip()
    yesterday       = request.args.get('yesterday', '').strip()
    offset          = (page - 1) * per_page

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)

        where_parts, params = [], []

        if search:
            where_parts.append(
                "(name LIKE %s OR phone LIKE %s OR email_address LIKE %s "
                "OR city LIKE %s OR invoice_number LIKE %s OR leads_owner LIKE %s)"
            )
            s = f"%{search}%"
            params.extend([s, s, s, s, s, s])

        if store_filter:
            where_parts.append("store = %s")
            params.append(store_filter)

        if month_filter:
            where_parts.append("month = %s")
            params.append(month_filter)

        if resp_filter:
            where_parts.append("response_summary = %s")
            params.append(resp_filter)

        if owner_filter:
            where_parts.append("leads_owner = %s")
            params.append(owner_filter)

        if source_filter:
            where_parts.append("lead_source = %s")
            params.append(source_filter)

        if crm_filter:
            where_parts.append("assigned_to_crm = %s")
            params.append(crm_filter)

        if date_from:
            where_parts.append("date >= %s")
            params.append(date_from)

        if date_to:
            where_parts.append("date <= %s")
            params.append(date_to)

        if spoc_filter:
            where_parts.append("LOWER(spoc_status) = LOWER(%s)")
            params.append(spoc_filter)

        if yesterday == '1':
            where_parts.append("date = CURDATE() - INTERVAL 1 DAY")

        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

        cursor.execute(f"SELECT COUNT(*) AS cnt FROM fms_leads {where_sql}", params)
        total = cursor.fetchone()['cnt']

        cursor.execute(
            f"SELECT * FROM fms_leads {where_sql} ORDER BY id DESC LIMIT %s OFFSET %s",
            params + [per_page, offset]
        )
        rows = [_serialize_row(r) for r in cursor.fetchall()]
        cursor.close()

        return jsonify({
            'success': True,
            'data': rows,
            'total': total,
            'page': page,
            'per_page': per_page,
            'pages': max(1, (total + per_page - 1) // per_page),
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: ADD SINGLE LEAD
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/add', methods=['POST'])
@login_required
def fms_leads_add():
    data = request.get_json() or {}
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        ensure_table(cursor)
        values       = [data.get(f) or None for f in FMS_COLUMNS]
        placeholders = ', '.join(['%s'] * len(FMS_COLUMNS))
        col_names    = ', '.join(FMS_COLUMNS)
        cursor.execute(f"INSERT INTO fms_leads ({col_names}) VALUES ({placeholders})", values)
        db.commit()
        new_id = cursor.lastrowid
        cursor.close()
        return jsonify({'success': True, 'id': new_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: INLINE UPDATE (single field)
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/update', methods=['POST'])
@login_required
def fms_leads_update():
    data    = request.get_json() or {}
    lead_id = data.get('id')
    field   = data.get('field')
    value   = data.get('value')

    if field not in set(FMS_COLUMNS):
        return jsonify({'success': False, 'error': 'Invalid field'}), 400

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        # Auto-set assign_date, calling_date, lead_date when SC is assigned for first time
        if field == 'assigned_to_crm' and value and str(value).strip():
            ensure_sc_tracker_columns(cursor)
            cursor.execute(
                """UPDATE fms_leads
                   SET assigned_to_crm = %s,
                       assign_date  = COALESCE(assign_date,  CURDATE()),
                       calling_date = COALESCE(calling_date, CURDATE()),
                       lead_date    = COALESCE(lead_date,    CURDATE()),
                       updated_at   = NOW()
                   WHERE id = %s""",
                (str(value).strip(), lead_id)
            )
        else:
            cursor.execute(
                f"UPDATE fms_leads SET `{field}` = %s, updated_at = NOW() WHERE id = %s",
                (value or None, lead_id)
            )
        db.commit()
        cursor.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: DELETE ROW
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/delete', methods=['POST'])
@login_required
def fms_leads_delete():
    data    = request.get_json() or {}
    lead_id = data.get('id')
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        cursor.execute("DELETE FROM fms_leads WHERE id = %s", (lead_id,))
        db.commit()
        cursor.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: DROPDOWN OPTIONS (distinct values from fms_leads columns)
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/dropdown-options')
@login_required
def fms_leads_dropdown_options():
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)

        def distinct_col(col):
            cursor.execute(
                f"SELECT DISTINCT `{col}` FROM fms_leads "
                f"WHERE `{col}` IS NOT NULL AND `{col}` <> '' ORDER BY `{col}` ASC"
            )
            return [r[col] for r in cursor.fetchall()]

        leads_owners     = distinct_col('leads_owner')
        lead_sources     = distinct_col('lead_source')
        assigned_to_crms = distinct_col('assigned_to_crm')

        cursor.close()
        return jsonify({
            'success'         : True,
            'leads_owners'    : leads_owners,
            'lead_sources'    : lead_sources,
            'assigned_to_crms': assigned_to_crms,
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: IMPORT CSV / XLSX
# ─────────────────────────────────────────────────────────────
COL_MAP = {
    'unique id': None, 'id': None,
    'timestamp': 'timestamp_col', 'timestamp_col': 'timestamp_col',
    'lead date': 'lead_date', 'lead_date': 'lead_date',
    'leads owner': 'leads_owner', 'leads_owner': 'leads_owner',
    'lead source': 'lead_source', 'lead_source': 'lead_source',
    'store': 'store',
    'name': 'name',
    'phone': 'phone',
    'email address': 'email_address', 'emailaddress': 'email_address',
    'email': 'email_address', 'email_address': 'email_address',
    'main source': 'main_source', 'main_source': 'main_source',
    'city': 'city',
    'looking for?': 'looking_for', 'looking for': 'looking_for', 'looking_for': 'looking_for',
    'assigned to crm': 'assigned_to_crm', 'assigned_to_crm': 'assigned_to_crm',
    'channel(call/wa/email)': 'channel', 'channel': 'channel',
    'calling date': 'calling_date', 'calling_date': 'calling_date',
    'occassion date': 'occasion_date', 'occasion date': 'occasion_date', 'occasion_date': 'occasion_date',
    'sentby': 'sent_by', 'sent by': 'sent_by', 'sent_by': 'sent_by',
    'runo calling\nno. of times': 'runo_calling_count',
    'runo calling no. of times': 'runo_calling_count',
    'runo calling': 'runo_calling_count', 'runo_calling_count': 'runo_calling_count',
    'responsesummary(interested/not interested)': 'response_summary',
    'response summary(interested/not interested)': 'response_summary',
    'response summary': 'response_summary', 'response_summary': 'response_summary',
    'connected@': 'connected_at', 'connected at': 'connected_at', 'connected_at': 'connected_at',
    'if interested,bookappointment(date)': 'appointment_date',
    'if interested, book appointment (date)': 'appointment_date',
    'appointment date': 'appointment_date', 'appointment_date': 'appointment_date',
    'remarks': 'remarks',
    'assignedstylist/ke': 'assigned_stylist', 'assigned stylist/ke': 'assigned_stylist',
    'assigned_stylist': 'assigned_stylist',
    'attendedby(ke)': 'attended_by', 'attended by(ke)': 'attended_by',
    'attended by': 'attended_by', 'attended_by': 'attended_by',
    'remindersent(y/n)': 'reminder_sent', 'reminder sent(y/n)': 'reminder_sent',
    'reminder sent': 'reminder_sent', 'reminder_sent': 'reminder_sent',
    'visit done(y/n)': 'visit_done', 'visit done': 'visit_done', 'visit_done': 'visit_done',
    'purchasemade(y/n)': 'purchase_made', 'purchase made(y/n)': 'purchase_made',
    'purchase made': 'purchase_made', 'purchase_made': 'purchase_made',
    'billvalue(updated 20th oct to 16th nov 25)': 'bill_value',
    'bill value(updated 20th oct to 16th nov 25)': 'bill_value',
    'bill value': 'bill_value', 'bill_value': 'bill_value',
    'outcomenotes': 'outcome_notes', 'outcome notes': 'outcome_notes', 'outcome_notes': 'outcome_notes',
    'nextfollowupdate(ifneeded)': 'next_followup_date',
    'next followup date(if needed)': 'next_followup_date',
    'next followup date': 'next_followup_date', 'next_followup_date': 'next_followup_date',
    'dob': 'dob',
    'invoice number': 'invoice_number', 'invoice_number': 'invoice_number',
    'invoice date': 'invoice_date', 'invoice_date': 'invoice_date',
    'weeks': 'weeks',
    'lastuser': 'last_user', 'last user': 'last_user', 'last_user': 'last_user',
    'admin user': 'admin_user', 'admin_user': 'admin_user',
    'login user': 'login_user', 'login_user': 'login_user',
    'super user': 'super_user', 'super_user': 'super_user',
    'recording url': 'recording_url', 'recording_url': 'recording_url',
    'complete conversation': 'complete_conversation', 'complete_conversation': 'complete_conversation',
    'improvements': 'improvements',
    'rating': 'rating',
    'customer interested (y/n)': 'customer_interested',
    'customer interested': 'customer_interested', 'customer_interested': 'customer_interested',
    'month': 'month',
}


@fms_leads_bp.route('/asp-app/api/import', methods=['POST'])
@login_required
def fms_leads_import():
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': 'No file provided'}), 400
    f = request.files['file']
    if not f.filename:
        return jsonify({'success': False, 'error': 'Empty filename'}), 400

    fname     = f.filename.lower()
    rows_data = []

    try:
        if fname.endswith('.csv'):
            content   = f.read().decode('utf-8-sig', errors='replace')
            reader    = csv.DictReader(io.StringIO(content))
            rows_data = list(reader)

        elif fname.endswith(('.xlsx', '.xls')):
            try:
                import openpyxl
                wb      = openpyxl.load_workbook(f, data_only=True)
                ws      = wb.active
                headers = [str(c.value).strip() if c.value else '' for c in ws[1]]
                for row in ws.iter_rows(min_row=2, values_only=True):
                    rd = {headers[i]: (str(v) if v is not None else '') for i, v in enumerate(row) if i < len(headers)}
                    rows_data.append(rd)
            except ImportError:
                return jsonify({'success': False, 'error': 'openpyxl not installed. Please upload as CSV.'}), 400
        else:
            return jsonify({'success': False, 'error': 'Unsupported format. Use CSV or XLSX.'}), 400

    except Exception as e:
        return jsonify({'success': False, 'error': f'File read error: {str(e)}'}), 400

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor   = db.cursor()
        ensure_table(cursor)
        imported = skipped = duplicates = 0
        errors   = []

        # Load existing (phone, name, date) keys once for duplicate detection
        existing_keys = _load_existing_dup_keys(db)

        for i, row in enumerate(rows_data):
            try:
                mapped = {}
                for k, v in row.items():
                    nk     = k.strip().lower()
                    db_col = COL_MAP.get(nk)
                    if db_col is None:
                        continue
                    val_str = str(v).strip() if v is not None else ''
                    if val_str in ('', 'None', 'nan', 'NaT', 'NULL', 'null'):
                        mapped[db_col] = None
                    elif db_col in DATE_FIELDS:
                        mapped[db_col] = _parse_date(val_str)
                    elif db_col in INT_FIELDS:
                        try:
                            mapped[db_col] = int(float(val_str))
                        except Exception:
                            mapped[db_col] = None
                    elif db_col in FLOAT_FIELDS:
                        try:
                            mapped[db_col] = float(val_str.replace(',', '').replace('₹', '').strip())
                        except Exception:
                            mapped[db_col] = None
                    else:
                        mapped[db_col] = val_str[:500]

                # Skip completely empty rows
                if not mapped.get('name') and not mapped.get('phone'):
                    skipped += 1
                    continue

                # Duplicate check: skip if (name, phone, date) already exists
                dup = _dup_key(mapped.get('name'), mapped.get('phone'), mapped.get('date'))
                if (dup[0] or dup[1]) and dup in existing_keys:
                    duplicates += 1
                    skipped += 1
                    continue

                mapped['imported_from'] = 'file_import'
                cols  = list(mapped.keys())
                vals  = list(mapped.values())
                col_str      = ', '.join([f'`{c}`' for c in cols])
                placeholders = ', '.join(['%s'] * len(cols))
                cursor.execute(f"INSERT INTO fms_leads ({col_str}) VALUES ({placeholders})", vals)
                existing_keys.add(dup)
                imported += 1

                if imported % 100 == 0:
                    db.commit()

            except Exception as e:
                skipped += 1
                if len(errors) < 10:
                    errors.append(f"Row {i + 2}: {str(e)}")

        db.commit()
        cursor.close()
        return jsonify({'success': True, 'imported': imported, 'skipped': skipped, 'duplicates': duplicates, 'errors': errors})

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: SYNC CLIENTS FROM STORE TABLES
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/sync-clients', methods=['POST'])
@login_required
def fms_leads_sync():
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor  = db.cursor(dictionary=True)
        ensure_table(cursor)
        db.commit()

        synced = skipped = 0

        # Load all existing (phone, name, date) keys globally — prevents duplicates
        # across stores and across multiple sync runs
        existing_keys = _load_existing_dup_keys(db)

        for store_name in STORES_LIST:
            try:
                cursor.execute("SHOW TABLES LIKE %s", (store_name,))
                if not cursor.fetchone():
                    continue

                # Pull distinct clients from the store table.
                # Use a subquery (latest row per client_number) to satisfy
                # MySQL strict only_full_group_by mode.
                cursor.execute(f"""
                    SELECT t.client_name, t.client_number, t.email,
                           t.city, t.dob, t.occasion_date, t.source, t.date,
                           t.spoc_status
                    FROM `{store_name}` t
                    INNER JOIN (
                        SELECT client_number, MAX(id) AS max_id
                        FROM `{store_name}`
                        WHERE client_number IS NOT NULL AND client_number <> ''
                        GROUP BY client_number
                    ) latest ON t.id = latest.max_id
                    ORDER BY latest.max_id DESC
                """)
                clients = cursor.fetchall()

                for c in clients:
                    ph = str(c.get('client_number', '') or '').strip()
                    if not ph:
                        skipped += 1
                        continue

                    # Duplicate check: skip if (name, phone, date) already exists
                    dup = _dup_key(c.get('client_name'), ph, c.get('date'))
                    if dup in existing_keys:
                        skipped += 1
                        continue

                    cursor.execute("""
                        INSERT INTO fms_leads
                            (store, name, phone, email_address, city, dob, occasion_date, main_source, date, spoc_status, imported_from)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        store_name,
                        c.get('client_name', ''),
                        ph,
                        c.get('email', ''),
                        c.get('city', ''),
                        c.get('dob'),
                        c.get('occasion_date'),
                        c.get('source', ''),
                        c.get('date'),
                        c.get('spoc_status'),
                        'store_sync',
                    ))
                    existing_keys.add(dup)
                    synced += 1

            except Exception as e:
                print(f"[FMS sync] Error on store '{store_name}': {e}")
                continue

        db.commit()
        cursor.close()
        return jsonify({'success': True, 'synced': synced, 'skipped': skipped})

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: EXPORT CSV
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/export')
@login_required
def fms_leads_export():
    search        = request.args.get('search', '').strip()
    store_filter  = request.args.get('store', '').strip()
    month_filter  = request.args.get('month', '').strip()
    resp_filter   = request.args.get('response', '').strip()
    owner_filter  = request.args.get('owner', '').strip()
    source_filter = request.args.get('source', '').strip()
    crm_filter    = request.args.get('assigned_crm', '').strip()
    date_from     = request.args.get('date_from', '').strip()
    date_to       = request.args.get('date_to', '').strip()
    spoc_filter   = request.args.get('spoc_status', '').strip()

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)

        where_parts, params = [], []

        if search:
            s = f"%{search}%"
            where_parts.append("(name LIKE %s OR phone LIKE %s OR city LIKE %s OR email_address LIKE %s)")
            params.extend([s, s, s, s])
        if store_filter:
            where_parts.append("store = %s"); params.append(store_filter)
        if month_filter:
            where_parts.append("month = %s"); params.append(month_filter)
        if resp_filter:
            where_parts.append("response_summary = %s"); params.append(resp_filter)
        if owner_filter:
            where_parts.append("leads_owner = %s"); params.append(owner_filter)
        if source_filter:
            where_parts.append("lead_source = %s"); params.append(source_filter)
        if crm_filter:
            where_parts.append("assigned_to_crm = %s"); params.append(crm_filter)
        if date_from:
            where_parts.append("date >= %s"); params.append(date_from)
        if date_to:
            where_parts.append("date <= %s"); params.append(date_to)
        if spoc_filter:
            where_parts.append("LOWER(spoc_status) = LOWER(%s)"); params.append(spoc_filter)

        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
        cursor.execute(f"SELECT * FROM fms_leads {where_sql} ORDER BY id DESC", params)
        rows = cursor.fetchall()
        cursor.close()

        output = io.StringIO()
        if rows:
            fieldnames = list(rows[0].keys())
            writer     = csv.DictWriter(output, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                for k, v in row.items():
                    if isinstance(v, (date, datetime)):
                        row[k] = v.isoformat() if v else ''
                    elif v is None:
                        row[k] = ''
                writer.writerow(row)

        resp = make_response(output.getvalue())
        resp.headers['Content-Type']        = 'text/csv; charset=utf-8'
        resp.headers['Content-Disposition'] = (
            f'attachment; filename=fms_leads_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
        )
        return resp

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: DOWNLOAD IMPORT TEMPLATE
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/template')
@login_required
def fms_leads_template():
    headers = [
        'Lead Date', 'Leads Owner', 'Lead Source', 'Store', 'Name', 'Phone',
        'Email Address', 'Main Source', 'City', 'Looking For?', 'Assigned To CRM',
        'Channel', 'Calling Date', 'Occasion Date', 'Sent By', 'Runo Calling No. Of Times',
        'Response Summary', 'Connected@', 'Appointment Date', 'Remarks',
        'Assigned Stylist/KE', 'Attended By', 'Reminder Sent', 'Visit Done',
        'Purchase Made', 'Bill Value', 'Outcome Notes', 'Next Followup Date',
        'DOB', 'Invoice Number', 'Invoice Date', 'Weeks', 'Last User',
        'Admin User', 'Login User', 'Super User', 'Recording URL',
        'Complete Conversation', 'Improvements', 'Rating', 'Customer Interested', 'Month',
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerow(['2025-01-15', 'John Doe', 'Instagram', 'santacruz', 'Sample Client',
                     '9876543210', 'client@example.com', 'Social Media', 'Mumbai',
                     'Lehenga', 'CRM User', 'Call', '2025-01-16', '2025-03-10',
                     'Agent Name', '2', 'Interested', '10:30 AM', '2025-01-20',
                     'Follow up needed', 'Stylist Name', 'KE Name', 'Y', 'Y',
                     'Y', '45000', 'Purchase completed', '2025-02-01',
                     '1990-05-15', 'INV-12345', '2025-01-20', '4', 'LastUser',
                     'Admin', 'LoginUser', 'SuperUser', 'https://recording.url',
                     'Full conversation notes', 'Area of improvement', '4', 'Y', 'January'])

    resp = make_response(output.getvalue())
    resp.headers['Content-Type']        = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=fms_leads_template.csv'
    return resp


# ─────────────────────────────────────────────────────────────
# API: BULK UPDATE FROM GOOGLE SHEET (by lead ID)
# ─────────────────────────────────────────────────────────────
def _get_fms_sheets_service():
    """Build a Google Sheets read-only service using the app service account."""
    cred_path = SERVICE_ACCOUNT_FILE
    if not os.path.exists(cred_path):
        # Try the json/ sub-folder (where credentials.json lives on some installs)
        cred_path = os.path.join('json', SERVICE_ACCOUNT_FILE)
    if not os.path.exists(cred_path):
        return None, f"credentials.json not found at '{SERVICE_ACCOUNT_FILE}' or 'json/{SERVICE_ACCOUNT_FILE}'"
    try:
        creds   = Credentials.from_service_account_file(cred_path, scopes=FMS_SHEET_SCOPES)
        service = build('sheets', 'v4', credentials=creds, cache_discovery=False)
        return service, None
    except Exception as e:
        return None, str(e)


@fms_leads_bp.route('/asp-app/api/bulk-update-from-sheet', methods=['POST'])
@login_required
def fms_leads_bulk_update_from_sheet():
    """
    Read the FMS Google Sheet (ID hard-coded), match rows by the 'id' column,
    and UPDATE matching fms_leads rows with the values from the sheet.
    The sheet MUST have a column named 'id' (or 'ID') as the first or any column.
    All other columns are mapped via COL_MAP, same as the CSV import.
    """
    if not GSHEETS_AVAILABLE:
        return jsonify({'success': False, 'error': 'Google Sheets libraries not installed (google-api-python-client).'}), 500

    data       = request.get_json() or {}
    sheet_id   = data.get('sheet_id', FMS_SHEET_ID).strip()
    tab_name   = data.get('tab_name', 'Sheet1').strip()
    range_name = f"{tab_name}!A1:BZ"

    service, err = _get_fms_sheets_service()
    if err:
        return jsonify({'success': False, 'error': err}), 500

    # ── 1. Fetch sheet data ──────────────────────────────────
    try:
        result = service.spreadsheets().values().get(
            spreadsheetId=sheet_id,
            range=range_name
        ).execute()
    except Exception as e:
        return jsonify({'success': False, 'error': f'Sheet read error: {str(e)}'}), 500

    values = result.get('values', [])
    if len(values) < 2:
        return jsonify({'success': False, 'error': 'Sheet is empty or has only a header row.'}), 400

    # ── 2. Parse headers ────────────────────────────────────
    raw_headers = [str(h).strip() for h in values[0]]
    # Find the 'id' column index
    id_col_idx = None
    for i, h in enumerate(raw_headers):
        if h.lower() in ('id', 'unique id', 'lead id'):
            id_col_idx = i
            break

    if id_col_idx is None:
        return jsonify({
            'success': False,
            'error': "Sheet must have a column named 'id', 'ID', 'Unique id', or 'Lead id' to match records."
        }), 400

    # Map each header to a DB column name using COL_MAP
    header_db_map = []
    for h in raw_headers:
        db_col = COL_MAP.get(h.lower())   # None means skip
        header_db_map.append(db_col)

    # ── 3. Build update list ─────────────────────────────────
    rows_to_update = []
    skipped_no_id  = 0

    for row_vals in values[1:]:
        # Pad short rows
        while len(row_vals) < len(raw_headers):
            row_vals.append('')

        lead_id_raw = str(row_vals[id_col_idx]).strip()
        if not lead_id_raw or lead_id_raw in ('None', 'nan', 'NULL', '0', ''):
            skipped_no_id += 1
            continue

        try:
            lead_id = int(float(lead_id_raw))
        except ValueError:
            skipped_no_id += 1
            continue

        mapped = {}
        for i, db_col in enumerate(header_db_map):
            if db_col is None or i == id_col_idx:
                continue
            if db_col not in set(FMS_COLUMNS):
                continue
            val_str = str(row_vals[i]).strip() if i < len(row_vals) else ''
            if val_str in ('', 'None', 'nan', 'NaT', 'NULL', 'null'):
                mapped[db_col] = None
            elif db_col in DATE_FIELDS:
                mapped[db_col] = _parse_date(val_str)
            elif db_col in INT_FIELDS:
                try:
                    mapped[db_col] = int(float(val_str))
                except Exception:
                    mapped[db_col] = None
            elif db_col in FLOAT_FIELDS:
                try:
                    mapped[db_col] = float(val_str.replace(',', '').replace('₹', '').strip())
                except Exception:
                    mapped[db_col] = None
            else:
                mapped[db_col] = val_str[:500]

        if mapped:
            rows_to_update.append((lead_id, mapped))

    if not rows_to_update:
        return jsonify({
            'success': False,
            'error': 'No valid rows with an id found in the sheet.',
            'skipped_no_id': skipped_no_id
        }), 400

    # ── 4. Apply updates to DB ───────────────────────────────
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor  = db.cursor()
        ensure_table(cursor)
        updated = not_found = skipped_empty = 0

        for lead_id, mapped in rows_to_update:
            if not mapped:
                skipped_empty += 1
                continue

            set_parts = ', '.join([f'`{col}` = %s' for col in mapped])
            values_list = list(mapped.values()) + [lead_id]
            cursor.execute(
                f"UPDATE fms_leads SET {set_parts}, updated_at = NOW() WHERE id = %s",
                values_list
            )
            if cursor.rowcount > 0:
                updated += 1
            else:
                not_found += 1

            if (updated + not_found) % 100 == 0:
                db.commit()

        db.commit()
        cursor.close()

        return jsonify({
            'success'       : True,
            'updated'       : updated,
            'not_found'     : not_found,
            'skipped_no_id' : skipped_no_id,
            'skipped_empty' : skipped_empty,
            'total_sheet_rows': len(values) - 1,
        })

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# CALL LOGS — table helper
# ─────────────────────────────────────────────────────────────
def ensure_call_logs_table(cursor):
    """Create asp_call_logs table if it does not exist."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS asp_call_logs (
            id                    INT AUTO_INCREMENT PRIMARY KEY,
            lead_id               INT NOT NULL,
            sc_name               VARCHAR(100) NOT NULL,
            client_name           VARCHAR(150),
            client_phone          VARCHAR(30),
            store                 VARCHAR(50),
            call_type             VARCHAR(30) DEFAULT 'Call',
            call_date             DATE,
            talk_duration_minutes DECIMAL(6,1) DEFAULT 0,
            outcome               VARCHAR(50),
            notes                 TEXT,
            created_by            VARCHAR(100),
            created_at            DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cl_lead   (lead_id),
            INDEX idx_cl_sc     (sc_name),
            INDEX idx_cl_date   (call_date),
            INDEX idx_cl_store  (store)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)


# ─────────────────────────────────────────────────────────────
# API: LOG A CALL
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/call-logs/add', methods=['POST'])
@login_required
def call_log_add():
    data = request.get_json() or {}
    lead_id  = data.get('lead_id')
    sc_name  = (data.get('sc_name') or '').strip()
    if not lead_id or not sc_name:
        return jsonify({'success': False, 'error': 'lead_id and sc_name are required'}), 400

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        ensure_call_logs_table(cursor)

        call_date = data.get('call_date') or datetime.now().strftime('%Y-%m-%d')
        duration  = data.get('talk_duration_minutes')
        try:
            duration = float(duration) if duration not in (None, '', 'null') else 0.0
        except (ValueError, TypeError):
            duration = 0.0

        cursor.execute("""
            INSERT INTO asp_call_logs
                (lead_id, sc_name, client_name, client_phone, store,
                 call_type, call_date, talk_duration_minutes, outcome, notes, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            lead_id,
            sc_name,
            (data.get('client_name') or '').strip() or None,
            (data.get('client_phone') or '').strip() or None,
            (data.get('store') or '').strip() or None,
            (data.get('call_type') or 'Call').strip(),
            call_date,
            duration,
            (data.get('outcome') or '').strip() or None,
            (data.get('notes') or '').strip() or None,
            session.get('name', session.get('user', '')),
        ))
        db.commit()
        new_id = cursor.lastrowid

        # ── Mirror key fields back to fms_leads so SC Tracker & analytics
        #    reflect the call immediately without a separate sync ────────
        outcome_val  = (data.get('outcome') or '').strip() or None
        fms_upd_parts, fms_params = [], []

        # Always write calling_date and assigned_to_crm; only set dates if not already filled
        fms_upd_parts.append("calling_date = %s");                               fms_params.append(call_date)
        fms_upd_parts.append("assigned_to_crm = %s");                            fms_params.append(sc_name)
        fms_upd_parts.append("lead_date   = COALESCE(lead_date,   %s)"); fms_params.append(call_date)
        fms_upd_parts.append("assign_date = COALESCE(assign_date, %s)"); fms_params.append(call_date)

        if outcome_val:
            fms_upd_parts.append("response_summary = %s"); fms_params.append(outcome_val)
            # Mark connected_at if outcome implies a connected call
            if outcome_val in ('Connected', 'Interested', 'Callback', 'Not Interested'):
                fms_upd_parts.append("connected_at = COALESCE(NULLIF(connected_at,''), %s)")
                fms_params.append(datetime.now().strftime('%H:%M'))

        fms_params.append(lead_id)
        cursor2 = db.cursor()
        cursor2.execute(
            f"UPDATE fms_leads SET {', '.join(fms_upd_parts)} WHERE id = %s",
            fms_params
        )
        db.commit()
        cursor2.close()
        cursor.close()
        return jsonify({'success': True, 'id': new_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: GET CALL LOGS FOR A LEAD
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/call-logs/<int:lead_id>')
@login_required
def call_log_list(lead_id):
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        ensure_call_logs_table(cursor)
        cursor.execute(
            "SELECT * FROM asp_call_logs WHERE lead_id = %s ORDER BY created_at DESC",
            (lead_id,)
        )
        rows = cursor.fetchall()
        for r in rows:
            if isinstance(r.get('call_date'), (date, datetime)):
                r['call_date'] = r['call_date'].isoformat()
            if isinstance(r.get('created_at'), datetime):
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M')
            if r.get('talk_duration_minutes') is not None:
                r['talk_duration_minutes'] = float(r['talk_duration_minutes'])
        cursor.close()
        return jsonify({'success': True, 'logs': rows})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: DELETE A CALL LOG
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/call-logs/delete', methods=['POST'])
@login_required
def call_log_delete():
    data   = request.get_json() or {}
    log_id = data.get('id')
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        cursor.execute("DELETE FROM asp_call_logs WHERE id = %s", (log_id,))
        db.commit()
        cursor.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# ANALYTICS DASHBOARD PAGE
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/analytics')
@login_required
def asp_analytics_page():
    user_store = session.get('store', '')
    user_name  = session.get('name', session.get('user', 'User'))
    user_role  = session.get('role', '')
    return render_template(
        'asp_analytics.html',
        user_store=user_store,
        user_name=user_name,
        user_role=user_role,
        stores_list=STORES_LIST,
    )


# ─────────────────────────────────────────────────────────────
# ANALYTICS API: STATS DATA
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/analytics/api/data')
@login_required
def asp_analytics_data():
    date_from = request.args.get('date_from', '').strip()
    date_to   = request.args.get('date_to', '').strip()
    store_f   = request.args.get('store', '').strip()
    sc_f      = request.args.get('sc', '').strip()

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_call_logs_table(cursor)

        # ── Date filter on JOIN so all assigned leads always appear ──
        join_parts, join_params = [], []
        if date_from:
            join_parts.append("cl.call_date >= %s"); join_params.append(date_from)
        if date_to:
            join_parts.append("cl.call_date <= %s"); join_params.append(date_to)
        join_clause = ("AND " + " AND ".join(join_parts)) if join_parts else ""

        where_parts = ["l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        where_params = []
        if store_f:
            where_parts.append("l.store = %s"); where_params.append(store_f)
        if sc_f:
            where_parts.append("l.assigned_to_crm = %s"); where_params.append(sc_f)
        where_sql  = "WHERE " + " AND ".join(where_parts)
        all_params = join_params + where_params

        # Lead-level WHERE for subquery (no 'l.' prefix)
        lead_where_parts = ["assigned_to_crm IS NOT NULL", "assigned_to_crm != ''"]
        lead_where_params = []
        if store_f:
            lead_where_parts.append("store = %s"); lead_where_params.append(store_f)
        if sc_f:
            lead_where_parts.append("assigned_to_crm = %s"); lead_where_params.append(sc_f)
        lead_where_sql = " AND ".join(lead_where_parts)

        # ── Per-SC stats — visits/purchases come from a separate lead-level subquery
        # to avoid JOIN multiplication (lead appears N times for N call-log rows).
        cursor.execute(f"""
            SELECT
                calls.sc_name,
                calls.total_assigned,
                calls.total_calls,
                calls.connected,
                calls.interested,
                calls.callback,
                calls.not_connected,
                calls.not_interested,
                calls.voicemail,
                calls.avg_duration,
                calls.total_duration,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases
            FROM (
                SELECT
                    l.assigned_to_crm                                                              AS sc_name,
                    COUNT(DISTINCT l.id)                                                           AS total_assigned,
                    COUNT(cl.id)                                                                   AS total_calls,
                    COALESCE(SUM(cl.outcome IN ('Interested','Not Interested')), 0)               AS connected,
                    COALESCE(SUM(cl.outcome = 'Interested'),     0)                                AS interested,
                    COALESCE(SUM(cl.outcome = 'Callback'),       0)                                AS callback,
                    COALESCE(SUM(cl.outcome = 'Not Connected'),  0)                                AS not_connected,
                    COALESCE(SUM(cl.outcome = 'Not Interested'), 0)                                AS not_interested,
                    COALESCE(SUM(cl.outcome = 'Voicemail'),      0)                                AS voicemail,
                    ROUND(AVG(cl.talk_duration_minutes), 1)                                        AS avg_duration,
                    COALESCE(SUM(cl.talk_duration_minutes), 0)                                     AS total_duration
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.assigned_to_crm
            ) calls
            LEFT JOIN (
                SELECT
                    assigned_to_crm,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END) AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                     AS purchases
                FROM fms_leads
                WHERE {lead_where_sql}
                GROUP BY assigned_to_crm
            ) ld ON ld.assigned_to_crm = calls.sc_name
            ORDER BY calls.total_assigned DESC
        """, all_params + lead_where_params)
        rows = cursor.fetchall()

        sc_stats            = []
        total_calls_sum     = 0
        total_minutes_sum   = 0.0
        total_connected_sum = 0
        for row in rows:
            ta = int(row['total_assigned'] or 0)
            tc = int(row['total_calls'] or 0)
            cn = int(row['connected'] or 0)
            vi = int(row['visits'] or 0)
            pu = int(row['purchases'] or 0)
            tm = round(float(row['total_duration'] or 0), 1)
            total_calls_sum     += tc
            total_minutes_sum   += tm
            total_connected_sum += cn
            sc_stats.append({
                'sc_name'          : row['sc_name'],
                'total_assigned'   : ta,
                'total_calls'      : tc,
                'connected'        : cn,
                'not_connected'    : int(row['not_connected'] or 0),
                'interested'       : int(row['interested'] or 0),
                'callback'         : int(row['callback'] or 0),
                'not_interested'   : int(row['not_interested'] or 0),
                'voicemail'        : int(row['voicemail'] or 0),
                'connection_rate'  : round(cn / tc * 100, 1) if tc else 0,
                'total_minutes'    : tm,
                'avg_minutes'      : round(float(row['avg_duration'] or 0), 1),
                'visited'          : vi,
                'purchased_leads'  : pu,
                'visited_pct'      : round(vi / ta * 100, 1) if ta else 0,
                'visit_convert_pct': round(pu / vi * 100, 1) if vi else 0,
            })

        summary = {
            'total_calls'    : total_calls_sum,
            'total_sc'       : len(sc_stats),
            'total_minutes'  : round(total_minutes_sum, 1),
            'avg_minutes'    : round(total_minutes_sum / total_calls_sum, 1) if total_calls_sum else 0,
            'connected_calls': total_connected_sum,
            'connection_rate': round(total_connected_sum / total_calls_sum * 100, 1) if total_calls_sum else 0,
        }

        # ── Daily trend (from asp_call_logs) ──────────────────────
        trend_parts  = ["cl.call_date IS NOT NULL", "l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        trend_params = []
        if date_from:
            trend_parts.append("cl.call_date >= %s"); trend_params.append(date_from)
        else:
            trend_parts.append("cl.call_date >= %s")
            trend_params.append((datetime.now().date() - timedelta(days=59)).isoformat())
        if date_to:
            trend_parts.append("cl.call_date <= %s"); trend_params.append(date_to)
        if store_f:
            trend_parts.append("l.store = %s"); trend_params.append(store_f)
        if sc_f:
            trend_parts.append("l.assigned_to_crm = %s"); trend_params.append(sc_f)
        trend_where = "WHERE " + " AND ".join(trend_parts)

        cursor.execute(f"""
            SELECT cl.call_date, COUNT(cl.id) AS calls,
                   COALESCE(SUM(cl.talk_duration_minutes), 0) AS minutes
            FROM asp_call_logs cl
            JOIN fms_leads l ON l.id = cl.lead_id
            {trend_where}
            GROUP BY cl.call_date
            ORDER BY cl.call_date
        """, trend_params)
        daily_trend = []
        for row in cursor.fetchall():
            d = row['call_date']
            daily_trend.append({
                'date'   : d.isoformat() if isinstance(d, (date, datetime)) else str(d),
                'calls'  : int(row['calls']),
                'minutes': round(float(row['minutes'] or 0), 1),
            })

        # ── Outcome distribution (from asp_call_logs) ─────────────
        od_parts  = ["cl.call_date IS NOT NULL", "l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        od_params = []
        if date_from:
            od_parts.append("cl.call_date >= %s"); od_params.append(date_from)
        if date_to:
            od_parts.append("cl.call_date <= %s"); od_params.append(date_to)
        if store_f:
            od_parts.append("l.store = %s"); od_params.append(store_f)
        if sc_f:
            od_parts.append("l.assigned_to_crm = %s"); od_params.append(sc_f)
        od_where = "WHERE " + " AND ".join(od_parts)

        cursor.execute(f"""
            SELECT COALESCE(cl.outcome,'Unknown') AS outcome, COUNT(*) AS cnt
            FROM asp_call_logs cl
            JOIN fms_leads l ON l.id = cl.lead_id
            {od_where}
            GROUP BY cl.outcome
            ORDER BY cnt DESC
        """, od_params)
        outcome_dist = {r['outcome']: int(r['cnt']) for r in cursor.fetchall()}

        # ── Store distribution ────────────────────────────────────
        cursor.execute(f"""
            SELECT COALESCE(l.store,'Unknown') AS store, COUNT(cl.id) AS cnt
            FROM fms_leads l
            LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
            {where_sql}
            GROUP BY l.store
            ORDER BY cnt DESC
        """, all_params)
        store_dist = {r['store']: int(r['cnt']) for r in cursor.fetchall()}

        # ── Distinct SCs for filter dropdown ─────────────────────
        sc_list = [s['sc_name'] for s in sc_stats if s['sc_name']]

        cursor.close()
        return jsonify({
            'success'     : True,
            'summary'     : summary,
            'sc_stats'    : sc_stats,
            'daily_trend' : daily_trend,
            'outcome_dist': outcome_dist,
            'store_dist'  : store_dist,
            'sc_list'     : sc_list,
        })

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ═════════════════════════════════════════════════════════════
# AUTO DIALER SETTINGS
# ═════════════════════════════════════════════════════════════

def ensure_app_settings_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS o2d_app_settings (
            setting_key   VARCHAR(100) PRIMARY KEY,
            setting_value TEXT,
            updated_by    VARCHAR(100),
            updated_at    DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        INSERT IGNORE INTO o2d_app_settings (setting_key, setting_value, updated_by)
        VALUES ('auto_dialer_enabled', '0', 'system')
    """)


@fms_leads_bp.route('/asp-app/api/dialer/status')
@login_required
def dialer_status():
    db = get_db()
    if not db:
        return jsonify({'enabled': False})
    try:
        cursor = db.cursor(dictionary=True)
        ensure_app_settings_table(cursor)
        db.commit()
        cursor.execute("SELECT setting_value FROM o2d_app_settings WHERE setting_key = 'auto_dialer_enabled'")
        row = cursor.fetchone()
        cursor.close()
        return jsonify({'enabled': row and row['setting_value'] == '1'})
    except Exception as e:
        return jsonify({'enabled': False, 'error': str(e)})
    finally:
        db.close()


@fms_leads_bp.route('/asp-app/api/dialer/toggle', methods=['POST'])
@login_required
def dialer_toggle():
    role = session.get('role', '')
    if role not in ('admin', 'manager'):
        return jsonify({'success': False, 'error': 'Only admin or manager can change Auto Dialer setting'}), 403

    data    = request.get_json() or {}
    enabled = '1' if data.get('enabled') else '0'
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        ensure_app_settings_table(cursor)
        cursor.execute("""
            INSERT INTO o2d_app_settings (setting_key, setting_value, updated_by)
            VALUES ('auto_dialer_enabled', %s, %s)
            ON DUPLICATE KEY UPDATE setting_value = %s, updated_by = %s, updated_at = NOW()
        """, (enabled, session.get('name',''), enabled, session.get('name','')))
        db.commit()
        cursor.close()
        return jsonify({'success': True, 'enabled': enabled == '1'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


@fms_leads_bp.route('/asp-app/api/sc-call-stats')
@login_required
def sc_call_stats():
    """Per-SC call statistics from asp_call_logs."""
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        store_filter = request.args.get('store', '').strip()
        date_from    = request.args.get('date_from', '').strip()
        date_to      = request.args.get('date_to', '').strip()

        # Date filters go on the JOIN so SCs with no calls still appear (LEFT JOIN preserved)
        join_parts, join_params = [], []
        if date_from:
            join_parts.append("cl.call_date >= %s"); join_params.append(date_from)
        if date_to:
            join_parts.append("cl.call_date <= %s"); join_params.append(date_to)
        join_clause = ("AND " + " AND ".join(join_parts)) if join_parts else ""

        where_parts = ["l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        where_params = []
        if store_filter:
            where_parts.append("l.store = %s"); where_params.append(store_filter)
        where_sql = " AND ".join(where_parts)

        # Lead-level WHERE for subquery (no 'l.' prefix — pure fms_leads aggregation)
        lead_where_parts = ["assigned_to_crm IS NOT NULL", "assigned_to_crm != ''"]
        lead_where_params = []
        if store_filter:
            lead_where_parts.append("store = %s"); lead_where_params.append(store_filter)
        lead_where_sql = " AND ".join(lead_where_parts)

        params = join_params + where_params

        # Visits/purchases/revenue come from a separate lead-level subquery to avoid
        # JOIN multiplication (a lead with N call-log rows would inflate SUM N×).
        cursor.execute(f"""
            SELECT
                calls.sc_name,
                calls.total_assigned,
                calls.total_calls,
                calls.connected,
                calls.interested,
                calls.callback,
                calls.not_connected,
                calls.not_interested,
                calls.voicemail,
                calls.avg_duration,
                calls.total_duration,
                calls.unique_leads,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    l.assigned_to_crm                                                         AS sc_name,
                    COUNT(DISTINCT l.id)                                                      AS total_assigned,
                    COUNT(cl.id)                                                              AS total_calls,
                    SUM(cl.outcome IN ('Interested','Not Interested'))                         AS connected,
                    SUM(cl.outcome = 'Interested')                                            AS interested,
                    SUM(cl.outcome = 'Callback')                                              AS callback,
                    SUM(cl.outcome = 'Not Connected')                                         AS not_connected,
                    SUM(cl.outcome = 'Not Interested')                                        AS not_interested,
                    SUM(cl.outcome = 'Voicemail')                                             AS voicemail,
                    ROUND(AVG(cl.talk_duration_minutes), 1)                                   AS avg_duration,
                    COALESCE(SUM(cl.talk_duration_minutes), 0)                                AS total_duration,
                    COUNT(DISTINCT cl.lead_id)                                                AS unique_leads
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                WHERE {where_sql}
                GROUP BY l.assigned_to_crm
            ) calls
            LEFT JOIN (
                SELECT
                    assigned_to_crm,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {lead_where_sql}
                GROUP BY assigned_to_crm
            ) ld ON ld.assigned_to_crm = calls.sc_name
            ORDER BY calls.total_assigned DESC
        """, params + lead_where_params)
        rows = cursor.fetchall()
        cursor.close()
        return jsonify({'success': True, 'rows': rows})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ═════════════════════════════════════════════════════════════
# SC LEAD TRACKER  (/asp-app/sc-leads)
# ═════════════════════════════════════════════════════════════

# Columns shown in the SC tracker (subset of fms_leads)
SC_TRACKER_COLUMNS = [
    'date', 'lead_date', 'leads_owner', 'lead_source', 'store', 'name', 'phone',
    'assigned_to_crm', 'assign_date', 'channel', 'calling_date',
    'response_summary', 'connected_at', 'appointment_date', 'remarks',
    'visit_done', 'purchase_made', 'bill_value', 'purchase_date', 'spoc_status',
]

# Only these fields may be saved via inline edit
SC_TRACKER_EDITABLE = {
    'channel', 'calling_date', 'response_summary', 'connected_at',
    'appointment_date', 'remarks', 'visit_done', 'purchase_made',
    'bill_value', 'assign_date', 'purchase_date',
}

SC_TRACKER_DATE_FIELDS  = {'date', 'lead_date', 'assign_date', 'calling_date', 'appointment_date', 'purchase_date'}
SC_TRACKER_FLOAT_FIELDS = {'bill_value'}


def ensure_sc_tracker_columns(cursor):
    """Add assign_date and purchase_date to fms_leads if they don't exist yet."""
    for col, definition in [
        ('date',                    'DATE DEFAULT NULL'),
        ('assign_date',             'DATE DEFAULT NULL'),
        ('purchase_date',           'DATE DEFAULT NULL'),
        ('spoc_status',             'VARCHAR(50) DEFAULT NULL'),
        ('invoice_order_converted', 'VARCHAR(200) DEFAULT NULL'),
    ]:
        try:
            cursor.execute("""
                SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME   = 'fms_leads'
                  AND COLUMN_NAME  = %s
            """, (col,))
            row = cursor.fetchone()
            # Handle both dict cursors and tuple cursors
            count = row['cnt'] if isinstance(row, dict) else row[0]
            if count == 0:
                cursor.execute(f"ALTER TABLE fms_leads ADD COLUMN `{col}` {definition}")
        except Exception as exc:
            print(f"[SC Tracker] Could not add column {col}: {exc}")


def _lookup_o2d_purchase(cursor, phone, calling_date, store=None):
    """
    Search O2D store tables for a matching purchase within 30 days after
    calling_date.  Matches on the last 10 digits of the phone number.
    Returns dict {purchase_date, amount, invoice, store} or None.
    """
    if not phone or not calling_date:
        return None

    clean = ''.join(filter(str.isdigit, str(phone)))
    if len(clean) < 7:
        return None
    tail = clean[-10:]

    stores_to_check = [store] if (store and store in STORES_LIST) else STORES_LIST
    for s in stores_to_check:
        try:
            cursor.execute(f"""
                SELECT date, final_amount, order_invoice, invoice_order_converted
                FROM `{s}`
                WHERE REGEXP_REPLACE(client_number, '[^0-9]', '') LIKE %s
                  AND date >= %s
                  AND date <= DATE_ADD(%s, INTERVAL 30 DAY)
                  AND final_amount IS NOT NULL
                  AND final_amount > 0
                ORDER BY date ASC
                LIMIT 1
            """, (f'%{tail}%', calling_date, calling_date))
            row = cursor.fetchone()
            if row:
                pd = row.get('date')
                if isinstance(pd, datetime):
                    pd = pd.date()
                amount = float(row.get('final_amount') or 0)
                return {
                    'purchase_date'          : pd.isoformat() if pd else None,
                    'amount'                 : amount,
                    'invoice'                : row.get('order_invoice', '') or '',
                    'invoice_order_converted': row.get('invoice_order_converted', '') or '',
                    'store'                  : s,
                }
        except Exception as exc:
            print(f"[SC Tracker] O2D lookup error store='{s}': {exc}")
    return None


# ─────────────────────────────────────────────────────────────
# SC LEADS PAGE
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/sc-leads')
@login_required
def sc_leads_page():
    user_store = session.get('store', '')
    user_name  = session.get('name', session.get('user', 'User'))
    user_role  = session.get('role', '')

    db = get_db()
    if not db:
        flash('Database connection failed', 'error')
        return redirect('/')

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)
        db.commit()

        base = "FROM fms_leads WHERE assigned_to_crm IS NOT NULL AND assigned_to_crm <> ''"

        cursor.execute(f"SELECT COUNT(*) AS c {base}")
        total = cursor.fetchone()['c']

        cursor.execute(f"""
            SELECT COUNT(DISTINCT l.id) AS c
            FROM fms_leads l
            JOIN asp_call_logs cl ON cl.lead_id = l.id
              AND cl.outcome IN ('Interested', 'Not Interested')
            WHERE l.assigned_to_crm IS NOT NULL AND l.assigned_to_crm <> ''
        """)
        total_connected = cursor.fetchone()['c']

        cursor.execute(f"SELECT COUNT(*) AS c {base} AND purchase_made = 'Y'")
        total_purchased = cursor.fetchone()['c']

        cursor.execute(f"SELECT COALESCE(SUM(bill_value),0) AS v {base} AND purchase_made = 'Y'")
        total_value = float(cursor.fetchone()['v'] or 0)

        cursor.execute(f"SELECT DISTINCT assigned_to_crm {base} ORDER BY assigned_to_crm")
        sc_list = [r['assigned_to_crm'] for r in cursor.fetchall()]

        ensure_app_settings_table(cursor)
        db.commit()
        cursor.execute("SELECT setting_value FROM o2d_app_settings WHERE setting_key = 'auto_dialer_enabled'")
        dialer_row = cursor.fetchone()
        dialer_enabled = dialer_row and dialer_row['setting_value'] == '1'

        cursor.close()
    finally:
        db.close()

    return render_template(
        'asp_sc_leads.html',
        user_store=user_store,
        user_name=user_name,
        user_role=user_role,
        total=total,
        total_connected=total_connected,
        total_purchased=total_purchased,
        total_value=total_value,
        sc_list=sc_list,
        stores_list=STORES_LIST,
        dialer_enabled=dialer_enabled,
    )


# ─────────────────────────────────────────────────────────────
# API: PAGINATED DATA
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/sc-leads/data')
@login_required
def sc_leads_data():
    page         = max(1, int(request.args.get('page', 1)))
    per_page     = min(200, max(10, int(request.args.get('per_page', 50))))
    search       = request.args.get('search', '').strip()
    store_filter = request.args.get('store', '').strip()
    sc_filter    = request.args.get('sc', '').strip()
    resp_filter  = request.args.get('response', '').strip()
    date_from    = request.args.get('date_from', '').strip()
    date_to      = request.args.get('date_to', '').strip()
    spoc_filter  = request.args.get('spoc_status', '').strip()
    yesterday    = request.args.get('yesterday', '').strip()
    offset       = (page - 1) * per_page

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)

        where_parts = ["(assigned_to_crm IS NOT NULL AND assigned_to_crm <> '')"]
        params = []

        if search:
            s = f"%{search}%"
            where_parts.append("(name LIKE %s OR phone LIKE %s OR assigned_to_crm LIKE %s)")
            params.extend([s, s, s])
        if store_filter:
            where_parts.append("store = %s"); params.append(store_filter)
        if sc_filter:
            where_parts.append("assigned_to_crm = %s"); params.append(sc_filter)
        if resp_filter:
            where_parts.append("response_summary = %s"); params.append(resp_filter)
        if date_from:
            where_parts.append("date >= %s"); params.append(date_from)
        if date_to:
            where_parts.append("date <= %s"); params.append(date_to)
        if spoc_filter:
            where_parts.append("LOWER(spoc_status) = LOWER(%s)"); params.append(spoc_filter)
        if yesterday == '1':
            where_parts.append("date = CURDATE() - INTERVAL 1 DAY")

        where_sql = "WHERE " + " AND ".join(where_parts)

        cursor.execute(f"SELECT COUNT(*) AS c FROM fms_leads {where_sql}", params)
        total = cursor.fetchone()['c']

        cols = ', '.join([f'`{c}`' for c in ['id'] + SC_TRACKER_COLUMNS])
        cursor.execute(
            f"SELECT {cols} FROM fms_leads {where_sql} ORDER BY id DESC LIMIT %s OFFSET %s",
            params + [per_page, offset]
        )
        rows = [_serialize_row(dict(r)) for r in cursor.fetchall()]
        cursor.close()

        return jsonify({
            'success' : True,
            'rows'    : rows,
            'total'   : total,
            'page'    : page,
            'per_page': per_page,
            'has_next': offset + per_page < total,
            'has_prev': page > 1,
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: INLINE SAVE
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/sc-leads/save', methods=['POST'])
@login_required
def sc_leads_save():
    data   = request.get_json() or {}
    row_id = data.get('id')
    field  = data.get('field', '').strip()
    value  = data.get('value')

    if not row_id or not field:
        return jsonify({'success': False, 'error': 'id and field required'}), 400
    if field not in SC_TRACKER_EDITABLE:
        return jsonify({'success': False, 'error': f'Field "{field}" not editable'}), 400

    if value in ('', None, 'null', 'None', 'NaN'):
        value = None
    elif field in SC_TRACKER_DATE_FIELDS:
        value = _parse_date(str(value)) if value else None
    elif field in SC_TRACKER_FLOAT_FIELDS:
        try:
            value = float(str(value).replace(',', '').replace('₹', '').strip())
        except Exception:
            value = None

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500
    try:
        cursor = db.cursor()
        cursor.execute(
            f"UPDATE fms_leads SET `{field}` = %s, updated_at = NOW() WHERE id = %s",
            (value, row_id)
        )
        db.commit()
        cursor.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: SYNC PURCHASE FROM O2D (30-day window after connected call)
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/sc-leads/sync-purchase', methods=['POST'])
@login_required
def sc_leads_sync_purchase():
    """
    For leads with assigned_to_crm + connected_at + calling_date set,
    search O2D store tables for a matching purchase within 30 days.
    Pass {"lead_id": 123} to sync a single lead, omit for bulk.
    """
    data    = request.get_json() or {}
    lead_id = data.get('lead_id')

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)

        base_cond = """
            assigned_to_crm IS NOT NULL AND assigned_to_crm <> ''
            AND calling_date IS NOT NULL
            AND connected_at IS NOT NULL AND connected_at <> ''
        """
        if lead_id:
            cursor.execute(
                f"SELECT id, phone, store, calling_date FROM fms_leads WHERE id = %s AND {base_cond}",
                (lead_id,)
            )
        else:
            # Also re-check leads that were previously synced with bill_value=0 (bad O2D entries)
            cursor.execute(f"""
                SELECT id, phone, store, calling_date FROM fms_leads
                WHERE {base_cond}
                  AND (
                    purchase_made IS NULL
                    OR purchase_made NOT IN ('Y','y')
                    OR (purchase_made IN ('Y','y') AND (bill_value IS NULL OR bill_value = 0))
                  )
                LIMIT 500
            """)
        leads = cursor.fetchall()

        upd_cur = db.cursor()
        updated = 0
        reset   = 0
        for lead in leads:
            phone = lead.get('phone', '')
            cd    = lead.get('calling_date')
            store = lead.get('store', '')
            if isinstance(cd, datetime):
                cd = cd.date()

            purchase = _lookup_o2d_purchase(cursor, phone, cd, store)
            if purchase:
                upd_cur.execute("""
                    UPDATE fms_leads
                    SET purchase_made            = 'Y',
                        bill_value               = %s,
                        invoice_number           = %s,
                        invoice_order_converted  = %s,
                        purchase_date            = %s,
                        updated_at               = NOW()
                    WHERE id = %s
                """, (
                    purchase['amount'] if purchase['amount'] > 0 else None,
                    purchase.get('invoice', ''),
                    purchase.get('invoice_order_converted', ''),
                    purchase['purchase_date'],
                    lead['id'],
                ))
                if upd_cur.rowcount > 0:
                    updated += 1
            else:
                # No valid O2D purchase found — if this lead was previously auto-synced
                # with bill_value=0, reset it (was a false positive like MORE CLIENT entry)
                upd_cur.execute("""
                    UPDATE fms_leads
                    SET purchase_made = NULL,
                        bill_value    = NULL,
                        purchase_date = NULL,
                        updated_at    = NOW()
                    WHERE id = %s
                      AND purchase_made IN ('Y','y')
                      AND (bill_value IS NULL OR bill_value = 0)
                """, (lead['id'],))
                if upd_cur.rowcount > 0:
                    reset += 1

        db.commit()
        upd_cur.close()
        cursor.close()
        return jsonify({'success': True, 'checked': len(leads), 'updated': updated, 'reset': reset})

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# API: EXPORT CSV
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/api/sc-leads/export')
@login_required
def sc_leads_export():
    search       = request.args.get('search', '').strip()
    store_filter = request.args.get('store', '').strip()
    sc_filter    = request.args.get('sc', '').strip()
    resp_filter  = request.args.get('response', '').strip()
    date_from    = request.args.get('date_from', '').strip()
    date_to      = request.args.get('date_to', '').strip()

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)

        where_parts = ["(assigned_to_crm IS NOT NULL AND assigned_to_crm <> '')"]
        params = []
        if search:
            s = f"%{search}%"
            where_parts.append("(name LIKE %s OR phone LIKE %s OR assigned_to_crm LIKE %s)")
            params.extend([s, s, s])
        if store_filter:
            where_parts.append("store = %s"); params.append(store_filter)
        if sc_filter:
            where_parts.append("assigned_to_crm = %s"); params.append(sc_filter)
        if resp_filter:
            where_parts.append("response_summary = %s"); params.append(resp_filter)
        if date_from:
            where_parts.append("date >= %s"); params.append(date_from)
        if date_to:
            where_parts.append("date <= %s"); params.append(date_to)

        where_sql = "WHERE " + " AND ".join(where_parts)
        cols = ', '.join([f'`{c}`' for c in ['id'] + SC_TRACKER_COLUMNS])
        cursor.execute(f"SELECT {cols} FROM fms_leads {where_sql} ORDER BY id DESC", params)
        rows = cursor.fetchall()
        cursor.close()

        CSV_HEADERS = [
            'ID', 'Lead Date', 'Leads Owner', 'Lead Source', 'Store', 'Name', 'Phone',
            'Assigned To CRM', 'Assign Date', 'Channel(Call/WA/Email)', 'Calling Date',
            'Response Summary(Interested/Not Interested)', 'Connected@',
            'If Interested,BookAppointment(Date)', 'Remarks',
            'Visit Done(Y/N)', 'PurchaseMade(Y/N)', 'Amount', 'Purchase Date',
        ]
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(CSV_HEADERS)
        for row in rows:
            writer.writerow([
                row.get('id', ''),
                row.get('lead_date', '') or '',
                row.get('leads_owner', '') or '',
                row.get('lead_source', '') or '',
                row.get('store', '') or '',
                row.get('name', '') or '',
                row.get('phone', '') or '',
                row.get('assigned_to_crm', '') or '',
                row.get('assign_date', '') or '',
                row.get('channel', '') or '',
                row.get('calling_date', '') or '',
                row.get('response_summary', '') or '',
                row.get('connected_at', '') or '',
                row.get('appointment_date', '') or '',
                row.get('remarks', '') or '',
                row.get('visit_done', '') or '',
                row.get('purchase_made', '') or '',
                row.get('bill_value', '') or '',
                row.get('purchase_date', '') or '',
            ])

        resp = make_response(output.getvalue())
        resp.headers['Content-Type']        = 'text/csv; charset=utf-8'
        resp.headers['Content-Disposition'] = (
            f'attachment; filename=sc_leads_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
        )
        return resp

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ═════════════════════════════════════════════════════════════
# ASP Dashboard DASHBOARD  (/asp-app/call-tracker)
# ═════════════════════════════════════════════════════════════

@fms_leads_bp.route('/asp-app/call-tracker')
@login_required
def call_tracker_page():
    user_store = session.get('store', '')
    user_name  = session.get('name', session.get('user', 'User'))
    user_role  = session.get('role', '')
    return render_template(
        'call_tracker.html',
        user_store=user_store,
        user_name=user_name,
        user_role=user_role,
        stores_list=STORES_LIST,
    )


@fms_leads_bp.route('/asp-app/call-tracker/api/data')
@login_required
def call_tracker_data():
    date_from = request.args.get('date_from', '').strip()
    date_to   = request.args.get('date_to', '').strip()
    store_f   = request.args.get('store', '').strip()
    sc_f      = request.args.get('sc', '').strip()
    outcome_f = request.args.get('outcome', '').strip()

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)
        ensure_call_logs_table(cursor)

        # ── Date + outcome filter on JOIN so all assigned leads appear ──
        join_parts, join_params = [], []
        if date_from:
            join_parts.append("cl.call_date >= %s"); join_params.append(date_from)
        if date_to:
            join_parts.append("cl.call_date <= %s"); join_params.append(date_to)
        if outcome_f:
            join_parts.append("cl.outcome = %s"); join_params.append(outcome_f)
        join_clause = ("AND " + " AND ".join(join_parts)) if join_parts else ""

        # ── Lead-level WHERE (always applied) ──────────────────
        where_parts  = ["l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        where_params = []
        if store_f:
            where_parts.append("l.store = %s"); where_params.append(store_f)
        if sc_f:
            where_parts.append("l.assigned_to_crm = %s"); where_params.append(sc_f)
        where_sql  = "WHERE " + " AND ".join(where_parts)
        all_params = join_params + where_params

        # ── 1. Summary KPIs ────────────────────────────────────
        # visits_done / purchases_made use COUNT(DISTINCT) to avoid counting a
        # lead multiple times when it has more than one call-log entry.
        cursor.execute(f"""
            SELECT
                COUNT(DISTINCT l.id)                                                                            AS total_leads,
                COUNT(DISTINCT l.assigned_to_crm)                                                               AS total_sc,
                COUNT(DISTINCT l.store)                                                                          AS total_stores,
                COUNT(cl.id)                                                                                     AS total_called,
                COALESCE(SUM(cl.outcome IN ('Interested','Not Interested')), 0)                                    AS connected,
                COALESCE(SUM(cl.outcome = 'Interested'),     0)                                                  AS interested,
                COALESCE(SUM(cl.outcome = 'Not Interested'), 0)                                                  AS not_interested,
                COALESCE(SUM(cl.outcome = 'Callback'),       0)                                                  AS callback,
                COALESCE(SUM(cl.outcome = 'Not Connected'),  0)                                                  AS not_connected,
                COUNT(DISTINCT CASE WHEN l.visit_done = 'Y' OR l.purchase_made = 'Y' THEN l.id END)             AS visits_done,
                COUNT(DISTINCT CASE WHEN l.purchase_made = 'Y' THEN l.id END)                                   AS purchases_made
            FROM fms_leads l
            LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
            {where_sql}
        """, all_params)
        s = cursor.fetchone()

        # Revenue from a direct lead-level query (no JOIN → no inflation)
        rev_parts  = where_parts + ["l.purchase_made = 'Y'"]
        rev_params = where_params[:]
        cursor.execute(
            f"SELECT COALESCE(SUM(COALESCE(l.bill_value,0)),0) AS total_revenue "
            f"FROM fms_leads l WHERE {' AND '.join(rev_parts)}",
            rev_params
        )
        total_revenue = round(float(cursor.fetchone()['total_revenue'] or 0), 2)

        total_called   = int(s['total_called'] or 0)
        connected      = int(s['connected'] or 0)
        visits_done    = int(s['visits_done'] or 0)
        purchases_made = int(s['purchases_made'] or 0)
        summary = {
            'total_leads'    : int(s['total_leads'] or 0),
            'total_sc'       : int(s['total_sc'] or 0),
            'total_stores'   : int(s['total_stores'] or 0),
            'total_called'   : total_called,
            'connected'      : connected,
            'interested'     : int(s['interested'] or 0),
            'not_interested' : int(s['not_interested'] or 0),
            'callback'       : int(s['callback'] or 0),
            'not_connected'  : int(s['not_connected'] or 0),
            'visits_done'    : visits_done,
            'purchases_made' : purchases_made,
            'total_revenue'  : total_revenue,
            'connection_rate': round(connected / total_called * 100, 1) if total_called else 0,
            'visit_rate'     : round(visits_done / total_called * 100, 1) if total_called else 0,
            'purchase_rate'  : round(purchases_made / max(visits_done, 1) * 100, 1),
        }

        # ── Call-level WHERE for INNER JOIN queries (trend/outcome) ──
        call_parts  = ["cl.call_date IS NOT NULL", "l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        call_params = []
        if date_from:
            call_parts.append("cl.call_date >= %s"); call_params.append(date_from)
        if date_to:
            call_parts.append("cl.call_date <= %s"); call_params.append(date_to)
        if store_f:
            call_parts.append("l.store = %s"); call_params.append(store_f)
        if sc_f:
            call_parts.append("l.assigned_to_crm = %s"); call_params.append(sc_f)
        if outcome_f:
            call_parts.append("cl.outcome = %s"); call_params.append(outcome_f)
        call_where = "WHERE " + " AND ".join(call_parts)

        # ── 2. Daily trend (from asp_call_logs) ────────────────
        cursor.execute(f"""
            SELECT
                cl.call_date,
                COUNT(cl.id)                                                                                   AS called,
                COALESCE(SUM(cl.outcome IN ('Interested','Not Interested')), 0)                                   AS connected,
                COALESCE(SUM(cl.outcome = 'Interested'), 0)                                                    AS interested,
                COUNT(DISTINCT CASE WHEN l.visit_done = 'Y' OR l.purchase_made = 'Y' THEN l.id END)           AS visits,
                COUNT(DISTINCT CASE WHEN l.purchase_made = 'Y' THEN l.id END)                                 AS purchases,
                COALESCE(SUM(DISTINCT CASE WHEN l.purchase_made='Y' AND l.bill_value IS NOT NULL
                             THEN l.bill_value ELSE NULL END), 0)                                              AS revenue
            FROM asp_call_logs cl
            JOIN fms_leads l ON l.id = cl.lead_id
            {call_where}
            GROUP BY cl.call_date
            ORDER BY cl.call_date
        """, call_params)
        daily_trend = []
        for row in cursor.fetchall():
            d = row['call_date']
            c = int(row['called'] or 0)
            daily_trend.append({
                'date'      : d.isoformat() if hasattr(d, 'isoformat') else str(d),
                'total'     : c,
                'called'    : c,
                'connected' : int(row['connected'] or 0),
                'interested': int(row['interested'] or 0),
                'visits'    : int(row['visits'] or 0),
                'purchases' : int(row['purchases'] or 0),
                'revenue'   : round(float(row['revenue'] or 0), 2),
            })

        # ── 3. Outcome distribution (from asp_call_logs) ───────
        cursor.execute(f"""
            SELECT COALESCE(cl.outcome,'Unknown') AS outcome, COUNT(*) AS cnt
            FROM asp_call_logs cl
            JOIN fms_leads l ON l.id = cl.lead_id
            {call_where}
            GROUP BY cl.outcome
            ORDER BY cnt DESC
        """, call_params)
        outcome_dist = {r['outcome']: int(r['cnt']) for r in cursor.fetchall()}

        # ── 4. Store-wise breakdown ────────────────────────────
        # Build lead-level WHERE (no 'l.' prefix) for revenue subquery
        store_lead_parts  = ["assigned_to_crm IS NOT NULL", "assigned_to_crm != ''"]
        store_lead_params = []
        if store_f:
            store_lead_parts.append("store = %s");            store_lead_params.append(store_f)
        if sc_f:
            store_lead_parts.append("assigned_to_crm = %s"); store_lead_params.append(sc_f)
        store_lead_where = " AND ".join(store_lead_parts)

        cursor.execute(f"""
            SELECT
                calls.store,
                calls.total,
                calls.called,
                calls.connected,
                calls.interested,
                calls.callback,
                calls.not_connected,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    COALESCE(l.store, 'Unknown')                                                  AS store,
                    COUNT(DISTINCT l.id)                                                          AS total,
                    COUNT(cl.id)                                                                  AS called,
                    COALESCE(SUM(cl.outcome IN ('Interested','Not Interested')), 0)             AS connected,
                    COALESCE(SUM(cl.outcome = 'Interested'),     0)                               AS interested,
                    COALESCE(SUM(cl.outcome = 'Callback'),       0)                               AS callback,
                    COALESCE(SUM(cl.outcome = 'Not Connected'),  0)                               AS not_connected
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.store
            ) calls
            LEFT JOIN (
                SELECT
                    COALESCE(store, 'Unknown') AS store,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {store_lead_where}
                GROUP BY store
            ) ld ON ld.store = calls.store
            ORDER BY calls.called DESC
        """, all_params + store_lead_params)
        store_stats = []
        for row in cursor.fetchall():
            tc = int(row['called'] or 0)
            store_stats.append({
                'store'        : row['store'],
                'total'        : int(row['total'] or 0),
                'called'       : tc,
                'connected'    : int(row['connected'] or 0),
                'interested'   : int(row['interested'] or 0),
                'callback'     : int(row['callback'] or 0),
                'not_connected': int(row['not_connected'] or 0),
                'visits'       : int(row['visits'] or 0),
                'purchases'    : int(row['purchases'] or 0),
                'revenue'      : round(float(row['revenue'] or 0), 2),
                'visit_rate'   : round(int(row['visits'] or 0) / tc * 100, 1) if tc else 0,
                'conv_rate'    : round(int(row['purchases'] or 0) / max(int(row['visits'] or 0), 1) * 100, 1),
            })

        # ── 5. SC-wise breakdown ───────────────────────────────
        cursor.execute(f"""
            SELECT
                calls.sc_name,
                calls.total,
                calls.called,
                calls.connected,
                calls.interested,
                calls.not_interested,
                calls.callback,
                calls.not_connected,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    l.assigned_to_crm                                                              AS sc_name,
                    COUNT(DISTINCT l.id)                                                           AS total,
                    COUNT(cl.id)                                                                   AS called,
                    COALESCE(SUM(cl.outcome IN ('Interested','Not Interested')), 0)              AS connected,
                    COALESCE(SUM(cl.outcome = 'Interested'),     0)                                AS interested,
                    COALESCE(SUM(cl.outcome = 'Not Interested'), 0)                                AS not_interested,
                    COALESCE(SUM(cl.outcome = 'Callback'),       0)                                AS callback,
                    COALESCE(SUM(cl.outcome = 'Not Connected'),  0)                                AS not_connected
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.assigned_to_crm
            ) calls
            LEFT JOIN (
                SELECT
                    assigned_to_crm,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {store_lead_where}
                GROUP BY assigned_to_crm
            ) ld ON ld.assigned_to_crm = calls.sc_name
            ORDER BY calls.called DESC
        """, all_params + store_lead_params)
        sc_stats = []
        for row in cursor.fetchall():
            tc = int(row['called'] or 0)
            vi = int(row['visits'] or 0)
            sc_stats.append({
                'sc_name'       : row['sc_name'],
                'total'         : int(row['total'] or 0),
                'called'        : tc,
                'connected'     : int(row['connected'] or 0),
                'interested'    : int(row['interested'] or 0),
                'not_interested': int(row['not_interested'] or 0),
                'callback'      : int(row['callback'] or 0),
                'not_connected' : int(row['not_connected'] or 0),
                'visits'        : vi,
                'purchases'     : int(row['purchases'] or 0),
                'revenue'       : round(float(row['revenue'] or 0), 2),
                'conn_rate'     : round(int(row['connected'] or 0) / tc * 100, 1) if tc else 0,
                'visit_rate'    : round(vi / tc * 100, 1) if tc else 0,
                'conv_rate'     : round(int(row['purchases'] or 0) / max(vi, 1) * 100, 1),
            })

        # ── 6. Pivot: SC × Store ───────────────────────────────
        cursor.execute(f"""
            SELECT
                calls.sc_name,
                calls.store,
                calls.called,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    COALESCE(l.assigned_to_crm, 'Unassigned') AS sc_name,
                    COALESCE(l.store, 'Unknown')               AS store,
                    COUNT(cl.id)                               AS called
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.assigned_to_crm, l.store
            ) calls
            LEFT JOIN (
                SELECT
                    COALESCE(assigned_to_crm, 'Unassigned') AS sc_name,
                    COALESCE(store, 'Unknown')               AS store,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {store_lead_where}
                GROUP BY assigned_to_crm, store
            ) ld ON ld.sc_name = calls.sc_name AND ld.store = calls.store
            ORDER BY calls.sc_name, calls.called DESC
        """, all_params + store_lead_params)
        pivot_rows = [
            {
                'sc_name'  : r['sc_name'],
                'store'    : r['store'],
                'called'   : int(r['called'] or 0),
                'visits'   : int(r['visits'] or 0),
                'purchases': int(r['purchases'] or 0),
                'revenue'  : round(float(r['revenue'] or 0), 2),
            }
            for r in cursor.fetchall()
        ]

        # ── 7. Lead Source breakdown ───────────────────────────
        cursor.execute(f"""
            SELECT
                calls.lead_source,
                calls.called,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    COALESCE(NULLIF(TRIM(l.lead_source), ''), 'Unknown') AS lead_source,
                    COUNT(cl.id)                                          AS called
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.lead_source
            ) calls
            LEFT JOIN (
                SELECT
                    COALESCE(NULLIF(TRIM(lead_source), ''), 'Unknown')  AS lead_source,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {store_lead_where}
                GROUP BY lead_source
            ) ld ON ld.lead_source = calls.lead_source
            ORDER BY calls.called DESC
        """, all_params + store_lead_params)
        lead_source_stats = [
            {
                'lead_source': r['lead_source'],
                'called'     : int(r['called'] or 0),
                'visits'     : int(r['visits'] or 0),
                'purchases'  : int(r['purchases'] or 0),
                'revenue'    : round(float(r['revenue'] or 0), 2),
                'visit_rate' : round(int(r['visits'] or 0) / max(int(r['called'] or 0), 1) * 100, 1),
                'conv_rate'  : round(int(r['purchases'] or 0) / max(int(r['visits'] or 0), 1) * 100, 1),
            }
            for r in cursor.fetchall()
        ]

        # ── 7b. Main Source breakdown ──────────────────────────
        cursor.execute(f"""
            SELECT
                calls.main_source,
                calls.called,
                COALESCE(ld.visits,    0) AS visits,
                COALESCE(ld.purchases, 0) AS purchases,
                COALESCE(ld.revenue,   0) AS revenue
            FROM (
                SELECT
                    COALESCE(NULLIF(TRIM(l.main_source), ''), 'Unknown') AS main_source,
                    COUNT(cl.id)                                          AS called
                FROM fms_leads l
                LEFT JOIN asp_call_logs cl ON cl.lead_id = l.id {join_clause}
                {where_sql}
                GROUP BY l.main_source
            ) calls
            LEFT JOIN (
                SELECT
                    COALESCE(NULLIF(TRIM(main_source), ''), 'Unknown')  AS main_source,
                    SUM(CASE WHEN visit_done = 'Y' OR purchase_made = 'Y' THEN 1 ELSE 0 END)              AS visits,
                    SUM(CASE WHEN purchase_made = 'Y' THEN 1 ELSE 0 END)                                  AS purchases,
                    COALESCE(SUM(CASE WHEN purchase_made = 'Y' THEN COALESCE(bill_value,0) ELSE 0 END),0) AS revenue
                FROM fms_leads
                WHERE {store_lead_where}
                GROUP BY main_source
            ) ld ON ld.main_source = calls.main_source
            ORDER BY calls.called DESC
        """, all_params + store_lead_params)
        main_source_stats = [
            {
                'main_source': r['main_source'],
                'called'     : int(r['called'] or 0),
                'visits'     : int(r['visits'] or 0),
                'purchases'  : int(r['purchases'] or 0),
                'revenue'    : round(float(r['revenue'] or 0), 2),
                'visit_rate' : round(int(r['visits'] or 0) / max(int(r['called'] or 0), 1) * 100, 1),
                'conv_rate'  : round(int(r['purchases'] or 0) / max(int(r['visits'] or 0), 1) * 100, 1),
            }
            for r in cursor.fetchall()
        ]

        # ── 8. Date-wise SC × Store pivot (from asp_call_logs) ─
        cursor.execute(f"""
            SELECT
                COALESCE(l.assigned_to_crm, 'Unassigned')                                                 AS sc_name,
                COALESCE(l.store, 'Unknown')                                                               AS store,
                cl.call_date,
                COUNT(cl.id)                                                                               AS called,
                COUNT(DISTINCT CASE WHEN l.visit_done = 'Y' OR l.purchase_made = 'Y' THEN l.id END)       AS visits,
                COUNT(DISTINCT CASE WHEN l.purchase_made = 'Y' THEN l.id END)                             AS purchases,
                COALESCE(SUM(DISTINCT CASE WHEN l.purchase_made='Y' AND l.bill_value IS NOT NULL
                             THEN l.bill_value ELSE NULL END), 0)                                          AS revenue
            FROM asp_call_logs cl
            JOIN fms_leads l ON l.id = cl.lead_id
            {call_where}
            GROUP BY l.assigned_to_crm, l.store, cl.call_date
            ORDER BY sc_name, store, cl.call_date
        """, call_params)
        date_pivot_rows = []
        for r in cursor.fetchall():
            d = r['call_date']
            date_pivot_rows.append({
                'sc_name'  : r['sc_name'],
                'store'    : r['store'],
                'date'     : d.isoformat() if hasattr(d, 'isoformat') else str(d),
                'called'   : int(r['called'] or 0),
                'visits'   : int(r['visits'] or 0),
                'purchases': int(r['purchases'] or 0),
                'revenue'  : round(float(r['revenue'] or 0), 2),
            })

        # ── 9. Dropdown lists ──────────────────────────────────
        cursor.execute("""
            SELECT DISTINCT assigned_to_crm FROM fms_leads
            WHERE assigned_to_crm IS NOT NULL AND assigned_to_crm <> ''
            ORDER BY assigned_to_crm
        """)
        sc_list = [r['assigned_to_crm'] for r in cursor.fetchall()]

        cursor.execute("""
            SELECT DISTINCT outcome FROM asp_call_logs
            WHERE outcome IS NOT NULL AND outcome <> ''
            ORDER BY outcome
        """)
        outcome_list = [r['outcome'] for r in cursor.fetchall()]

        cursor.close()
        return jsonify({
            'success'           : True,
            'summary'           : summary,
            'daily_trend'       : daily_trend,
            'outcome_dist'      : outcome_dist,
            'store_stats'       : store_stats,
            'sc_stats'          : sc_stats,
            'pivot_rows'        : pivot_rows,
            'lead_source_stats' : lead_source_stats,
            'main_source_stats' : main_source_stats,
            'date_pivot_rows'   : date_pivot_rows,
            'sc_list'           : sc_list,
            'outcome_list'      : outcome_list,
        })

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# KPI DRILLDOWN — lead list for a specific bucket
# ─────────────────────────────────────────────────────────────
@fms_leads_bp.route('/asp-app/call-tracker/api/kpi-leads')
@login_required
def call_tracker_kpi_leads():
    """Return the lead list that makes up a specific KPI bucket."""
    bucket    = request.args.get('bucket', '').strip()
    date_from = request.args.get('date_from', '').strip()
    date_to   = request.args.get('date_to',   '').strip()
    store_f   = request.args.get('store', '').strip()
    sc_f      = request.args.get('sc',    '').strip()

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        cursor = db.cursor(dictionary=True)

        # Lead-level base filters
        lw_parts  = ["l.assigned_to_crm IS NOT NULL", "l.assigned_to_crm != ''"]
        lw_params = []
        if store_f:
            lw_parts.append("l.store = %s");            lw_params.append(store_f)
        if sc_f:
            lw_parts.append("l.assigned_to_crm = %s"); lw_params.append(sc_f)
        lead_where = "WHERE " + " AND ".join(lw_parts)

        # Call-log date clause (for JOIN-based buckets)
        cl_date_parts, cl_date_params = [], []
        if date_from:
            cl_date_parts.append("cl.call_date >= %s"); cl_date_params.append(date_from)
        if date_to:
            cl_date_parts.append("cl.call_date <= %s"); cl_date_params.append(date_to)
        cl_date = ("AND " + " AND ".join(cl_date_parts)) if cl_date_parts else ""

        LEAD_COLS = """l.id, l.name, l.phone, l.store, l.lead_source, l.main_source,
                       l.assigned_to_crm, l.calling_date, l.response_summary,
                       l.connected_at, l.appointment_date, l.remarks,
                       l.visit_done, l.purchase_made, l.bill_value, l.purchase_date,
                       l.invoice_number, l.invoice_order_converted"""

        OUTCOME_MAP = {
            'interested'    : 'Interested',
            'not_interested': 'Not Interested',
            'callback'      : 'Callback',
            'not_connected' : 'Not Connected',
            'voicemail'     : 'Voicemail',
        }

        if bucket == 'all_calls':
            sql    = f"""SELECT DISTINCT {LEAD_COLS}
                         FROM fms_leads l
                         JOIN asp_call_logs cl ON cl.lead_id = l.id {cl_date}
                         {lead_where}
                         ORDER BY l.calling_date DESC LIMIT 1000"""
            params = cl_date_params + lw_params

        elif bucket == 'connected':
            sql    = f"""SELECT DISTINCT {LEAD_COLS}
                         FROM fms_leads l
                         JOIN asp_call_logs cl ON cl.lead_id = l.id
                             AND cl.outcome IN ('Interested','Not Interested') {cl_date}
                         {lead_where}
                         ORDER BY l.calling_date DESC LIMIT 1000"""
            params = cl_date_params + lw_params

        elif bucket in OUTCOME_MAP:
            sql    = f"""SELECT DISTINCT {LEAD_COLS}
                         FROM fms_leads l
                         JOIN asp_call_logs cl ON cl.lead_id = l.id
                             AND cl.outcome = %s {cl_date}
                         {lead_where}
                         ORDER BY l.calling_date DESC LIMIT 1000"""
            params = [OUTCOME_MAP[bucket]] + cl_date_params + lw_params

        elif bucket == 'store_visits':
            extra  = lw_parts + ["(l.visit_done = 'Y' OR l.purchase_made = 'Y')"]
            sql    = f"""SELECT DISTINCT {LEAD_COLS}
                         FROM fms_leads l
                         WHERE {' AND '.join(extra)}
                         ORDER BY l.purchase_date DESC, l.calling_date DESC LIMIT 1000"""
            params = lw_params

        elif bucket in ('purchases', 'revenue'):
            extra  = lw_parts + ["l.purchase_made = 'Y'"]
            order  = "l.bill_value DESC" if bucket == 'revenue' else "l.purchase_date DESC"
            sql    = f"""SELECT {LEAD_COLS}
                         FROM fms_leads l
                         WHERE {' AND '.join(extra)}
                         ORDER BY {order} LIMIT 1000"""
            params = lw_params

        else:
            return jsonify({'success': False, 'error': f'Unknown bucket: {bucket}'}), 400

        cursor.execute(sql, params)
        rows = cursor.fetchall()
        cursor.close()

        def serialize(row):
            out = {}
            for k, v in row.items():
                if hasattr(v, 'isoformat'):
                    out[k] = v.isoformat()
                else:
                    out[k] = v if v is not None else ''
            return out

        return jsonify({'success': True, 'leads': [serialize(r) for r in rows], 'count': len(rows)})

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# BACKGROUND AUTO-SYNC (runs at 12:30 AM via APScheduler)
# ─────────────────────────────────────────────────────────────
def _fms_auto_sync_job():
    """Sync clients from all store tables into fms_leads. Called by scheduler."""
    global _fms_db_pool
    if not _fms_db_pool:
        print("[FMS Auto Sync] No DB pool — skipping")
        return

    db = None
    try:
        db = _fms_db_pool.get_connection()
        cursor = db.cursor(dictionary=True)
        ensure_table(cursor)
        ensure_sc_tracker_columns(cursor)
        db.commit()

        synced = skipped = 0

        for store_name in STORES_LIST:
            try:
                cursor.execute("SHOW TABLES LIKE %s", (store_name,))
                if not cursor.fetchone():
                    continue

                cursor.execute(
                    "SELECT phone FROM fms_leads WHERE store = %s AND phone IS NOT NULL",
                    (store_name,)
                )
                existing_phones = {r['phone'] for r in cursor.fetchall()}

                cursor.execute(f"""
                    SELECT t.client_name, t.client_number, t.email,
                           t.city, t.dob, t.occasion_date, t.source, t.date,
                           t.spoc_status
                    FROM `{store_name}` t
                    INNER JOIN (
                        SELECT client_number, MAX(id) AS max_id
                        FROM `{store_name}`
                        WHERE client_number IS NOT NULL AND client_number <> ''
                        GROUP BY client_number
                    ) latest ON t.id = latest.max_id
                    ORDER BY latest.max_id DESC
                """)
                clients = cursor.fetchall()

                for c in clients:
                    ph = str(c.get('client_number', '') or '').strip()
                    if not ph or ph in existing_phones:
                        skipped += 1
                        continue

                    cursor.execute("""
                        INSERT INTO fms_leads
                            (store, name, phone, email_address, city, dob, occasion_date,
                             main_source, date, spoc_status, imported_from)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        store_name,
                        c.get('client_name', ''),
                        ph,
                        c.get('email', ''),
                        c.get('city', ''),
                        c.get('dob'),
                        c.get('occasion_date'),
                        c.get('source', ''),
                        c.get('date'),
                        c.get('spoc_status'),
                        'store_sync',
                    ))
                    existing_phones.add(ph)
                    synced += 1

            except Exception as e:
                print(f"[FMS Auto Sync] Error on store '{store_name}': {e}")
                continue

        db.commit()
        cursor.close()
        print(f"[FMS Auto Sync] Completed — synced={synced}, skipped={skipped}")

    except Exception as e:
        print(f"[FMS Auto Sync] Failed: {e}")
    finally:
        if db:
            db.close()


def _fms_sync_purchase_job():
    """
    Background job: sync O2D purchase data into fms_leads for all leads
    that are connected (have calling_date + connected_at) but not yet
    marked as purchased. Runs daily at 8:00 AM IST.
    """
    global _fms_db_pool
    if not _fms_db_pool:
        print("[FMS Purchase Sync] No DB pool — skipping")
        return

    db = None
    try:
        db = _fms_db_pool.get_connection()
        cursor  = db.cursor(dictionary=True)
        upd_cur = db.cursor()

        # Include leads previously synced with bill_value=0 (false positives like MORE CLIENT)
        cursor.execute("""
            SELECT id, phone, store, calling_date FROM fms_leads
            WHERE assigned_to_crm IS NOT NULL AND assigned_to_crm <> ''
              AND calling_date IS NOT NULL
              AND connected_at IS NOT NULL AND connected_at <> ''
              AND (
                purchase_made IS NULL
                OR purchase_made NOT IN ('Y','y')
                OR (purchase_made IN ('Y','y') AND (bill_value IS NULL OR bill_value = 0))
              )
            LIMIT 1000
        """)
        leads = cursor.fetchall()

        updated = 0
        reset   = 0
        for lead in leads:
            phone = lead.get('phone', '')
            cd    = lead.get('calling_date')
            store = lead.get('store', '')
            if isinstance(cd, datetime):
                cd = cd.date()

            purchase = _lookup_o2d_purchase(cursor, phone, cd, store)
            if purchase:
                upd_cur.execute("""
                    UPDATE fms_leads
                    SET purchase_made           = 'Y',
                        bill_value              = %s,
                        invoice_number          = %s,
                        invoice_order_converted = %s,
                        purchase_date           = %s
                    WHERE id = %s
                """, (
                    purchase.get('amount') or None,
                    purchase.get('invoice', ''),
                    purchase.get('invoice_order_converted', ''),
                    purchase.get('purchase_date'),
                    lead['id'],
                ))
                updated += 1
            else:
                # No valid O2D purchase found — reset if previously auto-synced with no amount
                upd_cur.execute("""
                    UPDATE fms_leads
                    SET purchase_made = NULL,
                        bill_value    = NULL,
                        purchase_date = NULL
                    WHERE id = %s
                      AND purchase_made IN ('Y','y')
                      AND (bill_value IS NULL OR bill_value = 0)
                """, (lead['id'],))
                if upd_cur.rowcount > 0:
                    reset += 1

        db.commit()
        cursor.close()
        upd_cur.close()
        print(f"[FMS Purchase Sync] Done — {updated} updated, {reset} reset (₹0 false positives), out of {len(leads)} checked")
    except Exception as e:
        print(f"[FMS Purchase Sync 8AM] Failed: {e}")
    finally:
        if db:
            db.close()


def init_fms_autosync(scheduler, db_pool):
    """Register the 12:30 AM FMS sync job and 8:00 AM purchase sync on the APScheduler instance."""
    global _fms_db_pool
    _fms_db_pool = db_pool

    from apscheduler.triggers.cron import CronTrigger

    # 12:30 AM — Import new leads from Google Sheet
    scheduler.add_job(
        func=_fms_auto_sync_job,
        trigger=CronTrigger(hour=0, minute=30, timezone='Asia/Kolkata'),
        id='fms_auto_sync_12_30am',
        name='FMS Leads Auto Sync (12:30 AM IST)',
        replace_existing=True
    )
    print("✅ FMS auto-sync scheduled at 12:30 AM IST")

    # 8:00 AM — Sync O2D purchase data into fms_leads
    scheduler.add_job(
        func=_fms_sync_purchase_job,
        trigger=CronTrigger(hour=8, minute=0, timezone='Asia/Kolkata'),
        id='fms_purchase_sync_8am',
        name='FMS Purchase Sync (8:00 AM IST)',
        replace_existing=True
    )
    print("✅ FMS purchase sync scheduled at 8:00 AM IST")

    # 11:00 PM — Sync O2D purchase data again (end-of-day sweep)
    scheduler.add_job(
        func=_fms_sync_purchase_job,
        trigger=CronTrigger(hour=23, minute=0, timezone='Asia/Kolkata'),
        id='fms_purchase_sync_11pm',
        name='FMS Purchase Sync (11:00 PM IST)',
        replace_existing=True
    )
    print("✅ FMS purchase sync scheduled at 11:00 PM IST")

    # Run a catch-up sync immediately on startup (idempotent — skips existing phones)
    import threading as _threading
    _threading.Thread(target=_fms_auto_sync_job, daemon=True).start()
    print("[FMS Auto Sync] Startup catch-up sync triggered")
