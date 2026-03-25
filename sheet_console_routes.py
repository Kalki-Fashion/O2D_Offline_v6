import os
import json
import csv
import io
import threading
from datetime import datetime, date
from functools import wraps

from flask import Blueprint, request, jsonify, session, make_response, render_template
import mysql.connector
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from auth_routes import login_required

sheet_console_bp = Blueprint('sheet_console', __name__)

# ============================================================================
# CONFIGURATION
# ============================================================================

SHEET_CONSOLE_CONFIG = {
    'sheet_id': '18YTVpzhv40to4YH_0QnaHRTEvMGBiodaI3GXpN5zaBg',
    'tab_name': 'RawData',
    'clear_before_export': True
}

# Emails allowed to export to Google Sheets
SHEET_CONSOLE_ACCESS_EMAILS = ['aayushm@kalkifashion.in', 'billing@kalkifashion.com']

# All columns in canonical order (matches DB schema)
ALL_COLUMNS = [
    'id', 'store', 'date', 'card_number', 'time_in', 'time_out', 'kalki_expert', 'stylist',
    'client_name', 'client_number', 'dob', 'anniversary', 'email', 'age_group', 'marital_status',
    'country', 'city', 'head_count', 'value_premium', 'client_region', 'floor', 'sale_category',
    'purpose', 'occasion', 'occasion_date', 'nbd_crr', 'client_visit', 'how_did_you_get_to_know_about_us',
    'advice_status', 'reason', 'potential_status', 'potential_date', 'sgcode_1', 'sgcode_2',
    'sgcode_3', 'sgcode_4', 'remarks', 'final_status', 'cn_ref_invoice', 'order_invoice',
    'invoice_order_converted', 'sgcode_invoice_details', 'category', 'image_link', 'product_value',
    'disc_amt', 'discount_approved_by', 'courier_charges', 'extra_charges', 'return_amt',
    'cn_amt_used', 'advance_amt', 'pending_amt', 'edd', 'client_date', 'order_type',
    'payment_verified', 'status', 'source', 'oc', 'difference_date', 'flags', 'spoc_status',
    'Sync Status', 'order_form_filled', 'piece_perfect', 'piece_incomplete ', 'out_for_delivery', 'recd_status',
    'receiving_date', 'realter_1', 'realter_2', 'realter_3', 'alteration', 'master', 'master_2',
    'alt_date', 'qc', 'if_fail_remark', 'rack', 'rack_user', 'shipped_by', 'tracking_no',
    'ship_date', 'extra_charges_description', 'extra_charges_amount', 'karigar_name',
    'karigar_amount', 'petty_courier_charges', 'cust_will_pickup', 'cust_feedback',
    'cust_potential_date', 'nps_score', 'called_by_crm', 'calling_date', 'user_email',
    'real_date', 'new_sgcode', 'mto_rts', 'delivery', 'ship_difference', 'final_amount',
    'kalki_design_number', 'sangeet', 'engagement', 'mehendi', 'reception', 'pheras', 'haldi',
    'cocktail', 'festive_pooja', 'trousseau', 'new_repeat', 'count_of_visit', 'last_visit_date',
    'last_store_visit', 'journey_stage', 'pin_code'
]

# Default columns pre-selected
DEFAULT_COLUMNS = [
    'id', 'store', 'date', 'card_number', 'kalki_expert',
    'client_name', 'client_number', 'email', 'city', 'country',
    'age_group', 'marital_status', 'client_region',
    'sale_category', 'category', 'source', 'nbd_crr', 'client_visit',
    'order_invoice', 'product_value', 'disc_amt', 'advance_amt', 'pending_amt',
    'edd', 'ship_date', 'status', 'spoc_status',
    'new_repeat', 'count_of_visit', 'last_visit_date', 'journey_stage', 'pin_code'
]

BATCH_SIZE = 5000

