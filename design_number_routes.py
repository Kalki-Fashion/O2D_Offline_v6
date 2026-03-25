# design_number_routes.py - Kalki Design Number Management Routes
"""
This module handles automatic population of Kalki Design Numbers
from IMS Master database based on SG Code matching.

Database Setup:
- Same MySQL server
- Database 1: kalki_o2d_offline (O2D orders)
- Database 2: ims_master (Product inventory with table: product_inventory)

Read-only access to ims_master, updates only kalki_o2d_offline.
"""

from flask import Blueprint, request, jsonify, session
import mysql.connector
from auth_routes import login_required
import os
from dotenv import load_dotenv
from flask import Blueprint, request, jsonify, session, render_template, redirect, flash, url_for, current_app


load_dotenv()

# Global progress tracking dictionary
batch_progress = {}

# Auto-scheduler state
_design_scheduler_initialized = False
_last_auto_run = None

# Create blueprint
design_number_bp = Blueprint('design_number', __name__)

# Store configuration
STORES = {
    'santacruz': {'table': 'santacruz'},
    'delhi': {'table': 'delhi'},
    'pitampura': {'table': 'pitampura'},
    'ahmedabad': {'table': 'ahmedabad'},
    'surat': {'table': 'surat'},
    'hyderabad': {'table': 'hyderabad'},
    'bangalore': {'table': 'bangalore'},
    'indore': {'table': 'indore'},
    'kalaghoda': {'table': 'kalaghoda'},
    'ludhiana': {'table': 'ludhiana'},
    'chennai': {'table': 'chennai'},
    'chhatarpur': {'table': 'chhatarpur'}
}


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def safe_json_response(func):
    """Decorator to ensure all responses are valid JSON"""
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f"Error in {func.__name__}: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e),
                'function': func.__name__
            }), 500
    wrapper.__name__ = func.__name__
    return wrapper


def fetch_design_number_from_ims(sgcode):
    """
    Fetch Kalki design number from IMS master database based on SG Code.
    Read-only operation - no changes to ims_master.
    
    Queries: ims_master.product_inventory table
    Columns: sgcode → kalki_design_no
    
    Args:
        sgcode: SG Code to look up
        
    Returns:
        Design number string or None if not found
    """
    if not sgcode or str(sgcode).strip() == '':
        return None
    
    try:
        db = get_db()
        if not db:
            print("Failed to connect to database server")
            return None
        
        cursor = db.cursor(dictionary=True)
        
        # Read-only query to product_inventory table in ims_master database
        # CORRECTED: Column name is kalki_design_no (not k_design_no)
        query = "SELECT `kalki_design_no` FROM `ims_master`.`product_inventory` WHERE `sgcode` = %s LIMIT 1"
        cursor.execute(query, (str(sgcode).strip(),))
        result = cursor.fetchone()
        
        cursor.close()
        db.close()
        
        if result and result.get('kalki_design_no'):
            design_no = str(result['kalki_design_no']).strip()
            print(f"✓ Found design number {design_no} for SG Code {sgcode}")
            return design_no
        else:
            print(f"✗ No design number found for SG Code {sgcode}")
            return None
        
    except Exception as e:
        print(f"Error fetching design number from IMS for SG Code {sgcode}: {e}")
        return None



def update_design_number_in_o2d(store_table, order_id, design_number):
    """
    Update kalki_design_number in the O2D store table.
    Only updates kalki_o2d_offline database, never touches ims_master.
    
    Args:
        store_table: Name of the store table
        order_id: Order ID to update
        design_number: Design number to set
        
    Returns:
        True if successful, False otherwise
    """
    try:
        db = get_db()
        if not db:
            return False
        
        cursor = db.cursor()
        
        # Update kalki_o2d_offline database only
        query = f"UPDATE `kalki_o2d_offline`.`{store_table}` SET `kalki_design_number` = %s WHERE `id` = %s"
        cursor.execute(query, (design_number, order_id))
        db.commit()
        
        rows_affected = cursor.rowcount
        cursor.close()
        db.close()
        
        if rows_affected > 0:
            print(f"✓ Updated design number {design_number} for order {order_id} in {store_table}")
            return True
        else:
            print(f"✗ No rows updated for order {order_id} in {store_table}")
            return False
        
    except Exception as e:
        print(f"Error updating design number in {store_table} for order {order_id}: {e}")
        return False


