# mto_pivot.py - ENHANCED: Dynamic sale categories from DB + Support for global filters + Update button + Clickable totals + Fixed Ready section
import uuid
from flask import Blueprint, render_template, request, jsonify, session, current_app
import mysql.connector
from datetime import datetime, date
from auth_routes import login_required
import traceback
import math
from flask import session


mto_pivot_bp = Blueprint('mto_pivot', __name__, url_prefix='/mto-pivot')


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


SECTION_CONFIG = {
    'MTO': [
        'Order Form Pending',
        'Order Sent - Not Confirmed', 
        'Order Confirmed',
        'Dispatched to Store',
        'Given to OC',
        'Order On Hold'
    ],
    'Ready': ['QC Pending', 'Ready for Trial', 'Out for trial']
}


ALL_MTO_STATUSES = SECTION_CONFIG['MTO'] + SECTION_CONFIG['Ready']


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def get_accessible_stores(user_store):
    if user_store == 'all':
        return list(STORES_CONFIG.keys())
    elif user_store in STORES_CONFIG:
        return [user_store]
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
    
    # Sale category filter - now uses exact match from DB
    sale_category = request_args.get('sale_category')
    if sale_category and sale_category != 'all':
        conditions.append("TRIM(category) = %s")
        params.append(sale_category.strip())
    
    # Global source filter
    global_source = request_args.get('global_source')
    if global_source and global_source != 'all':
        conditions.append("UPPER(TRIM(source)) = %s")
        params.append(global_source.upper())
    
    # 🚀 SEARCH FILTER (IDENTICAL TO new_pivot.py)
    search_term = request_args.get('search', '').strip()
    if search_term:
        print(f"DEBUG MTO_PIVOT: Search term='{search_term}'")  # DEBUG
        conditions.append("""
            (UPPER(TRIM(order_invoice)) LIKE %s OR 
             UPPER(TRIM(invoice_order_converted )) LIKE %s OR 
             UPPER(TRIM(client_number)) LIKE %s)
        """)
        like_term = f"%{search_term.upper()}%"
        params.extend([like_term, like_term, like_term])
    
    # Combine conditions
    if conditions:
        where_clause = "AND " + " AND ".join(conditions)
    else:
        where_clause = ""
    
    print(f"DEBUG MTO_PIVOT: Search conditions: {len(conditions)} total, search: {bool(search_term)}")
    return where_clause, params


def safe_json_response(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f"Error in {func.__name__}: {str(e)}")
            print(traceback.format_exc())
            return jsonify({'success': False, 'error': str(e)}), 500
    wrapper.__name__ = func.__name__
    return wrapper


