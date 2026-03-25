from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash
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
from auth_routes import login_required

# WebEngage Integration
# WebEngage Integration
try:
    from webengage_sync import (
        process_webengage_sync,  # Synchronous processing (more reliable)
        queue_webengage_sync,
        process_webengage_batch,
        is_webengage_sync_enabled,
        get_sync_status as get_webengage_status
    )
    WEBENGAGE_AVAILABLE = True
    print("=" * 60)
    print("WebEngage sync module loaded successfully")
    print(f"  WEBENGAGE_AVAILABLE = {WEBENGAGE_AVAILABLE}")
    print(f"  is_webengage_sync_enabled() = {is_webengage_sync_enabled()}")
    print("=" * 60)
    sys.stdout.flush()
except Exception as e:
    WEBENGAGE_AVAILABLE = False
    print("=" * 60)
    print(f"WebEngage sync module NOT available: {e}")
    print("=" * 60)
    sys.stdout.flush()

# Favkart CRM Integration
try:
    from favkart_crm_sync import send_to_favkart_crm, is_crm_sync_enabled
    FAVKART_CRM_AVAILABLE = True
    print("=" * 60)
    print("Favkart CRM sync module loaded successfully")
    print(f"  FAVKART_CRM_AVAILABLE = {FAVKART_CRM_AVAILABLE}")
    print(f"  is_crm_sync_enabled() = {is_crm_sync_enabled()}")
    print("=" * 60)
    sys.stdout.flush()
except Exception as e:
    FAVKART_CRM_AVAILABLE = False
    print("=" * 60)
    print(f"Favkart CRM sync module NOT available: {e}")
    print("=" * 60)
    sys.stdout.flush()


# Create Blueprint
sync_bulk_bp = Blueprint('sync_bulk', __name__)

# Global variables (will be initialized from main app)
DB_CONFIG = None
DB_POOL = None
STORES = None
SERVICE_ACCOUNT_FILE = None
SCOPES = None
AUTO_SYNC_ENABLED = False
main_sync_thread = None
bulk_sync_thread = None
bulk_update_event = Event()

# Per-store sync locks — prevents concurrent syncs for the same store
_sync_locks = {}
_sync_locks_meta = threading.Lock()

def _get_store_lock(store):
    """Get or create a non-reentrant lock for a specific store."""
    with _sync_locks_meta:
        if store not in _sync_locks:
            _sync_locks[store] = threading.Lock()
        return _sync_locks[store]

# Auto-sync configuration
AUTO_SYNC_CONFIG = {
    'main_interval_minutes': 15,     # Main tab sync every 15 minutes
    'bulk_interval_hours': 3,        # DB to BulkUpdate sync every 3 hours
    'timezone': 'Asia/Kolkata'
}

# Batch processing configuration
BATCH_CONFIG = {
    'DB_BATCH_SIZE': 1000,
    'SHEETS_BATCH_SIZE': 100,
    'DB_BATCH_DELAY': 1.0,
    'SHEETS_BATCH_DELAY': 2.0,
    'API_RETRY_MAX': 3,
    'RATE_LIMIT_BACKOFF': 2
}