# Global vars – set via init_sheet_console_config()
SC_DB_CONFIG = None
SC_DB_POOL = None
SC_STORES_CONFIG = None
SC_SERVICE_ACCOUNT_FILE = None
SC_SCOPES = None
SC_INSTANCE_PATH = None
SC_COLUMNS_FILE = None
SC_FILTERS_FILE = None
SC_AUTOSYNC_FILE = None

# Scheduler globals
_sc_scheduler = None
_sc_scheduler_initialized = False


# ============================================================================
# INITIALIZATION
# ============================================================================

def init_sheet_console_config(db_config, stores_config, service_account_file, scopes, db_pool=None):
    global SC_DB_CONFIG, SC_DB_POOL, SC_STORES_CONFIG, SC_SERVICE_ACCOUNT_FILE, SC_SCOPES
    global SC_INSTANCE_PATH, SC_COLUMNS_FILE, SC_FILTERS_FILE, SC_AUTOSYNC_FILE
    SC_DB_CONFIG = db_config
    SC_DB_POOL = db_pool
    SC_STORES_CONFIG = stores_config
    SC_SERVICE_ACCOUNT_FILE = service_account_file
    SC_SCOPES = scopes
    SC_INSTANCE_PATH = os.path.dirname(os.path.abspath(__file__))
    SC_COLUMNS_FILE = os.path.join(SC_INSTANCE_PATH, 'json', 'sheet_console_columns.json')
    SC_FILTERS_FILE = os.path.join(SC_INSTANCE_PATH, 'json', 'sheet_console_filters.json')
    SC_AUTOSYNC_FILE = os.path.join(SC_INSTANCE_PATH, 'json', 'sheet_console_autosync.json')
    print(f"✅ Sheet Console initialized ({len(ALL_COLUMNS)} columns, {len(DEFAULT_COLUMNS)} default selected)")


# ============================================================================
# ACCESS CONTROL
# ============================================================================

def sc_console_access_required(f):
    """Require admin or manager role"""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        if session.get('role') not in ['admin', 'manager']:
            return jsonify({'error': 'Console access denied. Admin or Manager required.'}), 403
        return f(*args, **kwargs)
    decorated.__name__ = f.__name__
    return decorated


def is_sheet_console_user():
    """Check if current user is allowed to export to Google Sheets"""
    try:
        user_email = session.get('email', '').lower().strip()
        if not user_email:
            return False
        allowed = [e.lower() for e in SHEET_CONSOLE_ACCESS_EMAILS]
        if user_email not in allowed:
            return False
        db = sc_get_db()
        if not db:
            return False
        cursor = db.cursor()
        cursor.execute("SELECT email FROM users WHERE email = %s", (user_email,))
        result = cursor.fetchone()
        cursor.close()
        db.close()
        return result is not None
    except Exception as e:
        print(f"[SC] Access check error: {e}")
        return False


# ============================================================================
# DATABASE
# ============================================================================

def sc_get_db():
    if SC_DB_POOL:
        try:
            return SC_DB_POOL.get_connection()
        except Exception as e:
            print(f"[SC] ❌ DB pool error: {e}")
            return None
    return None


# ============================================================================
# GOOGLE SERVICE
# ============================================================================

def sc_get_google_service(service_name='sheets', version='v4'):
    try:
        if not os.path.exists(SC_SERVICE_ACCOUNT_FILE):
            return None, f"Service account file not found: {SC_SERVICE_ACCOUNT_FILE}"
        extended_scopes = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/drive'
        ]
        creds = Credentials.from_service_account_file(SC_SERVICE_ACCOUNT_FILE, scopes=extended_scopes)
        service = build(service_name, version, credentials=creds, cache_discovery=False)
        return service, None
    except Exception as e:
        return None, str(e)


# ============================================================================
# COLUMN MANAGEMENT
# ============================================================================

