from flask import Blueprint, jsonify, request
import mysql.connector
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from datetime import datetime, date
import traceback
import pytz
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

check_orders_bp = Blueprint('check_orders', __name__)

DB_POOL = None

CHECK_ORDERS_CONFIG = {
    'db_config': None,
    'service_account_file': None,
    'scopes': None,
    'sheet_id': '1U7sUmJoKKe0lU4TmQTeXNCIpn7z9BW5GC9-BUi9SjgU',
    'tab_name': 'RawData',
    'scheduler': None,
    'auto_sync_enabled': True,
    'last_sync': None
}

STORE_TABLES = [
    'santacruz', 'ahmedabad', 'surat', 'indore', 'delhi', 'pitampura',
    'hyderabad', 'bangalore', 'kalaghoda', 'ludhiana', 'chennai', 'chhatarpur'
]

# Removed last column (order_form_filled)
SYNC_COLUMNS = [
    'id', 'store', 'date', 'order_invoice', 'sgcode_invoice_details',
    'edd', 'status', 'source', 'oc', 'spoc_status'
]


def init_check_orders_config(db_config, service_account_file, scopes, db_pool=None):
    """Initialize module configuration and start scheduler"""
    global DB_POOL
    DB_POOL = db_pool
    CHECK_ORDERS_CONFIG['db_config'] = db_config
    CHECK_ORDERS_CONFIG['service_account_file'] = service_account_file
    CHECK_ORDERS_CONFIG['scopes'] = scopes

    if CHECK_ORDERS_CONFIG['scheduler'] is None:
        scheduler = BackgroundScheduler(daemon=True)
        ist_tz = pytz.timezone('Asia/Kolkata')

        scheduler.add_job(
            func=scheduled_export_task,
            trigger=CronTrigger(hour=4, minute=0, timezone=ist_tz),
            id='check_orders_daily_export',
            name='Daily Check Orders Export at 4:00 AM IST',
            replace_existing=True
        )

        scheduler.start()
        CHECK_ORDERS_CONFIG['scheduler'] = scheduler
        print("[CHECK ORDERS] Scheduler initialized - Daily export at 4:00 AM IST (no startup load)")


def scheduled_export_task():
    """Background task for scheduled daily export"""
    try:
        if not CHECK_ORDERS_CONFIG['auto_sync_enabled']:
            print("[CHECK ORDERS] Auto-sync disabled, skipping scheduled export")
            return

        print(f"[CHECK ORDERS] Starting scheduled export at {datetime.now(pytz.timezone('Asia/Kolkata'))}")
        result = export_to_check_orders_internal()

        if result.get('success'):
            CHECK_ORDERS_CONFIG['last_sync'] = datetime.now(pytz.timezone('Asia/Kolkata'))
            print(f"[CHECK ORDERS] Scheduled export completed: {result.get('records_exported')} records")
        else:
            print(f"[CHECK ORDERS] Scheduled export failed: {result.get('error')}")
    except Exception as e:
        print(f"[CHECK ORDERS] Scheduled export error: {e}")
        traceback.print_exc()


def get_db():
    """Get database connection from shared pool"""
    if DB_POOL:
        try:
            return DB_POOL.get_connection()
        except Exception as e:
            print(f"Database pool error: {e}")
            return None
    return None


def get_google_service():
    """Get Google Sheets service"""
    try:
        creds = Credentials.from_service_account_file(
            CHECK_ORDERS_CONFIG['service_account_file'],
            scopes=CHECK_ORDERS_CONFIG['scopes']
        )
        service = build('sheets', 'v4', credentials=creds, cache_discovery=False)
        return service, None
    except Exception as e:
        return None, str(e)


def format_cell_value(value):
    """Format cell value for Google Sheets"""
    if value is None:
        return ''
    elif isinstance(value, (date, datetime)):
        return value.strftime('%Y-%m-%d')
    else:
        return str(value)


