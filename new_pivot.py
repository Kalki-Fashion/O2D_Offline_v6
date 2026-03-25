# new_pivot.py - ENHANCED: Dynamic sale categories from DB + Global filters + Clickable totals + Fixed Ready section + FIXED Pagination/Export

from flask import Blueprint, render_template, request, jsonify, session, current_app
import mysql.connector
from datetime import datetime, date
from auth_routes import login_required
import traceback
import os
import math

# Create blueprint
new_pivot_bp = Blueprint('new_pivot', __name__, url_prefix='/new-pivot')

# Store configuration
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

# SPOC Status configuration for sections
SECTION_CONFIG = {
    'Alterations': ['Sold - Not Received', 'Alteration', 'Re-Work', 'Outsource', 'TNA (Transfer Pending)'],
    'Ready': ['QC Pending', 'Ready for Trial', 'Out for trial']
}

# Flattened list for validation
ALL_STATUSES = ['Sold - Not Received', 'Alteration', 'Re-Work', 'Outsource', 
                'QC Pending', 'Ready for Trial', 'Out for trial', 'TNA (Transfer Pending)']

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

def get_sale_categories_from_db(accessible_stores):
    """Get unique sale categories from database across accessible stores"""
    db = get_db()
    if not db:
        return []
    
    try:
        cursor = db.cursor()
        all_categories = set()
        
        for store in accessible_stores:
            try:
                query = f"""
                SELECT DISTINCT TRIM(category) as category
                FROM {store}
                WHERE category IS NOT NULL 
                AND category != ''
                AND TRIM(category) != ''
                ORDER BY category
                """
                cursor.execute(query)
                results = cursor.fetchall()
                
                for row in results:
                    if row[0]:
                        all_categories.add(row[0].strip())
                        
            except mysql.connector.Error as e:
                print(f"Error querying categories from {store}: {e}")
                continue
        
        db.close()
        return sorted(list(all_categories))
        
    except Exception as e:
        print(f"Error getting sale categories: {e}")
        if db:
            db.close()
        return []

def build_global_filters_condition(request_args, accessible_stores):
    """Build WHERE condition for global filters + SEARCH (now with dynamic categories)"""
    conditions = []
    params = []
    
    # Date range filter
    date_from = request_args.get('date_from')
    date_to = request_args.get('date_to')
    
    if date_from:
        conditions.append("date >= %s")
        params.append(date_from)
    
    if date_to:
        conditions.append("date <= %s")
        params.append(date_to)

    # Regular category filter (single select from database)
    category = request_args.get('category')
    if category and category != 'all':
        conditions.append("TRIM(category) = %s")
        params.append(category.strip())

    # Sale category filter - multi-select from fixed list
    sale_categories = request_args.getlist('sale_category')
    if sale_categories and len(sale_categories) > 0:
        # Filter out empty values
        valid_sale_cats = [cat.strip() for cat in sale_categories if cat and cat.strip() != '' and cat != 'all']
        if valid_sale_cats:
            placeholders = ','.join(['%s'] * len(valid_sale_cats))
            conditions.append(f"TRIM(category) IN ({placeholders})")
            params.extend(valid_sale_cats)

    # Global source filter
    global_source = request_args.get('global_source')
    if global_source and global_source != 'all':
        conditions.append("UPPER(TRIM(source)) = %s")
        params.append(global_source.upper())
    
    # SEARCH FILTER
    search_term = request_args.get('search', '').strip()
    if search_term:
        print(f"DEBUG NEW_PIVOT: Search term='{search_term}'")
        conditions.append("""
            (UPPER(TRIM(order_invoice)) LIKE %s OR 
             UPPER(TRIM(client_name)) LIKE %s OR 
             UPPER(TRIM(client_number)) LIKE %s)
        """)
        like_term = f"%{search_term.upper()}%"
        params.extend([like_term, like_term, like_term])
    
    # Combine conditions
    if conditions:
        where_clause = "AND " + " AND ".join(conditions)
    else:
        where_clause = ""
    
    print(f"DEBUG NEW_PIVOT: Search conditions: {len(conditions)} total, search: {bool(search_term)}")
    return where_clause, params

def safe_json_response(func):
    """Decorator for error handling"""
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

@new_pivot_bp.route('/')
@login_required
def new_pivot_dashboard():
    """Main dashboard page"""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')

    accessible_stores = get_accessible_stores(user_store)

    if not accessible_stores:
        return render_template('error.html', 
                               error="No accessible stores found for your account"), 403

    return render_template('new_pivot.html',
                           user_store=user_store,
                           user_role=user_role,
                           accessible_stores=accessible_stores,
                           user_name=user_name)