def sc_load_selected_columns():
    """Load saved column selection; falls back to DEFAULT_COLUMNS"""
    if SC_COLUMNS_FILE and os.path.exists(SC_COLUMNS_FILE):
        try:
            with open(SC_COLUMNS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            cols = data.get('selected_columns')
            if isinstance(cols, list) and cols:
                return cols
        except Exception as e:
            print(f"[SC] Column load error: {e}")
    return list(DEFAULT_COLUMNS)


def _sc_atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def sc_save_selected_columns_to_file(columns, editor=None):
    try:
        _sc_atomic_write(SC_COLUMNS_FILE, {
            'selected_columns': columns,
            'timestamp': datetime.utcnow().isoformat() + 'Z',
            'updated_by': editor
        })
        return True
    except Exception as e:
        print(f"[SC] Column save error: {e}")
        return False


def sc_get_export_columns(data=None):
    """Return selected columns in canonical order, filtered to columns present in data"""
    selected = sc_load_selected_columns()
    ordered = [c for c in ALL_COLUMNS if c in selected]
    if data:
        available = set()
        for row in data:
            available.update(row.keys())
        ordered = [c for c in ordered if c in available]
    return ordered or list(selected)


# ============================================================================
# FILTER MANAGEMENT
# ============================================================================

def _sc_empty_filter():
    return {'filters': None, 'timestamp': None, 'version': 0, 'last_editor': None}


def sc_load_filters():
    if SC_FILTERS_FILE and os.path.exists(SC_FILTERS_FILE):
        try:
            with open(SC_FILTERS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"[SC] Filter load error: {e}")
    return {'sheets': _sc_empty_filter(), 'csv': _sc_empty_filter()}


def sc_save_filters_to_file(all_filters):
    try:
        _sc_atomic_write(SC_FILTERS_FILE, all_filters)
        return True
    except Exception as e:
        print(f"[SC] Filter save error: {e}")
        return False


# ============================================================================
# DATA HELPERS
# ============================================================================

def sc_format_value(v):
    if v is None:
        return ''
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(v, date):
        return v.strftime('%Y-%m-%d')
    return str(v).strip()


def sc_build_filter_query(base, params, filters):
    q = base
    if filters.get('date_from'):
        q += " AND date >= %s"
        params.append(filters['date_from'])
    if filters.get('date_to'):
        q += " AND date <= %s"
        params.append(filters['date_to'])
    if filters.get('ship_date_from'):
        q += " AND ship_date >= %s"
        params.append(filters['ship_date_from'])
    if filters.get('ship_date_to'):
        q += " AND ship_date <= %s"
        params.append(filters['ship_date_to'])
    for field in ['status', 'spoc_status', 'source', 'sale_category', 'category', 'floor']:
        vals = [v for v in (filters.get(field) or []) if v and str(v).strip()]
        if vals:
            q += f" AND {field} IN ({','.join(['%s'] * len(vals))})"
            params.extend(vals)
    return q, params


def sc_fetch_data(stores, filters):
    try:
        db = sc_get_db()
        if not db:
            return [], "Database connection failed"
        cursor = db.cursor(dictionary=True)
        all_data = []
        for store in stores:
            try:
                q, p = sc_build_filter_query(f"SELECT * FROM `{store}` WHERE 1=1", [], filters)
                cursor.execute(q, p)
                rows = cursor.fetchall()
                for row in rows:
                    row['store'] = store
                all_data.extend(rows)
                print(f"[SC] {store}: {len(rows)} rows")
            except Exception as e:
                print(f"[SC] {store} error: {e}")
        cursor.close()
        db.close()
        print(f"[SC] Total: {len(all_data)} rows from {len(stores)} stores")
        return all_data, None
    except Exception as e:
        return [], str(e)


def sc_col_index_to_letter(n):
    """Convert 1-based column index to A1-notation letter"""
    result = ''
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def sc_ensure_tab_exists(service, sheet_id, tab_name):
    """Create tab if it doesn't exist. Returns (sheet_int_id, error)."""
    try:
        meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        for s in meta.get('sheets', []):
            if s['properties']['title'] == tab_name:
                return s['properties']['sheetId'], None
        resp = service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={'requests': [{'addSheet': {'properties': {'title': tab_name}}}]}
        ).execute()
        new_id = resp['replies'][0]['addSheet']['properties']['sheetId']
        return new_id, None
    except Exception as e:
        return None, str(e)


