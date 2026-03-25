# overview_routes.py - Overview/Orders listing routes for KALKI O2D with Multi-Select Filters + Date Range
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app
import mysql.connector
from datetime import datetime, date
import math
from auth_routes import login_required
import os


# Create blueprint
overview_bp = Blueprint('overview', __name__)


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


# Columns to provide filter dropdowns for
FILTERABLE_COLUMNS = [
    'category', 'spoc_status', 'rack', 'kalki_expert', 
    'division', 'sale_category', 'status', 'payment_mode',
    'store', 'order_type', 'vendor_dispatch'
]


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


def format_date_for_display(date_value):
    """Format database date (YYYY-MM-DD) to display format (01 Jan 2025)"""
    if date_value is None:
        return 'N/A'
    
    try:
        if isinstance(date_value, date):
            return date_value.strftime('%d %b %Y')
        elif isinstance(date_value, datetime):
            return date_value.strftime('%d %b %Y')
        elif isinstance(date_value, str):
            date_str = date_value.strip()
            if not date_str or date_str.lower() in ['null', 'none', 'n/a', '']:
                return 'N/A'
            try:
                parsed_date = datetime.strptime(date_str, '%Y-%m-%d')
                return parsed_date.strftime('%d %b %Y')
            except ValueError:
                try:
                    parsed_date = datetime.strptime(date_str, '%d/%m/%Y')
                    return parsed_date.strftime('%d %b %Y')
                except ValueError:
                    return date_str
        else:
            return 'N/A'
    except Exception as e:
        print(f"Date formatting error for {date_value}: {e}")
        return str(date_value) if date_value else 'N/A'


def get_distinct_column_values(table_name, column_name):
    """Get distinct values for a column from database"""
    try:
        db = get_db()
        if not db:
            return []
        
        cursor = db.cursor()
        # Sanitize column name
        safe_column = column_name.replace('`', '').replace(';', '')
        
        query = f"""
            SELECT DISTINCT `{safe_column}` 
            FROM `{table_name}` 
            WHERE `{safe_column}` IS NOT NULL 
            AND `{safe_column}` != '' 
            ORDER BY `{safe_column}`
            LIMIT 500
        """
        cursor.execute(query)
        results = cursor.fetchall()
        cursor.close()
        db.close()
        
        return [str(row[0]) for row in results if row[0]]
    except Exception as e:
        print(f"Error getting distinct values for {column_name}: {e}")
        return []


def build_filter_conditions(filters):
    """Build SQL WHERE conditions from multi-select filters"""
    where_conditions = []
    params = []
    
    if not filters:
        return "", []
    
    for column, values in filters.items():
        if values and len(values) > 0:
            # Sanitize column name
            safe_column = column.replace('`', '').replace(';', '')
            
            # Create IN clause for multiple values
            placeholders = ','.join(['%s'] * len(values))
            where_conditions.append(f"`{safe_column}` IN ({placeholders})")
            params.extend(values)
    
    return where_conditions, params


def build_date_filter(start_date, end_date):
    """Build SQL WHERE conditions for date range filtering"""
    where_conditions = []
    params = []
    
    if start_date:
        where_conditions.append("`date` >= %s")
        params.append(start_date)
    
    if end_date:
        where_conditions.append("`date` <= %s")
        params.append(end_date)
    
    return where_conditions, params