# COMPLETE STORES CONFIGURATION - UPDATED: BulkUpdate range up to CI only
STORES_CONFIG = {
    'santacruz': {
        'table': 'santacruz',
        'sheet_id': '1pnX2piWvZPs7Hmd5c9Zt4HkS0zJj5iRsaSIyqRHQajM',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:CN'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'delhi': {
        'table': 'delhi',
        'sheet_id': '1Mf-sLq1NuwfNLP7Nn8QtAg-_u79TGfTFcoUB-s6-WBU',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'pitampura': {
        'table': 'pitampura',
        'sheet_id': '1gna4B71uAr_u9wrzGpw8ISNH5VdW-JKFF9_SXprpssY',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'ahmedabad': {
        'table': 'ahmedabad',
        'sheet_id': '1qz7Pm2legJpNDO0x5mc_n4Faqk2ieJi2yAolQ5drC-g',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'surat': {
        'table': 'surat',
        'sheet_id': '1Lwi66P3Uqx5kTE7mtYN39YiqzlWyFpq8tS23v3IJ048',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'hyderabad': {
        'table': 'hyderabad',
        'sheet_id': '1eMecVuQIPI5bvzpFDAvKT5mRceC_SJ25Fjnf1CI_1_4',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'bangalore': {
        'table': 'bangalore',
        'sheet_id': '1x490pwFIncuJ3cgDec7ArCojsODaP835Z2uLGiJY7D4',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },
    'indore': {
        'table': 'indore',
        'sheet_id': '1kO6wnrX9fmR0sZsgquDXYGDZtgot1Jv-g78QTKMobdM',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },

    'ludhiana': {
        'table': 'ludhiana',
        'sheet_id': '1fFYVibiAFHZy78MlD0BFeM91YpD0isAoehZ08JDGY8k',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },

    'chennai': {
        'table': 'chennai',
        'sheet_id': '1v3Z53tuQL8CJWS4pbxEqKiw6UoPF75rOovsXrO69nlk',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    },

    "kalaghoda": {
    "table": "kalaghoda",
    "sheet_id": "1iM4XmhL4X2IrCdOTVfXW6hRB7OIAj8X6ly4v7nsgWFY",  # Correct key name
    "tabs": {
        "main": {"name": "Main", "range": "Main!A:ZZ"},
        "bulkupdate": {"name": "BulkUpdate", "range": "BulkUpdate!A:ZZ"},
        "more_client": {  # Correct key name
            "name": "More Client",
            "range": "More Client!A:ZZ"
        }
    }
},
    'chhatarpur': {
        'table': 'chhatarpur',
        'sheet_id': '1T8HKvJsDHUdW-7sUMcI_t4TzsSDf3qJ82YKihPemkEA',
        'tabs': {
            'main': {'name': 'Main', 'range': 'Main!A:ZZ'},
            'bulkupdate': {'name': 'BulkUpdate', 'range': 'BulkUpdate!A:ZZ'},
            'more_client': {'name': 'More Client', 'range': 'More Client!A:ZZ'}
        }
    }

}

# HARD-CODED COLUMN MAPPING UP TO CI (87 columns) - FORMULA PROTECTION
BULKUPDATE_COLUMN_MAPPING = {
    'id': 0,                                        # A
    'store': 1,                                     # B
    'date': 2,                                      # C
    'card_number': 3,                               # D
    'time_in': 4,                                   # E
    'time_out': 5,                                  # F
    'kalki_expert': 6,                              # G
    'stylist': 7,                                   # H
    'client_name': 8,                               # I
    'client_number': 9,                             # J
    'dob': 10,                                      # K
    'anniversary': 11,                              # L
    'email': 12,                                    # M
    'age_group': 13,                                # N
    'marital_status': 14,                           # O
    'country': 15,                                  # P
    'city': 16,                                     # Q
    'head_count': 17,                               # R
    'value_premium': 18,                            # S
    'client_region': 19,                            # T
    'division': 20,                                 # U
    'sale_category': 21,                            # V
    'purpose': 22,                                  # W
    'occasion': 23,                                 # X
    'occasion_date': 24,                            # Y
    'nbd_crr': 25,                                  # Z
    'client_visit': 26,                             # AA
    'how_did_you_get_to_know_about_us': 27,        # AB
    'advice_status': 28,                            # AC
    'reason': 29,                                   # AD
    'potential_status': 30,                         # AE
    'potential_date': 31,                           # AF
    'sgcode_1': 32,                                 # AG
    'sgcode_2': 33,                                 # AH
    'sgcode_3': 34,                                 # AI
    'sgcode_4': 35,                                 # AJ
    'remarks': 36,                                  # AK
    'final_status': 37,                             # AL
    'cn_ref_invoice': 38,                           # AM
    'order_invoice': 39,                            # AN
    'invoice_order_converted': 40,                  # AO
    'sgcode_invoice_details': 41,                   # AP
    'category': 42,                                 # AQ
    'image_link': 43,                               # AR
    'product_value': 44,                            # AS
    'disc_amt': 45,                                 # AT
    'discount_approved_by': 46,                     # AU
    'courier_charges': 47,                          # AV
    'extra_charges': 48,                            # AW
    'return_amt': 49,                               # AX
    'cn_amt_used': 50,                              # AY
    'advance_amt': 51,                              # AZ
    'pending_amt': 52,                              # BA
    'edd': 53,                                      # BB
    'order_type': 54,                               # BC
    'payment_verified': 55,                         # BD
    'status': 56,                                   # BE
    'source': 57,                                   # BF
    'oc': 58,                                       # BG
    'sync_status': 59,                              # BH
    'order_form_filled': 60,                        # BI
    'piece_perfect': 61,                            # BJ
    'out_for_delivery': 62,                         # BK
    'recd_status': 63,                              # BL
    'receiving_date': 64,                           # BM
    'realter_1': 65,                                # BN
    'realter_2': 66,                                # BO
    'realter_3': 67,                                # BP
    'alteration': 68,                               # BQ
    'master': 69,                                   # BR
    'master_2': 70,                                 # BS
    'alt_date': 71,                                 # BT
    'qc': 72,                                       # BU
    'if_fail_remark': 73,                           # BV
    'rack': 74,                                     # BW
    'rack_user': 75,                                # BX
    'shipped_by': 76,                               # BY
    'tracking_no': 77,                              # BZ
    'ship_date': 78,                                # CA
    'user_email': 79,                               # CB
    'real_date': 80,                                # CC
    'new_sgcode': 81,                               # CD
    'extra_charges_description': 82,                # CE
    'extra_charges_amount': 83,                     # CF
    'karigar_name': 84,                             # CG
    'karigar_amount': 85,                           # CH
    'petty_courier_charges': 86,                    # CI (LAST COLUMN - Column 87)
    'piece_incomplete': 87,                         # CJ
    'journey_stage': 88,                            # CK
    'pin_code': 89,                                 # CL                       
    'state': 90,                                    # CM
    # Columns beyond CI (CJ, CK, CL...) contain FORMULAS and are PROTECTED
}

# ============================================================================
# OCCASION CHECKBOX FIELDS
# ============================================================================

OCCASION_FIELDS = [
    'sangeet',
    'engagement',
    'mehendi',
    'reception',
    'pheras',
    'haldi',
    'cocktail',
    'festive_pooja',
    'trousseau'
]

def convert_checkbox_to_boolean(value):
    """Convert Google Sheets checkbox values to Python boolean"""
    if value is None or value == '':
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        value_upper = value.strip().upper()
        return value_upper in ['TRUE', 'YES', '1', 'Y', 'ON', 'CHECKED']
    return False

# Maximum columns to update (up to CI = 87th column)
#MAX_BULKUPDATE_COLUMNS = 87

def init_sync_bulk_config(db_config, stores, service_account_file, scopes, db_pool=None):
    """Initialize configuration from main app and START automatic sync on app launch"""
    global DB_CONFIG, DB_POOL, STORES, SERVICE_ACCOUNT_FILE, SCOPES, AUTO_SYNC_ENABLED

    DB_CONFIG = db_config
    DB_POOL = db_pool
    STORES = stores if stores else STORES_CONFIG
    SERVICE_ACCOUNT_FILE = service_account_file
    SCOPES = scopes
    
    # CRITICAL: Start automatic sync immediately when app starts
    AUTO_SYNC_ENABLED = False
    # start_automatic_sync_on_app_launch()
    print("🚀 Automatic sync started on application launch")

# def start_automatic_sync_on_app_launch():
#     """Start automatic sync thread - ONLY for Main tab"""
#     global main_sync_thread
    
#     print("🔄 Starting automatic sync threads...")
    
#     # Thread 1: Main Tab → Database sync every 15 minutes (ACTIVE)
#     if main_sync_thread is None or not main_sync_thread.is_alive():
#         main_sync_thread = threading.Thread(target=auto_main_tab_sync_monitor, daemon=True)
#         main_sync_thread.start()
#         print(f"✅ Main tab auto-sync started (every {AUTO_SYNC_CONFIG['main_interval_minutes']} minutes)")
    
#     # Thread 2: BulkUpdate - DISABLED (manual only now)
#     print("ℹ️ BulkUpdate auto-sync is DISABLED - BulkUpdate is manual-only")

# def auto_main_tab_sync_monitor():
#     """15-minute auto sync: Main tab → Database (Sync Status = Yes only)"""
#     print(f"🔄 Starting Main Tab auto-sync monitor (every {AUTO_SYNC_CONFIG['main_interval_minutes']} minutes)")
    
#     # Run initial sync immediately on startup
#     print("🚀 Running initial Main tab sync on app startup...")
#     auto_main_tab_sync_workflow()
    
#     consecutive_errors = 0
#     max_consecutive_errors = 5
#     interval_seconds = AUTO_SYNC_CONFIG['main_interval_minutes'] * 60
    
#     while AUTO_SYNC_ENABLED:
#         try:
#             time.sleep(interval_seconds)  # Wait 15 minutes
            
#             if AUTO_SYNC_ENABLED:
#                 auto_main_tab_sync_workflow()
#                 consecutive_errors = 0
                
#         except Exception as e:
#             consecutive_errors += 1
#             print(f"❌ Main tab sync error: {e}")
            
#             if consecutive_errors >= max_consecutive_errors:
#                 wait_time = 300
#                 print(f"⚠️ Critical Main tab sync errors, waiting {wait_time}s")
#                 time.sleep(wait_time)
#                 consecutive_errors = 0
#             else:
#                 time.sleep(60)
    
#     print("🛑 Main tab auto-sync monitor stopped")

# def auto_bulk_update_sync_monitor():
#     """DISABLED - BulkUpdate auto-sync monitor is no longer active"""
#     print("ℹ️ BulkUpdate auto-sync monitor is disabled - BulkUpdate is manual-only")
#     while not bulk_update_event.is_set() and AUTO_SYNC_ENABLED:
#         time.sleep(3600)  # Just sleep, don't do anything
#     print("🛑 BulkUpdate monitor stopped")

# def auto_main_tab_sync_workflow():
#     """Automatic Main Tab → Database sync workflow (Sync Status = Yes only)"""
#     try:
#         current_time = datetime.now(pytz.timezone(AUTO_SYNC_CONFIG['timezone']))
#         print(f"\n🔄 AUTO MAIN TAB SYNC at {current_time.strftime('%Y-%m-%d %H:%M:%S IST')}")
        
#         total_synced = 0
        
#         for store_name, store_config in STORES.items():
#             if store_config['sheet_id']:
#                 try:
#                     print(f"\n📋 Processing auto Main tab sync for {store_name}...")
                    
#                     main_result = sync_main_tab_to_db(store_name)
                    
#                     if main_result.get('success') and main_result.get('synced_count', 0) > 0:
#                         store_synced = main_result['synced_count'] 
#                         total_synced += store_synced
#                         print(f"✅ {store_name}: {store_synced} new Main tab entries synced")
#                     else:
#                         print(f"ℹ️ {store_name}: No new entries to sync")
                        
#                 except Exception as store_error:
#                     print(f"❌ {store_name} Main sync error: {str(store_error)}")
#                     continue
                
#                 time.sleep(0.5)
        
#         print(f"\n🏁 AUTO MAIN TAB SYNC COMPLETED: {total_synced} total entries synced")
#         return True
        
#     except Exception as e:
#         print(f"❌ Auto Main tab sync workflow error: {str(e)}")
#         return False

# def auto_bulk_update_sync_workflow():
#     """DISABLED - No automatic BulkUpdate sync"""
#     print("ℹ️ Automatic BulkUpdate sync is disabled - BulkUpdate is manual-only")
#     return False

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
    """Get Google Sheets service using Service Account"""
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

def safe_sheets_request(service, request_func, max_retries=3):
    """Wrapper for Google Sheets API requests with retry logic"""
    for attempt in range(max_retries):
        try:
            return request_func()
        except HttpError as e:
            error_details = e.error_details if hasattr(e, 'error_details') else []
            
            if e.resp.status == 429 or any('RATE_LIMIT' in str(detail) for detail in error_details):
                wait_time = (2 ** attempt) + 1
                print(f"⚠️ Rate limit hit, waiting {wait_time}s before retry {attempt + 1}/{max_retries}")
                time.sleep(wait_time)
                continue
            
            elif e.resp.status == 403:
                if attempt == max_retries - 1:
                    raise Exception(f"Google Sheets API quota exceeded: {str(e)}")
                wait_time = 5 * (attempt + 1)
                print(f"⚠️ Quota issue, waiting {wait_time}s before retry {attempt + 1}/{max_retries}")
                time.sleep(wait_time)
                continue
            
            else:
                raise e
                
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            print(f"⚠️ Request failed, retry {attempt + 1}/{max_retries}: {str(e)}")
            time.sleep(2 ** attempt)
            continue
    
    raise Exception(f"Request failed after {max_retries} attempts")

def get_column_letter(col_num):
    """Convert column number to Excel column letter"""
    result = ""
    while col_num > 0:
        col_num -= 1
        result = chr(ord('A') + (col_num % 26)) + result
        col_num //= 26
    return result

def clean_date_value(value):
    """Clean date values that may have =' prefix from database"""
    if value is None or value == '':
        return None
    
    value = str(value).strip()
    
    # Remove common Excel/database prefixes that prevent date parsing
    value = value.lstrip('="').lstrip("='").rstrip('"').rstrip("'")
    
    if value == '' or value.lower() in ['null', 'none', 'n/a', '#n/a', 'na']:
        return None
    
    return value

def parse_google_sheets_date(value):
    """Enhanced date parsing for Google Sheets values with clean prefix removal"""
    if value is None or value == '':
        return None
    
    # Clean the value first
    value = clean_date_value(value)
    if not value:
        return None
    
    try:
        # Check if it's a Google Sheets serial number (like Excel)
        if value.replace('.', '').isdigit():
            serial_number = float(value)
            if 1 <= serial_number <= 2958465:  # Valid range for dates
                base_date = datetime(1899, 12, 30)
                parsed_date = base_date + timedelta(days=serial_number)
                return parsed_date.date()
        
        # Try various date formats
        date_formats = [
            '%Y-%m-%d',           # 2024-01-15
            '%d/%m/%Y',           # 15/01/2024
            '%m/%d/%Y',           # 01/15/2024
            '%d-%m-%Y',           # 15-01-2024
            '%d-%b-%Y',           # 18-Aug-1969 (Month abbreviation with dash)
            '%d-%B-%Y',           # 18-August-1969 (Full month name with dash)
            '%m-%d-%Y',           # 01-15-2024
            '%d.%m.%Y',           # 15.01.2024
            '%Y/%m/%d',           # 2024/01/15
            '%B %d, %Y',          # January 15, 2024
            '%b %d, %Y',          # Jan 15, 2024
            '%d %B %Y',           # 15 January 2024
            '%d %b %Y',           # 15 Jan 2024
            '%Y%m%d',             # 20240115
            '%d/%m/%y',           # 15/01/24
            '%m/%d/%y',           # 01/15/24
        ]
        
        for fmt in date_formats:
            try:
                parsed_date = datetime.strptime(value, fmt)
                return parsed_date.date()
            except ValueError:
                continue
        
        # Try parsing with dateutil if available
        try:
            from dateutil import parser
            parsed_date = parser.parse(value, dayfirst=True)
            return parsed_date.date()
        except:
            pass
        
        return None
        
    except Exception as e:
        print(f"Date parsing error for value '{value}': {e}")
        return None

def clean_and_convert_value(value, column_name, data_type=None):
    """Enhanced clean and convert value with improved date handling and BOOLEAN support"""
    if value is None or value == '':
        return None
    
    # Clean the value first (remove =' prefixes)
    value = clean_date_value(value)
    if not value:
        return None
    
    try:
        # BOOLEAN handling for occasion checkboxes - WITH DEBUG LOGGING
        if data_type == 'BOOLEAN':
            result = convert_checkbox_to_boolean(value)
            if column_name in OCCASION_FIELDS:
                print(f"🔄 Converting checkbox '{column_name}': '{value}' → {result}")
            return result
        elif data_type == 'DOUBLE':
            clean_value = re.sub(r'[^\d.-]', '', value)
            if clean_value == '' or clean_value == '-':
                return None
            return float(clean_value)
        elif data_type == 'FLOAT':
            clean_value = re.sub(r'[^\d.-]', '', value)
            if clean_value == '' or clean_value == '-':
                return None
            return float(clean_value)
        elif data_type == 'INT':
            clean_value = re.sub(r'[^\d-]', '', value)
            if clean_value == '' or clean_value == '-':
                return None
            return int(float(clean_value))
        elif data_type == 'DATE':
            return parse_google_sheets_date(value)
        elif data_type == 'DATETIME':
            if isinstance(value, str):
                try:
                    date_part = parse_google_sheets_date(value)
                    if date_part:
                        return datetime.combine(date_part, datetime.min.time())
                    
                    datetime_formats = [
                        '%Y-%m-%d %H:%M:%S',
                        '%d/%m/%Y %H:%M:%S',
                        '%m/%d/%Y %H:%M:%S',
                        '%Y-%m-%d %H:%M',
                        '%d/%m/%Y %H:%M',
                        '%m/%d/%Y %H:%M'
                    ]
                    
                    for fmt in datetime_formats:
                        try:
                            return datetime.strptime(value, fmt)
                        except ValueError:
                            continue
                    return None
                except:
                    return None
            return value
        elif data_type == 'TIME':
            if isinstance(value, str):
                try:
                    return datetime.strptime(value, '%H:%M:%S').time()
                except:
                    try:
                        return datetime.strptime(value, '%H:%M').time()
                    except:
                        return None
            return value
        else:
            # Fix phone numbers stored in scientific notation (e.g., "9.20E+11" → "920000000000")
            if column_name == 'client_number' and isinstance(value, str) and ('e' in value.lower()):
                try:
                    value = str(int(float(value)))
                except (ValueError, TypeError, OverflowError):
                    pass
            return value[:255] if len(value) > 255 else value
    except (ValueError, TypeError) as e:
        print(f"Conversion error for value '{value}' (column: {column_name}, type: {data_type}): {e}")
        if data_type in ['DOUBLE', 'FLOAT', 'INT', 'BOOLEAN', 'DATE', 'DATETIME', 'TIME']:
            return None
        else:
            # Fix phone numbers stored in scientific notation during error recovery too
            if column_name == 'client_number' and isinstance(value, str) and ('e' in value.lower()):
                try:
                    value = str(int(float(value)))
                except (ValueError, TypeError, OverflowError):
                    pass
            return value[:255] if len(value) > 255 else value



def get_table_structure(table_name):
    """Get database table structure with column types - ENHANCED for boolean detection"""
    try:
        db = get_db()
        if not db:
            return []
        
        cursor = db.cursor()
        cursor.execute(f"DESCRIBE {table_name}")
        columns = []
        for col in cursor.fetchall():
            col_name = col[0]
            col_type = col[1].upper()
            
            # CRITICAL: Check for occasion boolean columns by name first
            if col_name in OCCASION_FIELDS:
                data_type = 'BOOLEAN'
                print(f"✅ Detected occasion column '{col_name}' as BOOLEAN")
            elif 'DOUBLE' in col_type:
                data_type = 'DOUBLE'
            elif 'FLOAT' in col_type:
                data_type = 'FLOAT'
            elif 'INT' in col_type:
                data_type = 'INT'
            elif 'BOOLEAN' in col_type or 'TINYINT(1)' in col_type or col_type == 'TINYINT(1)':
                data_type = 'BOOLEAN'
            elif 'DATE' in col_type and 'DATETIME' not in col_type:
                data_type = 'DATE'
            elif 'DATETIME' in col_type or 'TIMESTAMP' in col_type:
                data_type = 'DATETIME'
            elif 'TIME' in col_type:
                data_type = 'TIME'
            elif 'ENUM' in col_type:
                data_type = 'ENUM'
            elif 'BLOB' in col_type:
                data_type = 'BLOB'
            else:
                data_type = 'VARCHAR'
            
            columns.append({
                'name': col_name,
                'type': col_type,
                'data_type': data_type
            })
        
        db.close()
        return columns
    except Exception as e:
        print(f"Error getting table structure: {e}")
        return []

def normalize_column_name(name):
    """Normalize column names for matching"""
    if not name:
        return ''
    return str(name).lower().strip().replace(' ', '_').replace('-', '_')

def map_sheet_to_db_columns(sheet_headers, db_columns, restrict_to_ci=True):
    """Map Google Sheet headers to database columns with types"""
    mapping = {}
    
    normalized_db_cols = {}
    for col_info in db_columns:
        normalized_name = normalize_column_name(col_info['name'])
        normalized_db_cols[normalized_name] = col_info
    
    for i, sheet_header in enumerate(sheet_headers):
        # Skip the Sync Status column as it's not in database
        if normalize_column_name(sheet_header) in ['sync_status', 'syncstatus', 'sync status']:
            continue
            
        normalized_header = normalize_column_name(sheet_header)
        
        if normalized_header in normalized_db_cols:
            mapping[i] = normalized_db_cols[normalized_header]
        else:
            header_no_underscore = normalized_header.replace('_', '')
            for norm_col, col_info in normalized_db_cols.items():
                if header_no_underscore == norm_col.replace('_', ''):
                    mapping[i] = col_info
                    break
    
    return mapping

def find_sync_status_column(sheet_headers):
    """Find the index of the Sync Status column with improved detection"""
    for i, header in enumerate(sheet_headers):
        if not header:
            continue
        normalized = normalize_column_name(header)
        if normalized in ['sync_status', 'syncstatus', 'sync status', 'sync', 'status_sync', 'synced']:
            print(f"✅ Found sync status column at index {i}: '{header}'")
            return i
    
    print(f"⚠️ Sync status column not found in headers: {sheet_headers[:10]}...")
    return None

def find_spoc_status_column(sheet_headers):
    """Find the index of the spoc_status column"""
    for i, header in enumerate(sheet_headers):
        if not header:
            continue
        normalized = normalize_column_name(header)
        if normalized in ['spoc_status', 'spocstatus', 'spoc status']:
            print(f"✅ Found spoc_status column at index {i}: '{header}'")
            return i
    
    print(f"⚠️ spoc_status column not found in headers")
    return None

def is_valid_data_row(row_data, sync_status_col=None, column_mapping=None):
    """Check if a row contains valid data worth processing - STRICT validation"""
    if not row_data:
        return False
    
    essential_fields = ['client_name', 'client_number', 'date', 'order_invoice', 'sgcode_1']
    has_essential_data = False
    meaningful_cells = 0
    
    for i, cell in enumerate(row_data):
        # Skip sync status column
        if sync_status_col is not None and i == sync_status_col:
            continue
            
        if cell and str(cell).strip():
            cell_str = str(cell).strip().lower()
            
            if cell_str in ['null', 'none', 'n/a', '#n/a', 'na', '-', '0', '00', '', 'nil', 'blank']:
                continue
                
            if column_mapping and i in column_mapping:
                col_name = column_mapping[i]['name']
                if col_name in essential_fields:
                    if len(cell_str) >= 2:
                        has_essential_data = True
                        meaningful_cells += 3
                    
                elif col_name not in ['id']:
                    meaningful_cells += 1
            else:
                if len(cell_str) >= 2:
                    meaningful_cells += 0.5
    
    return has_essential_data and meaningful_cells >= 5

def batch_update_sync_status_enhanced(service, sheet_id, sync_status_col, row_indices, batch_size=100):
    """Update multiple rows' sync status in batches with enhanced batch processing"""
    if not row_indices:
        return True
    
    try:
        total_rows = len(row_indices)
        total_batches = (total_rows + batch_size - 1) // batch_size
        
        print(f"🔄 Updating sync status in {total_batches} batches of {batch_size} rows each...")
        
        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, total_rows)
            batch_rows = row_indices[start_idx:end_idx]
            
            print(f"🔄 Processing sync status batch {batch_num + 1}/{total_batches} ({len(batch_rows)} rows)")
            
            data = []
            for row_idx in batch_rows:
                sync_status_range = f"Main!{get_column_letter(sync_status_col + 1)}{row_idx}"
                data.append({
                    'range': sync_status_range,
                    'values': [['Synced']]
                })
            
            max_retries = 3
            batch_success = False
            
            for attempt in range(max_retries):
                try:
                    body = {
                        'valueInputOption': 'RAW',
                        'data': data
                    }
                    
                    result = service.spreadsheets().values().batchUpdate(
                        spreadsheetId=sheet_id,
                        body=body
                    ).execute()
                    
                    batch_updated_cells = result.get('totalUpdatedCells', 0)
                    print(f"✅ Batch {batch_num + 1} sync status update completed: {batch_updated_cells} cells updated")
                    batch_success = True
                    break
                    
                except HttpError as e:
                    if e.resp.status == 429:
                        wait_time = (2 ** attempt) * 2
                        print(f"⚠️ Rate limit hit on batch {batch_num + 1}, waiting {wait_time}s before retry {attempt + 1}/{max_retries}")
                        time.sleep(wait_time)
                        continue
                    elif e.resp.status == 403:
                        wait_time = (2 ** attempt) * 5
                        print(f"⚠️ Quota issue on batch {batch_num + 1}, waiting {wait_time}s before retry {attempt + 1}/{max_retries}")
                        time.sleep(wait_time)
                        continue
                    else:
                        if attempt == max_retries - 1:
                            print(f"❌ Batch {batch_num + 1} sync status update failed after {max_retries} attempts: {str(e)}")
                            return False
                        print(f"⚠️ Batch {batch_num + 1} sync status retry {attempt + 1}/{max_retries}: {str(e)}")
                        time.sleep(2 ** attempt)
                        continue
                except Exception as e:
                    if attempt == max_retries - 1:
                        print(f"❌ Batch {batch_num + 1} sync status update failed after {max_retries} attempts: {str(e)}")
                        return False
                    print(f"⚠️ Batch {batch_num + 1} sync status retry {attempt + 1}/{max_retries}: {str(e)}")
                    time.sleep(2 ** attempt)
                    continue
            
            if not batch_success:
                print(f"❌ Failed to update sync status for batch {batch_num + 1}")
                return False
            
            if batch_num < total_batches - 1:
                if batch_size >= 100:
                    time.sleep(2.0)
                elif batch_size >= 50:
                    time.sleep(1.5)
                else:
                    time.sleep(1.0)
        
        print(f"🏁 All sync status batches completed successfully!")
        return True
                
    except Exception as e:
        print(f"❌ Error in batch sync status update: {str(e)}")
        return False

def is_likely_header_row(row_data):
    """Check if this is likely a header row that got mixed in with data"""
    if not row_data:
        return False
    
    header_patterns = [
        'store', 'date', 'invoice', 'client', 'name', 'number', 'status',
        'sgcode', 'id', 'sync', 'time', 'in', 'out', 'expert', 'stylist'
    ]
    
    header_matches = 0
    for cell in row_data[:10]:
        if cell and str(cell).strip():
            cell_str = str(cell).strip().lower()
            for pattern in header_patterns:
                if pattern in cell_str:
                    header_matches += 1
                    break
    
    return header_matches > 3

def sync_main_tab_to_db(store):
    """Sync Main tab data to database (YES status only) - WITH spoc_status FALSE check AND auto-setting"""
    if not STORES[store]['sheet_id']:
        return {'error': f'Sheet ID not configured for {store}'}
    
    try:
        service, error = get_google_service()
        if not service:
            return {'error': f'Google Sheets connection failed: {error}'}
        
        sheet_id = STORES[store]['sheet_id']
        range_name = 'Main!A:ZZ'
        
        print(f"📖 Starting Main tab sync for {store}")
        print(f"[WebEngage Status] Available: {WEBENGAGE_AVAILABLE}, Enabled: {is_webengage_sync_enabled() if WEBENGAGE_AVAILABLE else 'N/A'}")
        sys.stdout.flush()

        # Read all data from Main tab
        max_retries = 3
        for attempt in range(max_retries):
            try:
                result = service.spreadsheets().values().get(
                    spreadsheetId=sheet_id,
                    range=range_name
                ).execute()
                break
            except HttpError as e:
                if attempt == max_retries - 1:
                    return {'error': f'Google Sheets API error after {max_retries} attempts: {str(e)}'}
                print(f"⚠️ Google API retry {attempt + 1}/{max_retries}: {str(e)}")
                time.sleep(2 ** attempt)
                continue
        
        values = result.get('values', [])
        if len(values) < 2:
            return {'message': 'No data in Main tab'}
        
        sheet_headers = values[0]
        sync_status_col = find_sync_status_column(sheet_headers)
        spoc_status_col = find_spoc_status_column(sheet_headers)
        
        # Find source column for auto-setting spoc_status
        source_col = None
        for i, header in enumerate(sheet_headers):
            if header and normalize_column_name(header) == 'source':
                source_col = i
                print(f"✅ {store}: source column found at position {source_col}")
                break
        
        if sync_status_col is None:
            print(f"⚠️ Available headers for {store}: {sheet_headers}")
            return {'error': f'Sync Status column not found in Main tab for {store}. Available columns: {len(sheet_headers)}'}
        
        print(f"✅ {store}: Sync Status column found at position {sync_status_col}")
        if spoc_status_col is not None:
            print(f"✅ {store}: spoc_status column found at position {spoc_status_col}")
        else:
            print(f"⚠️ {store}: spoc_status column not found - will sync all rows with 'Yes' status")
        
        if source_col is None:
            print(f"⚠️ {store}: source column not found - spoc_status auto-setting will be skipped")
        
        # Get database structure
        db_structure = get_table_structure(STORES[store]['table'])[1:]  # Skip ID column
        column_mapping = map_sheet_to_db_columns(sheet_headers, db_structure, restrict_to_ci=False)  # Main tab doesn't restrict
        
        if not column_mapping:
            return {'error': 'No matching columns found between sheet and database'}
        
        print(f"📊 Column mapping found: {len(column_mapping)} columns mapped")
        
        db = get_db()
        if not db:
            return {'error': 'Database connection failed'}
        
        cursor = db.cursor()
        
        # Collect all valid rows for batch processing
        batch_data = []
        status_update_rows = []
        errors = []
        skipped_invalid = []
        skipped_headers = []
        skipped_false_spoc = []
        
        DB_BATCH_SIZE = 1000
        SHEETS_BATCH_SIZE = 100
        
        print(f"📦 Processing data in DB batches of {DB_BATCH_SIZE} rows and Sheets batches of {SHEETS_BATCH_SIZE} rows...")
        
        # First pass: collect all valid rows
        for row_idx, row_data in enumerate(values[1:], 2):
            # Check if Sync Status is "Yes" (ONLY sync these, not "Synced" ones)
            sync_status = ''
            if sync_status_col < len(row_data):
                sync_status = str(row_data[sync_status_col]).strip().lower()
            
            # CRITICAL: Only process rows with "Yes" status, NOT "Synced"
            if sync_status in ['yes', 'y']:
                # Check spoc_status - if FALSE, skip this row
                if spoc_status_col is not None and spoc_status_col < len(row_data):
                    spoc_status = str(row_data[spoc_status_col]).strip().lower()
                    if spoc_status in ['false', 'f', '0', 'no', 'n']:
                        skipped_false_spoc.append(row_idx)
                        print(f"⚠️ Skipping row {row_idx}: spoc_status is FALSE ('{row_data[spoc_status_col]}')")
                        continue
                
                print(f"📝 Preparing row {row_idx} for batch processing (status: '{sync_status}')")
                
                # Skip if this looks like a header row
                if is_likely_header_row(row_data):
                    skipped_headers.append(row_idx)
                    print(f"⚠️ Skipping row {row_idx}: Looks like header row")
                    continue
                
                # Skip if row doesn't contain valid data
                if not is_valid_data_row(row_data, sync_status_col, column_mapping):
                    skipped_invalid.append(row_idx)
                    print(f"⚠️ Skipping row {row_idx}: Insufficient valid data")
                    continue
                
                # Map data to database columns
                mapped_data = {}
                has_essential_data = False
                
                for sheet_idx, col_info in column_mapping.items():
                    if sheet_idx < len(row_data):
                        raw_value = row_data[sheet_idx]
                        cleaned_value = clean_and_convert_value(
                            raw_value, 
                            col_info['name'], 
                            col_info['data_type']
                        )
                        mapped_data[col_info['name']] = cleaned_value
                        
                        # Check if we have essential data
                        if (cleaned_value is not None and 
                            col_info['name'] in ['client_name', 'client_number', 'date', 'order_invoice']):
                            has_essential_data = True
                    else:
                        mapped_data[col_info['name']] = None
                
                # ============================================================
                # AUTO-SET SPOC_STATUS LOGIC (ONLY FOR FIRST-TIME IMPORT)
                # ============================================================
                if mapped_data and has_essential_data:
                    # Only proceed if we have both spoc_status and source columns mapped
                    if 'spoc_status' in mapped_data and source_col is not None:
                        try:
                            spoc_status_value = mapped_data.get('spoc_status')
                            source_value = None
                            
                            # Safely get source value from sheet
                            if source_col < len(row_data):
                                source_raw = row_data[source_col]
                                if source_raw is not None and str(source_raw).strip():
                                    source_value = str(source_raw).strip()
                            
                            # Only auto-set if spoc_status is truly empty
                            spoc_is_empty = (
                                spoc_status_value is None or 
                                str(spoc_status_value).strip() == '' or
                                str(spoc_status_value).strip().upper() in ('NULL', 'NONE')
                            )
                            
                            if spoc_is_empty and source_value:
                                if source_value == 'HP':
                                    mapped_data['spoc_status'] = 'Order Form Pending'
                                    print(f"🔧 Row {row_idx}: Auto-set spoc_status = 'Order Form Pending' (source = HP)")
                                elif source_value == 'Supplier':
                                    mapped_data['spoc_status'] = 'Order Form Pending'
                                    print(f"🔧 Row {row_idx}: Auto-set spoc_status = 'Order Form Pending' (source = Supplier)")
                                elif source_value == 'Store':
                                    mapped_data['spoc_status'] = 'Store'
                                    print(f"🔧 Row {row_idx}: Auto-set spoc_status = 'Store' (source = Store)")
                                else:
                                    print(f"ℹ️ Row {row_idx}: spoc_status empty, source = '{source_value}' (no auto-set rule)")
                            elif not spoc_is_empty:
                                print(f"ℹ️ Row {row_idx}: Preserving existing spoc_status = '{spoc_status_value}'")
                            else:
                                print(f"ℹ️ Row {row_idx}: spoc_status empty but no source value to auto-set from")
                        
                        except Exception as spoc_error:
                            # If spoc_status logic fails, log but don't break the entire import
                            print(f"⚠️ Row {row_idx}: spoc_status auto-set failed: {str(spoc_error)} - continuing with import")
                    
                    # Ensure store field is always set (sheet cells may be empty)
                    if not mapped_data.get('store'):
                        mapped_data['store'] = store

                    # Add to batch (this always happens regardless of spoc_status logic)
                    batch_data.append({
                        'row_idx': row_idx,
                        'data': mapped_data
                    })
                    status_update_rows.append(row_idx)
                    print(f"✅ Added row {row_idx} to batch")
                else:
                    skipped_invalid.append(row_idx)
                    print(f"⚠️ Skipping row {row_idx}: No essential data found")
            elif sync_status in ['synced', 'sync']:
                print(f"ℹ️ Skipping row {row_idx}: Already synced (status: '{sync_status}')")
            else:
                if sync_status != '':
                    print(f"ℹ️ Skipping row {row_idx}: Status not 'Yes' (status: '{sync_status}')")
        
        print(f"📦 Batch preparation complete: {len(batch_data)} rows ready for processing")
        
        # Process database inserts in large batches
        synced_rows = []
        total_db_batches = (len(batch_data) + DB_BATCH_SIZE - 1) // DB_BATCH_SIZE
        
        if batch_data:
            columns = list(batch_data[0]['data'].keys())
            placeholders = ', '.join(['%s'] * len(columns))
            insert_query = f"INSERT INTO {STORES[store]['table']} ({', '.join(columns)}) VALUES ({placeholders})"
            
            for batch_num in range(total_db_batches):
                start_idx = batch_num * DB_BATCH_SIZE
                end_idx = min(start_idx + DB_BATCH_SIZE, len(batch_data))
                current_batch = batch_data[start_idx:end_idx]
                
                print(f"🔄 Processing DB batch {batch_num + 1}/{total_db_batches} ({len(current_batch)} rows)")
                
                # Prepare batch values
                batch_values = []
                batch_row_indices = []
                
                for item in current_batch:
                    batch_values.append(list(item['data'].values()))
                    batch_row_indices.append(item['row_idx'])
                
                try:
                    # Execute batch insert with transaction for better performance
                    cursor.execute("START TRANSACTION")
                    cursor.executemany(insert_query, batch_values)
                    cursor.execute("COMMIT")

                    # Add successful rows to synced list
                    synced_rows.extend(batch_row_indices)

                    print(f"✅ DB batch {batch_num + 1} completed: {len(current_batch)} rows inserted")
                    sys.stdout.flush()

                    # ============================================================
                    # WEBENGAGE SYNC - Send records to WebEngage API (Synchronous)
                    # ============================================================
                    print(f"[DEBUG] WEBENGAGE_AVAILABLE={WEBENGAGE_AVAILABLE}, is_enabled={is_webengage_sync_enabled() if WEBENGAGE_AVAILABLE else 'N/A'}")
                    sys.stdout.flush()

                    if WEBENGAGE_AVAILABLE and is_webengage_sync_enabled():
                        print(f"📤 Sending {len(current_batch)} records to WebEngage...")
                        sys.stdout.flush()
                        webengage_success = 0
                        webengage_failed = 0
                        for item in current_batch:
                            try:
                                # Process each record synchronously for reliability
                                print(f"[WebEngage] Processing record for client: {item['data'].get('client_number', 'unknown')}")
                                sys.stdout.flush()
                                we_result = process_webengage_sync(item['data'], store)
                                if we_result.get('success'):
                                    webengage_success += 1
                                    print(f"[WebEngage] ✅ Success for {item['data'].get('client_number', 'unknown')}")
                                else:
                                    webengage_failed += 1
                                    print(f"⚠️ WebEngage sync failed for row {item.get('row_idx')}: {we_result.get('errors', [])}")
                                sys.stdout.flush()
                            except Exception as we_error:
                                webengage_failed += 1
                                print(f"⚠️ WebEngage error for row {item.get('row_idx')}: {we_error}")
                                sys.stdout.flush()
                        print(f"✅ WebEngage: {webengage_success} synced, {webengage_failed} failed")
                        sys.stdout.flush()
                    else:
                        print(f"[DEBUG] WebEngage SKIPPED - Available: {WEBENGAGE_AVAILABLE}, Enabled: {is_webengage_sync_enabled() if WEBENGAGE_AVAILABLE else False}")
                        sys.stdout.flush()

                    # ============================================================
                    # FAVKART CRM SYNC - Send records to Favkart CRM API
                    # ============================================================
                    if FAVKART_CRM_AVAILABLE and is_crm_sync_enabled():
                        print(f"📤 Sending {len(current_batch)} records to Favkart CRM...")
                        sys.stdout.flush()
                        crm_success = 0
                        crm_failed = 0
                        for item in current_batch:
                            try:
                                crm_result = send_to_favkart_crm(item['data'], store)
                                if crm_result.get('success'):
                                    crm_success += 1
                                else:
                                    crm_failed += 1
                                    print(f"⚠️ Favkart CRM failed for row {item.get('row_idx')}: {crm_result.get('error')}")
                            except Exception as crm_error:
                                crm_failed += 1
                                print(f"⚠️ Favkart CRM error for row {item.get('row_idx')}: {crm_error}")
                            sys.stdout.flush()
                        print(f"✅ Favkart CRM: {crm_success} sent, {crm_failed} failed")
                        sys.stdout.flush()
                    else:
                        print(f"[DEBUG] Favkart CRM SKIPPED - Available: {FAVKART_CRM_AVAILABLE}, Enabled: {is_crm_sync_enabled() if FAVKART_CRM_AVAILABLE else False}")
                        sys.stdout.flush()

                    # Small delay between large database batches to prevent overload
                    if batch_num < total_db_batches - 1:
                        time.sleep(1.0)
                    
                except Exception as e:
                    # If batch fails, rollback and try individual inserts
                    cursor.execute("ROLLBACK")
                    print(f"⚠️ DB batch {batch_num + 1} failed, trying individual inserts: {str(e)}")
                    
                    for i, (values, row_idx) in enumerate(zip(batch_values, batch_row_indices)):
                        try:
                            cursor.execute(insert_query, values)
                            synced_rows.append(row_idx)

                            # WebEngage sync for individual successful insert (Synchronous)
                            if WEBENGAGE_AVAILABLE and is_webengage_sync_enabled():
                                try:
                                    record_data = current_batch[i]['data']
                                    we_result = process_webengage_sync(record_data, store)
                                    if we_result.get('success'):
                                        print(f"✅ WebEngage synced for row {row_idx}")
                                    else:
                                        print(f"⚠️ WebEngage failed for row {row_idx}: {we_result.get('errors', [])}")
                                except Exception as we_error:
                                    print(f"⚠️ WebEngage error for row {row_idx}: {we_error}")

                            # Favkart CRM sync for individual successful insert
                            if FAVKART_CRM_AVAILABLE and is_crm_sync_enabled():
                                try:
                                    record_data = current_batch[i]['data']
                                    crm_result = send_to_favkart_crm(record_data, store)
                                    if crm_result.get('success'):
                                        print(f"✅ Favkart CRM sent for row {row_idx}")
                                    else:
                                        print(f"⚠️ Favkart CRM failed for row {row_idx}: {crm_result.get('error')}")
                                except Exception as crm_error:
                                    print(f"⚠️ Favkart CRM error for row {row_idx}: {crm_error}")
                        except Exception as individual_error:
                            errors.append(f"Row {row_idx}: {str(individual_error)}")
                            print(f"❌ Individual insert failed for row {row_idx}: {str(individual_error)}")
        
        # Final database commit
        if synced_rows:
            db.commit()
            print(f"💾 Database committed: {len(synced_rows)} rows")
        db.close()
        
        # Update Sync Status to "Synced" in smaller batches for Google Sheets API
        if synced_rows:
            print(f"🔄 Starting batch sync status updates for {len(synced_rows)} rows...")
            success = batch_update_sync_status_enhanced(service, sheet_id, sync_status_col, synced_rows, SHEETS_BATCH_SIZE)
            if success:
                print(f"✅ Successfully updated {len(synced_rows)} rows from 'Yes' to 'Synced' in batches")
            else:
                print(f"⚠️ Warning: Failed to update sync status for some rows")
        
        print(f"🏁 Main tab sync complete for {store}: {len(synced_rows)} synced, {len(skipped_invalid)} invalid, {len(skipped_headers)} headers, {len(skipped_false_spoc)} FALSE spoc_status, {len(errors)} errors")
        
        return {
            'success': True,
            'synced_rows': synced_rows,
            'synced_count': len(synced_rows),
            'skipped_invalid': len(skipped_invalid),
            'skipped_headers': len(skipped_headers),
            'skipped_false_spoc': len(skipped_false_spoc),
            'errors': errors[:10] if errors else [],
            'total_errors': len(errors),
            'db_batch_size': DB_BATCH_SIZE,
            'sheets_batch_size': SHEETS_BATCH_SIZE,
            'total_db_batches': total_db_batches
        }
        
    except Exception as e:
        print(f"❌ Main tab sync error for {store}: {str(e)}")
        return {'error': str(e)}


def format_value_for_sheet(value):
    """Format value properly for Google Sheets - NULL values become truly empty, dates cleaned"""
    if value is None:
        return ''
    elif isinstance(value, (datetime, date)):
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d %H:%M:%S')
        else:
            return value.strftime('%Y-%m-%d')
    elif isinstance(value, str):
        cleaned = clean_date_value(value)  # Use our date cleaning function
        return cleaned if cleaned else ''
    else:
        str_value = str(value).strip()
        return str_value if str_value else ''


    
    return row_array

def sync_bulk_update_to_db(store):
    """Sync BulkUpdate tab changes back to database - EXACT column name matching ONLY"""
    if not STORES[store]['sheet_id']:
        return {'error': f'Sheet ID not configured for {store}'}
    
    try:
        service, error = get_google_service()
        if not service:
            return {'error': f'Google Sheets connection failed: {error}'}
        
        db = get_db()
        if not db:
            return {'error': 'Database connection failed'}
        
        cursor = db.cursor(dictionary=True)
        sheet_id = STORES[store]['sheet_id']
        
        print(f"🔄 MANUAL BulkUpdate tab → DB sync for {store} (EXACT column name matching)")
        
        # Read ALL data from BulkUpdate tab
        range_name = f'BulkUpdate!A1:ZZ'
        
        result = safe_sheets_request(
            service,
            lambda: service.spreadsheets().values().get(
                spreadsheetId=sheet_id,
                range=range_name
            ).execute()
        )
        
        values = result.get('values', [])
        if len(values) < 2:
            return {'success': True, 'updated': 0, 'message': 'No data rows in BulkUpdate tab'}
        
        # First row = headers from sheet
        sheet_headers = values[0]
        
        # Get database column names (EXACT names)
        db_structure = get_table_structure(STORES[store]['table'])
        db_column_names = {col['name']: col for col in db_structure}
        
        print(f"📋 Database has {len(db_column_names)} columns")
        
        # Create EXACT column name mapping (case-sensitive, exact match only)
        column_mapping = {}
        id_column_index = None
        
        for idx, header in enumerate(sheet_headers):
            if not header:
                continue
            
            # Strip whitespace but keep exact case
            header_clean = str(header).strip()
            
            # Find ID column (exact match)
            if header_clean.lower() == 'id':
                id_column_index = idx
                print(f"✅ Found ID column at index {idx}")
                continue
            
            # EXACT match with database column names
            if header_clean in db_column_names:
                column_mapping[idx] = db_column_names[header_clean]
                print(f"✅ Mapped sheet column '{header_clean}' (index {idx}) → DB column '{header_clean}'")
            else:
                print(f"⚠️ Sheet column '{header_clean}' (index {idx}) NOT found in database (skipped)")
        
        if id_column_index is None:
            return {'error': 'ID column not found in BulkUpdate tab headers. Column must be named exactly "id" or "ID".'}
        
        print(f"✅ Total columns mapped for update: {len(column_mapping)}")
        
        # Process data rows (starting from row 2)
        updated_count = 0
        error_count = 0
        skipped_count = 0
        processed_ids = set()
        error_details = []
        
        for row_idx, row_data in enumerate(values[1:], 2):
            try:
                # Get record ID (must be present)
                record_id = None
                if len(row_data) > id_column_index and row_data[id_column_index]:
                    id_str = str(row_data[id_column_index]).strip()
                    id_str = clean_date_value(id_str)
                    if id_str and id_str.replace('.', '').replace('-', '').isdigit():
                        record_id = int(float(id_str))
                
                if not record_id:
                    skipped_count += 1
                    print(f"⚠️ Row {row_idx}: No valid ID found, skipping")
                    continue
                
                # Skip duplicate IDs
                if record_id in processed_ids:
                    skipped_count += 1
                    print(f"⚠️ Row {row_idx}: Duplicate ID {record_id}, skipping")
                    continue
                
                processed_ids.add(record_id)
                
                # Check if record exists in database
                cursor.execute(f"SELECT id FROM {STORES[store]['table']} WHERE id = %s", (record_id,))
                if not cursor.fetchone():
                    error_count += 1
                    error_msg = f"Row {row_idx}: ID {record_id} not found in database"
                    error_details.append(error_msg)
                    print(f"❌ {error_msg}")
                    continue
                
                # Collect updates from non-empty cells (EXACT column names only)
                updates = {}

                # Columns that must NEVER be overwritten via bulk update
                BULK_UPDATE_PROTECTED_COLS = {'ready_for_trial_tymstmp'}

                for col_idx, db_col_info in column_mapping.items():
                    # Skip protected columns — they are managed by app logic only
                    if db_col_info['name'] in BULK_UPDATE_PROTECTED_COLS:
                        continue
                    # Only process if cell has content
                    if col_idx < len(row_data) and row_data[col_idx]:
                        raw_value = str(row_data[col_idx]).strip()
                        
                        # Skip empty or null-like values
                        if raw_value and raw_value.lower() not in ['', 'null', 'none', 'n/a', '#n/a', 'na']:
                            # Clean and convert value
                            cleaned_value = clean_and_convert_value(
                                raw_value,
                                db_col_info['name'],
                                db_col_info['data_type']
                            )
                            
                            if cleaned_value is not None:
                                # Use EXACT database column name
                                updates[db_col_info['name']] = cleaned_value
                
                # Only update if we have fields to update
                if updates:
                    update_fields = [f"`{col}` = %s" for col in updates.keys()]
                    update_values = list(updates.values()) + [record_id]
                    
                    update_query = f"UPDATE `{STORES[store]['table']}` SET {', '.join(update_fields)} WHERE id = %s"
                    
                    cursor.execute(update_query, update_values)
                    
                    if cursor.rowcount > 0:
                        updated_count += 1
                        print(f"✅ Updated ID {record_id} with {len(updates)} field(s): {list(updates.keys())}")
                    else:
                        skipped_count += 1
                        print(f"ℹ️ ID {record_id}: No changes needed")
                else:
                    skipped_count += 1
                    print(f"ℹ️ Row {row_idx} (ID {record_id}): No fields to update (all empty)")
                    
            except Exception as e:
                error_count += 1
                error_msg = f"Row {row_idx} (ID {record_id if record_id else 'Unknown'}): {str(e)}"
                error_details.append(error_msg)
                print(f"❌ {error_msg}")
                continue
        
        # Commit all changes
        db.commit()
        db.close()
        
        print(f"🏁 MANUAL BulkUpdate → DB sync complete:")
        print(f"   ✅ Updated: {updated_count}")
        print(f"   ⚠️ Skipped: {skipped_count}")
        print(f"   ❌ Errors: {error_count}")
        
        return {
            'success': True,
            'updated': updated_count,
            'skipped': skipped_count,
            'errors': error_count,
            'error_details': error_details[:10] if error_details else [],
            'total_processed': len(processed_ids),
            'message': f'Updated {updated_count} records, skipped {skipped_count}, {error_count} errors'
        }
        
    except Exception as e:
        print(f"❌ BulkUpdate tab to DB sync error: {str(e)}")
        return {'error': str(e)}
    

def sync_db_to_bulk_update_tab_with_spoc_filter(store):
    """DISABLED - No automatic DB to BulkUpdate sync"""
    return {
        'success': False,
        'message': 'Automatic DB to BulkUpdate sync is disabled. BulkUpdate is now manual-only.',
        'records': 0
    }

def sync_db_to_bulk_update_tab(store):
    """DISABLED - No manual refresh from DB to BulkUpdate"""
    return {
        'success': False,
        'message': 'DB to BulkUpdate refresh is disabled. BulkUpdate is now manual-only for updates.',
        'records': 0
    }

def normalize_for_comparison(value):
    """Normalize values for accurate comparison between sheet and database"""
    if value is None:
        return None
    elif isinstance(value, str):
        cleaned = clean_date_value(value)
        return cleaned if cleaned else None
    elif isinstance(value, (int, float)):
        return value
    elif isinstance(value, (date, datetime)):
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d %H:%M:%S')
        else:
            return value.strftime('%Y-%m-%d')
    else:
        return str(value).strip() if str(value).strip() else None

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

# Routes - UPDATED: All manual routes with proper permission checking
@sync_bulk_bp.route('/sync/main/<store>', methods=['POST'])
@login_required
@safe_json_response
def sync_main_manual(store):
    """Manual trigger for Main tab sync"""
    user_store = session.get('store')
    
    # Check access permissions
    if user_store != 'all' and user_store != store:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    if store not in STORES:
        return jsonify({'error': 'Invalid store'}), 400
    
    store_lock = _get_store_lock(store)
    if not store_lock.acquire(blocking=False):
        return jsonify({'error': f'Sync already in progress for {store}. Please wait for it to finish.'}), 409

    try:
        print(f"🔧 Manual Main tab sync triggered by {session.get('name')} for {store}")
        result = sync_main_tab_to_db(store)
    finally:
        store_lock.release()

    if result.get('success'):
        return jsonify({
            'success': True,
            'message': f'Main tab sync completed: {result.get("synced_count", 0)} new entries processed',
            'synced_count': result.get('synced_count', 0),
            'details': result
        })
    else:
        return jsonify({'error': result.get('error', 'Unknown error')}), 500

@sync_bulk_bp.route('/sync/bulk-update/<store>', methods=['POST'])
@login_required
@safe_json_response
def sync_bulk_update_manual(store):
    """Manual trigger for BulkUpdate tab sync - Updates DB from sheet data"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    # Only admin users can access bulk update
    if user_role not in ['admin', 'manager']:
        return jsonify({'error': 'Admin or Manager role required for bulk updates'}), 403
    
    # Check access permissions
    if user_store != 'all' and user_store != store:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    if store not in STORES:
        return jsonify({'error': 'Invalid store'}), 400
    
    print(f"🔧 MANUAL BulkUpdate sync triggered by {session.get('name')} for {store}")
    
    # Sync BulkUpdate tab to DB (MANUAL ONLY - pure update mode)
    result = sync_bulk_update_to_db(store)
    
    if result.get('success'):
        return jsonify({
            'success': True,
            'message': result.get('message'),
            'updated': result.get('updated', 0),
            'skipped': result.get('skipped', 0),
            'errors': result.get('errors', 0),
            'error_details': result.get('error_details', [])
        })
    else:
        return jsonify({'error': result.get('error', 'Unknown error')}), 500

@sync_bulk_bp.route('/sync/refresh-bulk-update/<store>', methods=['POST'])
@login_required
@safe_json_response
def refresh_bulk_update_manual(store):
    """DISABLED - BulkUpdate is now manual-only for updates"""
    return jsonify({
        'success': False,
        'message': 'BulkUpdate refresh from DB is disabled. BulkUpdate is now manual-only for updates. Use the sheet to update database records by ID.'
    }), 400

@sync_bulk_bp.route('/auto-sync/toggle', methods=['POST'])
@login_required
@safe_json_response
def toggle_auto_sync():
    """AUTO SYNC DISABLED - Toggle functionality removed"""
    user_role = session.get('role')
    if user_role not in ['admin', 'manager']:
        return jsonify({'error': 'Admin or Manager role required'}), 403

    # AUTO SYNC IS PERMANENTLY DISABLED
    print("⚠️ Auto-sync toggle requested but auto-sync is permanently disabled")

    return jsonify({
        'success': False,
        'message': 'Auto-sync is permanently disabled. Only manual sync is available.',
        'auto_sync_enabled': False,
        'main_interval_minutes': AUTO_SYNC_CONFIG['main_interval_minutes'],
        'bulk_interval_hours': AUTO_SYNC_CONFIG['bulk_interval_hours']
    })

@sync_bulk_bp.route('/auto-sync/status')
@login_required
@safe_json_response
def auto_sync_status():
    """Get auto-sync status"""
    ist = pytz.timezone(AUTO_SYNC_CONFIG['timezone'])
    current_time = datetime.now(ist)

    # Get WebEngage status if available
    webengage_status = None
    if WEBENGAGE_AVAILABLE:
        try:
            webengage_status = get_webengage_status()
        except Exception as e:
            webengage_status = {"error": str(e)}

    return jsonify({
        'success': True,
        'auto_sync_enabled': AUTO_SYNC_ENABLED,
        'main_thread_alive': main_sync_thread.is_alive() if main_sync_thread else False,
        'bulk_thread_alive': bulk_sync_thread.is_alive() if bulk_sync_thread else False,
        'current_time': current_time.strftime('%Y-%m-%d %H:%M:%S IST'),
        'main_interval_minutes': AUTO_SYNC_CONFIG['main_interval_minutes'],
        'bulk_interval_hours': AUTO_SYNC_CONFIG['bulk_interval_hours'],
        'next_main_sync': f"Within {AUTO_SYNC_CONFIG['main_interval_minutes']} minutes" if AUTO_SYNC_ENABLED else "Auto-sync disabled",
        'next_bulk_sync': f"Within {AUTO_SYNC_CONFIG['bulk_interval_hours']} hours" if AUTO_SYNC_ENABLED else "Auto-sync disabled",
        'webengage': webengage_status
    })

@sync_bulk_bp.route('/webengage/status')
@login_required
@safe_json_response
def webengage_sync_status():
    """Get WebEngage sync status"""
    if not WEBENGAGE_AVAILABLE:
        return jsonify({
            'success': True,
            'available': False,
            'message': 'WebEngage sync module not available'
        })

    try:
        status = get_webengage_status()
        return jsonify({
            'success': True,
            'available': True,
            **status
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
    
@sync_bulk_bp.route('/webengage/toggle', methods=['POST'])
@login_required
@safe_json_response
def toggle_webengage_sync():
    """Toggle WebEngage sync on/off"""
    user_role = session.get('role')
    if user_role not in ['admin', 'manager']:
        return jsonify({'error': 'Admin or Manager role required'}), 403

    if not WEBENGAGE_AVAILABLE:
        return jsonify({
            'success': False,
            'error': 'WebEngage sync module not available'
        }), 400

    try:
        from webengage_sync import enable_webengage_sync, disable_webengage_sync, is_webengage_sync_enabled

        # Toggle the state
        if is_webengage_sync_enabled():
            disable_webengage_sync()
            new_state = False
        else:
            enable_webengage_sync()
            new_state = True

        print(f"🔄 WebEngage sync toggled to: {'ENABLED' if new_state else 'DISABLED'} by {session.get('name')}")

        return jsonify({
            'success': True,
            'webengage_sync_enabled': new_state,
            'message': f"WebEngage sync {'enabled' if new_state else 'disabled'}"
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
    
@sync_bulk_bp.route('/stores/list')
@login_required
@safe_json_response
def get_stores_list():
    """Get list of stores for dropdown"""
    user_store = session.get('store')
    user_role = session.get('role')

    if user_store == 'all':
        # Admin/Manager can see all stores
        stores = [{'value': store, 'label': store.title()} for store in STORES.keys()]
    else:
        # Regular user sees only their store
        stores = [{'value': user_store, 'label': user_store.title()}]

    # Get WebEngage status
    webengage_info = {
        'available': WEBENGAGE_AVAILABLE,
        'enabled': False
    }
    if WEBENGAGE_AVAILABLE:
        try:
            webengage_info['enabled'] = is_webengage_sync_enabled()
            webengage_info.update(get_webengage_status())
        except:
            pass

    return jsonify({
        'success': True,
        'stores': stores,
        'user_store': user_store,
        'user_role': user_role,
        'bulk_update_enabled': user_role in ['admin', 'manager'],
        'auto_sync_status': {
            'enabled': AUTO_SYNC_ENABLED,
            'main_interval': AUTO_SYNC_CONFIG['main_interval_minutes'],
            'bulk_interval': AUTO_SYNC_CONFIG['bulk_interval_hours']
        },
        'webengage_status': webengage_info
    })