def sc_resize_sheet_grid(service, sheet_id, sheet_int_id, needed_rows, needed_cols):
    """Expand the sheet grid so it fits needed_rows × needed_cols"""
    try:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={
                'requests': [{
                    'updateSheetProperties': {
                        'properties': {
                            'sheetId': sheet_int_id,
                            'gridProperties': {
                                'rowCount': needed_rows + 100,
                                'columnCount': needed_cols + 5
                            }
                        },
                        'fields': 'gridProperties.rowCount,gridProperties.columnCount'
                    }
                }]
            }
        ).execute()
        return None
    except Exception as e:
        return str(e)


def sc_export_to_sheets_fn(data, columns, sheet_id, tab_name):
    try:
        service, error = sc_get_google_service('sheets', 'v4')
        if error:
            return False, error
        if not data:
            return True, "No data to export"

        nc = len(columns)
        total_rows = len(data) + 1

        sheet_int_id, tab_err = sc_ensure_tab_exists(service, sheet_id, tab_name)
        if tab_err:
            return False, f"Could not prepare tab '{tab_name}': {tab_err}"

        resize_err = sc_resize_sheet_grid(service, sheet_id, sheet_int_id, total_rows, nc)
        if resize_err:
            print(f"[SC] Grid resize warning: {resize_err}")

        service.spreadsheets().values().clear(
            spreadsheetId=sheet_id,
            range=tab_name
        ).execute()

        formatted = [columns] + [[sc_format_value(row.get(c)) for c in columns] for row in data]
        total = len(formatted)
        end_col = sc_col_index_to_letter(nc)

        for i in range(0, total, BATCH_SIZE):
            batch = formatted[i:i + BATCH_SIZE]
            sr, er = i + 1, i + len(batch)
            range_name = f"{tab_name}!A{sr}:{end_col}{er}"
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=range_name,
                valueInputOption='RAW',
                body={'values': batch, 'majorDimension': 'ROWS'}
            ).execute()
            print(f"[SC] Batch {i // BATCH_SIZE + 1}: rows {sr}-{er}")

        return True, f"Exported {total - 1} rows × {nc} columns"
    except Exception as e:
        print(f"[SC] Sheet export error: {e}")
        return False, str(e)


# ============================================================================
# PAGE ROUTE
# ============================================================================

@sheet_console_bp.route('/sheet-console')
@login_required
@sc_console_access_required
def sheet_console():
    return render_template(
        'sheet_console.html',
        user_store=session.get('store'),
        user_name=session.get('name'),
        user_email=session.get('email', '').lower().strip(),
        has_sheets_access=is_sheet_console_user(),
        stores=list(SC_STORES_CONFIG.keys()),
        sheet_config=SHEET_CONSOLE_CONFIG,
        all_columns=ALL_COLUMNS,
        default_columns=DEFAULT_COLUMNS,
        selected_columns=sc_load_selected_columns()
    )


# ============================================================================
# COLUMN ROUTES
# ============================================================================

@sheet_console_bp.route('/sheet-console/get-columns')
@login_required
@sc_console_access_required
def sc_get_columns():
    return jsonify({
        'success': True,
        'selected_columns': sc_load_selected_columns(),
        'default_columns': DEFAULT_COLUMNS,
        'all_columns': ALL_COLUMNS,
        'total': len(ALL_COLUMNS)
    })