def log_mto_timeline_event(order_id, store_name, field_name, old_value, new_value):
    """Log MTO pivot checkbox changes to timeline - same format as order_update"""
    try:
        db = current_app.config['get_db']()
        if not db:
            return False
        cursor = db.cursor()
        
        user_name = session.get('name', 'Unknown User')
        user_email = session.get('email', 'unknown@kalki.com')
        user_id = session.get('user_id')
        session_id = str(uuid.uuid4())
        
        query = """
            INSERT INTO order_timeline 
            (order_id, store_name, action_type, field_name, old_value, new_value, 
             description, user_id, user_name, user_email, session_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        cursor.execute(query, (
            order_id, store_name, 'field_update', field_name,
            str(old_value) if old_value is not None else None,
            str(new_value) if new_value is not None else None,
            f"Updated {field_name.replace('_', ' ').title()}",
            user_id, user_name, user_email, session_id
        ))
        
        db.commit()
        db.close()
        return True
    except Exception as e:
        print(f"MTO Timeline log error: {e}")
        return False


@mto_pivot_bp.route('/orders')
@login_required
def orders_page():
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')
    
    section = request.args.get('section', '')
    spoc_status = request.args.get('spoc_status', '')
    date_category = request.args.get('date', '')
    store_filter = request.args.get('store', 'all')
    source_filter = request.args.get('source', 'all')
    page = request.args.get('page', '1')
    
    return render_template('mto_pivot_orders.html',
                         user_store=user_store,
                         user_role=user_role,
                         user_name=user_name,
                         section=section,
                         spoc_status=spoc_status,
                         date_category=date_category,
                         store_filter=store_filter,
                         source_filter=source_filter,
                         page=page)


def get_checkbox_condition(spoc_status):
    """
    Return WHERE condition for each status:
    - First 4 statuses: checkbox-based progression
    - Given to OC, Order On Hold, Ready statuses: NO checkbox filter
    """
    conditions = {
        'Order Form Pending': """
            AND (order_form_filled IS NULL OR order_form_filled = FALSE)
        """,
        'Order Sent - Not Confirmed': """
            AND (order_form_filled = TRUE)
            AND (order_sent_confirmed IS NULL OR order_sent_confirmed = FALSE)
        """,
        'Order Confirmed': """
            AND (order_form_filled = TRUE)
            AND (order_sent_confirmed = TRUE)
            AND (order_confirmed IS NULL OR order_confirmed = FALSE)
        """,
        'Dispatched to Store': """
            AND (order_form_filled = TRUE)
            AND (order_sent_confirmed = TRUE)
            AND (order_confirmed = TRUE)
            AND (dispatched_to_store IS NULL OR dispatched_to_store = FALSE)
        """,
        'Given to OC': "",
        'Order On Hold': "",
        'QC Pending': "",
        'Ready for Trial': "",
        'Out for trial': ""
    }
    return conditions.get(spoc_status, "")


@mto_pivot_bp.route('/api/pivot-table')
@login_required
@safe_json_response
def get_pivot_table():
    """FIXED: Get pivot table data with complete Out for trial counts + MTO checkbox logic"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    source_filter = request.args.get('source', 'all')
    
    print(f"DEBUG MTO Pivot: store={selected_store}, source={source_filter}")
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User store not found'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores'}), 403
    
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    
    # Build global filters condition (INCLUDES SEARCH) - now with dynamic categories
    global_filter_condition, global_filter_params = build_global_filters_condition(request.args, accessible_stores)
    
    print(f"DEBUG MTO: Global filter condition = {global_filter_condition}")
    print(f"DEBUG MTO: Global filter params = {global_filter_params}")
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor(dictionary=True)
        
        date_columns = [
            '1-Delay', '2-Today', '3-Tmrw', '4-3 Days', '5-4 Days', 
            '6-5 Days', '7-6 Days', '8-7 Days', 'After 8 Days', 'FALSE'
        ]
        
        pivot_data = {
            'MTO': {},
            'Ready': {}
        }
        
        for status in SECTION_CONFIG['MTO']:
            pivot_data['MTO'][status] = {col: 0 for col in date_columns}
            pivot_data['MTO'][status]['total'] = 0
        
        for status in SECTION_CONFIG['Ready']:
            pivot_data['Ready'][status] = {col: 0 for col in date_columns}
            pivot_data['Ready'][status]['total'] = 0
        
        section_totals = {'MTO': 0, 'Ready': 0}
        column_totals = {col: 0 for col in date_columns}
        grand_total = 0
        
        # Case-insensitive source filter
        if source_filter == 'HP':
            source_condition = "AND UPPER(TRIM(source)) = 'HP'"
        elif source_filter == 'Supplier':
            source_condition = "AND UPPER(TRIM(source)) = 'SUPPLIER'"
        else:
            source_condition = "AND (UPPER(TRIM(source)) = 'HP' OR UPPER(TRIM(source)) = 'SUPPLIER')"
        
        print(f"DEBUG MTO: Source condition = {source_condition}")
        
        # FIXED: Single query per store with CASE normalization (NO IN restriction)
        for store in stores_to_query:
            try:
                # FIXED QUERY: Uses CASE for status normalization + checkbox conditions
                query = f"""
                SELECT 
                    CASE 
                        WHEN UPPER(TRIM(spoc_status)) = 'ORDER FORM PENDING' 
                             AND (order_form_filled IS NULL OR order_form_filled = FALSE) THEN 'Order Form Pending'
                        WHEN UPPER(TRIM(spoc_status)) = 'ORDER SENT - NOT CONFIRMED' 
                             AND order_form_filled = TRUE 
                             AND (order_sent_confirmed IS NULL OR order_sent_confirmed = FALSE) THEN 'Order Sent - Not Confirmed'
                        WHEN UPPER(TRIM(spoc_status)) = 'ORDER CONFIRMED' 
                             AND order_form_filled = TRUE 
                             AND order_sent_confirmed = TRUE 
                             AND (order_confirmed IS NULL OR order_confirmed = FALSE) THEN 'Order Confirmed'
                        WHEN UPPER(TRIM(spoc_status)) = 'DISPATCHED TO STORE' 
                             AND order_form_filled = TRUE 
                             AND order_sent_confirmed = TRUE 
                             AND order_confirmed = TRUE 
                             AND (dispatched_to_store IS NULL OR dispatched_to_store = FALSE) THEN 'Dispatched to Store'
                        WHEN UPPER(TRIM(spoc_status)) = 'GIVEN TO OC' THEN 'Given to OC'
                        WHEN UPPER(TRIM(spoc_status)) = 'ORDER ON HOLD' THEN 'Order On Hold'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%QC%' THEN 'QC Pending'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%READY%TRIAL%' THEN 'Ready for Trial'
                        WHEN UPPER(TRIM(spoc_status)) LIKE '%OUT%TRIAL%' THEN 'Out for trial'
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
                {source_condition}
                {global_filter_condition}
                GROUP BY normalized_status, date_category
                HAVING normalized_status IS NOT NULL
                """
                
                # Execute with ONLY global filter params (no status list needed)
                cursor.execute(query, global_filter_params)
                results = cursor.fetchall()
                
                print(f"📊 MTO_PIVOT: Store {store} returned {len(results)} groups")
                
                # Process results
                for result in results:
                    spoc_status_result = result['normalized_status']
                    date_category = result['date_category']
                    count = result['count']
                    
                    if spoc_status_result in SECTION_CONFIG['MTO']:
                        section = 'MTO'
                    elif spoc_status_result in SECTION_CONFIG['Ready']:
                        section = 'Ready'
                    else:
                        continue
                    
                    pivot_data[section][spoc_status_result][date_category] += count
                    pivot_data[section][spoc_status_result]['total'] += count
                    section_totals[section] += count
                    column_totals[date_category] += count
                    grand_total += count
                
            except mysql.connector.Error as e:
                print(f"Error querying {store}: {e}")
                continue
        
        print(f"DEBUG MTO: MTO Total={section_totals['MTO']}, Ready Total={section_totals['Ready']}")
        
        return jsonify({
            'success': True,
            'pivot_data': pivot_data,
            'section_totals': section_totals,
            'date_columns': date_columns,
            'column_totals': column_totals,
            'grand_total': grand_total,
            'selected_store': selected_store,
            'source_filter': source_filter,
            'section_config': SECTION_CONFIG,
            'global_filters_applied': {
                'date_from': request.args.get('date_from'),
                'date_to': request.args.get('date_to'),
                'sale_category': request.args.get('sale_category'),
                'global_source': request.args.get('global_source'),
                'search': request.args.get('search', '')
            }
        })
        
    finally:
        if db:
            db.close()


