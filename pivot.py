from flask import Blueprint, render_template, request, jsonify, session, current_app
import mysql.connector
from datetime import datetime, date, timedelta
from auth_routes import login_required
import traceback
import os


# Create blueprint
pivot_bp = Blueprint('pivot', __name__, url_prefix='/pivot')


# Store configuration - hardcoded for reliability
STORES_CONFIG = {
    'santacruz': {'table': 'santacruz', 'display_name': 'Santacruz'},
    'delhi': {'table': 'delhi', 'display_name': 'Delhi'},
    'pitampura': {'table': 'pitampura', 'display_name': 'Pitampura'},
    'ahmedabad': {'table': 'ahmedabad', 'display_name': 'Ahmedabad'},
    'surat': {'table': 'surat', 'display_name': 'Surat'},
    'hyderabad': {'table': 'hyderabad', 'display_name': 'Hyderabad'},
    'bangalore': {'table': 'bangalore', 'display_name': 'Bangalore'},
    'indore': {'table': 'indore', 'display_name': 'Indore'},
    'kalaghoda': {'table': 'kalaghoda', 'display_name': 'Kala Ghoda'},
    'ludhiana': {'table': 'ludhiana', 'display_name': 'Ludhiana'},
    'chennai': {'table': 'chennai', 'display_name': 'Chennai'},
    'chhatarpur': {'table': 'chhatarpur', 'display_name': 'Chhatarpur'}
}


# Allowed SPOC status values - UPDATED to match new names
ALLOWED_STATUSES = [
    'Alteration', 'Given to OC', 'Home Production', 'Out for trial', 
    'Outsource', 'QC Pending', 'Re-Work', 'Sold - Not Received', 'Supplier', 'Ready for Trial'
]


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def get_accessible_stores(user_store):
    """Get list of stores accessible to user"""
    if user_store == 'all':
        return list(STORES_CONFIG.keys())
    elif user_store in STORES_CONFIG:
        return [user_store]
    else:
        print(f"Invalid user store: {user_store}")
        return []


def safe_json_response(func):
    """Decorator to ensure all responses are valid JSON with error handling"""
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except mysql.connector.Error as e:
            print(f"Database error in {func.__name__}: {str(e)}")
            print(traceback.format_exc())
            return jsonify({
                'success': False,
                'error': f'Database error: {str(e)}',
                'function': func.__name__
            }), 500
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


@pivot_bp.route('/')
@login_required
def pivot_dashboard():
    """Main pivot dashboard page"""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')
    
    # Get accessible stores
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return render_template('error.html', 
                             error="No accessible stores found for your account"), 403
    
    return render_template('pivot.html',
                         user_store=user_store,
                         user_role=user_role,
                         accessible_stores=accessible_stores,
                         user_name=user_name)


