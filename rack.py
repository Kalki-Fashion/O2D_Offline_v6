from flask import Blueprint, render_template, request, jsonify, session, current_app
import mysql.connector
from datetime import datetime, date
from auth_routes import login_required
import traceback


# Create blueprint
rack_bp = Blueprint('rack', __name__, url_prefix='/rack')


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
    'chhatarpur': {'table' :'chhatapur' , 'display_name': 'Chhatarpur'}
}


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


@rack_bp.route('/api/stores')
@login_required
@safe_json_response
def get_stores():
    """Get list of accessible stores for dropdown"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    stores = []
    for store in accessible_stores:
        stores.append({
            'value': store,
            'label': STORES_CONFIG[store]['display_name']
        })
    
    return jsonify({
        'success': True,
        'stores': stores,
        'user_store': user_store
    })


@rack_bp.route('/api/racks')
@login_required
@safe_json_response
def get_racks():
    """Get list of unique rack values from selected stores"""
    user_store = session.get('store')
    selected_stores = request.args.getlist('stores[]')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Validate selected stores
    stores_to_query = []
    for store in selected_stores:
        if store in accessible_stores:
            stores_to_query.append(store)
    
    if not stores_to_query:
        return jsonify({'success': False, 'error': 'No valid stores selected'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor()
        all_racks = set()
        
        for store in stores_to_query:
            try:
                query = f"""
                SELECT DISTINCT rack 
                FROM {store}
                WHERE rack IS NOT NULL 
                AND rack != ''
                ORDER BY rack
                """
                cursor.execute(query)
                results = cursor.fetchall()
                
                for row in results:
                    if row[0]:
                        all_racks.add(str(row[0]).strip())
                        
            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue
        
        # Sort racks
        sorted_racks = sorted(list(all_racks))
        
        return jsonify({
            'success': True,
            'racks': sorted_racks,
            'count': len(sorted_racks)
        })
        
    finally:
        if db:
            db.close()


@rack_bp.route('/api/orders')
@login_required
@safe_json_response
def get_rack_orders():
    """Get orders for selected store and rack with pagination"""
    user_store = session.get('store')
    selected_store = request.args.get('store')
    rack_value = request.args.get('rack')
    page = int(request.args.get('page', 1))
    per_page = 30
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    if selected_store not in accessible_stores:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    if not rack_value:
        return jsonify({'success': False, 'error': 'Rack value is required'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        
        count_query = f"""
        SELECT COUNT(*) as total
        FROM {selected_store}
        WHERE rack = %s
        AND rack IS NOT NULL
        AND rack != ''
        """
        cursor.execute(count_query, [rack_value])
        total_count = cursor.fetchone()['total']
        
        offset = (page - 1) * per_page
        
        query = f"""
        SELECT 
            id, image_link, date, order_invoice, invoice_order_converted,
            sgcode_invoice_details, sale_category, edd, rack
        FROM {selected_store}
        WHERE rack = %s
        AND rack IS NOT NULL
        AND rack != ''
        ORDER BY date DESC, id DESC
        LIMIT %s OFFSET %s
        """
        
        cursor.execute(query, [rack_value, per_page, offset])
        orders = cursor.fetchall()
        
        processed_orders = []
        for order in orders:
            # Format dates
            if order.get('date'):
                if isinstance(order['date'], date):
                    order['date_formatted'] = order['date'].strftime('%d/%m/%Y')
                else:
                    order['date_formatted'] = str(order['date'])
            else:
                order['date_formatted'] = 'N/A'
                
            if order.get('edd'):
                if isinstance(order['edd'], date):
                    order['edd_formatted'] = order['edd'].strftime('%d/%m/%Y')
                else:
                    order['edd_formatted'] = str(order['edd'])
            else:
                order['edd_formatted'] = 'N/A'
            
            # Process image link (EXACT SAME AS PIVOT.PY)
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
            
            text_fields = ['order_invoice', 'invoice_order_converted', 'sgcode_invoice_details', 
                          'sale_category', 'rack']
            
            for field in text_fields:
                if order.get(field) is not None:
                    if isinstance(order[field], str):
                        order[field] = order[field].strip()
                        if order[field] == '':
                            order[field] = None
                else:
                    order[field] = None
            
            processed_orders.append(order)
        
        total_pages = (total_count + per_page - 1) // per_page
        
        return jsonify({
            'success': True,
            'orders': processed_orders,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total_count': total_count,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            },
            'store': selected_store,
            'rack': rack_value
        })
        
    finally:
        if db:
            db.close()


@rack_bp.route('/api/search')
@login_required
@safe_json_response
def search_orders():
    """Search orders by order number or client number"""
    user_store = session.get('store')
    selected_store = request.args.get('store')
    search_query = request.args.get('q', '').strip()
    page = int(request.args.get('page', 1))
    per_page = 30
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    if selected_store not in accessible_stores:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    if not search_query:
        return jsonify({'success': False, 'error': 'Search query is required'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        
        search_pattern = f"%{search_query}%"
        
        count_query = f"""
        SELECT COUNT(*) as total
        FROM {selected_store}
        WHERE (
            order_invoice LIKE %s
            OR invoice_order_converted LIKE %s
            OR client_number LIKE %s
        )
        """
        cursor.execute(count_query, [search_pattern, search_pattern, search_pattern])
        total_count = cursor.fetchone()['total']
        
        offset = (page - 1) * per_page
        
        query = f"""
        SELECT 
            id, image_link, date, order_invoice, invoice_order_converted,
            sgcode_invoice_details, sale_category, edd, rack
        FROM {selected_store}
        WHERE (
            order_invoice LIKE %s
            OR invoice_order_converted LIKE %s
            OR client_number LIKE %s
        )
        ORDER BY date DESC, id DESC
        LIMIT %s OFFSET %s
        """
        
        cursor.execute(query, [search_pattern, search_pattern, search_pattern, per_page, offset])
        orders = cursor.fetchall()
        
        processed_orders = []
        for order in orders:
            if order.get('date'):
                if isinstance(order['date'], date):
                    order['date_formatted'] = order['date'].strftime('%d/%m/%Y')
                else:
                    order['date_formatted'] = str(order['date'])
            else:
                order['date_formatted'] = 'N/A'
                
            if order.get('edd'):
                if isinstance(order['edd'], date):
                    order['edd_formatted'] = order['edd'].strftime('%d/%m/%Y')
                else:
                    order['edd_formatted'] = str(order['edd'])
            else:
                order['edd_formatted'] = 'N/A'
            
            # Process image link (EXACT SAME AS PIVOT.PY)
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
            
            text_fields = ['order_invoice', 'invoice_order_converted', 'sgcode_invoice_details', 
                          'sale_category', 'rack']
            
            for field in text_fields:
                if order.get(field) is not None:
                    if isinstance(order[field], str):
                        order[field] = order[field].strip()
                        if order[field] == '':
                            order[field] = None
                else:
                    order[field] = None
            
            processed_orders.append(order)
        
        total_pages = (total_count + per_page - 1) // per_page
        
        return jsonify({
            'success': True,
            'orders': processed_orders,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total_count': total_count,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            },
            'store': selected_store,
            'search_query': search_query,
            'search_mode': True
        })
        
    finally:
        if db:
            db.close()


@rack_bp.route('/api/clear-rack', methods=['POST'])
@login_required
@safe_json_response
def clear_rack():
    """Clear rack value for selected orders"""
    user_store = session.get('store')
    data = request.get_json()
    
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    
    selected_store = data.get('store')
    order_ids = data.get('order_ids', [])
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Validate store access
    if selected_store not in accessible_stores:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403
    
    if not order_ids or not isinstance(order_ids, list):
        return jsonify({'success': False, 'error': 'Invalid order IDs provided'}), 400
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor()
        
        # Clear rack for selected orders
        placeholders = ','.join(['%s'] * len(order_ids))
        query = f"""
        UPDATE {selected_store}
        SET rack = NULL
        WHERE id IN ({placeholders})
        """
        
        cursor.execute(query, order_ids)
        db.commit()
        
        affected_rows = cursor.rowcount
        
        return jsonify({
            'success': True,
            'affected_rows': affected_rows,
            'message': f'Rack cleared for {affected_rows} order(s)'
        })
        
    except Exception as e:
        db.rollback()
        raise e
    finally:
        if db:
            db.close()