def export_to_check_orders_internal():
    """
    One-way export:
    - Reads from DB (SELECT only)
    - Writes to Google Sheet (clear + update)
    - Never modifies DB
    """
    try:
        db = get_db()
        if not db:
            return {'success': False, 'error': 'Database connection failed'}

        cursor = db.cursor(dictionary=True)  # returns rows as dicts [web:65]
        all_data = []

        for store in STORE_TABLES:
            try:
                # Case-insensitive + space-tolerant match for spoc_status:
                # - TRIM removes leading/trailing spaces
                # - REGEXP_REPLACE collapses multiple whitespace into single space (MySQL 8+)
                # - LOWER makes it case-insensitive
                query = f"""
                    SELECT {', '.join(SYNC_COLUMNS)}
                    FROM {store}
                    WHERE LOWER(REGEXP_REPLACE(TRIM(COALESCE(spoc_status, '')), '[[:space:]]+', ' ')) IN (
                        'order form pending',
                        'order sent - not confirmed'
                    )
                    ORDER BY date DESC, id DESC
                """
                cursor.execute(query)
                store_data = cursor.fetchall()

                for row in store_data:
                    if not row.get('store'):
                        row['store'] = store

                all_data.extend(store_data)

            except Exception as e:
                print(f"Error fetching from {store}: {e}")
                continue

        db.close()

        service, error = get_google_service()
        if not service:
            return {'success': False, 'error': f'Google Sheets error: {error}'}

        sheet_id = CHECK_ORDERS_CONFIG['sheet_id']
        tab_name = CHECK_ORDERS_CONFIG['tab_name']

        sheet_data = [SYNC_COLUMNS]
        for row in all_data:
            sheet_data.append([format_cell_value(row.get(col)) for col in SYNC_COLUMNS])

        # Only 10 columns now: A:J
        range_name = f'{tab_name}!A:J'

        # Clear then write (so old extra rows don't remain) [web:35]
        service.spreadsheets().values().clear(
            spreadsheetId=sheet_id,
            range=range_name
        ).execute()

        result = service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f'{tab_name}!A1',
            valueInputOption='RAW',
            body={'values': sheet_data}
        ).execute()  # [web:16]

        return {
            'success': True,
            'records_exported': len(all_data),
            'updated_cells': result.get('updatedCells', 0),
            'message': f'Successfully exported {len(all_data)} records'
        }

    except Exception as e:
        print(f"Export error: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


@check_orders_bp.route('/check-orders/export', methods=['POST'])
def export_to_check_orders():
    """Manual export trigger - refreshes sheet with latest data"""
    result = export_to_check_orders_internal()
    if result.get('success'):
        CHECK_ORDERS_CONFIG['last_sync'] = datetime.now(pytz.timezone('Asia/Kolkata'))
        return jsonify(result)
    return jsonify(result), 500


@check_orders_bp.route('/check-orders/config', methods=['GET'])
def get_check_orders_config():
    """Get Check Orders configuration"""
    last_sync_str = None
    if CHECK_ORDERS_CONFIG['last_sync']:
        last_sync_str = CHECK_ORDERS_CONFIG['last_sync'].strftime('%Y-%m-%d %H:%M:%S IST')

    return jsonify({
        'success': True,
        'config': {
            'sheet_id': CHECK_ORDERS_CONFIG['sheet_id'],
            'tab_name': CHECK_ORDERS_CONFIG['tab_name'],
            'sheet_url': f"https://docs.google.com/spreadsheets/d/{CHECK_ORDERS_CONFIG['sheet_id']}",
            'columns': SYNC_COLUMNS,
            'stores': STORE_TABLES,
            'filter': 'spoc_status = "Order Form Pending" OR "Order Sent - Not Confirmed" (case/space-insensitive)',
            'auto_sync_enabled': CHECK_ORDERS_CONFIG['auto_sync_enabled'],
            'scheduled_time': '4:00 AM IST daily',
            'last_sync': last_sync_str
        }
    })


@check_orders_bp.route('/check-orders/toggle-auto-sync', methods=['POST'])
def toggle_auto_sync():
    """Toggle automatic daily sync on/off"""
    try:
        data = request.get_json() or {}
        enable = data.get('enable', not CHECK_ORDERS_CONFIG['auto_sync_enabled'])

        CHECK_ORDERS_CONFIG['auto_sync_enabled'] = bool(enable)

        return jsonify({
            'success': True,
            'auto_sync_enabled': CHECK_ORDERS_CONFIG['auto_sync_enabled'],
            'message': f'Automatic daily sync {"enabled" if CHECK_ORDERS_CONFIG["auto_sync_enabled"] else "disabled"}'
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@check_orders_bp.route('/check-orders/test', methods=['GET'])
def test_check_orders():
    """Test Check Orders sheet connection"""
    try:
        service, error = get_google_service()
        if not service:
            return jsonify({'success': False, 'error': f'Connection failed: {error}'}), 500

        sheet_id = CHECK_ORDERS_CONFIG['sheet_id']
        result = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        sheet_title = result.get('properties', {}).get('title', 'Unknown')

        return jsonify({
            'success': True,
            'message': f'Successfully connected to sheet: {sheet_title}',
            'sheet_title': sheet_title,
            'sheet_id': sheet_id,
            'tab_name': CHECK_ORDERS_CONFIG['tab_name']
        })

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@check_orders_bp.route('/check-orders/stats', methods=['GET'])
def get_check_orders_stats():
    """Read-only stats from DB (SELECT COUNT only)"""
    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        total_count = 0
        store_counts = {}

        for store in STORE_TABLES:
            try:
                query = f"""
                    SELECT COUNT(*) as count
                    FROM {store}
                    WHERE LOWER(REGEXP_REPLACE(TRIM(COALESCE(spoc_status, '')), '[[:space:]]+', ' ')) IN (
                        'order form pending',
                        'order sent - not confirmed'
                    )
                """
                cursor.execute(query)
                result = cursor.fetchone()
                count = result['count'] if result else 0
                store_counts[store] = count
                total_count += count
            except Exception as e:
                print(f"Error getting stats for {store}: {e}")
                store_counts[store] = 0

        db.close()

        return jsonify({
            'success': True,
            'total_records': total_count,
            'by_store': store_counts,
            'message': f'{total_count} records with allowed spoc_status values'
        })

    except Exception as e:
        print(f"Stats error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500