@pivot_bp.route('/api/pivot-table')
@login_required
@safe_json_response
def get_pivot_table():
    """Get pivot table data with EDD-based date columns and SPOC status as rows"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    # Get accessible stores
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Determine which stores to query
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        
        # Initialize pivot structure with new date logic
        date_columns = [
            '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
            '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE'
        ]
        
        # Initialize pivot data structure
        pivot_data = {}
        column_totals = {col: 0 for col in date_columns}
        grand_total = 0
        
        # Query each store
        for store in stores_to_query:
            try:
                status_placeholders = ','.join(['%s'] * len(ALLOWED_STATUSES))
                
                query = f"""
                SELECT 
                    spoc_status,
                    edd,
                    CASE 
                        WHEN edd IS NULL THEN 'FALSE'
                        WHEN edd < CURDATE() THEN '1-Delay'
                        WHEN edd = CURDATE() THEN '2-Today'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 1 DAY) THEN '3-Tmrw'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 2 DAY) THEN '4-3 Days'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 3 DAY) THEN '5-4 Days'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 4 DAY) THEN '6-5 Days'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 5 DAY) THEN '7-6 Days'
                        WHEN edd = DATE_ADD(CURDATE(), INTERVAL 6 DAY) THEN '8-7 Days'
                        WHEN edd > DATE_ADD(CURDATE(), INTERVAL 6 DAY) THEN 'After 8 Days'
                        ELSE 'FALSE'
                    END as date_category
                FROM {store}
                WHERE spoc_status IS NOT NULL
                AND spoc_status IN ({status_placeholders})
                """
                
                cursor.execute(query, ALLOWED_STATUSES)
                results = cursor.fetchall()
                
                for result in results:
                    spoc_status = result['spoc_status']
                    date_category = result['date_category']
                    
                    # Initialize SPOC status row if not exists
                    if spoc_status not in pivot_data:
                        pivot_data[spoc_status] = {col: 0 for col in date_columns}
                        pivot_data[spoc_status]['total'] = 0
                    
                    # Increment counters
                    pivot_data[spoc_status][date_category] += 1
                    pivot_data[spoc_status]['total'] += 1
                    column_totals[date_category] += 1
                    grand_total += 1
                        
            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue
        
        # Convert to list format for easier frontend handling
        pivot_rows = []
        for spoc_status, data in pivot_data.items():
            row = {'spoc_status': spoc_status}
            row.update(data)
            pivot_rows.append(row)
        
        # Sort by SPOC status to match the updated order
        status_order = ['Alteration', 'Given to OC', 'Home Production', 'Out for trial', 
                       'Outsource', 'QC Pending', 'Re-Work', 'Sold - Not Received', 'Supplier', 'Ready for Trial']
        
        pivot_rows.sort(key=lambda x: status_order.index(x['spoc_status']) if x['spoc_status'] in status_order else 999)
        
        return jsonify({
            'success': True,
            'pivot_data': pivot_rows,
            'date_columns': date_columns,
            'column_totals': column_totals,
            'grand_total': grand_total,
            'selected_store': selected_store,
            'accessible_stores': accessible_stores,
            'stores_to_query': stores_to_query,
            'user_store': user_store,
            'allow_total_clicks': True
        })
        
    finally:
        if db:
            db.close()


@pivot_bp.route('/api/pivot-orders/<spoc_status>/<date_category>')
@login_required
@safe_json_response
def get_pivot_orders(spoc_status, date_category):
    """Get orders for specific SPOC status and date category combination"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    # Get accessible stores and validate access
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Determine which stores to query
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    # Validate inputs
    valid_date_categories = [
        '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
        '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE'
    ]
    
    if date_category not in valid_date_categories:
        return jsonify({'success': False, 'error': 'Invalid date category'}), 400
        
    if spoc_status not in ALLOWED_STATUSES:
        return jsonify({'success': False, 'error': 'Invalid SPOC status'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        all_orders = []
        
        for store in stores_to_query:
            try:
                # Determine date condition based on category
                if date_category == 'FALSE':
                    date_condition = "AND edd IS NULL"
                elif date_category == '1-Delay':
                    date_condition = "AND edd < CURDATE()"
                elif date_category == '2-Today':
                    date_condition = "AND edd = CURDATE()"
                elif date_category == '3-Tmrw':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 1 DAY)"
                elif date_category == '4-3 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 2 DAY)"
                elif date_category == '5-4 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 3 DAY)"
                elif date_category == '6-5 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 4 DAY)"
                elif date_category == '7-6 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 5 DAY)"
                elif date_category == '8-7 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 6 DAY)"
                elif date_category == 'After 8 Days':
                    date_condition = "AND edd > DATE_ADD(CURDATE(), INTERVAL 6 DAY)"
                
                query = f"""
                SELECT 
                    id, order_invoice, invoice_order_converted, sgcode_invoice_details, client_name, client_number,
                    kalki_expert, rack, email, date, edd, category, mto_rts, spoc_status,
                    image_link, final_amount,
                    CASE 
                        WHEN edd IS NULL THEN NULL
                        WHEN edd < CURDATE() THEN DATEDIFF(CURDATE(), edd)
                        ELSE 0
                    END as delay_days
                FROM {store}
                WHERE spoc_status = %s
                {date_condition}
                ORDER BY edd ASC, date DESC
                """
                
                cursor.execute(query, [spoc_status])
                store_orders = cursor.fetchall()
                
                # Add store info to each order
                for order in store_orders:
                    order['store'] = store
                    order['store_display'] = STORES_CONFIG[store]['display_name']
                
                all_orders.extend(store_orders)
                
            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue
        
        # Process orders data
        processed_orders = []
        for order in all_orders:
            # Format dates
            if order.get('date'):
                if isinstance(order['date'], date):
                    order['date_formatted'] = order['date'].strftime('%Y-%m-%d')
                    order['formatted_date'] = order['date'].strftime('%d/%m/%Y')
                else:
                    order['date_formatted'] = str(order['date'])
                    order['formatted_date'] = str(order['date'])
            else:
                order['date_formatted'] = ''
                order['formatted_date'] = 'N/A'
                
            if order.get('edd'):
                if isinstance(order['edd'], date):
                    order['edd_formatted'] = order['edd'].strftime('%Y-%m-%d')
                else:
                    order['edd_formatted'] = str(order['edd'])
            else:
                order['edd_formatted'] = 'N/A'
            
            # Process image link
            order['image_thumbnail'] = None
            order['image_full'] = None
            
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link:
                    if not image_link.startswith(('http://', 'https://')):
                        if len(image_link) > 10 and '/' not in image_link:
                            order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
                            order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        order['image_thumbnail'] = image_link
                        order['image_full'] = image_link
            
            # Format final_amount
            if order.get('final_amount') is not None:
                try:
                    amount = float(order['final_amount'])
                    order['formatted_amount'] = f"₹{amount:,.2f}"
                except (ValueError, TypeError):
                    order['formatted_amount'] = 'N/A'
            else:
                order['formatted_amount'] = 'N/A'
            
            # Add delay flag based on new logic
            delay_days = order.get('delay_days', 0)
            if date_category == 'FALSE':
                order['delay_flag'] = "no-edd"
            elif date_category == '1-Delay':
                if delay_days is not None and delay_days > 0:
                    if delay_days <= 3:
                        order['delay_flag'] = f"{delay_days}d-minor"
                    elif delay_days <= 7:
                        order['delay_flag'] = f"{delay_days}d-warning"
                    else:
                        order['delay_flag'] = f"{delay_days}d-critical"
                else:
                    order['delay_flag'] = "delayed"
            else:
                order['delay_flag'] = "on-time"
            
            # Clean text fields
            text_fields = ['client_name', 'client_number', 'kalki_expert', 'sgcode_invoice_details',
                          'order_invoice', 'category', 'spoc_status', 'email', 'rack']
            
            for field in text_fields:
                if order.get(field) is not None:
                    if isinstance(order[field], str):
                        order[field] = order[field].strip()
                        if order[field] == '':
                            order[field] = None
                else:
                    order[field] = None
            
            processed_orders.append(order)
        
        return jsonify({
            'success': True,
            'spoc_status': spoc_status,
            'date_category': date_category,
            'selected_store': selected_store,
            'stores_queried': stores_to_query,
            'orders': processed_orders,
            'count': len(processed_orders)
        })
        
    finally:
        if db:
            db.close()


@pivot_bp.route('/api/stores/list')
@login_required
@safe_json_response
def get_stores_list():
    """Get list of available stores for dropdown"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    stores = []
    
    # Add "All Stores" option only for admin users
    if user_store == 'all':
        stores.append({
            'value': 'all',
            'label': 'All Stores'
        })
    
    # Add individual stores
    for store in accessible_stores:
        stores.append({
            'value': store,
            'label': STORES_CONFIG[store]['display_name']
        })
    
    return jsonify({
        'success': True,
        'stores': stores,
        'user_store': user_store,
        'accessible_stores': accessible_stores
    })


@pivot_bp.route('/api/test-connection')
@login_required
@safe_json_response
def test_connection():
    """Test database and configuration"""
    user_store = session.get('store')
    accessible_stores = get_accessible_stores(user_store)
    
    db = get_db()
    if not db:
        return jsonify({
            'success': False,
            'error': 'Database connection failed'
        })
    
    try:
        cursor = db.cursor()
        test_results = {}
        
        for store in accessible_stores:
            try:
                cursor.execute(f"SELECT COUNT(*) FROM {store} LIMIT 1")
                count = cursor.fetchone()[0]
                test_results[store] = {'status': 'OK', 'count': count}
            except Exception as e:
                test_results[store] = {'status': 'ERROR', 'error': str(e)}
        
        return jsonify({
            'success': True,
            'user_store': user_store,
            'accessible_stores': accessible_stores,
            'stores_config': list(STORES_CONFIG.keys()),
            'allowed_statuses': ALLOWED_STATUSES,
            'test_results': test_results
        })
        
    finally:
        if db:
            db.close()


# Legacy routes for backward compatibility
@pivot_bp.route('/api/delay-analysis')
@login_required
@safe_json_response
def get_delay_analysis():
    """Legacy route - redirects to new pivot table format"""
    return get_pivot_table()


@pivot_bp.route('/api/delay-orders/<category>')
@login_required
@safe_json_response  
def get_delay_orders_by_category(category):
    """Legacy route for delay orders by category only - maps to new date categories"""
    # Map old categories to new date categories
    category_mapping = {
        'No Delay': '2-Today',
        '1-Day Delay': '1-Delay',
        '2-Day Delay': '1-Delay',
        '3-Day Delay': '1-Delay',
        '4-Day Delay': '1-Delay',
        '5-Day Delay': '1-Delay',
        '6-Day Delay': '1-Delay',
        '7-Day Delay': '1-Delay',
        'After 7-Day Delay': '1-Delay'
    }
    
    mapped_category = category_mapping.get(category, '1-Delay')
    first_spoc_status = ALLOWED_STATUSES[0]
    return get_pivot_orders(first_spoc_status, mapped_category)


@pivot_bp.route('/api/pivot-orders-by-date/<date_category>')
@login_required
@safe_json_response
def get_pivot_orders_by_date(date_category):
    """Get all orders for a specific date category across all SPOC statuses"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    valid_date_categories = [
        '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
        '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE'
    ]
    
    if date_category not in valid_date_categories:
        return jsonify({'success': False, 'error': 'Invalid date category'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        all_orders = []
        
        for store in stores_to_query:
            try:
                if date_category == 'FALSE':
                    date_condition = "AND edd IS NULL"
                elif date_category == '1-Delay':
                    date_condition = "AND edd < CURDATE()"
                elif date_category == '2-Today':
                    date_condition = "AND edd = CURDATE()"
                elif date_category == '3-Tmrw':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 1 DAY)"
                elif date_category == '4-3 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 2 DAY)"
                elif date_category == '5-4 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 3 DAY)"
                elif date_category == '6-5 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 4 DAY)"
                elif date_category == '7-6 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 5 DAY)"
                elif date_category == '8-7 Days':
                    date_condition = "AND edd = DATE_ADD(CURDATE(), INTERVAL 6 DAY)"
                elif date_category == 'After 8 Days':
                    date_condition = "AND edd > DATE_ADD(CURDATE(), INTERVAL 6 DAY)"
                
                status_placeholders = ','.join(['%s'] * len(ALLOWED_STATUSES))
                
                query = f"""
                SELECT 
                    id, order_invoice, invoice_order_converted, sgcode_invoice_details, client_name, client_number,
                    kalki_expert, rack, email, date, edd, category, mto_rts, spoc_status,
                    image_link, final_amount,
                    CASE 
                        WHEN edd IS NULL THEN NULL
                        WHEN edd < CURDATE() THEN DATEDIFF(CURDATE(), edd)
                        ELSE 0
                    END as delay_days
                FROM {store}
                WHERE spoc_status IN ({status_placeholders})
                {date_condition}
                ORDER BY spoc_status, edd ASC, date DESC
                """
                
                cursor.execute(query, ALLOWED_STATUSES)
                store_orders = cursor.fetchall()
                
                for order in store_orders:
                    order['store'] = store
                    order['store_display'] = STORES_CONFIG[store]['display_name']
                
                all_orders.extend(store_orders)
                
            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue
        
        processed_orders = []
        for order in all_orders:
            if order.get('date'):
                if isinstance(order['date'], date):
                    order['date_formatted'] = order['date'].strftime('%Y-%m-%d')
                    order['formatted_date'] = order['date'].strftime('%d/%m/%Y')
                else:
                    order['date_formatted'] = str(order['date'])
                    order['formatted_date'] = str(order['date'])
            else:
                order['date_formatted'] = ''
                order['formatted_date'] = 'N/A'
                
            if order.get('edd'):
                if isinstance(order['edd'], date):
                    order['edd_formatted'] = order['edd'].strftime('%Y-%m-%d')
                else:
                    order['edd_formatted'] = str(order['edd'])
            else:
                order['edd_formatted'] = 'N/A'
            
            order['image_thumbnail'] = None
            order['image_full'] = None
            
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link:
                    if not image_link.startswith(('http://', 'https://')):
                        if len(image_link) > 10 and '/' not in image_link:
                            order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
                            order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        order['image_thumbnail'] = image_link
                        order['image_full'] = image_link
            
            if order.get('final_amount') is not None:
                try:
                    amount = float(order['final_amount'])
                    order['formatted_amount'] = f"₹{amount:,.2f}"
                except (ValueError, TypeError):
                    order['formatted_amount'] = 'N/A'
            else:
                order['formatted_amount'] = 'N/A'
            
            delay_days = order.get('delay_days', 0)
            if date_category == 'FALSE':
                order['delay_flag'] = "no-edd"
            elif date_category == '1-Delay':
                if delay_days is not None and delay_days > 0:
                    if delay_days <= 3:
                        order['delay_flag'] = f"{delay_days}d-minor"
                    elif delay_days <= 7:
                        order['delay_flag'] = f"{delay_days}d-warning"
                    else:
                        order['delay_flag'] = f"{delay_days}d-critical"
                else:
                    order['delay_flag'] = "delayed"
            else:
                order['delay_flag'] = "on-time"
            
            text_fields = ['client_name', 'client_number', 'kalki_expert', 'sgcode_invoice_details',
                          'order_invoice', 'category', 'spoc_status', 'email', 'rack']
            
            for field in text_fields:
                if order.get(field) is not None:
                    if isinstance(order[field], str):
                        order[field] = order[field].strip()
                        if order[field] == '':
                            order[field] = None
                else:
                    order[field] = None
            
            processed_orders.append(order)
        
        return jsonify({
            'success': True,
            'date_category': date_category,
            'selected_store': selected_store,
            'stores_queried': stores_to_query,
            'orders': processed_orders,
            'count': len(processed_orders)
        })
        
    finally:
        if db:
            db.close()


@pivot_bp.route('/api/pivot-orders-by-status/<spoc_status>')
@login_required
@safe_json_response
def get_pivot_orders_by_status(spoc_status):
    """Get all orders for a specific SPOC status across all date categories"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    if spoc_status not in ALLOWED_STATUSES:
        return jsonify({'success': False, 'error': 'Invalid SPOC status'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        all_orders = []
        
        for store in stores_to_query:
            try:
                query = f"""
                SELECT 
                    id, order_invoice, invoice_order_converted, sgcode_invoice_details, client_name, client_number,
                    kalki_expert, rack, email, date, edd, category, mto_rts, spoc_status,
                    image_link, final_amount,
                    CASE 
                        WHEN edd IS NULL THEN NULL
                        WHEN edd < CURDATE() THEN DATEDIFF(CURDATE(), edd)
                        ELSE 0
                    END as delay_days
                FROM {store}
                WHERE spoc_status = %s
                ORDER BY edd ASC, date DESC
                """
                
                cursor.execute(query, [spoc_status])
                store_orders = cursor.fetchall()
                
                for order in store_orders:
                    order['store'] = store
                    order['store_display'] = STORES_CONFIG[store]['display_name']
                
                all_orders.extend(store_orders)
                
            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue
        
        processed_orders = []
        for order in all_orders:
            if order.get('date'):
                if isinstance(order['date'], date):
                    order['date_formatted'] = order['date'].strftime('%Y-%m-%d')
                    order['formatted_date'] = order['date'].strftime('%d/%m/%Y')
                else:
                    order['date_formatted'] = str(order['date'])
                    order['formatted_date'] = str(order['date'])
            else:
                order['date_formatted'] = ''
                order['formatted_date'] = 'N/A'
                
            if order.get('edd'):
                if isinstance(order['edd'], date):
                    order['edd_formatted'] = order['edd'].strftime('%Y-%m-%d')
                    edd_date = order['edd']
                    today = date.today()
                    if edd_date < today:
                        date_cat = '1-Delay'
                    elif edd_date == today:
                        date_cat = '2-Today'
                    elif edd_date == today + timedelta(days=1):
                        date_cat = '3-Tmrw'
                    elif edd_date == today + timedelta(days=2):
                        date_cat = '4-3 Days'
                    elif edd_date == today + timedelta(days=3):
                        date_cat = '5-4 Days'
                    elif edd_date == today + timedelta(days=4):
                        date_cat = '6-5 Days'
                    elif edd_date == today + timedelta(days=5):
                        date_cat = '7-6 Days'
                    elif edd_date == today + timedelta(days=6):
                        date_cat = '8-7 Days'
                    else:
                        date_cat = 'After 8 Days'
                    order['date_category'] = date_cat
                else:
                    order['edd_formatted'] = str(order['edd'])
                    order['date_category'] = 'FALSE'
            else:
                order['edd_formatted'] = 'N/A'
                order['date_category'] = 'FALSE'
            
            order['image_thumbnail'] = None
            order['image_full'] = None
            
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link:
                    if not image_link.startswith(('http://', 'https://')):
                        if len(image_link) > 10 and '/' not in image_link:
                            order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
                            order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        order['image_thumbnail'] = image_link
                        order['image_full'] = image_link
            
            if order.get('final_amount') is not None:
                try:
                    amount = float(order['final_amount'])
                    order['formatted_amount'] = f"₹{amount:,.2f}"
                except (ValueError, TypeError):
                    order['formatted_amount'] = 'N/A'
            else:
                order['formatted_amount'] = 'N/A'
            
            delay_days = order.get('delay_days', 0)
            date_cat = order.get('date_category', 'FALSE')
            if date_cat == 'FALSE':
                order['delay_flag'] = "no-edd"
            elif date_cat == '1-Delay':
                if delay_days is not None and delay_days > 0:
                    if delay_days <= 3:
                        order['delay_flag'] = f"{delay_days}d-minor"
                    elif delay_days <= 7:
                        order['delay_flag'] = f"{delay_days}d-warning"
                    else:
                        order['delay_flag'] = f"{delay_days}d-critical"
                else:
                    order['delay_flag'] = "delayed"
            else:
                order['delay_flag'] = "on-time"
            
            text_fields = ['client_name', 'client_number', 'kalki_expert', 'sgcode_invoice_details',
                          'order_invoice', 'invoice_order_converted', 'category', 'spoc_status', 'email', 'rack']
            
            for field in text_fields:
                if order.get(field) is not None:
                    if isinstance(order[field], str):
                        order[field] = order[field].strip()
                        if order[field] == '':
                            order[field] = None
                else:
                    order[field] = None
            
            processed_orders.append(order)
        
        return jsonify({
            'success': True,
            'spoc_status': spoc_status,
            'selected_store': selected_store,
            'stores_queried': stores_to_query,
            'orders': processed_orders,
            'count': len(processed_orders)
        })
        
    finally:
        if db:
            db.close()
