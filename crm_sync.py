# crm_sync.py
from flask import Blueprint, jsonify, request
import mysql.connector
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from datetime import datetime, date
import traceback
import pytz
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger



crm_sync_bp = Blueprint('crm_sync', __name__)

DB_POOL = None

CRM_SYNC_CONFIG = {
    'db_config': None,
    'service_account_file': None,
    'scopes': None,
    'sheet_id': '1ibKQgjgtwKFaz8lzg42IYbo8mCfDgu_ZB6kMzIE3AIg',
    'tab_name': 'Data',
    'scheduler': None,
    'auto_sync_enabled': True,
    'last_export': None,
    'last_import': None
}



STORE_TABLES = [
    'santacruz', 'ahmedabad', 'surat', 'indore', 'delhi',
    'pitampura', 'hyderabad', 'bangalore', 'kalaghoda', 'ludhiana', 'chennai', 'chhatarpur'
]



# Columns to export from database to sheets (UPDATED with 3 new columns)
EXPORT_COLUMNS = [
    'id', 'store', 'date', 'kalki_expert', 'stylist', 'client_name',
    'client_number', 'email', 'country', 'sale_category', 'purpose',
    'occasion', 'occasion_date', 'client_visit', 'advice_status',
    'reason', 'potential_status', 'manager_ke_crm_name', 'store_remarks',
    'called_by_nps', 'calling_date', 'nps_score', 'reason_nps','cust_feedback', 'call_status'
]



# Columns to import from sheets to database (UPDATED with 3 new columns)
IMPORT_COLUMNS = [
    'manager_ke_crm_name', 'store_remarks', 'called_by_nps',
    'calling_date', 'nps_score', 'reason_nps','cust_feedback', 'call_status'
]



def init_crm_sync_config(db_config, service_account_file, scopes, db_pool=None):
    """Initialize CRM sync configuration and start scheduler"""
    global DB_POOL
    DB_POOL = db_pool
    CRM_SYNC_CONFIG['db_config'] = db_config
    CRM_SYNC_CONFIG['service_account_file'] = service_account_file
    CRM_SYNC_CONFIG['scopes'] = scopes
    
    # Initial export on app startup - ALWAYS runs with FORCE REFRESH
    print("[CRM SYNC] ========================================")
    print("[CRM SYNC] Starting FULL REFRESH on app startup...")
    print("[CRM SYNC] ========================================")
    try:
        result = export_to_crm_sheet_internal(force_refresh=True)
        if result.get('success'):
            CRM_SYNC_CONFIG['last_export'] = datetime.now(pytz.timezone('Asia/Kolkata'))
            print(f"[CRM SYNC] ✓ Startup full refresh completed successfully!")
            print(f"[CRM SYNC] ✓ Total records in sheet: {result.get('records_exported')}")
            print(f"[CRM SYNC] ✓ Message: {result.get('message')}")
        else:
            print(f"[CRM SYNC] ✗ Startup refresh failed: {result.get('error')}")
    except Exception as e:
        print(f"[CRM SYNC] ✗ Startup refresh error: {e}")
        traceback.print_exc()
    print("[CRM SYNC] ========================================")
    
    if CRM_SYNC_CONFIG['scheduler'] is None:
        scheduler = BackgroundScheduler(daemon=True)
        ist_tz = pytz.timezone('Asia/Kolkata')
        
        # Morning export: 10:00 AM - Database to Sheets (APPEND+UPDATE mode)
        scheduler.add_job(
            func=scheduled_export_task,
            trigger=CronTrigger(hour=10, minute=0, timezone=ist_tz),
            id='crm_daily_export',
            name='Daily CRM Export at 10:00 AM IST',
            replace_existing=True
        )
        
        # Evening import: 9:00 PM - Sheets to Database
        scheduler.add_job(
            func=scheduled_import_task,
            trigger=CronTrigger(hour=21, minute=0, timezone=ist_tz),
            id='crm_daily_import',
            name='Daily CRM Import at 9:00 PM IST',
            replace_existing=True
        )
        
        scheduler.start()
        CRM_SYNC_CONFIG['scheduler'] = scheduler
        print("[CRM SYNC] Scheduler initialized successfully")
        print("[CRM SYNC] - Export (DB → Sheets): 10:00 AM IST daily (all records)")
        print("[CRM SYNC] - Import (Sheets → DB): 9:00 PM IST daily")
        print("[CRM SYNC] ========================================")