@sheet_console_bp.route('/sheet-console/save-columns', methods=['POST'])
@login_required
@sc_console_access_required
def sc_save_columns():
    payload = request.get_json(force=True) or {}
    columns = payload.get('columns', [])
    if not isinstance(columns, list):
        return jsonify({'success': False, 'error': 'columns must be a list'}), 400
    valid = [c for c in columns if c in ALL_COLUMNS]
    if not valid:
        return jsonify({'success': False, 'error': 'No valid columns provided'}), 400
    editor = {'name': session.get('name'), 'email': session.get('email'), 'role': session.get('role')}
    if sc_save_selected_columns_to_file(valid, editor):
        print(f"[SC] Columns saved by {session.get('email')}: {len(valid)} columns")
        return jsonify({'success': True, 'message': f'{len(valid)} columns saved', 'count': len(valid)})
    return jsonify({'success': False, 'error': 'Failed to save columns'}), 500


@sheet_console_bp.route('/sheet-console/reset-columns', methods=['POST'])
@login_required
@sc_console_access_required
def sc_reset_columns():
    editor = {'name': session.get('name'), 'email': session.get('email'), 'role': session.get('role')}
    if sc_save_selected_columns_to_file(list(DEFAULT_COLUMNS), editor):
        return jsonify({
            'success': True,
            'message': f'Reset to {len(DEFAULT_COLUMNS)} default columns',
            'selected_columns': DEFAULT_COLUMNS
        })
    return jsonify({'success': False, 'error': 'Failed to reset columns'}), 500


# ============================================================================
# FILTER ROUTES
# ============================================================================

@sheet_console_bp.route('/sheet-console/filter-options')
@login_required
@sc_console_access_required
def sc_get_filter_options():
    try:
        db = sc_get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
        cursor = db.cursor()
        stores = list(SC_STORES_CONFIG.keys())
        options = {'stores': [{'value': s, 'label': s.title()} for s in stores]}

        for field in ['status', 'spoc_status', 'source', 'sale_category', 'category', 'floor']:
            vals = set()
            for s in stores:
                try:
                    cursor.execute(
                        f"SELECT DISTINCT {field} FROM `{s}` WHERE {field} IS NOT NULL AND {field} != ''"
                    )
                    for (v,) in cursor.fetchall():
                        if v and str(v).strip():
                            vals.add(str(v).strip())
                except Exception:
                    pass
            options[field] = [{'value': v, 'label': v} for v in sorted(vals)]

        min_d = max_d = ship_min = ship_max = None
        for s in stores:
            try:
                cursor.execute(f"SELECT MIN(date), MAX(date) FROM `{s}` WHERE date IS NOT NULL")
                row = cursor.fetchone()
                if row and row[0]:
                    d0 = row[0] if isinstance(row[0], date) else datetime.strptime(str(row[0]), '%Y-%m-%d').date()
                    d1 = row[1] if isinstance(row[1], date) else datetime.strptime(str(row[1]), '%Y-%m-%d').date()
                    min_d = d0 if min_d is None else min(min_d, d0)
                    max_d = d1 if max_d is None else max(max_d, d1)
            except Exception:
                pass
            try:
                cursor.execute(f"SELECT MIN(ship_date), MAX(ship_date) FROM `{s}` WHERE ship_date IS NOT NULL")
                row = cursor.fetchone()
                if row and row[0]:
                    s0 = row[0] if isinstance(row[0], date) else datetime.strptime(str(row[0]), '%Y-%m-%d').date()
                    s1 = row[1] if isinstance(row[1], date) else datetime.strptime(str(row[1]), '%Y-%m-%d').date()
                    ship_min = s0 if ship_min is None else min(ship_min, s0)
                    ship_max = s1 if ship_max is None else max(ship_max, s1)
            except Exception:
                pass

        options['date_range'] = {
            'min': min_d.strftime('%Y-%m-%d') if min_d else None,
            'max': max_d.strftime('%Y-%m-%d') if max_d else None
        }
        options['ship_date_range'] = {
            'min': ship_min.strftime('%Y-%m-%d') if ship_min else None,
            'max': ship_max.strftime('%Y-%m-%d') if ship_max else None
        }
        cursor.close()
        db.close()
        return jsonify({'success': True, 'filter_options': options})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@sheet_console_bp.route('/sheet-console/save-filters', methods=['POST'])
