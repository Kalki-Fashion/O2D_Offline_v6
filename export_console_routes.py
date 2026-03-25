import os
import json
from datetime import datetime, date, timedelta
import base64
from functools import wraps
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

from flask import Blueprint, request, jsonify, session, make_response, current_app
import mysql.connector
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

from auth_routes import login_required
import csv
import io


# Create Blueprint
export_console_bp = Blueprint('export_console', __name__)


def console_access_required(f):
    """Decorator to require console access (admin or manager only) for export console routes"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        role = session.get('role')
        if role not in ['admin', 'manager']:
            return jsonify({'error': 'Console access denied. Only Admin and Manager can access this feature.'}), 403

        return f(*args, **kwargs)
    return decorated_function

# Global variables (init from main app)
DB_CONFIG = None
DB_POOL = None
STORES_CONFIG = None
SERVICE_ACCOUNT_FILE = None
SCOPES = None


GOOGLE_SHEETS_EXPORT_CONFIG = {
    'sheet_id': '1IYZ6L0IrZQDXpdmz6I7MBINBKMkYtvQ4Vla6VVIlaLs',
    'tab_name': 'RawData',
    'clear_before_export': True
}

# Drive-specific service account file
DRIVE_SERVICE_ACCOUNT_FILE = 'offlineo2d-65cf302f94fb.json'


# Daily Export Configuration - UPDATED WITH SHARED DRIVE FOLDER
DAILY_EXPORT_CONFIG = {
    'recipient_email': 'divya.pc@kalkifashion.in',
    'drive_folder_id': '1b23IPZpWqlruJJeouchzbEfeKnvq19_A',
    'export_hour': 21,
    'export_minute': 0
}



# EXACT column order as specified - 105 COLUMNS
COLUMN_ORDER = [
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
    'Sync Status', 'order_form_filled', 'piece_perfect','piece_incomplete ', 'out_for_delivery', 'recd_status', 
    'receiving_date', 'realter_1', 'realter_2', 'realter_3', 'alteration', 'master', 'master_2', 
    'alt_date', 'qc', 'if_fail_remark', 'rack', 'rack_user', 'shipped_by', 'tracking_no', 
    'ship_date', 'extra_charges_description', 'extra_charges_amount', 'karigar_name', 
    'karigar_amount', 'petty_courier_charges', 'cust_will_pickup', 'cust_feedback', 
    'cust_potential_date', 'nps_score', 'called_by_crm', 'calling_date', 'user_email', 
    'real_date', 'new_sgcode', 'mto_rts', 'delivery', 'ship_difference', 'final_amount',
    'kalki_design_number', 'sangeet', 'engagement', 'mehendi', 'reception', 'pheras', 'haldi', 'cocktail', 'festive_pooja', 
    'trousseau', 'new_repeat', 'count_of_visit', 'last_visit_date', 'last_store_visit', 'journey_stage', 'pin_code'
]


# Shared Filters State
_VALID_TYPES = {"sheets", "csv"}

def is_billing_user():
    """Check if current user email in database is billing@kalkifashion.com"""
    try:
        user_email = session.get('email', '').lower().strip()
        if not user_email:
            return False
        
        db = get_db()
        if not db:
            return False
        
        cursor = db.cursor()
        
        # Query the users table to check the actual email
        query = "SELECT email FROM users WHERE email = %s AND email = 'billing@kalkifashion.com'"
        cursor.execute(query, (user_email,))
        result = cursor.fetchone()
        
        db.close()
        
        # Return True only if the email exists in users table and matches billing@kalkifashion.com
        return result is not None
        
    except Exception as e:
        print(f"Error checking billing user access: {e}")
        return False
    
def _empty_payload():
    return {"filters": None, "timestamp": None, "version": 0, "last_editor": None}


def _init_empty_all():
    return {t: _empty_payload() for t in _VALID_TYPES}


INSTANCE_PATH = None
try:
    INSTANCE_PATH = current_app.instance_path
except Exception:
    INSTANCE_PATH = os.path.dirname(os.path.abspath(__file__))


FILTERS_FILE = os.path.join(INSTANCE_PATH, "saved_filters.json")
try:
    os.makedirs(os.path.dirname(FILTERS_FILE), exist_ok=True)
except Exception:
    pass


BATCH_SIZE = 5000


# Global scheduler variable - SINGLE INSTANCE ONLY
_scheduler = None
_scheduler_initialized = False



def _load_filters_from_file():
    if os.path.exists(FILTERS_FILE):
        try:
            with open(FILTERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            out = _init_empty_all()
            for t in _VALID_TYPES:
                if isinstance(data.get(t), dict):
                    raw = data[t]
                    out[t] = {
                        "filters": raw.get("filters"),
                        "timestamp": raw.get("timestamp"),
                        "version": int(raw.get("version") or 0),
                        "last_editor": raw.get("last_editor"),
                    }
            return out
        except Exception as e:
            print(f"[ERROR] Failed to load filters: {e}")
    return _init_empty_all()



def _atomic_write_json(path, data):
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as tmp:
        json.dump(data, tmp, indent=2, ensure_ascii=False)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(temp_path, path)



def _save_filters_to_file(all_filters):
    try:
        merged = _init_empty_all()
        for t in _VALID_TYPES:
            merged[t] = all_filters.get(t, _empty_payload())
        _atomic_write_json(FILTERS_FILE, merged)
        return True
    except Exception as e:
        print(f"[ERROR] Failed to save filters: {e}")
        return False



def _validate_type(filter_type):
    if filter_type not in _VALID_TYPES:
        raise ValueError("Invalid type. Must be 'sheets' or 'csv'.")



def init_export_console_config(db_config, stores_config, service_account_file, scopes, db_pool=None):
    global DB_CONFIG, DB_POOL, STORES_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES
    DB_CONFIG = db_config
    DB_POOL = db_pool
    STORES_CONFIG = stores_config
    SERVICE_ACCOUNT_FILE = service_account_file
    SCOPES = scopes
    print(f"✅ Export Console initialized successfully ({len(COLUMN_ORDER)} columns)")



def get_db():
    if DB_POOL:
        try:
            return DB_POOL.get_connection()
        except Exception as e:
            print(f"❌ Database pool error: {e}")
            return None
    return None



def get_google_service(service_name='sheets', version='v4'):
    """Get Google service with extended scopes for Gmail and Drive"""
    try:
        # Use different service account for Drive operations ONLY
        if service_name == 'drive':
            service_account_file = DRIVE_SERVICE_ACCOUNT_FILE
            print(f"[DRIVE] Using service account: {DRIVE_SERVICE_ACCOUNT_FILE}")
        else:
            service_account_file = SERVICE_ACCOUNT_FILE
        
        if not os.path.exists(service_account_file):
            return None, f"Service account file '{service_account_file}' not found"
        
        # Extended scopes for Gmail and Drive
        extended_scopes = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/gmail.send',
            'https://www.googleapis.com/auth/drive.file'
        ]
        
        creds = Credentials.from_service_account_file(
            service_account_file, 
            scopes=extended_scopes
        )
        
        service = build(service_name, version, credentials=creds, cache_discovery=False)
        return service, None
    except Exception as e:
        return None, f"Google service error: {str(e)}"


def safe_json_response(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f"❌ Error in {func.__name__}: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e),
                'function': func.__name__
            }), 500
    wrapper.__name__ = func.__name__
    return wrapper



def format_value_for_export(value):
    if value is None:
        return ''
    elif isinstance(value, (datetime, date)):
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d %H:%M:%S')
        else:
            return value.strftime('%Y-%m-%d')
    else:
        return str(value).strip()



def get_ordered_headers(data):
    """Get headers in the specified order, adding any missing columns at the end"""
    if not data:
        return COLUMN_ORDER.copy()
    
    # Get all available columns from the data
    all_columns = set()
    for row in data:
        all_columns.update(row.keys())
    
    # Start with the predefined order
    ordered_headers = []
    
    # Add columns in the specified order if they exist in the data
    for col in COLUMN_ORDER:
        if col in all_columns:
            ordered_headers.append(col)
    
    # Add any additional columns that aren't in the predefined order
    remaining_columns = all_columns - set(COLUMN_ORDER)
    ordered_headers.extend(sorted(remaining_columns))
    
    print(f"[EXPORT] Using {len(ordered_headers)} columns in specified order")
    return ordered_headers

@export_console_bp.route('/console')
@login_required
@console_access_required
def console():
    """Management Console with database-verified role-based access"""
    from flask import render_template
    
    user_store = session.get('store')
    user_name = session.get('name')
    user_email = session.get('email', '').lower().strip()
    
    # Check if user has Google Sheets access via database
    has_sheets_access = is_billing_user()
    
    # Log access check for security
    if has_sheets_access:
        print(f"[ACCESS] Google Sheets access granted to {user_email} (verified in database)")
    else:
        print(f"[ACCESS] Google Sheets access denied to {user_email} (not billing@kalkifashion.com in database)")
    
    return render_template('console.html', 
                         user_store=user_store, 
                         user_name=user_name,
                         user_email=user_email,
                         has_sheets_access=has_sheets_access,
                         stores=list(STORES_CONFIG.keys()),
                         export_config=GOOGLE_SHEETS_EXPORT_CONFIG)

def build_filter_query(base_query, params, filters):
    """Build SQL query with applied filters"""
    query = base_query
    
    # Date filters
    if filters.get('date_from'):
        query += " AND date >= %s"
        params.append(filters['date_from'])
        
    if filters.get('date_to'):
        query += " AND date <= %s"
        params.append(filters['date_to'])
        
    # Ship date filters
    if filters.get('ship_date_from'):
        query += " AND ship_date >= %s"
        params.append(filters['ship_date_from'])
        
    if filters.get('ship_date_to'):
        query += " AND ship_date <= %s"
        params.append(filters['ship_date_to'])
        
    # Multi-select filters
    multi_select_filters = {
        'status': 'status',
        'spoc_status': 'spoc_status',
        'source': 'source',
        'sale_category': 'sale_category',
        'category': 'category',
        'floor': 'floor'
    }
    
    for filter_key, column_name in multi_select_filters.items():
        values = filters.get(filter_key, [])
        if values and len(values) > 0:
            values = [v for v in values if v and str(v).strip()]
            if values:
                placeholders = ','.join(['%s'] * len(values))
                query += f" AND {column_name} IN ({placeholders})"
                params.extend(values)
    
    return query, params



def fetch_data_with_filters(stores, filters):
    """Fetch data from database with applied filters"""
    try:
        db = get_db()
        if not db:
            return [], "Database connection failed"
        
        cursor = db.cursor(dictionary=True)
        all_data = []
        
        print(f"[EXPORT] Fetching data from {len(stores)} stores with filters")
        
        for store in stores:
            try:
                base_query = f"SELECT * FROM `{store}` WHERE 1=1"
                params = []
                
                # Apply filters to the query
                filtered_query, filtered_params = build_filter_query(base_query, params, filters)
                
                cursor.execute(filtered_query, filtered_params)
                store_data = cursor.fetchall()
                
                # Add store column to each row
                for row in store_data:
                    row['store'] = store
                    
                all_data.extend(store_data)
                print(f"[EXPORT] Fetched {len(store_data)} records from {store}")
                
            except Exception as e:
                print(f"[ERROR] Failed to fetch from {store}: {e}")
                continue
        
        cursor.close()
        db.close()
        
        print(f"[EXPORT] Total: {len(all_data)} records")
        return all_data, None
        
    except Exception as e:
        print(f"[ERROR] Database error: {e}")
        return [], str(e)



def fetch_all_data_from_all_stores():
    """Fetch ALL data from ALL stores without any filters"""
    try:
        db = get_db()
        if not db:
            return [], "Database connection failed"
        
        cursor = db.cursor(dictionary=True)
        all_data = []
        all_stores = list(STORES_CONFIG.keys())
        
        print(f"[DAILY EXPORT] Fetching ALL data from {len(all_stores)} stores (NO FILTERS)")
        
        for store in all_stores:
            try:
                query = f"SELECT * FROM `{store}`"
                cursor.execute(query)
                store_data = cursor.fetchall()
                
                # Add store column to each row
                for row in store_data:
                    row['store'] = store
                    
                all_data.extend(store_data)
                print(f"[DAILY EXPORT] Fetched {len(store_data)} records from {store}")
                
            except Exception as e:
                print(f"[ERROR] Failed to fetch from {store}: {e}")
                continue
        
        cursor.close()
        db.close()
        
        print(f"[DAILY EXPORT] Total: {len(all_data)} records from all stores")
        return all_data, None
        
    except Exception as e:
        print(f"[ERROR] Database error: {e}")
        return [], str(e)



def generate_csv_file(data, filename):
    """Generate CSV file and save to disk"""
    try:
        # Create exports directory if not exists
        exports_dir = os.path.join(INSTANCE_PATH, 'daily_exports')
        os.makedirs(exports_dir, exist_ok=True)
        
        filepath = os.path.join(exports_dir, filename)
        
        # Get ordered headers
        fieldnames = get_ordered_headers(data)
        
        # Write CSV file
        with open(filepath, 'w', newline='', encoding='utf-8') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            
            for row in data:
                clean_row = {}
                for key in fieldnames:
                    clean_row[key] = format_value_for_export(row.get(key))
                writer.writerow(clean_row)
        
        print(f"[DAILY EXPORT] ✅ CSV file generated: {filepath}")
        return filepath, None
        
    except Exception as e:
        print(f"[ERROR] CSV generation failed: {e}")
        return None, str(e)



def send_email_with_attachment(recipient_email, subject, body, attachment_path):
    """Send email using Gmail API with CSV attachment"""
    try:
        print(f"[EMAIL] Sending to {recipient_email}")
        
        # Get Gmail service
        service, error = get_google_service('gmail', 'v1')
        if error:
            return False, error
        
        # Create message
        message = MIMEMultipart()
        message['to'] = recipient_email
        message['subject'] = subject
        
        # Email body
        msg_body = MIMEText(body, 'html')
        message.attach(msg_body)
        
        # Attach CSV file
        filename = os.path.basename(attachment_path)
        with open(attachment_path, 'rb') as f:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(f.read())
        
        encoders.encode_base64(part)
        part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
        message.attach(part)
        
        # Encode message
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
        
        # Send email
        send_message = {'raw': raw_message}
        service.users().messages().send(userId='me', body=send_message).execute()
        
        print(f"[EMAIL] ✅ Email sent successfully to {recipient_email}")
        return True, "Email sent successfully"
        
    except Exception as e:
        print(f"[ERROR] Email sending failed: {e}")
        return False, str(e)



def upload_to_google_drive(file_path, folder_id):
    """Upload CSV file to Google Drive Shared Drive folder"""
    try:
        print(f"[DRIVE] Uploading to Shared Drive folder: {folder_id}")
        
        # Get Drive service
        service, error = get_google_service('drive', 'v3')
        if error:
            return False, error
        
        filename = os.path.basename(file_path)
        
        # Check if folder exists and is accessible
        try:
            folder_check = service.files().get(
                fileId=folder_id,
                fields='id, name, capabilities, driveId',
                supportsAllDrives=True
            ).execute()
            print(f"[DRIVE] Target folder: {folder_check.get('name', 'Unknown')}")
            
            # Check if it's in a Shared Drive
            if folder_check.get('driveId'):
                print(f"[DRIVE] Using Shared Drive: {folder_check.get('driveId')}")
            else:
                print(f"[DRIVE] Warning: Not a Shared Drive folder")
        except Exception as e:
            return False, f"Folder access error: {str(e)}"
        
        # File metadata
        file_metadata = {
            'name': filename,
            'parents': [folder_id]
        }
        
        # Upload file with Shared Drive support
        media = MediaFileUpload(file_path, mimetype='text/csv', resumable=True)
        
        uploaded_file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id, name, webViewLink',
            supportsAllDrives=True  # Critical for Shared Drives
        ).execute()
        
        file_id = uploaded_file.get('id')
        web_link = uploaded_file.get('webViewLink')
        
        print(f"[DRIVE] ✅ File uploaded: {filename}")
        print(f"[DRIVE] File ID: {file_id}")
        print(f"[DRIVE] Link: {web_link}")
        
        return True, f"Uploaded to Drive: {web_link}"
        
    except Exception as e:
        error_msg = str(e)
        print(f"[ERROR] Drive upload failed: {error_msg}")
        
        # Service account storage quota error
        if 'storageQuotaExceeded' in error_msg or 'Service Accounts do not have storage quota' in error_msg:
            return False, "Service account storage error. Ensure using Shared Drive folder."
        
        # Permission errors
        elif '403' in error_msg or 'permission' in error_msg.lower():
            return False, f"Permission error. Ensure service account has access to Shared Drive."
        
        else:
            return False, f"Upload error: {error_msg[:300]}"



def daily_consolidated_export():
    """Main function for daily 9 PM export - Email + Drive Upload"""
    try:
        print("\n" + "="*80)
        print(f"[DAILY EXPORT] 🕘 Starting daily consolidated export at {datetime.now()}")
        print("="*80)
        
        # 1. Fetch ALL data from ALL stores
        data, error = fetch_all_data_from_all_stores()
        if error:
            print(f"[DAILY EXPORT] ❌ Data fetch failed: {error}")
            return
        
        if not data:
            print("[DAILY EXPORT] ⚠️ No data found")
            return
        
        # 2. Generate filename: dd-mm-yyyy_hhmm_offline_export.csv
        now = datetime.now()
        filename = now.strftime('%d-%m-%Y_%H%M') + '_offline_export.csv'
        
        # 3. Generate CSV file
        csv_path, error = generate_csv_file(data, filename)
        if error:
            print(f"[DAILY EXPORT] ❌ CSV generation failed: {error}")
            return
        
        # 4. Upload to Google Drive
        drive_success, drive_message = upload_to_google_drive(
            csv_path, 
            DAILY_EXPORT_CONFIG['drive_folder_id']
        )
        
        # 5. Send email with attachment
        email_subject = f"Daily Offline Export - {now.strftime('%d-%m-%Y %H:%M')}"
        email_body = f"""
        <html>
        <body>
            <h2>Daily Offline Export - Kalki Fashion</h2>
            <p><strong>Export Date:</strong> {now.strftime('%d %B %Y, %I:%M %p IST')}</p>
            <p><strong>Total Records:</strong> {len(data):,}</p>
            <p><strong>Stores Included:</strong> {len(STORES_CONFIG)} stores</p>
            <p><strong>Filename:</strong> {filename}</p>
            <p><strong>Columns:</strong> {len(COLUMN_ORDER)} columns</p>
            <hr>
            <p>This is an automated export containing consolidated data from all stores.</p>
            <p>The file has also been uploaded to Google Drive.</p>
            <br>
            <p><em>Generated by Kalki Export Console</em></p>
        </body>
        </html>
        """
        
        email_success, email_message = send_email_with_attachment(
            DAILY_EXPORT_CONFIG['recipient_email'],
            email_subject,
            email_body,
            csv_path
        )
        
        # 6. Summary
        print("\n" + "-"*80)
        print("[DAILY EXPORT] SUMMARY:")
        print(f"  📊 Records exported: {len(data):,}")
        print(f"  📁 Filename: {filename}")
        print(f"  📋 Columns: {len(COLUMN_ORDER)}")
        print(f"  ☁️  Drive upload: {'✅ Success' if drive_success else '❌ Failed'}")
        print(f"  📧 Email sent: {'✅ Success' if email_success else '❌ Failed'}")
        print(f"  👤 Recipient: {DAILY_EXPORT_CONFIG['recipient_email']}")
        print("-"*80)
        print(f"[DAILY EXPORT] ✅ Daily export completed at {datetime.now()}")
        print("="*80 + "\n")
        
        # Optional: Clean up old files (keep last 7 days)
        cleanup_old_export_files(days=7)
        
    except Exception as e:
        print(f"[DAILY EXPORT] ❌ Fatal error: {e}")
        import traceback
        traceback.print_exc()



def cleanup_old_export_files(days=7):
    """Delete CSV files older than specified days"""
    try:
        exports_dir = os.path.join(INSTANCE_PATH, 'daily_exports')
        if not os.path.exists(exports_dir):
            return
        
        cutoff_date = datetime.now() - timedelta(days=days)
        deleted_count = 0
        
        for filename in os.listdir(exports_dir):
            if filename.endswith('_offline_export.csv') or filename.endswith('_manual_drive_sync.csv'):
                filepath = os.path.join(exports_dir, filename)
                file_time = datetime.fromtimestamp(os.path.getmtime(filepath))
                
                if file_time < cutoff_date:
                    os.remove(filepath)
                    deleted_count += 1
        
        if deleted_count > 0:
            print(f"[CLEANUP] Deleted {deleted_count} old export files (older than {days} days)")
                
    except Exception as e:
        print(f"[ERROR] Cleanup failed: {e}")



def export_data_to_sheets(data, sheet_id, tab_name):
    """Export data to Google Sheets in batches with correct column order"""
    try:
        service, error = get_google_service('sheets', 'v4')
        if error:
            return False, error
        
        if not data:
            print("[EXPORT] No data to export")
            return True, "No data to export"
        
        # Clear existing data
        clear_range = f"{tab_name}!A:ZZ"
        service.spreadsheets().values().clear(
            spreadsheetId=sheet_id,
            range=clear_range
        ).execute()
        print(f"[EXPORT] Cleared {tab_name}")
        
        # Get headers in correct order
        headers = get_ordered_headers(data)
        formatted_data = [headers]
        
        # Format data rows in correct order
        for row in data:
            formatted_row = []
            for header in headers:
                value = row.get(header)
                formatted_value = format_value_for_export(value)
                formatted_row.append(formatted_value)
            formatted_data.append(formatted_row)
        
        # Export in batches
        total_rows = len(formatted_data)
        batch_count = 0
        
        for i in range(0, total_rows, BATCH_SIZE):
            batch_data = formatted_data[i:i + BATCH_SIZE]
            start_row = i + 1
            end_row = i + len(batch_data)
            
            # Calculate column range
            num_cols = len(headers)
            if num_cols <= 26:
                end_col = chr(64 + num_cols)
            else:
                end_col = 'ZZ'
            
            range_name = f"{tab_name}!A{start_row}:{end_col}{end_row}"
            
            body = {
                'values': batch_data,
                'majorDimension': 'ROWS'
            }
            
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=range_name,
                valueInputOption='RAW',
                body=body
            ).execute()
            
            batch_count += 1
            print(f"[EXPORT] Batch {batch_count}: rows {start_row}-{end_row}")
        
        print(f"[EXPORT] ✅ Exported {total_rows} rows in {batch_count} batches")
        return True, f"Exported {total_rows} rows in {batch_count} batches"
        
    except Exception as e:
        print(f"[ERROR] Export failed: {e}")
        return False, str(e)



# ============================================================================
# FILTER ROUTES
# ============================================================================


@export_console_bp.route('/export-console/save-filters', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def save_filters():
    payload = request.get_json(force=True) or {}
    filter_type = payload.get('type')
    filters = payload.get('filters', {})
    user_email = session.get('email', '').lower().strip()
    
    _validate_type(filter_type)
    
    if not isinstance(filters, dict):
        return jsonify(success=False, error="filters must be an object"), 400
    
    # Check access for sheets filters via database
    if filter_type == 'sheets' and not is_billing_user():
        print(f"[SECURITY] Google Sheets filter save blocked for {user_email}")
        return jsonify({
            'success': False, 
            'error': 'Access denied. Google Sheets filters are restricted to billing@kalkifashion.com (verified in database)'
        }), 403
    
    all_filters = _load_filters_from_file()
    prev = all_filters.get(filter_type) or _empty_payload()
    editor = {
        "name": session.get("name"),
        "email": session.get("email"),
        "role": session.get("role"),
    }
    
    all_filters[filter_type] = {
        "filters": filters,
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "version": prev.get("version", 0) + 1,
        "last_editor": editor,
    }
    
    success = _save_filters_to_file(all_filters)
    if success:
        print(f"✅ {filter_type.upper()} filters saved by {user_email}")
        return jsonify(success=True, message=f"{filter_type.capitalize()} filters saved")
    else:
        return jsonify(success=False, error="Failed to save"), 500



@export_console_bp.route('/export-console/get-filters')
@login_required
@console_access_required
@safe_json_response
def get_filters():
    user_email = session.get('email', '').lower().strip()
    has_sheets_access = is_billing_user()
    
    all_filters = _load_filters_from_file()
    result = {"success": True}
    
    # Always provide CSV filters (accessible by everyone)
    result["csv_filters"] = all_filters.get("csv")
    
    # Only provide sheets filters if user has access
    if has_sheets_access:
        result["sheets_filters"] = all_filters.get("sheets")
        print(f"[ACCESS] Sheets filters provided to {user_email}")
    else:
        result["sheets_filters"] = None
        print(f"[ACCESS] Sheets filters withheld from {user_email}")
    
    return jsonify(result)



# ============================================================================
# GOOGLE SHEETS EXPORT
# ============================================================================


@export_console_bp.route('/export-console/export-sheets', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def export_to_google_sheets_filtered():
    user_email = session.get('email', '').lower().strip()
    
    # Check access via database
    if not is_billing_user():
        print(f"[SECURITY] Google Sheets export attempt blocked for {user_email}")
        return jsonify({
            'success': False, 
            'error': 'Access denied. Google Sheets export is restricted to billing@kalkifashion.com (verified in database)'
        }), 403
    
    print(f"[ACCESS] Google Sheets export authorized for {user_email}")
    
    try:
        all_filters = _load_filters_from_file()
        sheets_filters = all_filters.get("sheets", {}).get("filters", {})
        
        filter_stores = sheets_filters.get('stores', [])
        if filter_stores:
            selected_stores = filter_stores
        else:
            selected_stores = list(STORES_CONFIG.keys())
        
        print(f"[EXPORT] Sheets export from {len(selected_stores)} stores by {user_email}")
        
        data, error = fetch_data_with_filters(selected_stores, sheets_filters)
        if error:
            return jsonify({'success': False, 'error': error})
        
        success, message = export_data_to_sheets(
            data, 
            GOOGLE_SHEETS_EXPORT_CONFIG['sheet_id'],
            GOOGLE_SHEETS_EXPORT_CONFIG['tab_name']
        )
        
        if success:
            return jsonify({
                'success': True,
                'message': message,
                'records': len(data),
                'stores': selected_stores
            })
        else:
            return jsonify({'success': False, 'error': message})
            
    except Exception as e:
        print(f"[ERROR] Export failed for {user_email}: {e}")
        return jsonify({'success': False, 'error': str(e)})



# ============================================================================
# CSV EXPORT
# ============================================================================


@export_console_bp.route('/export-console/export-csv', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def export_csv_filtered():
    try:
        all_filters = _load_filters_from_file()
        csv_data = all_filters.get("csv", {})
        filters = csv_data.get("filters") if csv_data else {}
        
        if not filters:
            filters = {}
        
        filter_stores = filters.get('stores', [])
        if filter_stores:
            selected_stores = filter_stores
        else:
            selected_stores = list(STORES_CONFIG.keys())
        
        print(f"[CSV] Exporting from {len(selected_stores)} stores")
        
        data, error = fetch_data_with_filters(selected_stores, filters)
        if error:
            return jsonify({'success': False, 'error': error})
        
        output = io.StringIO()
        fieldnames = get_ordered_headers(data)
        writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        
        for row in data:
            clean_row = {}
            for key in fieldnames:
                clean_row[key] = format_value_for_export(row.get(key))
            writer.writerow(clean_row)
            
        csv_content = output.getvalue()
        output.close()
        
        # Generate filename
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'kalki_export_{timestamp}.csv'
        
        response = make_response(csv_content)
        response.headers['Content-Type'] = 'text/csv; charset=utf-8'
        response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        print(f"[CSV] ✅ Generated {len(data)} rows")
        return response
        
    except Exception as e:
        print(f"[ERROR] CSV failed: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500



# ============================================================================
# DRIVE SYNC - MANUAL BUTTON
# ============================================================================


@export_console_bp.route('/export-console/manual-drive-sync', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def manual_drive_sync():
    """Manual Drive sync button - generates CSV and uploads to Drive"""
    try:
        print("\n" + "="*80)
        print(f"[MANUAL DRIVE SYNC] 🔄 Starting manual Drive sync at {datetime.now()}")
        print("="*80)
        
        # Fetch ALL data from ALL stores (same as daily export)
        data, error = fetch_all_data_from_all_stores()
        if error:
            return jsonify({'success': False, 'error': f'Data fetch failed: {error}'})
        
        if not data:
            return jsonify({'success': False, 'error': 'No data found'})
        
        # Generate filename
        now = datetime.now()
        filename = now.strftime('%d-%m-%Y_%H%M') + '_manual_drive_sync.csv'
        
        # Generate CSV file
        csv_path, error = generate_csv_file(data, filename)
        if error:
            return jsonify({'success': False, 'error': f'CSV generation failed: {error}'})
        
        # Upload to Google Drive
        drive_success, drive_message = upload_to_google_drive(
            csv_path, 
            DAILY_EXPORT_CONFIG['drive_folder_id']
        )
        
        if not drive_success:
            return jsonify({'success': False, 'error': f'Drive upload failed: {drive_message}'})
        
        print(f"[MANUAL DRIVE SYNC] ✅ Completed at {datetime.now()}")
        print("="*80 + "\n")
        
        return jsonify({
            'success': True,
            'message': 'File uploaded to Drive successfully',
            'filename': filename,
            'records': len(data),
            'columns': len(COLUMN_ORDER),
            'drive_message': drive_message
        })
        
    except Exception as e:
        print(f"[ERROR] Manual Drive sync failed: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)})



# ============================================================================
# FILTER OPTIONS
# ============================================================================


@export_console_bp.route('/export-console/filter-options')
@login_required
@console_access_required
@safe_json_response
def get_export_filter_options():
    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
            
        cursor = db.cursor()
        filter_options = {}
        stores = list(STORES_CONFIG.keys())
        
        filter_options['stores'] = [
            {'value': store, 'label': store.title()} for store in stores
        ]
        
        distinct_fields = ['status', 'spoc_status', 'source', 'sale_category', 'category', 'floor']
        for field in distinct_fields:
            values = set()
            for store in stores:
                try:
                    query = f"SELECT DISTINCT {field} FROM `{store}` WHERE {field} IS NOT NULL AND {field} != ''"
                    cursor.execute(query)
                    results = cursor.fetchall()
                    for result in results:
                        if result[0] and str(result[0]).strip():
                            values.add(str(result[0]).strip())
                except Exception:
                    continue
                    
            filter_options[field] = [
                {'value': val, 'label': val} for val in sorted(values) if val
            ]
        
        # Date ranges
        min_date = max_date = None
        for store in stores:
            try:
                cursor.execute(f"SELECT MIN(date), MAX(date) FROM `{store}` WHERE date IS NOT NULL")
                result = cursor.fetchone()
                if result and result[0] and result[1]:
                    store_min = result[0] if isinstance(result[0], date) else datetime.strptime(str(result[0]), '%Y-%m-%d').date()
                    store_max = result[1] if isinstance(result[1], date) else datetime.strptime(str(result[1]), '%Y-%m-%d').date()
                    if min_date is None or store_min < min_date:
                        min_date = store_min
                    if max_date is None or store_max > max_date:
                        max_date = store_max
            except Exception:
                continue
        
        filter_options['date_range'] = {
            'min': min_date.strftime('%Y-%m-%d') if min_date else None,
            'max': max_date.strftime('%Y-%m-%d') if max_date else None
        }
        
        # Ship date ranges
        ship_min = ship_max = None
        for store in stores:
            try:
                cursor.execute(f"SELECT MIN(ship_date), MAX(ship_date) FROM `{store}` WHERE ship_date IS NOT NULL")
                result = cursor.fetchone()
                if result and result[0] and result[1]:
                    s_min = result[0] if isinstance(result[0], date) else datetime.strptime(str(result[0]), '%Y-%m-%d').date()
                    s_max = result[1] if isinstance(result[1], date) else datetime.strptime(str(result[1]), '%Y-%m-%d').date()
                    if ship_min is None or s_min < ship_min:
                        ship_min = s_min
                    if ship_max is None or s_max > ship_max:
                        ship_max = s_max
            except Exception:
                continue
        
        filter_options['ship_date_range'] = {
            'min': ship_min.strftime('%Y-%m-%d') if ship_min else None,
            'max': ship_max.strftime('%Y-%m-%d') if ship_max else None
        }
        
        db.close()
        return jsonify({'success': True, 'filter_options': filter_options})
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



# ============================================================================
# CONFIG & TEST
# ============================================================================


@export_console_bp.route('/export-console/config')
@login_required
@console_access_required
@safe_json_response
def get_export_config():
    try:
        return jsonify({
            'success': True,
            'config': {
                'google_sheets': GOOGLE_SHEETS_EXPORT_CONFIG,
                'daily_export': DAILY_EXPORT_CONFIG,
                'stores': list(STORES_CONFIG.keys()),
                'column_count': len(COLUMN_ORDER)
            }
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



@export_console_bp.route('/export-console/test-connection', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def test_export_sheet():
    try:
        service, error = get_google_service('sheets', 'v4')
        if error:
            return jsonify({'success': False, 'error': error})
        
        sheet_id = GOOGLE_SHEETS_EXPORT_CONFIG['sheet_id']
        tab_name = GOOGLE_SHEETS_EXPORT_CONFIG['tab_name']
        
        sheet_metadata = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        sheet_title = sheet_metadata.get('properties', {}).get('title', 'Unknown')
        
        return jsonify({
            'success': True,
            'sheet_title': sheet_title,
            'sheet_id': sheet_id,
            'tab_name': tab_name
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})



# ============================================================================
# AUTOSYNC - 20 MINUTE INTERVALS
# ============================================================================


def autosync_google_sheets():
    """Auto-sync with filters and correct column order"""
    try:
        print("[AUTOSYNC] ⏰ Starting 20-minute sync...")
        
        # Need app context for database operations
        from flask import Flask
        app = Flask(__name__)
        
        with app.app_context():
            all_filters = _load_filters_from_file()
            # Use `or {}` so that a stored None value (from _empty_payload) is
            # treated the same as a missing key — both fall back to an empty dict.
            sheets_filters = (all_filters.get("sheets") or {}).get("filters") or {}

            filter_stores = sheets_filters.get('stores', [])
            if filter_stores:
                selected_stores = filter_stores
            else:
                selected_stores = list(STORES_CONFIG.keys())
            
            print(f"[AUTOSYNC] Syncing {len(selected_stores)} stores")
            
            data, error = fetch_data_with_filters(selected_stores, sheets_filters)
            if error:
                print(f"[AUTOSYNC] ❌ Error: {error}")
                return
            
            success, message = export_data_to_sheets(
                data, 
                GOOGLE_SHEETS_EXPORT_CONFIG['sheet_id'],
                GOOGLE_SHEETS_EXPORT_CONFIG['tab_name']
            )
            
            if success:
                print(f"[AUTOSYNC] ✅ {message}")
            else:
                print(f"[AUTOSYNC] ❌ {message}")
                
    except Exception as e:
        print(f"[AUTOSYNC] ❌ Exception: {e}")
        import traceback
        traceback.print_exc()



def init_autosync_scheduler():
    """Initialize 20-minute auto-sync scheduler + Daily 9 PM export"""
    global _scheduler, _scheduler_initialized
    
    if _scheduler_initialized:
        print("[SCHEDULER] ⚠️ Already running")
        return
    
    try:
        _scheduler = BackgroundScheduler(daemon=True, timezone='Asia/Kolkata')
        
        # 20-minute auto-sync job
        _scheduler.add_job(
            func=autosync_google_sheets,
            trigger=IntervalTrigger(minutes=20),
            id='google_sheets_autosync',
            name='Google Sheets Auto-sync (20 min)',
            replace_existing=True
        )
        
        # Daily 9 PM IST export job
        _scheduler.add_job(
            func=daily_consolidated_export,
            trigger=CronTrigger(
                hour=DAILY_EXPORT_CONFIG['export_hour'], 
                minute=DAILY_EXPORT_CONFIG['export_minute'],
                timezone='Asia/Kolkata'
            ),
            id='daily_9pm_export',
            name='Daily 9 PM Consolidated Export',
            replace_existing=True
        )
        
        _scheduler.start()
        _scheduler_initialized = True
        print("✅ Auto-sync scheduler started (20-minute intervals)")
        print(f"✅ Daily export scheduled at {DAILY_EXPORT_CONFIG['export_hour']}:00 IST")
        print(f"✅ Drive folder ID: {DAILY_EXPORT_CONFIG['drive_folder_id']}")
        print(f"✅ Column order maintained ({len(COLUMN_ORDER)} columns)")
        
    except Exception as e:
        print(f"❌ Scheduler failed: {e}")



def stop_autosync_scheduler():
    """Stop the scheduler"""
    global _scheduler, _scheduler_initialized
    
    if _scheduler and _scheduler_initialized:
        try:
            _scheduler.shutdown()
            _scheduler_initialized = False
            print("✅ Scheduler stopped")
        except Exception as e:
            print(f"❌ Stop error: {e}")



# ============================================================================
# SCHEDULER MANAGEMENT
# ============================================================================


@export_console_bp.route('/export-console/scheduler/start', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def start_scheduler():
    init_autosync_scheduler()
    return jsonify({'success': True, 'message': 'Scheduler started'})



@export_console_bp.route('/export-console/scheduler/stop', methods=['POST'])
@login_required
@console_access_required
@safe_json_response
def stop_scheduler():
    stop_autosync_scheduler()
    return jsonify({'success': True, 'message': 'Scheduler stopped'})



@export_console_bp.route('/export-console/scheduler/status')
@login_required
@console_access_required
@safe_json_response
def scheduler_status():
    global _scheduler, _scheduler_initialized
    
    if _scheduler_initialized and _scheduler and _scheduler.running:
        jobs = []
        for job in _scheduler.get_jobs():
            jobs.append({
                'id': job.id,
                'name': job.name,
                'next_run': job.next_run_time.isoformat() if job.next_run_time else None
            })
        return jsonify({
            'success': True,
            'running': True,
            'jobs': jobs,
            'columns': len(COLUMN_ORDER),
            'drive_folder': DAILY_EXPORT_CONFIG['drive_folder_id']
        })
    else:
        return jsonify({
            'success': True,
            'running': False,
            'jobs': []
        })