@mto_pivot_bp.route('/api/orders')
@login_required
@safe_json_response
def get_orders():
    """ENHANCED: Get orders with global filters + search + Support for clickable totals"""
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    section = request.args.get('section', '')
    spoc_status = request.args.get('spoc_status')
    date_category = request.args.get('date')
    source_filter = request.args.get('source', 'all')
    search_term = request.args.get('search', '').strip()  # NEW: Search parameter
    page = int(request.args.get('page', 1))
    per_page = 50

    print(f"DEBUG MTO ORDERS: section={section}, status={spoc_status}, date={date_category}, search='{search_term}', store={selected_store}")

    if not user_store or not date_category:
        return jsonify({'success': False, 'error': 'Missing parameters'}), 400

    # HANDLE CLICKABLE TOTALS: "all_statuses" and "all_dates"
    query_all_statuses = (spoc_status == 'all_statuses')
    query_all_dates = (date_category == 'all_dates')
    
    if query_all_statuses and query_all_dates:
        return jsonify({'success': False, 'error': 'Cannot query all statuses and all dates simultaneously'}), 400

    # Determine valid statuses based on section
    if query_all_statuses:
        if section == 'MTO':
            valid_statuses = SECTION_CONFIG['MTO']
        elif section == 'Ready':
            valid_statuses = SECTION_CONFIG['Ready']
        else:
            valid_statuses = ALL_MTO_STATUSES
    else:
        if not spoc_status:
            return jsonify({'success': False, 'error': 'Missing spoc_status'}), 400
        if spoc_status not in ALL_MTO_STATUSES:
            return jsonify({'success': False, 'error': 'Invalid SPOC status'}), 400
        valid_statuses = [spoc_status]

    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores'}), 403

    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied'}), 403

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
            date_condition_sql = "1=1"  # No date filter
        else:
            date_conditions = {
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
            date_condition_sql = date_conditions.get(date_category, "1=1")

        # Source filter
        if source_filter == 'HP':
            source_condition = "AND UPPER(TRIM(source)) = 'HP'"
        elif source_filter == 'Supplier':
            source_condition = "AND UPPER(TRIM(source)) = 'SUPPLIER'"
        else:
            source_condition = "AND (UPPER(TRIM(source)) = 'HP' OR UPPER(TRIM(source)) = 'SUPPLIER')"

        # NEW: Search condition
        search_condition = ""
        search_params = []
        if search_term:
            search_condition = """
                AND (
                    UPPER(TRIM(order_invoice)) LIKE %s OR 
                    UPPER(TRIM(client_name)) LIKE %s OR 
                    UPPER(TRIM(client_number)) LIKE %s
                )
            """
            like_term = f"%{search_term.upper()}%"
            search_params = [like_term, like_term, like_term]
            print(f"DEBUG MTO: Search term='{search_term}' -> LIKE '{like_term}'")

        for store in stores_to_query:
            try:
                # Query each valid status
                for status in valid_statuses:
                    checkbox_condition = get_checkbox_condition(status)

                    query = f"""
                    SELECT 
                        id, order_invoice, invoice_order_converted, sgcode_invoice_details, 
                        client_name, client_number, kalki_expert, email, date, edd, sale_category, 
                        category, floor, mto_rts, spoc_status, source, image_link, final_amount,
                        COALESCE(order_form_filled, FALSE) as order_form_filled,
                        COALESCE(order_sent_confirmed, FALSE) as order_sent_confirmed,
                        COALESCE(order_confirmed, FALSE) as order_confirmed,
                        COALESCE(dispatched_to_store, FALSE) as dispatched_to_store,
                        CASE 
                            WHEN edd IS NULL THEN NULL
                            WHEN edd < CURDATE() THEN DATEDIFF(CURDATE(), edd)
                            ELSE 0
                        END as delay_days
                    FROM {store}
                    WHERE spoc_status = %s
                    {source_condition}
                    {checkbox_condition}
                    AND {date_condition_sql}
                    {global_filter_condition}
                    {search_condition}
                    ORDER BY 
                        CASE WHEN edd IS NULL THEN 9999 ELSE DATEDIFF(edd, CURDATE()) END ASC,
                        date DESC
                    """

                    # Combine parameters: status + global filters + search params
                    query_params = [status] + global_filter_params + search_params

                    print(f"DEBUG MTO: Executing query for {store}.{status} with {len(query_params)} params")
                    cursor.execute(query, query_params)
                    store_orders = cursor.fetchall()
                    print(f"DEBUG MTO: Found {len(store_orders)} orders in {store}")

                    for order in store_orders:
                        order['store'] = store
                        order['store_display'] = STORES_CONFIG[store]['display_name']

                    all_orders.extend(store_orders)

            except mysql.connector.Error as e:
                print(f"Error querying {store}: {e}")
                continue

        print(f"DEBUG MTO: Total orders found: {len(all_orders)}")

        # Process orders (YOUR EXISTING PROCESSING CODE - NO CHANGE NEEDED)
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
                except:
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

            order['is_order_form_filled'] = bool(order.get('order_form_filled', False))
            order['is_order_sent_confirmed'] = bool(order.get('order_sent_confirmed', False))
            order['is_confirmed'] = bool(order.get('order_confirmed', False))
            order['is_dispatched'] = bool(order.get('dispatched_to_store', False))

            # Show Update button for "Dispatched to Store" status
            order['show_update_button'] = (order.get('spoc_status') == 'Dispatched to Store')

        # Pagination
        total_orders = len(all_orders)
        total_pages = math.ceil(total_orders / per_page) if total_orders > 0 else 1
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        paginated_orders = all_orders[start_idx:end_idx]

        return jsonify({
            'success': True,
            'section': section,
            'spoc_status': spoc_status if not query_all_statuses else 'All Statuses',
            'date_category': date_category if not query_all_dates else 'All Dates',
            'selected_store': selected_store,
            'source_filter': source_filter,
            'search_term': search_term,  # NEW: Return search term for frontend
            'orders': paginated_orders,
            'all_orders': all_orders,
            'count': len(all_orders),
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total_orders,
                'total_pages': total_pages,
                'has_prev': page > 1,
                'has_next': page < total_pages
            },
            'global_filters_applied': {
                'date_from': request.args.get('date_from'),
                'date_to': request.args.get('date_to'),
                'sale_category': request.args.get('sale_category'),
                'global_source': request.args.get('global_source'),
                'search': search_term  # NEW: Include search in applied filters
            }
        })

    finally:
        if db:
            db.close()