@login_required
@sc_console_access_required
def sc_save_filters_route():
    payload = request.get_json(force=True) or {}
    ftype = payload.get('type')
    filters = payload.get('filters', {})
    if ftype not in ('sheets', 'csv'):
        return jsonify({'success': False, 'error': 'Invalid type'}), 400
    if ftype == 'sheets' and not is_sheet_console_user():
        return jsonify({'success': False, 'error': 'Access denied for sheets filters'}), 403
    all_f = sc_load_filters()
    prev = all_f.get(ftype) or _sc_empty_filter()
    all_f[ftype] = {
        'filters': filters,
        'timestamp': datetime.utcnow().isoformat() + 'Z',
        'version': (prev.get('version') or 0) + 1,
        'last_editor': {
            'name': session.get('name'),
            'email': session.get('email'),
            'role': session.get('role')
        }
    }
    if sc_save_filters_to_file(all_f):
        return jsonify({'success': True, 'message': f'{ftype} filters saved'})
    return jsonify({'success': False, 'error': 'Failed to save'}), 500


@sheet_console_bp.route('/sheet-console/get-filters')
@login_required
@sc_console_access_required
def sc_get_filters_route():
    all_f = sc_load_filters()
    has_access = is_sheet_console_user()
    return jsonify({
        'success': True,
        'csv_filters': all_f.get('csv'),
        'sheets_filters': all_f.get('sheets') if has_access else None
    })


# ============================================================================
# EXPORT ROUTES
# ============================================================================

@sheet_console_bp.route('/sheet-console/export-sheets', methods=['POST'])
@login_required
@sc_console_access_required
def sc_export_sheets():
    user_email = session.get('email', '').lower().strip()
    if not is_sheet_console_user():
        print(f"[SC] Sheets export blocked for {user_email}")
        return jsonify({
            'success': False,
            'error': 'Access denied. Google Sheets export requires aayushm@kalkifashion.in or billing@kalkifashion.com.'
        }), 403

    print(f"[SC] Sheets export authorized for {user_email}")
    try:
        all_f = sc_load_filters()
        filters = (all_f.get('sheets') or {}).get('filters') or {}
        stores = filters.get('stores') or list(SC_STORES_CONFIG.keys())

        data, error = sc_fetch_data(stores, filters)
        if error:
            return jsonify({'success': False, 'error': error})

        columns = sc_get_export_columns(data)
        ok, msg = sc_export_to_sheets_fn(
            data, columns,
            SHEET_CONSOLE_CONFIG['sheet_id'],
            SHEET_CONSOLE_CONFIG['tab_name']
        )
        if ok:
            return jsonify({
                'success': True,
                'message': msg,
                'records': len(data),
                'columns': len(columns),
                'stores': stores
            })
        return jsonify({'success': False, 'error': msg})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@sheet_console_bp.route('/sheet-console/export-csv', methods=['POST'])
