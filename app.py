from flask import Flask, render_template, request, jsonify, redirect, session, url_for, flash
import mysql.connector
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import json
import os
import traceback
from datetime import datetime, date, timedelta
from dotenv import load_dotenv
import re
import threading
import time
import csv
import io
from flask import make_response
import schedule
from threading import Event
import sys
import pytz
from auth_routes import login_required, console_access_required, manager_required
import requests


load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-secret-key')

app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
app.config['TEMPLATES_AUTO_RELOAD'] = True

@app.context_processor
def inject_cache_buster():
    return {'cache_buster': int(time.time())}

# Add no-cache headers to all responses
@app.after_request
def after_request(response):
    # Only apply no-cache to HTML/JSON responses, NOT to session cookies
    if response.content_type and ('text/html' in response.content_type or 'application/json' in response.content_type):
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


from auth_routes import auth_bp, login_required, admin_required
app.register_blueprint(auth_bp, url_prefix='/auth')

# Add session configuration
from datetime import timedelta

# Session Configuration - robust session persistence
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)  # 30 days session lifetime
app.config['SESSION_COOKIE_NAME'] = 'kalki_o2d_session'        # Unique cookie name to avoid conflicts
app.config['SESSION_COOKIE_SECURE'] = False                     # Set to True if using HTTPS
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_PATH'] = '/'                         # Cookie valid for entire app
app.config['SESSION_REFRESH_EACH_REQUEST'] = True               # Resets timer on every request

# Ensure session stays permanent on every request
@app.before_request
def make_session_permanent():
    if 'user_id' in session:
        session.permanent = True
        # Adjust lifetime: 30 days for "remember me", 8 hours otherwise
        if session.get('remember_me'):
            app.permanent_session_lifetime = timedelta(days=30)
        else:
            app.permanent_session_lifetime = timedelta(hours=1)

# Register overview blueprint
from overview_routes import overview_bp
app.register_blueprint(overview_bp, url_prefix='/overview')

# Order Management Blueprint
from order_management_routes import order_management_bp
app.register_blueprint(order_management_bp)

# Order Update Blueprint
from order_update import order_update_bp
app.register_blueprint(order_update_bp)

# Import design number blueprint
from design_number_routes import design_number_bp

# Register design number blueprint
app.register_blueprint(design_number_bp, url_prefix='/design')

# Database config
# Database config
DB_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', '12345678'),
    'database': os.getenv('DB_NAME', 'kalki_o2d_offline')
}

# ===== NEW: CONNECTION POOLING - ADD THIS ENTIRE BLOCK =====
import mysql.connector.pooling

# Create connection pool ONCE - shared across entire app
DB_POOL = mysql.connector.pooling.MySQLConnectionPool(
    pool_name="kalki_offline_o2d_pool",
    pool_size=32,
    pool_reset_session=True,
    **DB_CONFIG
)

app.config['DB_POOL'] = DB_POOL

# OLD FUNCTION - Keep for reference but don't use
def get_db_pooled():
    """Get database connection from pool - FAST"""
    try:
        return DB_POOL.get_connection()
    except Exception as e:
        print(f"Database pooling error: {e}")
        return None

# SAFE FUNCTION - Handles pool exhaustion with simple retry (no destructive cleanup)
import threading