@new_pivot_bp.route('/orders')
@login_required
def orders_page():
    """Separate page for displaying filtered orders"""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')

    # Get filter parameters from query string
    section = request.args.get('section', '')
    spoc_status = request.args.get('spoc_status', '')
    date_category = request.args.get('date', '')
    store_filter = request.args.get('store', 'all')
    page = request.args.get('page', '1')

    return render_template('new_pivot_orders.html',
                           user_store=user_store,
                           user_role=user_role,
                           user_name=user_name,
                           section=section,
                           spoc_status=spoc_status,
                           date_category=date_category,
                           store_filter=store_filter,
                           page=page)

@new_pivot_bp.route('/api/pivot-table')
@login_required
@safe_json_response
def get_pivot_table():
    """FIXED: Get pivot table data with complete Out for trial counts"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')

    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401

    accessible_stores = get_accessible_stores(user_store)

    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403

    # Determine stores to query
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403

    # Build global filters condition - now with dynamic categories
    global_filter_condition, global_filter_params = build_global_filters_condition(request.args, accessible_stores)

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)

        # Date columns
        date_columns = [
            '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
            '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE'
        ]

        # Initialize pivot structure
        pivot_data = {
            'Alterations': {},
            'Ready': {}
        }

        # Initialize each SPOC status with zero counts
        for status in SECTION_CONFIG['Alterations']:
            pivot_data['Alterations'][status] = {col: 0 for col in date_columns}
            pivot_data['Alterations'][status]['total'] = 0

        for status in SECTION_CONFIG['Ready']:
            pivot_data['Ready'][status] = {col: 0 for col in date_columns}
            pivot_data['Ready'][status]['total'] = 0

        # Initialize totals
        section_totals = {'Alterations': 0, 'Ready': 0}
        column_totals = {col: 0 for col in date_columns}
        grand_total = 0

        # FIXED: Query without IN restriction - uses CASE for normalization
        for store in stores_to_query:
            try:
                query = f"""
                SELECT 
                    CASE 
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%SOLD%NOT%RECEIVED%' THEN 'Sold - Not Received'
                        WHEN UPPER(TRIM(spoc_status)) = 'ALTERATION' THEN 'Alteration'
                        WHEN UPPER(TRIM(spoc_status)) = 'RE-WORK' THEN 'Re-Work'
                        WHEN UPPER(TRIM(spoc_status)) = 'OUTSOURCE' THEN 'Outsource'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%QC%PENDING%' THEN 'QC Pending'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%READY%TRIAL%' THEN 'Ready for Trial'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%OUT%TRIAL%' THEN 'Out for trial'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%TNA%TRANSFER%PENDING%' THEN 'TNA (Transfer Pending)'
                        ELSE NULL
                    END as normalized_status,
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
                    END as date_category,
                    COUNT(*) as count
                FROM {store}
                WHERE spoc_status IS NOT NULL
                AND spoc_status != ''
                {global_filter_condition}
                GROUP BY normalized_status, date_category
                HAVING normalized_status IS NOT NULL
                """

                cursor.execute(query, global_filter_params)
                results = cursor.fetchall()
                
                print(f"📊 NEW_PIVOT: Store {store} returned {len(results)} groups")

                # Process results
                for result in results:
                    spoc_status = result['normalized_status']
                    date_category = result['date_category']
                    count = result['count']

                    # Determine section
                    if spoc_status in SECTION_CONFIG['Alterations']:
                        section = 'Alterations'
                    elif spoc_status in SECTION_CONFIG['Ready']:
                        section = 'Ready'
                    else:
                        continue

                    # Add to counts
                    pivot_data[section][spoc_status][date_category] += count
                    pivot_data[section][spoc_status]['total'] += count
                    section_totals[section] += count
                    column_totals[date_category] += count
                    grand_total += count

            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue

        return jsonify({
            'success': True,
            'pivot_data': pivot_data,
            'section_totals': section_totals,
            'date_columns': date_columns,
            'column_totals': column_totals,
            'grand_total': grand_total,
            'selected_store': selected_store,
            'accessible_stores': accessible_stores,
            'stores_to_query': stores_to_query,
            'user_store': user_store,
            'section_config': SECTION_CONFIG,
            'global_filters_applied': {
                'date_from': request.args.get('date_from'),
                'date_to': request.args.get('date_to'),
                'sale_category': request.args.get('sale_category'),
                'global_source': request.args.get('global_source')
            }
        })

    finally:
        if db:
            db.close()

@new_pivot_bp.route('/api/orders')
@login_required
@safe_json_response
def get_orders():
    """ENHANCED: Get orders with global filters + SEARCH + Support for clickable totals + FIXED Pagination/Export"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    section = request.args.get('section')
    spoc_status = request.args.get('spoc_status')
    date_category = request.args.get('date')
    search_term = request.args.get('search', '').strip()
    page = int(request.args.get('page', 1))
    per_page = 50  # Fixed per page

    print(f"DEBUG NEW_PIVOT: Fetching orders - section={section}, spoc_status={spoc_status}, date={date_category}, search='{search_term}', store={selected_store}, page={page}")

    if not user_store or not date_category:
        return jsonify({'success': False, 'error': 'Missing required parameters'}), 400

    # HANDLE CLICKABLE TOTALS
    query_all_statuses = (spoc_status == 'all_statuses')
    query_all_dates = (date_category == 'all_dates')
    
    if query_all_statuses and query_all_dates:
        return jsonify({'success': False, 'error': 'Cannot query all statuses and all dates simultaneously'}), 400

    # Determine valid statuses based on section
    if query_all_statuses:
        if section == 'Alterations':
            valid_statuses = SECTION_CONFIG['Alterations']
        elif section == 'Ready':
            valid_statuses = SECTION_CONFIG['Ready']
        else:
            valid_statuses = ALL_STATUSES
    else:
        if not spoc_status:
            return jsonify({'success': False, 'error': 'Missing spoc_status'}), 400
        if spoc_status not in ALL_STATUSES:
            return jsonify({'success': False, 'error': 'Invalid SPOC status'}), 400
        valid_statuses = [spoc_status]

    # Validate date category
    valid_date_categories = [
        '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
        '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE', 'all_dates'
    ]
    if date_category not in valid_date_categories:
        return jsonify({'success': False, 'error': 'Invalid date category'}), 400

    # Get accessible stores
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403

    # Determine stores to query
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403

    # Build global filters condition - now with dynamic categories
    global_filter_condition, global_filter_params = build_global_filters_condition(request.args, accessible_stores)

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        all_orders = []

        # Date condition
        if query_all_dates:
            date_condition_sql = "1=1"
        else:
            date_conditions_map = {
                'FALSE': "edd IS NULL",
                '1-Delay': "edd < CURDATE()",
                '2-Today': "edd = CURDATE()",
                '3-Tmrw': "edd = DATE_ADD(CURDATE(), INTERVAL 1 DAY)",
                '4-3 Days': "edd = DATE_ADD(CURDATE(), INTERVAL 2 DAY)",
                '5-4 Days': "edd = DATE_ADD(CURDATE(), INTERVAL 3 DAY)",
                '6-5 Days': "edd = DATE_ADD(CURDATE(), INTERVAL 4 DAY)",
                '7-6 Days': "edd = DATE_ADD(CURDATE(), INTERVAL 5 DAY)",
                '8-7 Days': "edd = DATE_ADD(CURDATE(), INTERVAL 6 DAY)",
                'After 8 Days': "edd > DATE_ADD(CURDATE(), INTERVAL 6 DAY)"
            }
            date_condition_sql = date_conditions_map.get(date_category, "1=1")

        # Search condition
        search_condition = ""
        search_params = []
        if search_term:
            search_condition = """
                AND (
                    UPPER(TRIM(order_invoice)) LIKE %s OR 
                    UPPER(TRIM(invoice_order_converted)) LIKE %s OR 
                    UPPER(TRIM(client_number)) LIKE %s
                )
            """
            like_term = f"%{search_term.upper()}%"
            search_params = [like_term, like_term, like_term]
            print(f"DEBUG NEW_PIVOT: Search term='{search_term}' -> LIKE '{like_term}'")

        # Query all stores
        for store in stores_to_query:
            try:
                # Query each valid status
                for status in valid_statuses:
                    # Build status condition using same normalization as pivot table
                    status_condition = ""
                    if status == 'Sold - Not Received':
                        status_condition = "UPPER(TRIM(spoc_status)) LIKE '%SOLD%NOT%RECEIVED%'"
                    elif status == 'Alteration':
                        status_condition = "UPPER(TRIM(spoc_status)) = 'ALTERATION'"
                    elif status == 'Re-Work':
                        status_condition = "UPPER(TRIM(spoc_status)) = 'RE-WORK'"
                    elif status == 'Outsource':
                        status_condition = "UPPER(TRIM(spoc_status)) = 'OUTSOURCE'"
                    elif status == 'QC Pending':
                        status_condition = "UPPER(TRIM(spoc_status)) LIKE '%QC%PENDING%'"
                    elif status == 'Ready for Trial':
                        status_condition = "UPPER(TRIM(spoc_status)) LIKE '%READY%TRIAL%'"
                    elif status == 'Out for trial':
                        status_condition = "UPPER(TRIM(spoc_status)) LIKE '%OUT%TRIAL%'"
                    elif status == 'TNA (Transfer Pending)':
                        status_condition = "UPPER(TRIM(spoc_status)) LIKE '%TNA%TRANSFER%PENDING%'"
                    else:
                        # Fallback to exact match
                        status_condition = "spoc_status = %s"

                    query = f"""
                    SELECT
                        id, order_invoice, invoice_order_converted,sgcode_invoice_details,
                        client_name, client_number, kalki_expert, email, date, edd,
                        sale_category,category, floor, mto_rts, spoc_status, source, image_link, final_amount,
                        COALESCE(order_confirmed, FALSE) as order_confirmed,
                        COALESCE(dispatched_to_store, FALSE) as dispatched_to_store,
                        CASE
                            WHEN edd IS NULL THEN NULL
                            WHEN edd < CURDATE() THEN DATEDIFF(CURDATE(), edd)
                            ELSE 0
                        END as delay_days
                    FROM {store}
                    WHERE {status_condition}
                    AND {date_condition_sql}
                    {global_filter_condition}
                    {search_condition}
                    ORDER BY
                        CASE
                            WHEN edd IS NULL THEN 9999
                            ELSE DATEDIFF(edd, CURDATE())
                        END ASC,
                        date DESC
                    """

                    # Only add status param if using parameterized query
                    if status_condition == "spoc_status = %s":
                        query_params = [status] + global_filter_params + search_params
                    else:
                        query_params = global_filter_params + search_params

                    print(f"DEBUG NEW_PIVOT: Querying store {store} for spoc_status '{status}' with {len(query_params)} params")
                    cursor.execute(query, query_params)
                    store_orders = cursor.fetchall()
                    print(f"DEBUG NEW_PIVOT: Found {len(store_orders)} orders in {store}")

                    # Add store info
                    for order in store_orders:
                        order['store'] = store
                        order['store_display'] = STORES_CONFIG[store]['display_name']

                    all_orders.extend(store_orders)

            except mysql.connector.Error as store_error:
                print(f"Error querying store {store}: {store_error}")
                continue

        print(f"DEBUG NEW_PIVOT: Total orders found: {len(all_orders)}")

        # Process orders
        for order in all_orders:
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

            # Process image link
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link and not image_link.startswith(('http://', 'https://')):
                    if len(image_link) > 10 and '/' not in image_link:
                        order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
                        order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        order['image_thumbnail'] = None
                        order['image_full'] = None
                else:
                    order['image_thumbnail'] = image_link if image_link else None
                    order['image_full'] = image_link if image_link else None
            else:
                order['image_thumbnail'] = None
                order['image_full'] = None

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

            # Format amount
            if order.get('final_amount') is not None:
                try:
                    amount = float(order['final_amount'])
                    order['formatted_amount'] = f"₹{amount:,.2f}"
                except (ValueError, TypeError):
                    order['formatted_amount'] = 'N/A'
            else:
                order['formatted_amount'] = 'N/A'

            # Delay flag
            delay_days = order.get('delay_days', 0)
            if date_category == 'FALSE' or query_all_dates:
                order['delay_flag'] = "no-edd"
            elif date_category == '1-Delay':
                if delay_days and delay_days > 0:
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

            # Order status flags
            order['is_confirmed'] = bool(order.get('order_confirmed', False))
            order['is_dispatched'] = bool(order.get('dispatched_to_store', False))

        # ✅ FIXED: Pagination - return ALL orders + paginated subset
        total_orders = len(all_orders)
        total_pages = math.ceil(total_orders / per_page) if total_orders > 0 else 1
        start_idx = (page - 1) * per_page
        end_idx = min(start_idx + per_page, total_orders)
        paginated_orders = all_orders[start_idx:end_idx]

        return jsonify({
            'success': True,
            'section': section,
            'spoc_status': spoc_status if not query_all_statuses else 'All Statuses',
            'date_category': date_category if not query_all_dates else 'All Dates',
            'selected_store': selected_store,
            'stores_queried': stores_to_query,
            'search_term': search_term,
            'orders': paginated_orders,             # ✅ Paginated for table display
            'all_orders': all_orders,               # ✅ ALL orders for export
            'count': len(paginated_orders),
            'total_orders': total_orders,           # ✅ Total count
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total_orders,
                'total_pages': total_pages,
                'has_prev': page > 1,
                'has_next': page < total_pages,
                'start_idx': start_idx + 1,
                'end_idx': end_idx
            },
            'global_filters_applied': {
                'date_from': request.args.get('date_from'),
                'date_to': request.args.get('date_to'),
                'sale_category': request.args.get('sale_category'),
                'global_source': request.args.get('global_source'),
                'search': search_term
            }
        })

    finally:
        if db:
            db.close()