@mto_pivot_bp.route('/api/progress-order', methods=['POST'])
@login_required
@safe_json_response
def progress_order():
    """Progress order through checkbox-based statuses"""
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    
    data = request.get_json()
    order_id = data.get('order_id')
    store = data.get('store')
    current_status = data.get('current_status')
    
    if not all([order_id, store, current_status]):
        return jsonify({'success': False, 'error': 'Missing required fields'}), 400
    
    # Define status progression
    status_progression = {
        'Order Form Pending': {
            'checkbox_field': 'order_form_filled',
            'next_spoc_status': 'Order Sent - Not Confirmed'
        },
        'Order Sent - Not Confirmed': {
            'checkbox_field': 'order_sent_confirmed',
            'next_spoc_status': 'Order Confirmed'
        },
        'Order Confirmed': {
            'checkbox_field': 'order_confirmed',
            'next_spoc_status': 'Dispatched to Store'
        }
    }
    
    progression = status_progression.get(current_status)
    if not progression:
        return jsonify({'success': False, 'error': 'This status cannot be progressed from this interface'}), 400
    
    accessible_stores = get_accessible_stores(user_store)
    if store not in accessible_stores:
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor()
        
        checkbox_field = progression['checkbox_field']
        next_spoc_status = progression['next_spoc_status']
        
        query = f"""
        UPDATE {store} 
        SET {checkbox_field} = TRUE, spoc_status = %s 
        WHERE id = %s
        """
        cursor.execute(query, [next_spoc_status, order_id])
        
        db.commit()
        
        if cursor.rowcount == 0:
            return jsonify({'success': False, 'error': 'Order not found'}), 404
        
        return jsonify({
            'success': True,
            'message': f'Order progressed from "{current_status}" to "{next_spoc_status}"',
            'next_status': next_spoc_status,
            'checkbox_updated': checkbox_field,
            'previous_status': current_status
        })
        
    finally:
        if db:
            db.close()