def scheduled_export_task():
    """Background task for scheduled morning export (10 AM) - NEW+CHANGED records"""
    try:
        if not CRM_SYNC_CONFIG['auto_sync_enabled']:
            print("[CRM SYNC] Auto-sync disabled, skipping scheduled export")
            return
        
        print(f"[CRM SYNC] ========================================")
        print(f"[CRM SYNC] Starting scheduled export at {datetime.now(pytz.timezone('Asia/Kolkata'))}")
        result = export_to_crm_sheet_internal(force_refresh=False)  # Enhanced append+update mode
        print(f"[CRM SYNC] ========================================")
        
        if result.get('success'):
            CRM_SYNC_CONFIG['last_export'] = datetime.now(pytz.timezone('Asia/Kolkata'))
            print(f"[CRM SYNC] ✓ Scheduled export completed: {result.get('records_exported')} records")
            print(f"[CRM SYNC] ✓ {result.get('message')}")
        else:
            print(f"[CRM SYNC] ✗ Scheduled export failed: {result.get('error')}")
    except Exception as e:
        print(f"[CRM SYNC] ✗ Scheduled export error: {e}")
        traceback.print_exc()



def scheduled_import_task():
    """Background task for scheduled evening import (9 PM)"""
    try:
        if not CRM_SYNC_CONFIG['auto_sync_enabled']:
            print("[CRM SYNC] Auto-sync disabled, skipping scheduled import")
            return
        
        print(f"[CRM SYNC] ========================================")
        print(f"[CRM SYNC] Starting scheduled import at {datetime.now(pytz.timezone('Asia/Kolkata'))}")
        result = import_from_crm_sheet_internal()
        
        if result.get('success'):
            CRM_SYNC_CONFIG['last_import'] = datetime.now(pytz.timezone('Asia/Kolkata'))
            print(f"[CRM SYNC] ✓ Scheduled import completed: {result.get('updated_count')} records")
            print(f"[CRM SYNC] ✓ {result.get('message')}")
        else:
            print(f"[CRM SYNC] ✗ Scheduled import failed: {result.get('error')}")
        print(f"[CRM SYNC] ========================================")
    except Exception as e:
        print(f"[CRM SYNC] ✗ Scheduled import error: {e}")
        traceback.print_exc()



def get_db():
    """Get database connection from shared pool"""
    if DB_POOL:
        try:
            return DB_POOL.get_connection()
        except Exception as e:
            print(f"[CRM SYNC] Database pool error: {e}")
            return None
    return None