@new_pivot_bp.route('/api/stores/list')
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

    # Add "All Stores" option for admin
    if user_store == 'all':
        stores.append({'value': 'all', 'label': 'All Stores'})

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

@new_pivot_bp.route('/api/sale-categories/list')
@login_required
@safe_json_response
def get_sale_categories_list():
    """Get list of available sale categories - now from database"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Get categories from database
    categories_from_db = get_sale_categories_from_db(accessible_stores)
    
    categories = [
        {'value': cat, 'label': cat} 
        for cat in categories_from_db
    ]
    
    return jsonify({
        'success': True,
        'categories': categories
    })

@new_pivot_bp.route('/api/global-sources/list')
@login_required
@safe_json_response
def get_global_sources_list():
    """Get list of available sources across all accessible stores"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor()
        all_sources = set()
        
        for store in accessible_stores:
            try:
                query = f"SELECT DISTINCT UPPER(TRIM(source)) as source FROM {store} WHERE source IS NOT NULL AND source != '' ORDER BY source"
                cursor.execute(query)
                results = cursor.fetchall()
                for row in results:
                    if row[0]:
                        all_sources.add(row[0])
            except mysql.connector.Error as e:
                print(f"Error querying sources from {store}: {e}")
                continue
        
        sources_list = [
            {'value': source, 'label': source} 
            for source in sorted(list(all_sources))
        ]
        
        return jsonify({
            'success': True,
            'sources': sources_list
        })
        
    finally:
        if db:
            db.close()