@mto_pivot_bp.route('/api/stores/list')
@login_required
@safe_json_response
def get_stores_list():
    user_store = session.get('store')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    stores = []
    
    if user_store == 'all':
        stores.append({'value': 'all', 'label': 'All Stores'})
    
    for store in accessible_stores:
        stores.append({'value': store, 'label': STORES_CONFIG[store]['display_name']})
    
    return jsonify({'success': True, 'stores': stores})


@mto_pivot_bp.route('/api/sources/list')
@login_required
@safe_json_response
def get_sources_list():
    user_store = session.get('store')
    selected_store = request.args.get('store', 'all')
    
    if not user_store:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    
    accessible_stores = get_accessible_stores(user_store)
    if not accessible_stores:
        return jsonify({'success': False, 'error': 'No accessible stores'}), 403
    
    if selected_store == 'all':
        stores_to_query = accessible_stores
    elif selected_store in accessible_stores:
        stores_to_query = [selected_store]
    else:
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    
    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500
    
    try:
        cursor = db.cursor()
        all_sources = set()
        
        for store in stores_to_query:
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
        
        sources_list = sorted(list(all_sources))
        
        return jsonify({
            'success': True,
            'sources': sources_list
        })
        
    finally:
        if db:
            db.close()


@mto_pivot_bp.route('/api/sale-categories/list')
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


@mto_pivot_bp.route('/api/global-sources/list')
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

@mto_pivot_bp.route('/api/mto-toggle/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def toggle_mto_field(order_id):
    """Log MTO checkbox changes to timeline - NON-INTRUSIVE"""
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    
    store = data.get('store')
    field = data.get('field')
    value = data.get('value')
    
    if not store or store not in STORES_CONFIG:
        return jsonify({'success': False, 'error': 'Invalid store'}), 400
    
    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
            
        cursor = db.cursor(dictionary=True)
        table = STORES_CONFIG[store]['table']
        query = f"SELECT {field} FROM {table} WHERE id = %s"
        cursor.execute(query, (order_id,))
        result = cursor.fetchone()
        old_value = result[field] if result else None
        
        # Log to timeline
        log_mto_timeline_event(
            order_id=order_id,
            store_name=store,
            field_name=field,
            old_value=old_value,
            new_value=value
        )
        
        # Update field
        update_query = f"UPDATE {table} SET {field} = %s, updated_at = NOW() WHERE id = %s"
        cursor.execute(update_query, (value, order_id))
        db.commit()
        db.close()
        
        return jsonify({'success': True})
        
    except Exception as e:
        print(f"MTO toggle error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500