@overview_bp.route('/')
@login_required
def overview():
    """Main overview page with orders table and multi-select filters"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    if user_store == 'all':
        available_stores = list(STORES.keys())
        selected_store = request.args.get('store', available_stores[0])
    else:
        available_stores = [user_store]
        selected_store = user_store
    
    if selected_store not in STORES:
        flash('Invalid store access', 'error')
        return redirect(url_for('overview.overview'))
    
    current_page = request.args.get('page', 1, type=int)
    per_page = 25
    search_query = request.args.get('search', '').strip()
    
    # Get date range filters
    date_from = request.args.get('date_from', '').strip()
    date_to = request.args.get('date_to', '').strip()
    
    # Get multi-select filters from query parameters
    filters = {}
    for key in request.args.keys():
        if key.startswith('filter_'):
            column_name = key.replace('filter_', '')
            # Get all selected values for this filter
            selected_values = request.args.getlist(key)
            if selected_values and any(v.strip() for v in selected_values):
                filters[column_name] = [v for v in selected_values if v.strip()]
    
    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return render_template('overview.html',
                                 orders=[],
                                 selected_store=selected_store,
                                 available_stores=available_stores,
                                 user_store=user_store,
                                 user_role=user_role,
                                 current_page=1,
                                 total_pages=0,
                                 total_orders=0,
                                 has_prev=False,
                                 has_next=False,
                                 prev_num=None,
                                 next_num=None,
                                 page_range=[],
                                 search_query=search_query,
                                 date_from=date_from,
                                 date_to=date_to,
                                 active_filters={},
                                 filter_options={})
        
        cursor = db.cursor(dictionary=True)
        table_name = STORES[selected_store]['table']
        
        # Get distinct values for filterable columns
        filter_options = {}
        for column in FILTERABLE_COLUMNS:
            try:
                cursor.execute(f"SHOW COLUMNS FROM `{table_name}` LIKE '{column}'")
                if cursor.fetchone():
                    filter_options[column] = get_distinct_column_values(table_name, column)
            except:
                pass
        
        where_conditions = []
        search_params = []
        
        # Add global search condition
        if search_query:
            search_fields = [
                "client_name", "client_number", "order_invoice", 
                "invoice_order_converted", "sgcode_invoice_details",
                "sgcode_1", "email", "status", "category"
            ]
            search_conditions = [f"`{field}` LIKE %s" for field in search_fields]
            where_conditions.append(f"({' OR '.join(search_conditions)})")
            search_param = f"%{search_query}%"
            search_params.extend([search_param] * len(search_fields))
        
        # Add date range filter conditions
        date_conditions, date_params = build_date_filter(date_from, date_to)
        where_conditions.extend(date_conditions)
        search_params.extend(date_params)
        
        # Add multi-select filter conditions
        filter_conditions, filter_params = build_filter_conditions(filters)
        where_conditions.extend(filter_conditions)
        search_params.extend(filter_params)
        
        where_clause = f" WHERE {' AND '.join(where_conditions)}" if where_conditions else ""
        
        # Count total records
        count_query = f"SELECT COUNT(*) as total FROM `{table_name}` {where_clause}"
        cursor.execute(count_query, search_params)
        count_result = cursor.fetchone()
        total_orders = count_result['total'] if count_result else 0
        
        total_pages = math.ceil(total_orders / per_page) if total_orders > 0 else 1
        current_page = max(1, min(current_page, total_pages))
        offset = (current_page - 1) * per_page
        
        # Fetch paginated orders
        orders_query = f"""
            SELECT * FROM `{table_name}` 
            {where_clause}
            ORDER BY `date` DESC, `id` DESC 
            LIMIT %s OFFSET %s
        """
        cursor.execute(orders_query, search_params + [per_page, offset])
        orders = cursor.fetchall()
        
        # Format order data
        for order in orders:
            order['formatted_date'] = format_date_for_display(order.get('date'))
            
            image_link = str(order.get('image_link', '')).strip()
            if image_link and not image_link.startswith(('http://', 'https://')) and len(image_link) > 10:
                order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w200"
                order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
            else:
                order['image_thumbnail'] = image_link if image_link else None
                order['image_full'] = image_link if image_link else None


            for key, value in order.items():
                if value is None:
                    order[key] = ''
                elif isinstance(value, datetime):
                    order[key] = value.strftime('%d %b %Y %H:%M:%S')
                elif isinstance(value, date) and key != 'date' and key != 'formatted_date':
                    order[key] = value.strftime('%d %b %Y')

            # Fix client_number: convert numeric/scientific notation to plain string
            if order.get('client_number'):
                try:
                    val = order['client_number']
                    if isinstance(val, (int, float)):
                        order['client_number'] = str(int(val))
                    elif isinstance(val, str) and ('e' in val.lower()):
                        order['client_number'] = str(int(float(val)))
                except (ValueError, TypeError, OverflowError):
                    order['client_number'] = str(order['client_number'])


        db.close()
        
        has_prev = current_page > 1
        has_next = current_page < total_pages
        prev_num = current_page - 1 if has_prev else None
        next_num = current_page + 1 if has_next else None
        page_range = list(range(max(1, current_page - 2), min(total_pages, current_page + 2) + 1))
        
        return render_template('overview.html',
                               orders=orders,
                               selected_store=selected_store,
                               available_stores=available_stores,
                               user_store=user_store,
                               user_role=user_role,
                               current_page=current_page,
                               total_pages=total_pages,
                               total_orders=total_orders,
                               has_prev=has_prev,
                               has_next=has_next,
                               prev_num=prev_num,
                               next_num=next_num,
                               page_range=page_range,
                               search_query=search_query,
                               date_from=date_from,
                               date_to=date_to,
                               active_filters=filters,
                               filter_options=filter_options)
        
    except Exception as e:
        print(f"Error in overview route: {e}")
        flash('Error loading orders data', 'error')
        return render_template('overview.html',
                             orders=[],
                             selected_store=selected_store,
                             available_stores=available_stores,
                             user_store=user_store,
                             user_role=user_role,
                             current_page=1,
                             total_pages=0,
                             total_orders=0,
                             has_prev=False,
                             has_next=False,
                             prev_num=None,
                             next_num=None,
                             page_range=[],
                             search_query=search_query,
                             date_from='',
                             date_to='',
                             active_filters={},
                             filter_options={})


@overview_bp.route('/api/order/<int:order_id>')
@login_required
@safe_json_response
def get_order_details(order_id):
    """Get detailed order information for modal/popup"""
    user_store = session.get('store')
    selected_store = request.args.get('store', user_store)
    
    if user_store != 'all' and user_store != selected_store:
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    
    if selected_store not in STORES:
        return jsonify({'success': False, 'error': 'Invalid store'}), 400
    
    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        table_name = STORES[selected_store]['table']
        cursor.execute(f"SELECT * FROM `{table_name}` WHERE `id` = %s", (order_id,))
        order = cursor.fetchone()
        db.close()
        
        if not order:
            return jsonify({'success': False, 'error': 'Order not found'}), 404


        image_link = str(order.get('image_link', '')).strip()
        if image_link and not image_link.startswith(('http://', 'https://')) and len(image_link) > 10:
            order['image_direct'] = f"https://drive.google.com/uc?id={image_link}"
            order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
        else:
            order['image_direct'] = image_link if image_link else None
            order['image_full'] = image_link if image_link else None


        for key, value in order.items():
            if value is None:
                order[key] = ''
            elif isinstance(value, datetime):
                order[key] = value.strftime('%d %b %Y %H:%M:%S')
            elif isinstance(value, date):
                order[key] = value.strftime('%d %b %Y')
        
        return jsonify({'success': True, 'order': order})
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@overview_bp.route('/api/update-vendor-dispatch', methods=['POST'])
@login_required
@safe_json_response
def update_vendor_dispatch():
    """Update vendor dispatch checkbox and date when ticked"""
    try:
        data = request.get_json() or {}
        order_id = data.get('order_id')
        store = data.get('store')
        is_checked = data.get('is_checked', False)
        
        if not order_id or not store:
            return jsonify({'success': False, 'error': 'Missing order_id or store'}), 400
        
        user_store = session.get('store')
        if user_store != 'all' and user_store != store:
            return jsonify({'success': False, 'error': 'Access denied'}), 403
        
        if store not in STORES:
            return jsonify({'success': False, 'error': 'Invalid store'}), 400
        
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        table_name = STORES[store]['table']
        
        if is_checked:
            current_date = datetime.now().strftime('%Y-%m-%d')
            query = f"UPDATE `{table_name}` SET `vendor_dispatch` = 1, `vendor_dispatch_date` = %s WHERE `id` = %s"
            cursor.execute(query, (current_date, order_id))
        else:
            query = f"UPDATE `{table_name}` SET `vendor_dispatch` = 0, `vendor_dispatch_date` = NULL WHERE `id` = %s"
            cursor.execute(query, (order_id,))
        
        db.commit()
        
        cursor.execute(f"SELECT `vendor_dispatch`, `vendor_dispatch_date` FROM `{table_name}` WHERE `id` = %s", (order_id,))
        updated_order = cursor.fetchone()
        
        cursor.close()
        db.close()
        
        vendor_date = None
        if updated_order and updated_order.get('vendor_dispatch_date'):
            vendor_date = format_date_for_display(updated_order['vendor_dispatch_date'])
        
        return jsonify({
            'success': True,
            'vendor_dispatch': updated_order.get('vendor_dispatch') if updated_order else 0,
            'vendor_dispatch_date': vendor_date,
            'message': 'Vendor dispatch updated successfully'
        })
        
    except Exception as e:
        print(f"Error updating vendor dispatch: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# Export the blueprint
__all__ = ['overview_bp']