@login_required
@sc_console_access_required
def sc_export_csv():
    try:
        all_f = sc_load_filters()
        filters = (all_f.get('csv') or {}).get('filters') or {}
        stores = filters.get('stores') or list(SC_STORES_CONFIG.keys())

        data, error = sc_fetch_data(stores, filters)
        if error:
            return jsonify({'success': False, 'error': error})

        columns = sc_get_export_columns(data)

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        for row in data:
            writer.writerow({c: sc_format_value(row.get(c)) for c in columns})
        csv_content = output.getvalue()
        output.close()

        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        resp = make_response(csv_content)
        resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
        resp.headers['Content-Disposition'] = f'attachment; filename="sheet_console_export_{ts}.csv"'
        print(f"[SC] CSV export: {len(data)} rows × {len(columns)} columns")
        return resp
    except Exception as e:
        print(f"[SC] CSV error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================================
# UTILITY ROUTES
# ============================================================================

@sheet_console_bp.route('/sheet-console/test-connection', methods=['POST'])
@login_required
@sc_console_access_required
def sc_test_connection():
    if not is_sheet_console_user():
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    try:
        service, error = sc_get_google_service('sheets', 'v4')
        if error:
            return jsonify({'success': False, 'error': error})
        meta = service.spreadsheets().get(spreadsheetId=SHEET_CONSOLE_CONFIG['sheet_id']).execute()
        return jsonify({
            'success': True,
            'sheet_title': meta.get('properties', {}).get('title', 'Unknown'),
            'sheet_id': SHEET_CONSOLE_CONFIG['sheet_id'],
            'tab_name': SHEET_CONSOLE_CONFIG['tab_name']
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@sheet_console_bp.route('/sheet-console/share-sheet', methods=['POST'])
@login_required
@sc_console_access_required
def sc_share_sheet():
    """Share the spreadsheet with the allowed email addresses via Drive API"""
    if not is_sheet_console_user():
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    try:
        service, error = sc_get_google_service('drive', 'v3')
        if error:
            return jsonify({'success': False, 'error': error})
        results = []
        for email in SHEET_CONSOLE_ACCESS_EMAILS:
            try:
                service.permissions().create(
                    fileId=SHEET_CONSOLE_CONFIG['sheet_id'],
                    body={'type': 'user', 'role': 'writer', 'emailAddress': email},
                    sendNotificationEmail=False
                ).execute()
                results.append({'email': email, 'status': 'shared as writer'})
                print(f"[SC] Shared sheet with {email}")
            except Exception as e:
                results.append({'email': email, 'status': 'error', 'message': str(e)[:200]})
                print(f"[SC] Share failed for {email}: {e}")
        return jsonify({'success': True, 'results': results})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


# ============================================================================
# AUTO-SYNC SCHEDULER (Daily 6 AM IST)
# ============================================================================

def sc_load_autosync_config():
    if SC_AUTOSYNC_FILE and os.path.exists(SC_AUTOSYNC_FILE):
        try:
            with open(SC_AUTOSYNC_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"[SC] Autosync config load error: {e}")
    return {'enabled': True, 'schedule_hour': 6, 'schedule_minute': 0, 'last_sync': None}


def sc_save_autosync_config(config):
    try:
        _sc_atomic_write(SC_AUTOSYNC_FILE, config)
        return True
    except Exception as e:
        print(f"[SC] Autosync config save error: {e}")
        return False


def sc_scheduled_export_job():
    """Runs at 6 AM IST daily: loads saved filters + columns and exports to Google Sheets"""
    config = sc_load_autosync_config()
    if not config.get('enabled', True):
        print("[SC Scheduler] Skipping — auto-sync disabled")
        return

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"[SC Scheduler] Starting scheduled export at {ts}")
    try:
        all_f = sc_load_filters()
        filters = (all_f.get('sheets') or {}).get('filters') or {}
        stores = filters.get('stores') or list(SC_STORES_CONFIG.keys())

        data, error = sc_fetch_data(stores, filters)
        if error:
            raise RuntimeError(error)

        columns = sc_get_export_columns(data)
        ok, msg = sc_export_to_sheets_fn(
            data, columns,
            SHEET_CONSOLE_CONFIG['sheet_id'],
            SHEET_CONSOLE_CONFIG['tab_name']
        )
        config['last_sync'] = {
            'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'success': ok,
            'message': msg,
            'records': len(data)
        }
        sc_save_autosync_config(config)
        print(f"[SC Scheduler] Done — {msg}")
    except Exception as e:
        print(f"[SC Scheduler] Error: {e}")
        config['last_sync'] = {
            'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'success': False,
            'message': str(e),
            'records': 0
        }
        sc_save_autosync_config(config)


def init_sc_autosync_scheduler():
    global _sc_scheduler, _sc_scheduler_initialized
    if _sc_scheduler_initialized:
        print("[SC Scheduler] Already running")
        return
    try:
        config = sc_load_autosync_config()
        _sc_scheduler = BackgroundScheduler(daemon=True, timezone='Asia/Kolkata')
        _sc_scheduler.add_job(
            func=sc_scheduled_export_job,
            trigger=CronTrigger(
                hour=config.get('schedule_hour', 6),
                minute=config.get('schedule_minute', 0),
                timezone='Asia/Kolkata'
            ),
            id='sc_daily_export',
            name='Sheet Console Daily 6 AM Export',
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True
        )
        _sc_scheduler.start()
        _sc_scheduler_initialized = True
        h = config.get('schedule_hour', 6)
        m = config.get('schedule_minute', 0)
        print(f"✅ Sheet Console auto-sync scheduler started (daily {h:02d}:{m:02d} IST)")
        # Run immediately if today's scheduled sync was missed (app restarted after scheduled time)
        if config.get('enabled', True):
            last_sync = config.get('last_sync', {})
            last_time_str = last_sync.get('time', '')
            now = datetime.now()
            today_scheduled = now.replace(hour=h, minute=m, second=0, microsecond=0)
            try:
                last_dt = datetime.strptime(last_time_str, '%Y-%m-%d %H:%M:%S') if last_time_str else None
                if last_dt is None or last_dt.date() < now.date():
                    print("[SC Scheduler] Last sync was on a previous day — triggering catch-up sync now")
                    threading.Thread(target=sc_scheduled_export_job, daemon=True).start()
            except Exception as e:
                print(f"[SC Scheduler] Startup catch-up check error: {e}")
    except Exception as e:
        print(f"❌ Sheet Console scheduler init error: {e}")


def stop_sc_autosync_scheduler():
    global _sc_scheduler, _sc_scheduler_initialized
    if _sc_scheduler and _sc_scheduler_initialized:
        try:
            _sc_scheduler.shutdown()
            _sc_scheduler_initialized = False
            print("[SC Scheduler] Stopped")
        except Exception as e:
            print(f"[SC Scheduler] Stop error: {e}")


# ============================================================================
# AUTO-SYNC ROUTES
# ============================================================================

@sheet_console_bp.route('/sheet-console/autosync-status')
@login_required
@sc_console_access_required
def sc_autosync_status():
    config = sc_load_autosync_config()
    next_run = None
    if _sc_scheduler and _sc_scheduler_initialized:
        job = _sc_scheduler.get_job('sc_daily_export')
        if job and job.next_run_time:
            next_run = job.next_run_time.strftime('%Y-%m-%d %H:%M:%S %Z')
    return jsonify({
        'success': True,
        'enabled': config.get('enabled', True),
        'schedule_hour': config.get('schedule_hour', 6),
        'schedule_minute': config.get('schedule_minute', 0),
        'last_sync': config.get('last_sync'),
        'scheduler_running': _sc_scheduler_initialized,
        'next_run': next_run
    })


@sheet_console_bp.route('/sheet-console/autosync-toggle', methods=['POST'])
@login_required
@sc_console_access_required
def sc_autosync_toggle():
    if not is_sheet_console_user():
        return jsonify({'success': False, 'error': 'Access denied. Sheets export users only.'}), 403
    payload = request.get_json(force=True) or {}
    enabled = bool(payload.get('enabled', True))
    config = sc_load_autosync_config()
    config['enabled'] = enabled
    sc_save_autosync_config(config)
    print(f"[SC Scheduler] Auto-sync {'enabled' if enabled else 'disabled'} by {session.get('email')}")
    return jsonify({'success': True, 'enabled': enabled,
                    'message': f'Auto-sync {"enabled" if enabled else "disabled"}'})


@sheet_console_bp.route('/sheet-console/autosync-run-now', methods=['POST'])
@login_required
@sc_console_access_required
def sc_autosync_run_now():
    if not is_sheet_console_user():
        return jsonify({'success': False, 'error': 'Access denied. Sheets export users only.'}), 403
    t = threading.Thread(target=sc_scheduled_export_job, daemon=True)
    t.start()
    return jsonify({'success': True, 'message': 'Sync triggered — check status in a few seconds'})