@new_pivot_bp.route('/api/sale-categories-list')
@login_required
@safe_json_response
def get_sale_categories_from_db_route():
    """Get list of available sale categories from database (dynamic) - UPDATED"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores found'}), 403
    
    # Use the helper function
    categories_from_db = get_sale_categories_from_db(accessible_stores)
    
    # Sort and format
    categories_list = [
        {'value': cat, 'label': cat} 
        for cat in categories_from_db
    ]
    
    return jsonify({
        'success': True,
        'categories': categories_list
    })

@new_pivot_bp.route('/api/update-order-status', methods=['POST'])
@login_required
@safe_json_response
def update_order_status():
    """Update order_confirmed or dispatched_to_store status"""
    user_store = session.get('store')

    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found in session'}), 401

    data = request.get_json()
    order_id = data.get('order_id')
    store = data.get('store')
    field = data.get('field')
    value = data.get('value')

    # Validate
    if not all([order_id, store, field]):
        return jsonify({'success': False, 'error': 'Missing required fields'}), 400

    if field not in ['order_confirmed', 'dispatched_to_store']:
        return jsonify({'success': False, 'error': 'Invalid field name'}), 400

    # Convert to boolean
    if isinstance(value, str):
        value = value.lower() == 'true'
    else:
        value = bool(value)

    # Check access
    accessible_stores = get_accessible_stores(user_store)
    if store not in accessible_stores:
        return jsonify({'success': False, 'error': 'Access denied to selected store'}), 403

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500

    try:
        cursor = db.cursor()

        query = f"""
        UPDATE {store}
        SET {field} = %s
        WHERE id = %s
        """

        cursor.execute(query, [value, order_id])
        db.commit()

        if cursor.rowcount == 0:
            return jsonify({'success': False, 'error': 'Order not found'}), 404

        return jsonify({
            'success': True,
            'message': f'{field} updated successfully',
            'order_id': order_id,
            'store': store,
            'field': field,
            'value': value
        })

    finally:
        if db:
            db.close()