def get_google_service():
    """Get Google Sheets service"""
    try:
        creds = Credentials.from_service_account_file(
            CRM_SYNC_CONFIG['service_account_file'],
            scopes=CRM_SYNC_CONFIG['scopes']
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



def parse_date_value(value):
    """Parse date value from Google Sheets - handles multiple formats"""
    if not value or str(value).strip() == '':
        return None
    
    value_str = str(value).strip()
    
    # Try various date formats
    formats = ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%Y/%m/%d']
    
    for fmt in formats:
        try:
            return datetime.strptime(value_str, fmt).date()
        except ValueError:
            continue
    
    return None



def normalize_text_value(value):
    """Normalize text values - handles case sensitivity and whitespace"""
    if value is None or str(value).strip() == '':
        return None
    return str(value).strip()



def export_to_crm_sheet_internal(force_refresh=False):
    """
    Export data from database to Google Sheets
    
    Args:
        force_refresh: If True, clears sheet and exports all data (used on startup).
                       If False, exports NEW+CHANGED records only (used for scheduled 10 AM sync).
    
    FILTERS: 
    - Only exports records where status = 'More Client'
    - Only exports records where date >= '2025-11-01'
    READ-ONLY: Does NOT modify database
    """
    try:
        db = get_db()
        if not db:
            return {'success': False, 'error': 'Database connection failed'}
        
        cursor = db.cursor(dictionary=True)
        
        # Get Google Sheets service
        service, error = get_google_service()
        if not service:
            return {'success': False, 'error': f'Google Sheets error: {error}'}
        
        sheet_id = CRM_SYNC_CONFIG['sheet_id']
        tab_name = CRM_SYNC_CONFIG['tab_name']
        
        # ====================================================================
        # FORCE REFRESH MODE: Clear sheet and reload all data (STARTUP ONLY)
        # ====================================================================
        if force_refresh:
            print("[CRM SYNC] Force refresh mode - clearing sheet and reloading all data...")
            
            # Collect ALL data matching filters from all tables
            all_rows = []
            
            for store in STORE_TABLES:
                try:
                    columns_str = ', '.join(EXPORT_COLUMNS)
                    query = f"""
                        SELECT {columns_str}
                        FROM {store}
                        WHERE status = 'More Client'
                        AND date >= '2025-11-01'
                        ORDER BY date DESC, id DESC
                    """
                    
                    cursor.execute(query)
                    rows = cursor.fetchall()
                    
                    for row in rows:
                        row['store'] = store
                        formatted_row = [format_cell_value(row.get(col)) for col in EXPORT_COLUMNS]
                        all_rows.append(formatted_row)
                    
                except Exception as e:
                    print(f"[CRM SYNC] Error fetching from {store}: {e}")
                    continue
            
            db.close()
            
            # Clear sheet and write all data with header
            sheet_data = [EXPORT_COLUMNS] + all_rows
            range_name = f'{tab_name}!A1'
            
            # Clear existing data first
            service.spreadsheets().values().clear(
                spreadsheetId=sheet_id,
                range=f'{tab_name}!A:Z'
            ).execute()
            
            # Write fresh data
            body = {'values': sheet_data}
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=range_name,
                valueInputOption='RAW',
                body=body
            ).execute()
            
            return {
                'success': True,
                'records_exported': len(all_rows),
                'message': f'Full refresh completed: {len(all_rows)} total records (status="More Client", date>=2025-11-01)'
            }
        
        # ====================================================================
        # DAILY SYNC MODE: Fetch ALL records from DB (same as force_refresh for reliability)
        # ====================================================================
        else:
            print("[CRM SYNC] Daily sync mode - fetching all records from database...")

            # Collect ALL data matching filters from all tables (same as force_refresh)
            all_rows = []

            for store in STORE_TABLES:
                try:
                    columns_str = ', '.join(EXPORT_COLUMNS)
                    query = f"""
                        SELECT {columns_str}
                        FROM {store}
                        WHERE status = 'More Client'
                        AND date >= '2025-11-01'
                        ORDER BY date DESC, id DESC
                    """

                    cursor.execute(query)
                    rows = cursor.fetchall()

                    for row in rows:
                        row['store'] = store
                        formatted_row = [format_cell_value(row.get(col)) for col in EXPORT_COLUMNS]
                        all_rows.append(formatted_row)

                except Exception as e:
                    print(f"[CRM SYNC] Error fetching from {store}: {e}")
                    continue

            db.close()

            # Clear sheet and write all data with header
            sheet_data = [EXPORT_COLUMNS] + all_rows
            range_name = f'{tab_name}!A1'

            # Clear existing data first
            service.spreadsheets().values().clear(
                spreadsheetId=sheet_id,
                range=f'{tab_name}!A:Z'
            ).execute()

            # Write fresh data
            body = {'values': sheet_data}
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=range_name,
                valueInputOption='RAW',
                body=body
            ).execute()

            return {
                'success': True,
                'records_exported': len(all_rows),
                'message': f'Daily sync completed: {len(all_rows)} total records (status="More Client", date>=2025-11-01)'
            }
        
    except Exception as e:
        print(f"[CRM SYNC] Export error: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}



def import_from_crm_sheet_internal():
    """
    Import data from Google Sheets to database (9 PM daily)
    Updates: manager_ke_crm_name, store_remarks, called_by_nps, calling_date, nps_score, cust_feedback, call_status
    Based on id and store columns
    SAFE UPDATE: Only updates fields that have non-empty values in the sheet
    Preserves existing database values if sheet cell is empty
    """
    try:
        service, error = get_google_service()
        if not service:
            return {'success': False, 'error': f'Google Sheets error: {error}'}
        
        sheet_id = CRM_SYNC_CONFIG['sheet_id']
        tab_name = CRM_SYNC_CONFIG['tab_name']
        
        range_name = f'{tab_name}!A:Z'
        result = service.spreadsheets().values().get(
            spreadsheetId=sheet_id,
            range=range_name
        ).execute()
        
        values = result.get('values', [])
        
        if not values or len(values) < 2:
            return {'success': False, 'error': 'No data found in sheet'}
        
        headers = values[0]
        data_rows = values[1:]
        
        # Find column indices
        col_indices = {}
        for col in EXPORT_COLUMNS:
            try:
                col_indices[col] = headers.index(col)
            except ValueError:
                return {'success': False, 'error': f'Column {col} not found in sheet'}
        
        db = get_db()
        if not db:
            return {'success': False, 'error': 'Database connection failed'}
        
        cursor = db.cursor()
        updated_count = 0
        error_count = 0
        errors = []
        skipped_count = 0
        
        for row_idx, row in enumerate(data_rows, start=2):
            try:
                # Ensure row has enough columns
                while len(row) < len(headers):
                    row.append('')
                
                # Extract id and store
                row_id = normalize_text_value(row[col_indices['id']])
                store = normalize_text_value(row[col_indices['store']])
                
                if not row_id or not store:
                    errors.append(f"Row {row_idx}: Missing ID or Store")
                    error_count += 1
                    continue
                
                store_lower = store.lower()
                
                if store_lower not in STORE_TABLES:
                    errors.append(f"Row {row_idx}: Invalid store '{store}'")
                    error_count += 1
                    continue
                
                # Extract values for update columns (8 columns now)
                manager_ke_crm_name = normalize_text_value(row[col_indices['manager_ke_crm_name']])
                store_remarks = normalize_text_value(row[col_indices['store_remarks']])
                called_by_nps = normalize_text_value(row[col_indices['called_by_nps']])
                calling_date = parse_date_value(row[col_indices['calling_date']])
                nps_score = normalize_text_value(row[col_indices['nps_score']])
                cust_feedback = normalize_text_value(row[col_indices['cust_feedback']])
                call_status = normalize_text_value(row[col_indices['call_status']])
                reason_nps = normalize_text_value(row[col_indices['reason_nps']])
                
                # Build dynamic UPDATE query - only update fields that have values
                update_parts = []
                update_values = []
                
                if manager_ke_crm_name is not None:
                    update_parts.append("manager_ke_crm_name = %s")
                    update_values.append(manager_ke_crm_name)
                
                if store_remarks is not None:
                    update_parts.append("store_remarks = %s")
                    update_values.append(store_remarks)
                
                if called_by_nps is not None:
                    update_parts.append("called_by_nps = %s")
                    update_values.append(called_by_nps)

                if reason_nps is not None:
                    update_parts.append("reason_nps = %s")
                    update_values.append(reason_nps)
                
                if calling_date is not None:
                    update_parts.append("calling_date = %s")
                    update_values.append(calling_date)
                
                if nps_score is not None:
                    update_parts.append("nps_score = %s")
                    update_values.append(nps_score)
                
                if cust_feedback is not None:
                    update_parts.append("cust_feedback = %s")
                    update_values.append(cust_feedback)
                
                if call_status is not None:
                    update_parts.append("call_status = %s")
                    update_values.append(call_status)
                
                # If no fields to update, skip this row
                if not update_parts:
                    skipped_count += 1
                    continue
                
                # Add WHERE clause value
                update_values.append(row_id)
                
                # Build and execute update query
                update_query = f"""
                    UPDATE {store_lower}
                    SET {', '.join(update_parts)}
                    WHERE id = %s
                """
                
                cursor.execute(update_query, update_values)
                
                if cursor.rowcount > 0:
                    updated_count += 1
                else:
                    skipped_count += 1
                
            except Exception as e:
                error_count += 1
                error_msg = f"Row {row_idx}: {str(e)}"
                errors.append(error_msg)
                print(f"[CRM SYNC] Error updating row {row_idx}: {e}")
                continue
        
        db.commit()
        db.close()
        
        response_data = {
            'success': True,
            'updated_count': updated_count,
            'error_count': error_count,
            'skipped_count': skipped_count,
            'total_rows': len(data_rows),
            'message': f'Successfully updated {updated_count} records in database (preserved existing values for empty cells)'
        }
        
        if errors:
            response_data['errors'] = errors[:20]
            if len(errors) > 20:
                response_data['more_errors'] = len(errors) - 20
        
        return response_data
        
    except Exception as e:
        print(f"[CRM SYNC] Import error: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}



# ============================================================================
# API ROUTES - UNCHANGED
# ============================================================================

@crm_sync_bp.route('/crm-sync/export', methods=['POST'])
def export_to_crm_sheet():
    """Manual export trigger - supports both append and force refresh modes"""
    try:
        data = request.get_json() or {}
        force_refresh = data.get('force_refresh', False)
        
        result = export_to_crm_sheet_internal(force_refresh=force_refresh)
        
        if result.get('success'):
            CRM_SYNC_CONFIG['last_export'] = datetime.now(pytz.timezone('Asia/Kolkata'))
            return jsonify(result)
        else:
            return jsonify(result), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



@crm_sync_bp.route('/crm-sync/import', methods=['POST'])
def import_from_crm_sheet():
    """Manual import trigger - syncs sheet data back to database"""
    result = import_from_crm_sheet_internal()
    
    if result.get('success'):
        CRM_SYNC_CONFIG['last_import'] = datetime.now(pytz.timezone('Asia/Kolkata'))
        return jsonify(result)
    else:
        return jsonify(result), 500



@crm_sync_bp.route('/crm-sync/config', methods=['GET'])
def get_crm_sync_config():
    """Get CRM sync configuration"""
    last_export_str = None
    last_import_str = None
    
    if CRM_SYNC_CONFIG['last_export']:
        last_export_str = CRM_SYNC_CONFIG['last_export'].strftime('%Y-%m-%d %H:%M:%S IST')
    if CRM_SYNC_CONFIG['last_import']:
        last_import_str = CRM_SYNC_CONFIG['last_import'].strftime('%Y-%m-%d %H:%M:%S IST')
    
    return jsonify({
        'success': True,
        'config': {
            'sheet_id': CRM_SYNC_CONFIG['sheet_id'],
            'tab_name': CRM_SYNC_CONFIG['tab_name'],
            'sheet_url': f"https://docs.google.com/spreadsheets/d/{CRM_SYNC_CONFIG['sheet_id']}",
            'export_columns': EXPORT_COLUMNS,
            'import_columns': IMPORT_COLUMNS,
            'stores': STORE_TABLES,
            'filter': 'status = "More Client" AND date >= "2025-11-01"',
            'auto_sync_enabled': CRM_SYNC_CONFIG['auto_sync_enabled'],
            'export_schedule': '10:00 AM IST daily (all records)',
            'import_schedule': '9:00 PM IST daily',
            'startup_behavior': 'Full refresh (clear and reload all data)',
            'last_export': last_export_str,
            'last_import': last_import_str,
            'sync_behavior': 'Startup: FULL REFRESH. 10 AM: ALL records. 9 PM: UPDATE 8 CRM fields'
        }
    })



@crm_sync_bp.route('/crm-sync/toggle-auto-sync', methods=['POST'])
def toggle_auto_sync():
    """Toggle automatic daily sync on/off"""
    try:
        data = request.get_json() or {}
        enable = data.get('enable', not CRM_SYNC_CONFIG['auto_sync_enabled'])
        
        CRM_SYNC_CONFIG['auto_sync_enabled'] = bool(enable)
        
        return jsonify({
            'success': True,
            'auto_sync_enabled': CRM_SYNC_CONFIG['auto_sync_enabled'],
            'message': f'Automatic daily sync {"enabled" if CRM_SYNC_CONFIG["auto_sync_enabled"] else "disabled"}'
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



@crm_sync_bp.route('/crm-sync/test', methods=['GET'])
def test_crm_sync():
    """Test CRM sheet connection"""
    try:
        service, error = get_google_service()
        if not service:
            return jsonify({'success': False, 'error': f'Connection failed: {error}'}), 500
        
        sheet_id = CRM_SYNC_CONFIG['sheet_id']
        result = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        sheet_title = result.get('properties', {}).get('title', 'Unknown')
        
        return jsonify({
            'success': True,
            'message': f'Successfully connected to sheet: {sheet_title}',
            'sheet_title': sheet_title,
            'sheet_id': sheet_id,
            'tab_name': CRM_SYNC_CONFIG['tab_name']
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



@crm_sync_bp.route('/crm-sync/stats', methods=['GET'])
def get_crm_sync_stats():
    """Get statistics about CRM data (status = 'More Client' AND date >= 2025-11-01)"""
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
                    WHERE status = 'More Client'
                    AND date >= '2025-11-01'
                """
                cursor.execute(query)
                result = cursor.fetchone()
                count = result['count'] if result else 0
                store_counts[store] = count
                total_count += count
            except Exception as e:
                print(f"[CRM SYNC] Error getting stats for {store}: {e}")
                store_counts[store] = 0
        
        db.close()
        
        return jsonify({
            'success': True,
            'total_records': total_count,
            'by_store': store_counts,
            'filter': 'status = "More Client" AND date >= "2025-11-01"',
            'message': f'{total_count} records with status = "More Client" and date >= 2025-11-01 across all stores'
        })
        
    except Exception as e:
        print(f"[CRM SYNC] Stats error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500