def get_db_safe():
    """Get database connection from pool with retry on exhaustion."""
    max_retries = 5

    for attempt in range(1, max_retries + 1):
        try:
            return DB_POOL.get_connection()

        except mysql.connector.errors.PoolError:
            print(f"⚠️ Pool exhausted (attempt {attempt}/{max_retries}), waiting...")
            if attempt < max_retries:
                time.sleep(0.5 * attempt)  # 0.5s, 1s, 1.5s, 2s between retries

        except Exception as e:
            print(f"DB connection error (attempt {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(0.5)

    print(f"❌ Failed to get connection after {max_retries} retries")
    return None

# CHANGE THIS LINE - Use the safe version instead
app.config['get_db'] = get_db_safe  # Changed from get_db_pooled

# ===== END NEW BLOCK =====


# Dashboard Blueprint Registration
from dashboard import dashboard_bp, init_dashboard_config

# Initialize dashboard with your DB config and shared pool
init_dashboard_config(DB_CONFIG, DB_POOL)


# Register dashboard blueprint
# Pivot Blueprint
from pivot import pivot_bp

app.register_blueprint(pivot_bp)

# MTO Pivot Blueprint
from mto_pivot import mto_pivot_bp
app.register_blueprint(mto_pivot_bp)

# New Pivot Blueprint - ADD THIS
from new_pivot import new_pivot_bp
app.register_blueprint(new_pivot_bp)
print("✅ New Pivot Blueprint registered successfully")

# Rack Blueprint - ADD THIS
from rack import rack_bp

app.register_blueprint(rack_bp)
print("Rack Blueprint registered successfully")


# The above modifications should be added to your existing app.py file
# Make sure to place the import at the top with other blueprint imports
# And place the initialization and registration after your other blueprint registrations

# Google Sheets config
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
SERVICE_ACCOUNT_FILE = "credentials.json"

# Register NEW sync and bulk update blueprint
from sync_and_bulk_routes import sync_bulk_bp, init_sync_bulk_config, STORES_CONFIG

# Initialize the sync_bulk module with configurations
# Note: STORES config is handled internally in the blueprint
init_sync_bulk_config(DB_CONFIG, None, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register the blueprint
app.register_blueprint(sync_bulk_bp, url_prefix='/sync_bulk')


# ============================================================================
# EXPORT CONSOLE BLUEPRINT REGISTRATION
# ============================================================================

from export_console_routes import export_console_bp, init_export_console_config, init_autosync_scheduler

# Initialize export console with configurations
init_export_console_config(DB_CONFIG, STORES_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register export console blueprint
app.register_blueprint(export_console_bp)

print("✅ Export Console Blueprint registered successfully")

# START THE AUTO-SYNC SCHEDULER (20-minute intervals)
init_autosync_scheduler()
print("✅ Export Console Auto-sync Scheduler started (20-minute intervals)")
# =================================================================

# ============================================================================
# OMNICHANNEL CONSOLE BLUEPRINT REGISTRATION
# ============================================================================

from omnichannel_console_routes import omnichannel_console_bp, init_omnichannel_config, init_omni_autosync_scheduler

# Initialize with same config as export console
init_omnichannel_config(DB_CONFIG, STORES_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register blueprint
app.register_blueprint(omnichannel_console_bp)

print("✅ Omnichannel Console Blueprint registered successfully")

# START OMNICHANNEL DAILY 4 AM AUTO-SYNC
init_omni_autosync_scheduler()
print("✅ Omnichannel Auto-sync Scheduler started (daily 04:00 IST)")
# =================================================================

# ============================================================================
# SHEET CONSOLE BLUEPRINT REGISTRATION
# ============================================================================

from sheet_console_routes import sheet_console_bp, init_sheet_console_config, init_sc_autosync_scheduler

# Initialize with same config as omnichannel console
init_sheet_console_config(DB_CONFIG, STORES_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register blueprint
app.register_blueprint(sheet_console_bp)

print("✅ Sheet Console Blueprint registered successfully")

# START SHEET CONSOLE DAILY 6 AM AUTO-SYNC
init_sc_autosync_scheduler()
print("✅ Sheet Console Auto-sync Scheduler started (daily 06:00 IST)")
# =================================================================

# ============================================================================
# CHECK ORDERS BLUEPRINT
# ============================================================================

from check_orders import check_orders_bp, init_check_orders_config

# Initialize the check_orders module with configurations
init_check_orders_config(DB_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register the blueprint
app.register_blueprint(check_orders_bp, url_prefix='/check_orders')


# ============================================================================
# CRM SYNC BLUEPRINT
# ============================================================================

from crm_sync import crm_sync_bp, init_crm_sync_config

# Initialize the CRM sync module with configurations
init_crm_sync_config(DB_CONFIG, SERVICE_ACCOUNT_FILE, SCOPES, db_pool=DB_POOL)

# Register the blueprint
app.register_blueprint(crm_sync_bp, url_prefix='/crm')

print("✅ CRM Sync Blueprint registered successfully")

from crm_trial import crm_trial_bp
app.register_blueprint(crm_trial_bp)

from forecast import forecast_bp, init_forecast_config
# Initialize and register forecast blueprint
init_forecast_config(DB_CONFIG, db_pool=DB_POOL)
app.register_blueprint(forecast_bp, url_prefix='/forecast')

# Payment Pending Blueprint
from payment_pending_routes import payment_pending_bp
app.register_blueprint(payment_pending_bp)
print("Payment Pending Blueprint registered successfully")

# ============================================================================
# AUTO-SYNC CONFIGURATION - 15 MINUTE BATCHES
# ============================================================================

# Support Analytics Blueprint
from support_analytics_routes import analytics_bp
app.register_blueprint(analytics_bp)
print("[OK] Support Analytics Blueprint registered successfully")


# ============================================================================
# AUTO-SYNC FUNCTIONS
# ============================================================================
from apscheduler.schedulers.background import BackgroundScheduler
from export_console_routes import autosync_google_sheets


# ============================================================================
# SETTINGS BLUEPRINT REGISTRATION
# ============================================================================
from settings_routes import settings_bp, init_settings_tables
app.register_blueprint(settings_bp)
print("[OK] Settings Blueprint registered successfully")

# ============================================================================
# ============================================================================
# USER ACTIVITY BLUEPRINT REGISTRATION
# ============================================================================
from user_activity_routes import user_activity_bp, init_activity_tables
app.register_blueprint(user_activity_bp)
app.config['get_db'] = get_db_safe  # ensure get_db is set before init
with app.app_context():
    init_activity_tables()
print("[OK] User Activity Blueprint registered successfully")

# ============================================================================
# SUPPORT BLUEPRINT REGISTRATION
# ============================================================================
from support_routes import support_bp, init_support_config
app.register_blueprint(support_bp)
init_support_config(DB_CONFIG, db_pool=DB_POOL)
print("[OK] Support Blueprint registered successfully")

# ============================================================================
# NOTIFICATION BLUEPRINT REGISTRATION
# ============================================================================
from notification_routes import notification_bp
app.register_blueprint(notification_bp)
print("[OK] Notification Blueprint registered successfully")

# ============================================================================
# AI REPORT BLUEPRINT REGISTRATION
# ============================================================================
from ai_report_routes import ai_report_bp
app.register_blueprint(ai_report_bp)
print("[OK] AI Report Blueprint registered successfully")

# ============================================================================
# FMS LEADS BLUEPRINT REGISTRATION
# ============================================================================
from fms_leads_routes import fms_leads_bp, init_fms_autosync
app.register_blueprint(fms_leads_bp)
print("[OK] FMS Leads Blueprint registered successfully")

# Register FMS 12:30 AM auto-sync on the existing scheduler
try:
    from export_console_routes import _scheduler
    if _scheduler and _scheduler.running:
        init_fms_autosync(_scheduler, DB_POOL)
except Exception as _e:
    print(f"[FMS Auto Sync] Could not register scheduler job: {_e}")

def get_db():
    """Get database connection - NOW USING POOL WITH SAFETY"""
    return get_db_safe()  # Calls the SAFE pooled version



def get_google_service():
    """Get Google Sheets service using Service Account - for export functionality"""
    try:
        if not os.path.exists(SERVICE_ACCOUNT_FILE):
            return None, f"Service account file '{SERVICE_ACCOUNT_FILE}' not found"
        
        creds = Credentials.from_service_account_file(
            SERVICE_ACCOUNT_FILE, 
            scopes=SCOPES
        )
        
        service = build('sheets', 'v4', credentials=creds, 
                       cache_discovery=False)
        
        return service, None
        
    except Exception as e:
        return None, f"Google service error: {str(e)}"

def safe_json_response(func):
    """Decorator to ensure all responses are valid JSON"""
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f"Error in {func.__name__}: {str(e)}")
            print(traceback.format_exc())
            return jsonify({
                'success': False,
                'error': str(e),
                'function': func.__name__
            }), 500
    wrapper.__name__ = func.__name__
    return wrapper

# ============================================================================
# AUTO-SYNC API ROUTES
# ============================================================================




@app.route('/')
def index():
    """Root redirect - login check"""
    if 'user_id' in session:
        role = session.get('role', '')
        if role == 'crm':
            return redirect('/asp-app/sc-leads')
        elif role == 'crm_manager':
            return redirect('/asp-app')
        return redirect('/order-management')
    else:
        # User not logged in, redirect to login page
        return redirect('/auth/login')

@app.route('/store/<store_name>')
def store_page(store_name):
    """Store management page"""
    from sync_and_bulk_routes import STORES_CONFIG
    
    if store_name not in STORES_CONFIG:
        flash('Invalid store', 'error')
        return redirect(url_for('index'))
    
    if not STORES_CONFIG[store_name]['sheet_id']:
        flash(f'Sheet ID not configured for {store_name} store. Please update in sync_and_bulk_routes.py', 'warning')
    
    return render_template('store.html', store=store_name, config=STORES_CONFIG[store_name])

# Export functionality (KEEP - needed for reports)
EXPORT_CONFIG = {
    'sheet_id': '',
    'tab_name': 'Orders',
    'filters': {},
    'schedule_type': 'interval',
    'interval_minutes': 20,
    'daily_time': '21:00',
    'auto_enabled': False
}
export_scheduler_thread = None
export_scheduler_event = Event()


def export_data_to_google_sheet(filters):
    """Export filtered data to Google Sheet"""
    from export_console_routes import fetch_data_with_filters, export_data_to_sheets
    from sync_and_bulk_routes import STORES_CONFIG as _stores
    selected_stores = filters.get('stores', list(_stores.keys()))
    data, error = fetch_data_with_filters(selected_stores, filters)
    if error:
        return {'success': False, 'error': error}
    success, message = export_data_to_sheets(
        data,
        EXPORT_CONFIG.get('sheet_id', ''),
        EXPORT_CONFIG.get('tab_name', 'Orders')
    )
    return {'success': success, 'message': message}


def export_scheduler_monitor():
    """Periodically export data to Google Sheets while scheduler is active"""
    while True:
        interval = EXPORT_CONFIG.get('interval_minutes', 20) * 60
        if export_scheduler_event.wait(timeout=interval):
            break  # Event was set — stop
        export_data_to_google_sheet(EXPORT_CONFIG.get('filters', {}))


# NOTE: /console route is defined in export_console_routes.py with proper role-based access control
# It redirects viewers/staff with a flash message to order-management page



    
@app.route('/auto-sync/status')
@console_access_required
@safe_json_response
def get_auto_sync_status():
    """Get auto-sync status for console display - delegates to APScheduler"""
    try:
        from export_console_routes import _scheduler, _scheduler_initialized
        
        return jsonify({
            'success': True,
            'auto_sync_enabled': _scheduler_initialized,
            'is_syncing': False,  # APScheduler handles this internally
            'interval_minutes': 20,
            'last_sync': None  # Can be enhanced if needed
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/auto-sync/toggle', methods=['POST'])
@console_access_required
@safe_json_response
def toggle_auto_sync():
    """Toggle auto-sync - delegates to APScheduler start/stop"""
    try:
        data = request.get_json() or {}
        enable = data.get('enable', True)
        
        from export_console_routes import init_autosync_scheduler, stop_autosync_scheduler
        
        if enable:
            init_autosync_scheduler()
            return jsonify({
                'success': True,
                'auto_sync_enabled': True,
                'message': 'Auto-sync enabled'
            })
        else:
            stop_autosync_scheduler()
            return jsonify({
                'success': True,
                'auto_sync_enabled': False,
                'message': 'Auto-sync disabled'
            })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/test/google-auth-legacy')  # Changed name
@login_required
@safe_json_response
def test_google_auth_legacy():  # Changed function name
    """Test Google Sheets authentication - Legacy route"""
    service, error = get_google_service()
    if not service:
        return jsonify({'success': False, 'error': error})
    
    return jsonify({
        'success': True, 
        'message': 'Google Sheets authenticated successfully',
        'service_account': 'kalki-399@eminent-wares-454211-g4.iam.gserviceaccount.com'
    })

@app.route('/export-console/test-google-sheets', methods=['POST'])
@login_required  
@safe_json_response
def test_export_sheet_legacy():
    """Legacy route redirect to new blueprint route"""
    from export_console_routes import test_export_sheet
    return test_export_sheet()


@app.route('/export/filter-options')
@safe_json_response
def get_filter_options():
    """Get distinct values for filter dropdowns"""
    try:
        from sync_and_bulk_routes import STORES_CONFIG
        
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor()
        filter_options = {}
        
        stores = list(STORES_CONFIG.keys())
        filter_options['stores'] = [{'value': store, 'label': store.title()} for store in stores]
        
        distinct_fields = ['status', 'spoc_status', 'sale_category', 'category', 'division']
        
        for field in distinct_fields:
            values = set()
            for store in stores:
                try:
                    query = f"SELECT DISTINCT {field} FROM {store} WHERE {field} IS NOT NULL AND {field} != ''"
                    cursor.execute(query)
                    results = cursor.fetchall()
                    for result in results:
                        if result[0] and str(result[0]).strip():
                            values.add(str(result[0]).strip())
                except Exception as e:
                    print(f"Error getting {field} values from {store}: {e}")
                    continue
            
            filter_options[field] = [
                {'value': val, 'label': val} 
                for val in sorted(values) if val
            ]
        
        # Get date range for regular date field
        min_date = None
        max_date = None
        
        for store in stores:
            try:
                query = f"SELECT MIN(date), MAX(date) FROM {store} WHERE date IS NOT NULL"
                cursor.execute(query)
                result = cursor.fetchone()
                
                if result and len(result) >= 2:
                    store_min = result[0]
                    store_max = result[1]
                    
                    if store_min:
                        if isinstance(store_min, datetime):
                            store_min = store_min.date()
                        elif isinstance(store_min, str):
                            try:
                                store_min = datetime.strptime(store_min, '%Y-%m-%d').date()
                            except:
                                continue
                        
                        if min_date is None or (isinstance(store_min, date) and store_min < min_date):
                            min_date = store_min
                    
                    if store_max:
                        if isinstance(store_max, datetime):
                            store_max = store_max.date()
                        elif isinstance(store_max, str):
                            try:
                                store_max = datetime.strptime(store_max, '%Y-%m-%d').date()
                            except:
                                continue
                        
                        if max_date is None or (isinstance(store_max, date) and store_max > max_date):
                            max_date = store_max
                        
            except Exception as e:
                print(f"Error getting date range from {store}: {e}")
                continue
        
        # Get shipped date range for ship_date field
        ship_min_date = None
        ship_max_date = None
        
        for store in stores:
            try:
                query = f"SELECT MIN(ship_date), MAX(ship_date) FROM {store} WHERE ship_date IS NOT NULL"
                cursor.execute(query)
                result = cursor.fetchone()
                
                if result and len(result) >= 2:
                    store_min = result[0]
                    store_max = result[1]
                    
                    if store_min:
                        if isinstance(store_min, datetime):
                            store_min = store_min.date()
                        elif isinstance(store_min, str):
                            try:
                                store_min = datetime.strptime(store_min, '%Y-%m-%d').date()
                            except:
                                continue
                        
                        if ship_min_date is None or (isinstance(store_min, date) and store_min < ship_min_date):
                            ship_min_date = store_min
                    
                    if store_max:
                        if isinstance(store_max, datetime):
                            store_max = store_max.date()
                        elif isinstance(store_max, str):
                            try:
                                store_max = datetime.strptime(store_max, '%Y-%m-%d').date()
                            except:
                                continue
                        
                        if ship_max_date is None or (isinstance(store_max, date) and store_max > ship_max_date):
                            ship_max_date = store_max
                        
            except Exception as e:
                print(f"Error getting ship_date range from {store}: {e}")
                continue
        
        filter_options['date_range'] = {
            'min': min_date.strftime('%Y-%m-%d') if min_date and hasattr(min_date, 'strftime') else None,
            'max': max_date.strftime('%Y-%m-%d') if max_date and hasattr(max_date, 'strftime') else None
        }
        
        filter_options['ship_date_range'] = {
            'min': ship_min_date.strftime('%Y-%m-%d') if ship_min_date and hasattr(ship_min_date, 'strftime') else None,
            'max': ship_max_date.strftime('%Y-%m-%d') if ship_max_date and hasattr(ship_max_date, 'strftime') else None
        }
        
        db.close()
        return jsonify({
            'success': True,
            'filter_options': filter_options
        })
        
    except Exception as e:
        print(f"Error getting filter options: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/export/csv', methods=['POST'])
@safe_json_response
def export_csv():
    """Export filtered data to CSV"""
    try:
        from sync_and_bulk_routes import STORES_CONFIG
        
        filters = request.get_json() or {}
        
        selected_stores = filters.get('stores', [])
        if not selected_stores:
            selected_stores = list(STORES_CONFIG.keys())
            
        date_from = filters.get('date_from')
        date_to = filters.get('date_to')
        ship_date_from = filters.get('ship_date_from')
        ship_date_to = filters.get('ship_date_to')
        status_values = filters.get('status', [])
        spoc_status_values = filters.get('spoc_status', [])
        sale_category_values = filters.get('sale_category', [])
        category_values = filters.get('category', [])
        division_values = filters.get('division', [])
        
        selected_stores = [store for store in selected_stores if store in STORES_CONFIG]
        if not selected_stores:
            selected_stores = list(STORES_CONFIG.keys())
        
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        all_data = []
        
        for store in selected_stores:
            try:
                query = f"SELECT * FROM {store} WHERE 1=1"
                params = []
                
                if date_from:
                    query += " AND date >= %s"
                    params.append(date_from)
                if date_to:
                    query += " AND date <= %s"
                    params.append(date_to)
                
                if ship_date_from:
                    query += " AND ship_date >= %s"
                    params.append(ship_date_from)
                if ship_date_to:
                    query += " AND ship_date <= %s"
                    params.append(ship_date_to)
                
                if status_values:
                    placeholders = ','.join(['%s'] * len(status_values))
                    query += f" AND status IN ({placeholders})"
                    params.extend(status_values)
                
                if spoc_status_values:
                    placeholders = ','.join(['%s'] * len(spoc_status_values))
                    query += f" AND spoc_status IN ({placeholders})"
                    params.extend(spoc_status_values)
                
                if sale_category_values:
                    placeholders = ','.join(['%s'] * len(sale_category_values))
                    query += f" AND sale_category IN ({placeholders})"
                    params.extend(sale_category_values)
                
                if category_values:
                    placeholders = ','.join(['%s'] * len(category_values))
                    query += f" AND category IN ({placeholders})"
                    params.extend(category_values)
                
                if division_values:
                    placeholders = ','.join(['%s'] * len(division_values))
                    query += f" AND division IN ({placeholders})"
                    params.extend(division_values)
                
                query += " ORDER BY date DESC"
                
                cursor.execute(query, params)
                store_data = cursor.fetchall()
                
                for row in store_data:
                    if not row.get('store'):
                        row['store'] = store
                
                all_data.extend(store_data)
                
            except Exception as e:
                print(f"Error querying {store}: {e}")
                continue
        
        db.close()
        
        if not all_data:
            return jsonify({'error': 'No data found with the applied filters'}), 404
        
        # Create CSV content
        output = io.StringIO()
        if all_data:
            fieldnames = list(all_data[0].keys())
            writer = csv.DictWriter(output, fieldnames=fieldnames)
            
            writer.writeheader()
            
            for row in all_data:
                clean_row = {}
                for key, value in row.items():
                    if value is None:
                        clean_row[key] = ''
                    elif isinstance(value, (date, datetime)):
                        if isinstance(value, datetime):
                            clean_row[key] = value.strftime('%Y-%m-%d %H:%M:%S')
                        else:
                            clean_row[key] = value.strftime('%Y-%m-%d')
                    else:
                        clean_row[key] = str(value)
                writer.writerow(clean_row)
        
        csv_content = output.getvalue()
        output.close()
        
        filename_parts = ['kalki_export']
        if len(selected_stores) == 1:
            filename_parts.append(selected_stores[0])
        elif len(selected_stores) < len(STORES_CONFIG):
            filename_parts.append(f"{len(selected_stores)}stores")
        else:
            filename_parts.append("all_stores")
        
        if date_from or date_to:
            if date_from and date_to:
                filename_parts.append(f"{date_from}_to_{date_to}")
            elif date_from:
                filename_parts.append(f"from_{date_from}")
            elif date_to:
                filename_parts.append(f"until_{date_to}")
        
        if ship_date_from or ship_date_to:
            if ship_date_from and ship_date_to:
                filename_parts.append(f"shipped_{ship_date_from}_to_{ship_date_to}")
            elif ship_date_from:
                filename_parts.append(f"shipped_from_{ship_date_from}")
            elif ship_date_to:
                filename_parts.append(f"shipped_until_{ship_date_to}")
        
        filename = '_'.join(filename_parts) + '.csv'
        
        response = make_response(csv_content)
        response.headers['Content-Type'] = 'text/csv'
        response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response
        
    except Exception as e:
        print(f"CSV export error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/export/google-sheets', methods=['POST'])
@safe_json_response
def export_google_sheets():
    """Export data to Google Sheets manually"""
    try:
        filters = request.get_json() or {}
        result = export_data_to_google_sheet(filters)
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/export/config', methods=['GET', 'POST'])
@safe_json_response
def export_config():
    """Get or update export configuration"""
    global EXPORT_CONFIG, export_scheduler_thread
    
    if request.method == 'GET':
        return jsonify({
            'success': True,
            'config': EXPORT_CONFIG
        })
    
    elif request.method == 'POST':
        try:
            new_config = request.get_json() or {}
            
            if 'sheet_id' in new_config:
                EXPORT_CONFIG['sheet_id'] = new_config['sheet_id']
            if 'tab_name' in new_config:
                EXPORT_CONFIG['tab_name'] = new_config['tab_name']
            if 'filters' in new_config:
                EXPORT_CONFIG['filters'].update(new_config['filters'])
            if 'schedule_type' in new_config:
                EXPORT_CONFIG['schedule_type'] = new_config['schedule_type']
            if 'interval_minutes' in new_config:
                EXPORT_CONFIG['interval_minutes'] = int(new_config['interval_minutes'])
            if 'daily_time' in new_config:
                EXPORT_CONFIG['daily_time'] = new_config['daily_time']
            
            if 'auto_enabled' in new_config:
                old_enabled = EXPORT_CONFIG['auto_enabled']
                EXPORT_CONFIG['auto_enabled'] = new_config['auto_enabled']
                
                if EXPORT_CONFIG['auto_enabled'] and not old_enabled:
                    if export_scheduler_thread is None or not export_scheduler_thread.is_alive():
                        export_scheduler_event.clear()
                        export_scheduler_thread = threading.Thread(target=export_scheduler_monitor, daemon=True)
                        export_scheduler_thread.start()
                        print("[EXPORT] Scheduler ENABLED")
                elif not EXPORT_CONFIG['auto_enabled'] and old_enabled:
                    export_scheduler_event.set()
                    print("[EXPORT] Scheduler DISABLED")
            
            return jsonify({
                'success': True,
                'config': EXPORT_CONFIG,
                'message': 'Configuration updated successfully'
            })
            
        except Exception as e:
            return jsonify({'error': str(e)}), 500

@app.route('/export/test-sheet', methods=['POST'])
@safe_json_response
def test_export_sheet():
    """Test Google Sheets connection and write access"""
    try:
        data = request.get_json() or {}
        sheet_id = data.get('sheet_id', EXPORT_CONFIG['sheet_id'])
        tab_name = data.get('tab_name', EXPORT_CONFIG['tab_name'])
        
        service, error = get_google_service()
        if not service:
            return jsonify({'error': f'Google Sheets connection failed: {error}'})
        
        try:
            result = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
            sheet_title = result.get('properties', {}).get('title', 'Unknown')
            
            test_data = [['Test', 'Connection', datetime.now().strftime('%Y-%m-%d %H:%M:%S')]]
            test_range = f'{tab_name}!A1:C1'
            
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=test_range,
                valueInputOption='RAW',
                body={'values': test_data}
            ).execute()
            
            return jsonify({
                'success': True,
                'message': f'Successfully connected to sheet: {sheet_title}',
                'sheet_title': sheet_title,
                'sheet_id': sheet_id,
                'tab_name': tab_name
            })
            
        except HttpError as e:
            if e.resp.status == 403:
                return jsonify({'error': 'Access denied. Please share the sheet with the service account email.'})
            elif e.resp.status == 404:
                return jsonify({'error': 'Sheet not found. Please check the sheet ID.'})
            else:
                return jsonify({'error': f'Google Sheets API error: {str(e)}'})
                
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/export/toggle-auto', methods=['POST'])
@safe_json_response
def toggle_auto_export():
    """Toggle automatic export on/off"""
    global export_scheduler_thread
    
    try:
        data = request.get_json() or {}
        enable = data.get('enable', not EXPORT_CONFIG['auto_enabled'])
        
        old_enabled = EXPORT_CONFIG['auto_enabled']
        EXPORT_CONFIG['auto_enabled'] = bool(enable)
        
        if EXPORT_CONFIG['auto_enabled'] and not old_enabled:
            # Start the scheduler
            if export_scheduler_thread is None or not export_scheduler_thread.is_alive():
                export_scheduler_event.clear()
                export_scheduler_thread = threading.Thread(target=export_scheduler_monitor, daemon=True)
                export_scheduler_thread.start()
                print("[EXPORT] Automatic export ENABLED")
        elif not EXPORT_CONFIG['auto_enabled'] and old_enabled:
            # Stop the scheduler
            export_scheduler_event.set()
            print("[EXPORT] Automatic export DISABLED")
        
        return jsonify({
            'success': True,
            'auto_enabled': EXPORT_CONFIG['auto_enabled'],
            'message': f'Automatic export {"enabled" if EXPORT_CONFIG["auto_enabled"] else "disabled"}'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/test/database')
@safe_json_response
def test_database():
    """Test database connection"""
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Could not connect to database'})
    
    try:
        cursor = db.cursor()
        cursor.execute("SELECT 1")
        cursor.execute("SHOW TABLES")
        tables = [table[0] for table in cursor.fetchall()]
        db.close()
        
        return jsonify({
            'success': True, 
            'message': 'Database connected successfully',
            'available_tables': tables,
            'kalki_tables': [table for table in tables if any(store in table for store in ['santacruz', 'delhi', 'pitampura', 'ahmedabad', 'surat', 'hyderabad', 'bangalore', 'indore', 'ludhiana','chennai', 'chhatarpur'])]
        })
    except Exception as e:
        return jsonify({'success': False, 'error': f'Database query failed: {str(e)}'})

@app.route('/test/google-auth')
@safe_json_response
def test_google_auth():
    """Test Google Sheets authentication"""
    service, error = get_google_service()
    if not service:
        return jsonify({'success': False, 'error': error})
    
    return jsonify({
        'success': True, 
        'message': 'Google Sheets authenticated successfully',
        'service_account': 'kalki-399@eminent-wares-454211-g4.iam.gserviceaccount.com'
    })

@app.route('/order-entry')
@login_required
def order_entry():
    """Order entry page with embedded Google Sheets"""
    user_store = session.get('store')
    
    if user_store == 'all':
        from sync_and_bulk_routes import STORES_CONFIG
        available_stores = list(STORES_CONFIG.keys())
        user_store = request.args.get('store', available_stores[0])
    
    return render_template('order_entry.html', 
                         store=user_store,
                         user_name=session.get('name'),
                         user_role=session.get('role'))

@app.route('/dashboard')
@login_required
def dashboard():
    """Dashboard page with store selection for admin"""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')
    
    from sync_and_bulk_routes import STORES_CONFIG
    
    # Define store mapping
    STORES = {
        'santacruz': 'Santacruz',
        'ahmedabad': 'Ahmedabad',
        'surat': 'Surat',
        'indore': 'Indore',
        'delhi': 'Delhi',
        'pitampura': 'Pitampura',
        'hyderabad': 'Hyderabad',
        'bangalore': 'Bangalore',
        'kalaghoda': 'Kalaghoda',
        'ludhiana': 'Ludhiana',
        'chennai': 'Chennai',
        'chhatarpur': 'Chhatarpur'
    }
    
    # Determine available stores and selected store
    if user_store == 'all':
        # Admin can see all stores - add "All Stores" option
        available_stores = {'all': 'All Stores'}
        available_stores.update(STORES)
        # Default to "all" for admin
        selected_store = request.args.get('store', 'all')
        # Validate selected store
        if selected_store not in available_stores:
            selected_store = 'all'
        accessible_stores = list(STORES_CONFIG.keys())
    else:
        # Regular user can only see their store
        available_stores = {user_store: STORES.get(user_store, user_store.title())}
        selected_store = user_store
        accessible_stores = [user_store]
    
    # Default date range last 30 days
    from datetime import timedelta
    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
    
    # Get store stats
    store_stats = {}
    try:
        db = get_db()
        if db:
            cursor = db.cursor(dictionary=True)
            
            for store in accessible_stores:
                try:
                    cursor.execute(f"SELECT COUNT(*) as total FROM `{store}`")
                    total_result = cursor.fetchone()
                    total_orders = total_result['total'] if total_result else 0
                    
                    cursor.execute(f"SELECT COUNT(*) as today FROM `{store}` WHERE DATE(date) = CURDATE()")
                    today_result = cursor.fetchone()
                    today_orders = today_result['today'] if today_result else 0
                    
                    cursor.execute(f"""
                        SELECT COUNT(*) as pending FROM `{store}` 
                        WHERE LOWER(COALESCE(status, '')) NOT IN ('delivered', 'shipped') 
                        AND date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
                    """)
                    pending_result = cursor.fetchone()
                    pending_orders = pending_result['pending'] if pending_result else 0
                    
                    store_stats[store] = {
                        'total': total_orders,
                        'today': today_orders,
                        'pending': pending_orders,
                        'configured': bool(STORES_CONFIG[store]['sheet_id'])
                    }
                except Exception as e:
                    print(f"Error getting stats for {store}: {e}")
                    store_stats[store] = {
                        'total': 0,
                        'today': 0,
                        'pending': 0,
                        'configured': bool(STORES_CONFIG[store]['sheet_id'])
                    }
            
            db.close()
    except Exception as e:
        print(f"Database error in dashboard: {e}")
        store_stats = {store: {'total': 0, 'today': 0, 'pending': 0, 'configured': False} 
                      for store in accessible_stores}
    
    return render_template('dashboard.html',
                         default_start=start_date,
                         default_end=end_date,
                         user_store=user_store,
                         user_role=user_role,
                         user_name=user_name,
                         available_stores=available_stores,
                         selected_store=selected_store,
                         is_admin=(user_store == 'all'),
                         accessible_stores=accessible_stores,
                         store_stats=store_stats)


@app.route('/order-management')
@login_required
def order_management():
    """Order management page"""
    user_store = session.get('store')
    
    from sync_and_bulk_routes import STORES_CONFIG
    
    if user_store == 'all':
        available_stores = list(STORES_CONFIG.keys())
        selected_store = request.args.get('store', available_stores[0])
    else:
        available_stores = [user_store]
        selected_store = user_store
    
    try:
        db = get_db()
        if db:
            cursor = db.cursor(dictionary=True)
            
            page = request.args.get('page', 1, type=int)
            per_page = 50
            offset = (page - 1) * per_page
            
            cursor.execute(f"""
                SELECT * FROM {selected_store} 
                ORDER BY date DESC, id DESC 
                LIMIT %s OFFSET %s
            """, (per_page, offset))
            
            orders = cursor.fetchall()
            
            cursor.execute(f"SELECT COUNT(*) as total FROM {selected_store}")
            total_result = cursor.fetchone()
            total_orders = total_result['total'] if total_result else 0
            
            db.close()
            
            has_prev = page > 1
            has_next = offset + per_page < total_orders
            prev_num = page - 1 if has_prev else None
            next_num = page + 1 if has_next else None
            
    except Exception as e:
        print(f"Error loading orders: {e}")
        orders = []
        total_orders = 0
        has_prev = has_next = False
        prev_num = next_num = None
    
    return render_template('order_management.html',
                         selected_store=selected_store,
                         available_stores=available_stores,
                         orders=orders,
                         total_orders=total_orders,
                         page=page,
                         has_prev=has_prev,
                         has_next=has_next,
                         prev_num=prev_num,
                         next_num=next_num)

@app.route('/reports')
@login_required
def reports():
    """Reports page"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    if user_role not in ['admin', 'manager']:
        flash('Access denied. Manager or Admin role required.', 'error')
        return redirect(url_for('dashboard'))
    
    return render_template('reports.html',
                         user_store=user_store,
                         user_role=user_role)

@app.route('/settings')
@login_required
def settings():
    """User settings page"""
    return render_template('settings.html')

@app.route('/api/user-session')
@login_required
@safe_json_response
def get_user_session():
    """Get current user session data"""
    return jsonify({
        'success': True,
        'user': {
            'name': session.get('name'),
            'email': session.get('email'),
            'role': session.get('role'),
            'store': session.get('store')
        }
    })

@app.route('/api/sheet-config/<store>')
@login_required
@safe_json_response
def get_sheet_config(store):
    """Get Google Sheet configuration for a store"""
    user_store = session.get('store')
    
    if user_store != 'all' and user_store != store:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    from sync_and_bulk_routes import STORES_CONFIG
    
    if store not in STORES_CONFIG:
        return jsonify({'error': 'Invalid store'}), 400
    
    if not STORES_CONFIG[store]['sheet_id']:
        return jsonify({'error': 'Sheet not configured for this store'}), 404
    
    return jsonify({
        'success': True,
        'store': store,
        'sheet_id': STORES_CONFIG[store]['sheet_id'],
        'sheet_url': f"https://docs.google.com/spreadsheets/d/{STORES_CONFIG[store]['sheet_id']}"
    })

@app.route('/api/stats/<store>')
@login_required
@safe_json_response
def get_store_stats(store):
    """Get statistics for a store"""
    user_store = session.get('store')
    
    if user_store != 'all' and user_store != store:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    from sync_and_bulk_routes import STORES_CONFIG
    
    if store not in STORES_CONFIG:
        return jsonify({'error': 'Invalid store'}), 400
    
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        stats = {}
        
        cursor.execute(f"SELECT COUNT(*) as total FROM {store}")
        result = cursor.fetchone()
        stats['total'] = result['total'] if result else 0
        
        cursor.execute(f"""
            SELECT COUNT(*) as synced_today FROM {store} 
            WHERE DATE(date) = CURDATE()
        """)
        result = cursor.fetchone()
        stats['synced_today'] = result['synced_today'] if result else 0
        
        cursor.execute(f"""
            SELECT COUNT(*) as pending FROM {store} 
            WHERE LOWER(COALESCE(status, '')) NOT IN ('delivered', 'shipped')
            AND date >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
        """)
        result = cursor.fetchone()
        stats['pending'] = result['pending'] if result else 0
        
        cursor.execute(f"""
            SELECT COUNT(*) as this_month FROM {store} 
            WHERE MONTH(date) = MONTH(CURDATE()) AND YEAR(date) = YEAR(CURDATE())
        """)
        result = cursor.fetchone()
        stats['this_month'] = result['this_month'] if result else 0
        
        db.close()
        
        return jsonify({
            'success': True,
            'stats': stats,
            'store': store
        })
        
    except Exception as e:
        print(f"Error getting stats for {store}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/sync-status/<store>')
@login_required
@safe_json_response
def get_sync_status(store):
    """Get sync status for a store"""
    user_store = session.get('store')
    
    if user_store != 'all' and user_store != store:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    from sync_and_bulk_routes import STORES_CONFIG
    
    if store not in STORES_CONFIG:
        return jsonify({'error': 'Invalid store'}), 400
    
    try:
        service, error = get_google_service()
        if not service:
            return jsonify({
                'success': False,
                'status': 'offline',
                'message': f'Google Sheets connection failed: {error}'
            })
        
        sheet_id = STORES_CONFIG[store]['sheet_id']
        if not sheet_id:
            return jsonify({
                'success': False,
                'status': 'offline',
                'message': 'Sheet not configured'
            })
        
        result = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        sheet_title = result.get('properties', {}).get('title', 'Unknown')
        
        return jsonify({
            'success': True,
            'status': 'online',
            'message': f'Connected to {sheet_title}',
            'sheet_title': sheet_title
        })
        
    except Exception as e:
        print(f"Error checking sync status for {store}: {e}")
        return jsonify({
            'success': False,
            'status': 'offline',
            'message': f'Connection error: {str(e)}'
        })
# ============== DASHBOARD API ROUTES (Add these to app.py) ==============

@app.route('/dashboard/api/kpi_summary')
@login_required
def dashboard_api_kpi_summary():
    """Get KPI summary data"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        total_orders = 0
        total_revenue = 0
        total_walkins = 0
        total_converted = 0
        
        for table in store_tables:
            # Total orders
            cursor.execute(f"SELECT COUNT(*) AS cnt FROM `{table}` WHERE date BETWEEN %s AND %s", (start_date, end_date))
            total_orders += cursor.fetchone()['cnt']
            
            # Total revenue
            cursor.execute(f"SELECT COALESCE(SUM(final_amount), 0) AS rev FROM `{table}` WHERE date BETWEEN %s AND %s AND final_amount IS NOT NULL", (start_date, end_date))
            total_revenue += cursor.fetchone()['rev']
            
            # Walk-ins: count unique client_number per day
            cursor.execute(f"""
                SELECT COUNT(DISTINCT client_number) AS walkins 
                FROM `{table}` 
                WHERE date BETWEEN %s AND %s 
                AND client_number IS NOT NULL 
                AND client_number != ''
            """, (start_date, end_date))
            walkins_result = cursor.fetchone()
            total_walkins += walkins_result['walkins'] if walkins_result else 0
            
            # Converted: spoc_status NOT 'More Client' (case-insensitive)
            cursor.execute(f"""
                SELECT COUNT(DISTINCT client_number) AS converted 
                FROM `{table}` 
                WHERE date BETWEEN %s AND %s 
                AND client_number IS NOT NULL 
                AND client_number != ''
                AND (spoc_status IS NULL OR LOWER(spoc_status) != 'more client')
            """, (start_date, end_date))
            converted_result = cursor.fetchone()
            total_converted += converted_result['converted'] if converted_result else 0

        cursor.close()
        db.close()

        # Calculate conversion rate
        conversion_rate = (total_converted / total_walkins * 100) if total_walkins > 0 else 0

        return jsonify({
            'total_orders': total_orders,
            'total_revenue': float(total_revenue) if total_revenue else 0,
            'conversion_rate': round(conversion_rate, 2),
            'date_range': {'start': start_date, 'end': end_date}
        })
    except Exception as e:
        print(f"KPI Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500



@app.route('/dashboard/api/spoc_status_distribution')
@login_required
def dashboard_api_spoc_status():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        aggregated_data = {}
        for table in store_tables:
            cursor.execute(f"""
                SELECT CASE WHEN spoc_status IS NULL OR spoc_status = '' THEN 'Unknown' ELSE spoc_status END AS spoc_status, COUNT(*) AS count
                FROM `{table}` WHERE date BETWEEN %s AND %s GROUP BY spoc_status
            """, (start_date, end_date))
            for row in cursor.fetchall():
                status = row['spoc_status']
                aggregated_data[status] = aggregated_data.get(status, 0) + row['count']

        cursor.close()
        db.close()
        data = [{'spoc_status': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)
        return jsonify(data)
    except Exception as e:
        print(f"SPOC Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/dashboard/api/sale_category_distribution')
@login_required
def dashboard_api_sale_category():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        aggregated_data = {}
        for table in store_tables:
            cursor.execute(f"""
                SELECT CASE WHEN sale_category IS NULL OR sale_category = '' THEN 'Unknown' ELSE sale_category END AS sale_category, COUNT(*) AS count
                FROM `{table}` WHERE date BETWEEN %s AND %s GROUP BY sale_category
            """, (start_date, end_date))
            for row in cursor.fetchall():
                cat = row['sale_category']
                aggregated_data[cat] = aggregated_data.get(cat, 0) + row['count']

        cursor.close()
        db.close()
        data = [{'sale_category': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)
        return jsonify(data)
    except Exception as e:
        print(f"Category Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/dashboard/api/status_distribution')
@login_required
def dashboard_api_status():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        aggregated_data = {}
        for table in store_tables:
            cursor.execute(f"""
                SELECT CASE WHEN status IS NULL OR status = '' THEN 'Unknown' ELSE status END AS status, COUNT(*) AS count
                FROM `{table}` WHERE date BETWEEN %s AND %s GROUP BY status
            """, (start_date, end_date))
            for row in cursor.fetchall():
                st = row['status']
                aggregated_data[st] = aggregated_data.get(st, 0) + row['count']

        cursor.close()
        db.close()
        data = [{'status': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)
        return jsonify(data)
    except Exception as e:
        print(f"Status Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/dashboard/api/source_distribution')
@login_required
def dashboard_api_source():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        aggregated_data = {}
        for table in store_tables:
            cursor.execute(f"""
                SELECT CASE WHEN source IS NULL OR source = '' THEN 'Unknown' ELSE source END AS source, COUNT(*) AS count
                FROM `{table}` WHERE date BETWEEN %s AND %s GROUP BY source
            """, (start_date, end_date))
            for row in cursor.fetchall():
                src = row['source']
                aggregated_data[src] = aggregated_data.get(src, 0) + row['count']

        cursor.close()
        db.close()
        data = [{'source': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)
        return jsonify(data)
    except Exception as e:
        print(f"Source Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/dashboard/api/order_trends')
@login_required
def dashboard_api_trends():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        aggregated_data = {}
        for table in store_tables:
            cursor.execute(f"""
                SELECT DATE(date) AS order_date, COUNT(*) AS orders
                FROM `{table}` WHERE date BETWEEN %s AND %s GROUP BY order_date
            """, (start_date, end_date))
            for row in cursor.fetchall():
                date_str = row['order_date'].strftime('%Y-%m-%d') if row['order_date'] else None
                if date_str:
                    aggregated_data[date_str] = aggregated_data.get(date_str, 0) + row['orders']

        cursor.close()
        db.close()
        data = [{'order_date': k, 'orders': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['order_date'])
        return jsonify(data)
    except Exception as e:
        print(f"Trends Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/dashboard/api/staff_performance')
@login_required
def dashboard_api_staff():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        # Collect all data: For 'all', use "kalki_expert (store)", otherwise just "kalki_expert"
        expert_data = {}
        
        for table in store_tables:
            cursor.execute(f"""
                SELECT kalki_expert, final_status, COUNT(*) AS count
                FROM `{table}` 
                WHERE date BETWEEN %s AND %s 
                AND kalki_expert IS NOT NULL AND kalki_expert != ''
                AND final_status IS NOT NULL AND final_status != ''
                GROUP BY kalki_expert, final_status
            """, (start_date, end_date))
            
            for row in cursor.fetchall():
                base_expert = row['kalki_expert']
                status = row['final_status']
                count = row['count']
                
                # If viewing all stores, append store name to expert
                if selected_store == 'all':
                    expert = f"{base_expert} ({table.capitalize()})"
                else:
                    expert = base_expert
                
                if expert not in expert_data:
                    expert_data[expert] = {}
                
                if status in expert_data[expert]:
                    expert_data[expert][status] += count
                else:
                    expert_data[expert][status] = count

        cursor.close()
        db.close()
        
        # Convert to format for frontend
        result = []
        for expert, statuses in expert_data.items():
            total = sum(statuses.values())
            result.append({
                'kalki_expert': expert,
                'statuses': statuses,
                'total_orders': total
            })
        
        # Sort by total orders descending
        result.sort(key=lambda x: x['total_orders'], reverse=True)
        return jsonify(result[:30])
        
    except Exception as e:
        print(f"Staff Error: {e}")
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500



if __name__ == '__main__':
    print("Starting KALKI O2D Management System - ENHANCED VERSION...")
    print(f"Service Account File: {SERVICE_ACCOUNT_FILE}")
    print(f"Database: {DB_CONFIG['database']}")
    print("AUTO-SYNC: DISABLED - Manual sync only")
    print("EXPORT: 15-minute batch intervals to Google Sheets RawData tab")
    print("FILTERS: Persistent across sessions with localStorage")
    print("Access the application at: http://127.0.0.1:6001")
    
    try:
        import pytz
        print("pytz package found")
    except ImportError:
        print("Please install pytz: pip install pytz")
        sys.exit(1)
    
    app.run(debug=False, host='0.0.0.0', port=6001)