@design_number_bp.route('/api/fetch-design-number', methods=['POST'])
@login_required
@safe_json_response
def fetch_and_update_design_number():
    """
    API endpoint to fetch design number from IMS and update O2D database.
    Can be used for single order or triggered automatically on order entry.
    """
    try:
        data = request.get_json() or {}
        order_id = data.get('order_id')
        store = data.get('store')
        sgcode = data.get('sgcode_invoice_details', '').strip()
        
        # Validate required parameters
        if not order_id or not store:
            return jsonify({
                'success': False,
                'error': 'Missing required parameters: order_id and store'
            }), 400
        
        # Validate store access
        user_store = session.get('store')
        if user_store != 'all' and user_store != store:
            return jsonify({
                'success': False,
                'error': 'Access denied to this store'
            }), 403
        
        if store not in STORES:
            return jsonify({
                'success': False,
                'error': f'Invalid store: {store}'
            }), 400
        
        table_name = STORES[store]['table']
        
        # If sgcode not provided, fetch it from database
        if not sgcode:
            db = get_db()
            if not db:
                return jsonify({
                    'success': False,
                    'error': 'Database connection failed'
                }), 500
            
            cursor = db.cursor(dictionary=True)
            cursor.execute(
                f"SELECT `sgcode_invoice_details` FROM `kalki_o2d_offline`.`{table_name}` WHERE `id` = %s",
                (order_id,)
            )
            order = cursor.fetchone()
            cursor.close()
            db.close()
            
            if not order:
                return jsonify({
                    'success': False,
                    'error': f'Order {order_id} not found in {store}'
                }), 404
            
            sgcode = str(order.get('sgcode_invoice_details', '')).strip()
        
        # Check if sgcode exists
        if not sgcode:
            return jsonify({
                'success': False,
                'error': 'No SG Code found for this order'
            }), 400
        
        # Fetch design number from IMS (read-only)
        design_number = fetch_design_number_from_ims(sgcode)
        
        if not design_number:
            return jsonify({
                'success': False,
                'error': f'No matching design number found in IMS master for SG Code: {sgcode}'
            }), 404
        
        # Update O2D database
        success = update_design_number_in_o2d(table_name, order_id, design_number)
        
        if success:
            return jsonify({
                'success': True,
                'design_number': design_number,
                'sgcode': sgcode,
                'message': f'Design number {design_number} updated successfully'
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to update design number in database'
            }), 500
        
    except Exception as e:
        print(f"Error in fetch_and_update_design_number: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@design_number_bp.route('/api/batch-update-design-numbers', methods=['POST'])
@login_required
@safe_json_response
def batch_update_design_numbers():
    """
    OPTIMIZED: Batch update with real-time progress tracking
    """
    try:
        user_role = session.get('role')
        if user_role != 'admin':
            return jsonify({
                'success': False,
                'error': 'Admin access required for batch operations'
            }), 403
        
        data = request.get_json() or {}
        store = data.get('store')
        
        if not store:
            return jsonify({'success': False, 'error': 'Store parameter required'}), 400
        
        if store not in STORES:
            return jsonify({'success': False, 'error': f'Invalid store: {store}'}), 400
        
        table_name = STORES[store]['table']
        chunk_size = 2000
        
        # Initialize progress tracking
        batch_progress[store] = {
            'status': 'running',
            'current': 0,
            'total': 0,
            'percent': 0,
            'updated': 0,
            'failed': 0
        }
        
        db = get_db()
        if not db:
            batch_progress[store]['status'] = 'error'
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        
        # Get total count
        count_query = f"""
            SELECT COUNT(*) as total
            FROM `kalki_o2d_offline`.`{table_name}` 
            WHERE `sgcode_invoice_details` IS NOT NULL 
            AND `sgcode_invoice_details` != '' 
            AND (`kalki_design_number` IS NULL OR `kalki_design_number` = '')
        """
        cursor.execute(count_query)
        total_count = cursor.fetchone()['total']
        
        batch_progress[store]['total'] = total_count
        
        if total_count == 0:
            batch_progress[store]['status'] = 'completed'
            cursor.close()
            db.close()
            return jsonify({
                'success': True,
                'message': 'No orders found to update',
                'updated': 0,
                'failed': 0,
                'total_processed': 0
            })
        
        print(f"[{store}] Found {total_count} orders to process")
        
        # Process in chunks
        total_updated = 0
        total_failed = 0
        offset = 0
        
        while offset < total_count:
            # Update progress
            batch_progress[store]['current'] = offset
            batch_progress[store]['percent'] = int((offset / total_count) * 100) if total_count > 0 else 0
            
            print(f"[{store}] Processing: {offset}/{total_count} ({batch_progress[store]['percent']}%)")
            
            # Fetch chunk
            chunk_query = f"""
                SELECT `id`, `sgcode_invoice_details` 
                FROM `kalki_o2d_offline`.`{table_name}` 
                WHERE `sgcode_invoice_details` IS NOT NULL 
                AND `sgcode_invoice_details` != '' 
                AND (`kalki_design_number` IS NULL OR `kalki_design_number` = '')
                LIMIT {chunk_size} OFFSET {offset}
            """
            cursor.execute(chunk_query)
            orders = cursor.fetchall()
            
            if not orders:
                break
            
            # Get unique SG codes
            sgcodes = list(set([str(order['sgcode_invoice_details']).strip() 
                              for order in orders if order['sgcode_invoice_details']]))
            
            if sgcodes:
                # Bulk fetch from IMS
                ims_cursor = db.cursor(dictionary=True)
                placeholders = ','.join(['%s'] * len(sgcodes))
                ims_query = f"""
                    SELECT `sgcode`, `kalki_design_no` 
                    FROM `ims_master`.`product_inventory` 
                    WHERE `sgcode` IN ({placeholders})
                """
                ims_cursor.execute(ims_query, sgcodes)
                ims_results = ims_cursor.fetchall()
                ims_cursor.close()
                
                # Create mapping
                design_map = {}
                for row in ims_results:
                    if row.get('kalki_design_no'):
                        design_map[str(row['sgcode']).strip()] = str(row['kalki_design_no']).strip()
                
                # Build bulk update
                update_cases = []
                update_ids = []
                
                for order in orders:
                    order_id = order['id']
                    sgcode = str(order['sgcode_invoice_details']).strip()
                    
                    if sgcode in design_map:
                        design_number = design_map[sgcode].replace("'", "''")
                        update_cases.append(f"WHEN {order_id} THEN '{design_number}'")
                        update_ids.append(order_id)
                
                # Execute bulk update
                if update_cases:
                    update_cursor = db.cursor()
                    ids_placeholder = ','.join(map(str, update_ids))
                    
                    bulk_update_query = f"""
                        UPDATE `kalki_o2d_offline`.`{table_name}`
                        SET `kalki_design_number` = CASE `id`
                            {' '.join(update_cases)}
                        END
                        WHERE `id` IN ({ids_placeholder})
                    """
                    
                    update_cursor.execute(bulk_update_query)
                    db.commit()
                    update_cursor.close()
                    
                    chunk_updated = len(update_ids)
                    chunk_failed = len(orders) - chunk_updated
                    
                    total_updated += chunk_updated
                    total_failed += chunk_failed
                    
                    # Update progress counters
                    batch_progress[store]['updated'] = total_updated
                    batch_progress[store]['failed'] = total_failed
                    
                    print(f"[{store}] Chunk: {chunk_updated} updated, {chunk_failed} not found")
                else:
                    total_failed += len(orders)
                    batch_progress[store]['failed'] = total_failed
            else:
                total_failed += len(orders)
                batch_progress[store]['failed'] = total_failed
            
            offset += chunk_size
        
        # Mark as completed
        batch_progress[store]['status'] = 'completed'
        batch_progress[store]['current'] = total_count
        batch_progress[store]['percent'] = 100
        
        cursor.close()
        db.close()
        
        print(f"[{store}] COMPLETE: {total_updated} updated, {total_failed} failed")
        
        return jsonify({
            'success': True,
            'store': store,
            'total_processed': total_updated + total_failed,
            'updated': total_updated,
            'failed': total_failed,
            'message': f'Batch update completed: {total_updated} updated, {total_failed} failed'
        })
        
    except Exception as e:
        if store:
            batch_progress[store]['status'] = 'error'
            batch_progress[store]['error'] = str(e)
        print(f"[{store}] ERROR: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500





@design_number_bp.route('/api/check-ims-connection', methods=['GET'])
@login_required
@safe_json_response
def check_ims_connection():
    """
    Health check endpoint to verify IMS database connectivity.
    """
    try:
        db = get_db()
        if db:
            cursor = db.cursor()
            # CORRECTED: Column name is kalki_design_no
            cursor.execute("SELECT COUNT(*) as count FROM `ims_master`.`product_inventory`")
            result = cursor.fetchone()
            count = result[0] if result else 0
            cursor.close()
            db.close()
            
            return jsonify({
                'success': True,
                'connected': True,
                'total_records': count,
                'message': 'IMS database connection successful'
            })
        else:
            return jsonify({
                'success': False,
                'connected': False,
                'message': 'Failed to connect to database server'
            }), 500
            
    except Exception as e:
        return jsonify({
            'success': False,
            'connected': False,
            'error': str(e)
        }), 500



# Helper function to be called from other modules
def auto_populate_design_number(store_table, order_id, sgcode_invoice_details):
    """
    Helper function to automatically populate design number.
    Can be imported and called from other routes (e.g., order entry).
    
    Usage:
        from design_number_routes import auto_populate_design_number
        auto_populate_design_number('santacruz', 123, 'ABC123')
    
    Args:
        store_table: Name of the store table
        order_id: Order ID
        sgcode_invoice_details: SG Code from invoice
        
    Returns:
        Design number if successful, None otherwise
    """
    if not sgcode_invoice_details or str(sgcode_invoice_details).strip() == '':
        return None
    
    try:
        # Fetch from IMS (read-only)
        design_number = fetch_design_number_from_ims(sgcode_invoice_details)
        
        if design_number:
            # Update O2D database
            success = update_design_number_in_o2d(store_table, order_id, design_number)
            if success:
                return design_number
        
        return None
        
    except Exception as e:
        print(f"Error in auto_populate_design_number: {e}")
        return None
    

@design_number_bp.route('/api/batch-progress/<store>')
@login_required
@safe_json_response
def get_batch_progress(store):
    """Get real-time progress for batch update"""
    progress = batch_progress.get(store, {
        'status': 'idle',
        'current': 0,
        'total': 0,
        'percent': 0,
        'updated': 0,
        'failed': 0
    })
    return jsonify(progress)

@design_number_bp.route('/admin')
@login_required
def design_number_admin():
    """Admin page for batch design number updates"""
    user_role = session.get('role')
    if user_role != 'admin':
        flash('Admin access required', 'error')
        return redirect(url_for('dashboard'))
    
    return render_template('design_number_admin.html')


def auto_update_all_design_numbers():
    """
    Scheduled job: batch update design numbers for ALL stores.
    Runs daily at 10:30 PM IST. Only updates records missing design numbers.
    """
    global _last_auto_run
    from datetime import datetime
    import pytz

    ist = pytz.timezone('Asia/Kolkata')
    run_time = datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')
    print(f"[Design Auto-Update] Starting scheduled run at {run_time}")

    stores = list(STORES.keys())
    total_updated = 0
    total_failed = 0

    for store in stores:
        table_name = STORES[store]['table']
        try:
            from flask import current_app
            app = current_app._get_current_object()
            with app.app_context():
                db = get_db()
                if not db:
                    print(f"[Design Auto-Update] DB connection failed for {store}")
                    continue

                cursor = db.cursor(dictionary=True)

                # Get records with SG code but no design number
                cursor.execute(f"""
                    SELECT `id`, `sgcode_invoice_details`
                    FROM `kalki_o2d_offline`.`{table_name}`
                    WHERE `sgcode_invoice_details` IS NOT NULL
                    AND `sgcode_invoice_details` != ''
                    AND (`kalki_design_number` IS NULL OR `kalki_design_number` = '')
                """)
                orders = cursor.fetchall()

                if not orders:
                    cursor.close()
                    db.close()
                    print(f"[Design Auto-Update] {store}: nothing to update")
                    continue

                sgcodes = list(set([str(o['sgcode_invoice_details']).strip() for o in orders if o['sgcode_invoice_details']]))
                placeholders = ','.join(['%s'] * len(sgcodes))
                cursor.execute(f"""
                    SELECT `sgcode`, `kalki_design_no`
                    FROM `ims_master`.`product_inventory`
                    WHERE `sgcode` IN ({placeholders})
                """, sgcodes)
                ims_rows = cursor.fetchall()
                cursor.close()

                design_map = {str(r['sgcode']).strip(): str(r['kalki_design_no']).strip()
                              for r in ims_rows if r.get('kalki_design_no')}

                update_cases = []
                update_ids = []
                for order in orders:
                    sgcode = str(order['sgcode_invoice_details']).strip()
                    if sgcode in design_map:
                        dn = design_map[sgcode].replace("'", "''")
                        update_cases.append(f"WHEN {order['id']} THEN '{dn}'")
                        update_ids.append(order['id'])

                if update_cases:
                    ids_placeholder = ','.join(map(str, update_ids))
                    upd_cursor = db.cursor()
                    upd_cursor.execute(f"""
                        UPDATE `kalki_o2d_offline`.`{table_name}`
                        SET `kalki_design_number` = CASE `id`
                            {' '.join(update_cases)}
                        END
                        WHERE `id` IN ({ids_placeholder})
                    """)
                    db.commit()
                    upd_cursor.close()

                db.close()
                store_updated = len(update_ids)
                store_failed = len(orders) - store_updated
                total_updated += store_updated
                total_failed += store_failed
                print(f"[Design Auto-Update] {store}: {store_updated} updated, {store_failed} not found in IMS")

        except Exception as e:
            print(f"[Design Auto-Update] Error for {store}: {e}")

    _last_auto_run = run_time
    print(f"[Design Auto-Update] Done — total updated: {total_updated}, failed: {total_failed}")


def init_design_number_scheduler(scheduler, app):
    """
    Register the daily 10:30 PM design number auto-update job
    on the provided APScheduler BackgroundScheduler instance.
    Call this from app.py after init_autosync_scheduler().
    """
    global _design_scheduler_initialized
    if _design_scheduler_initialized:
        return

    from apscheduler.triggers.cron import CronTrigger

    def _job():
        with app.app_context():
            auto_update_all_design_numbers()

    scheduler.add_job(
        func=_job,
        trigger=CronTrigger(hour=22, minute=30, timezone='Asia/Kolkata'),
        id='design_number_daily_update',
        name='Daily 10:30 PM Design Number Auto-Update',
        replace_existing=True
    )
    _design_scheduler_initialized = True
    print("[Design Auto-Update] Scheduled daily at 10:30 PM IST")


@design_number_bp.route('/api/auto-sync-status')
@login_required
def design_auto_sync_status():
    """Return the auto-sync schedule info and last run time"""
    return jsonify({
        'enabled': _design_scheduler_initialized,
        'schedule': 'Daily at 10:30 PM IST',
        'last_run': _last_auto_run or 'Not run yet'
    })


# Export the blueprint
__all__ = ['design_number_bp', 'auto_populate_design_number', 'init_design_number_scheduler']
