# order_management_routes.py - Enhanced Order Management routes for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app, Response
import mysql.connector
from datetime import datetime, date
import math
import csv
import io
from auth_routes import login_required
import os

# Create blueprint
order_management_bp = Blueprint('order_management', __name__)

# Store configuration
STORES = {
    'santacruz': {'table': 'santacruz', 'display_name': 'Santa Cruz'},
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

def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def get_accessible_stores(user_store):
    """Get list of stores accessible to user"""
    if user_store == 'all':
        return list(STORES.keys())
    else:
        return [user_store]

def build_union_query_for_all_stores(base_query_template, stores, order_by="ORDER BY date DESC, id DESC"):
    """Build UNION query for multiple stores with store identification"""
    union_parts = []
    for store in stores:
        store_query = base_query_template.format(
            table=STORES[store]['table'],
            store_name=f"'{store}'"
        )
        union_parts.append(f"({store_query})")
    
    full_query = " UNION ALL ".join(union_parts)
    if order_by:
        full_query += f" {order_by}"
    
    return full_query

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

@order_management_bp.route('/order-management')
@login_required
def order_management_dashboard():
    """Order management dashboard with spoc_status cards - All accessible stores"""
    user_store = session.get('store')
    user_role = session.get('role')

    accessible_stores = get_accessible_stores(user_store)

    # Store filter parameter (only meaningful when user_store == 'all')
    store_filter = request.args.get('store', 'all').strip()
    if store_filter != 'all' and store_filter not in accessible_stores:
        store_filter = 'all'

    # Determine which stores to query for the dashboard cards
    if user_store == 'all':
        if store_filter != 'all':
            stores_to_query = [store_filter]
        else:
            stores_to_query = accessible_stores
    else:
        stores_to_query = [user_store]
        store_filter = user_store  # keep consistent for template

    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect(url_for('dashboard'))

        cursor = db.cursor(dictionary=True)

        if len(stores_to_query) > 1:
            # Query multiple stores with UNION
            base_query = """
                SELECT
                    ANY_VALUE(COALESCE(TRIM(spoc_status), 'Unknown')) as status_group,
                    COUNT(*) as order_count,
                    COALESCE(SUM(final_amount), 0) as total_amount,
                    COALESCE(AVG(final_amount), 0) as avg_amount,
                    {store_name} as store_source
                FROM {table}
                WHERE LOWER(COALESCE(spoc_status, '')) != 'shipped'
                GROUP BY LOWER(TRIM(COALESCE(spoc_status, 'Unknown')))
            """

            union_query = build_union_query_for_all_stores(base_query, stores_to_query, "")

            cursor.execute(union_query)
            all_results = cursor.fetchall()

            # Aggregate results by status across all stores - NO BIFURCATION
            # Use lowercase key to merge case-variant duplicates (e.g. "Credit Note" vs "credit note")
            status_aggregation = {}
            for result in all_results:
                status = result['status_group']
                status_key = status.lower().strip()
                if status_key not in status_aggregation:
                    status_aggregation[status_key] = {
                        'status_group': status,
                        'order_count': 0,
                        'total_amount': 0
                    }

                status_aggregation[status_key]['order_count'] += result['order_count']
                status_aggregation[status_key]['total_amount'] += result['total_amount']

            # Calculate averages and format data - NO STORE BREAKDOWN
            spoc_cards = []
            for status_data in status_aggregation.values():
                status_data['avg_amount'] = (status_data['total_amount'] / status_data['order_count']
                                           if status_data['order_count'] > 0 else 0)
                spoc_cards.append(status_data)

            # Sort by total amount
            spoc_cards.sort(key=lambda x: x['total_amount'], reverse=True)

            # Get total orders count across queried stores
            total_query = build_union_query_for_all_stores(
                "SELECT COUNT(*) as store_total FROM {table}",
                stores_to_query,
                ""
            )
            cursor.execute(f"SELECT SUM(store_total) as total_orders FROM ({total_query}) as totals")

        else:
            # Single store query
            single_store = stores_to_query[0]
            query = f"""
                SELECT
                    ANY_VALUE(COALESCE(TRIM(spoc_status), 'Unknown')) as status_group,
                    COUNT(*) as order_count,
                    COALESCE(SUM(final_amount), 0) as total_amount,
                    COALESCE(AVG(final_amount), 0) as avg_amount
                FROM {STORES[single_store]['table']}
                WHERE LOWER(COALESCE(spoc_status, '')) != 'shipped'
                GROUP BY LOWER(TRIM(COALESCE(spoc_status, 'Unknown')))
                ORDER BY total_amount DESC
            """

            cursor.execute(query)
            spoc_cards = cursor.fetchall()

            cursor.execute(f"SELECT COUNT(*) as total_orders FROM {STORES[single_store]['table']}")
        
        total_result = cursor.fetchone()
        total_orders = total_result['total_orders'] if total_result else 0
        
        # Calculate total amount for percentage calculation
        total_amount_all = sum(card['total_amount'] for card in spoc_cards)
        
        # Process cards data
        for card in spoc_cards:
            # Calculate percentage
            if total_amount_all > 0:
                card['percentage'] = (card['total_amount'] / total_amount_all) * 100
            else:
                card['percentage'] = 0
            
            # Format amounts
            card['formatted_amount'] = f"₹{card['total_amount']:,.0f}" if card['total_amount'] else "₹0"
            card['formatted_avg'] = f"₹{card['avg_amount']:,.0f}" if card['avg_amount'] else "₹0"
            
            # Clean status name
            card['status_display'] = card['status_group'].title() if card['status_group'] != 'Unknown' else 'Unknown Status'
        
        db.close()
        
        return render_template('order_management.html',
                             spoc_cards=spoc_cards,
                             accessible_stores=accessible_stores,
                             user_store=user_store,
                             user_role=user_role,
                             total_orders=total_orders,
                             total_amount_all=total_amount_all,
                             store_filter=store_filter,
                             is_multi_store=(user_store == 'all'))
        
    except Exception as e:
        print(f"Error in order management dashboard: {e}")
        flash('Error loading order management data', 'error')
        return redirect(url_for('dashboard'))

@order_management_bp.route('/order-management/<status>')
@login_required
def order_management_details(status):
    """Order management details for specific spoc_status - All accessible stores"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    accessible_stores = get_accessible_stores(user_store)
    
    # Pagination parameters
    page = request.args.get('page', 1, type=int)
    per_page = 25
    search_query = request.args.get('search', '').strip()
    store_filter = request.args.get('store', 'all')  # FIXED: Changed from 'store_filter' to 'store'
    
    # Date filter parameters (NEW)
    from_date = request.args.get('from_date', '').strip()
    to_date = request.args.get('to_date', '').strip()
    today_date = date.today().strftime('%Y-%m-%d')
    
    # Validate store filter
    if store_filter != 'all' and store_filter not in accessible_stores:
        store_filter = 'all'
    
    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect(url_for('order_management.order_management_dashboard'))
        
        cursor = db.cursor(dictionary=True)
        
        # Determine which stores to query
        if user_store == 'all' and store_filter == 'all':
            stores_to_query = accessible_stores
        elif user_store == 'all' and store_filter != 'all':
            stores_to_query = [store_filter]
        else:
            stores_to_query = [user_store]
        
        # Build base query template
        base_conditions = []
        query_params = []
        
        # Status filter
        if status == 'Unknown':
            base_conditions.append("(spoc_status IS NULL OR spoc_status = '' OR spoc_status = 'Unknown')")
        else:
            base_conditions.append("spoc_status = %s")
            query_params.append(status)
        
        # Date filters (NEW)
        if from_date:
            try:
                datetime.strptime(from_date, '%Y-%m-%d')
                base_conditions.append("date >= %s")
                query_params.append(from_date)
            except ValueError:
                flash('Invalid from date format', 'warning')
                from_date = ''
        
        if to_date:
            try:
                datetime.strptime(to_date, '%Y-%m-%d')
                base_conditions.append("date <= %s")
                query_params.append(to_date)
            except ValueError:
                flash('Invalid to date format', 'warning')
                to_date = ''
        
        # Search filter
        if search_query:
            search_conditions = [
                "client_name LIKE %s",
                "client_number LIKE %s",
                "order_invoice LIKE %s",
                "sgcode_invoice_details LIKE %s",
                "email LIKE %s",
                "kalki_expert LIKE %s",
                "rack LIKE %s"
            ]
            base_conditions.append(f"({' OR '.join(search_conditions)})")
            search_param = f"%{search_query}%"
            query_params.extend([search_param] * len(search_conditions))
        
        where_clause = f"WHERE {' AND '.join(base_conditions)}" if base_conditions else ""
        
        if len(stores_to_query) == 1:
            # Single store query
            store = stores_to_query[0]
            
            # Get total count
            count_query = f"SELECT COUNT(*) as total FROM {STORES[store]['table']} {where_clause}"
            cursor.execute(count_query, query_params)
            total_result = cursor.fetchone()
            total_orders = total_result['total'] if total_result else 0
            
            # Get orders for current page
            orders_query = f"""
                SELECT *, '{store}' as store_source
                FROM {STORES[store]['table']} {where_clause}
                ORDER BY date DESC, id DESC
                LIMIT %s OFFSET %s
            """
            
            offset = (page - 1) * per_page
            all_params = query_params + [per_page, offset]
            cursor.execute(orders_query, all_params)
            orders = cursor.fetchall()
            
        else:
            # Multi-store query with UNION
            count_template = f"SELECT COUNT(*) as store_total FROM {{table}} {where_clause}"
            count_union = build_union_query_for_all_stores(count_template, stores_to_query, "")
            cursor.execute(f"SELECT SUM(store_total) as total FROM ({count_union}) as counts", 
                          query_params * len(stores_to_query))
            total_result = cursor.fetchone()
            total_orders = total_result['total'] if total_result else 0
            
            # Get orders across all stores with pagination
            orders_template = f"""
                SELECT *, {{store_name}} as store_source
                FROM {{table}} {where_clause}
            """
            
            orders_union = build_union_query_for_all_stores(
                orders_template, 
                stores_to_query,
                f"ORDER BY date DESC, id DESC LIMIT {per_page} OFFSET {(page - 1) * per_page}"
            )
            
            cursor.execute(orders_union, query_params * len(stores_to_query))
            orders = cursor.fetchall()
        
        # Calculate pagination
        total_pages = math.ceil(total_orders / per_page)
        
        # Process orders data
        for order in orders:
            # Add store display name
            order['store_display'] = STORES.get(order['store_source'], {}).get('display_name', order['store_source'].title())
            
            # Format dates
            if order.get('date') and isinstance(order['date'], date):
                order['formatted_date'] = order['date'].strftime('%Y-%m-%d')
            else:
                order['formatted_date'] = 'N/A'
            
            # Handle image_link
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link and not image_link.startswith(('http://', 'https://')):
                    if len(image_link) > 10:
                        order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w200"
                        order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        order['image_thumbnail'] = None
                        order['image_full'] = None
                else:
                    order['image_thumbnail'] = image_link
                    order['image_full'] = image_link
            else:
                order['image_thumbnail'] = None
                order['image_full'] = None
            
            # Handle None values
            from datetime import timedelta as _timedelta
            for key, value in order.items():
                if value is None:
                    order[key] = ''
                elif isinstance(value, datetime):
                    order[key] = value.strftime('%Y-%m-%d %H:%M:%S')
                elif isinstance(value, date):
                    order[key] = value.strftime('%Y-%m-%d')
                elif isinstance(value, _timedelta):
                    total_seconds = int(value.total_seconds())
                    hours, remainder = divmod(abs(total_seconds), 3600)
                    minutes, seconds = divmod(remainder, 60)
                    order[key] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        
        # Get summary for this status across selected stores
        if len(stores_to_query) == 1:
            summary_query = f"""
                SELECT 
                    COUNT(*) as count,
                    COALESCE(SUM(final_amount), 0) as total_amount,
                    COALESCE(AVG(final_amount), 0) as avg_amount
                FROM {STORES[stores_to_query[0]]['table']} {where_clause}
            """
            cursor.execute(summary_query, query_params)
        else:
            summary_template = f"""
                SELECT 
                    COUNT(*) as count,
                    COALESCE(SUM(final_amount), 0) as total_amount
                FROM {{table}} {where_clause}
            """
            summary_union = build_union_query_for_all_stores(summary_template, stores_to_query, "")
            cursor.execute(f"""
                SELECT 
                    SUM(count) as count,
                    SUM(total_amount) as total_amount,
                    AVG(total_amount/count) as avg_amount
                FROM ({summary_union}) as summaries
            """, query_params * len(stores_to_query))
        
        summary = cursor.fetchone()
        db.close()
        
        # Calculate pagination info
        has_prev = page > 1
        has_next = page < total_pages
        prev_num = page - 1 if has_prev else None
        next_num = page + 1 if has_next else None
        
        # Calculate page range
        page_range = []
        start_page = max(1, page - 2)
        end_page = min(total_pages, page + 2)
        page_range = list(range(start_page, end_page + 1))
        
        return render_template('order_management_details.html',
                             orders=orders,
                             status=status,
                             status_display=status.title() if status != 'Unknown' else 'Unknown Status',
                             accessible_stores=accessible_stores,
                             user_store=user_store,
                             user_role=user_role,
                             current_page=page,
                             total_pages=total_pages,
                             total_orders=total_orders,
                             per_page=per_page,
                             has_prev=has_prev,
                             has_next=has_next,
                             prev_num=prev_num,
                             next_num=next_num,
                             page_range=page_range,
                             search_query=search_query,
                             summary=summary,
                             store_filter=store_filter,
                             from_date=from_date,  # NEW
                             to_date=to_date,      # NEW
                             today_date=today_date, # NEW
                             is_multi_store=(user_store == 'all'),
                             stores_config=STORES)
        
    except Exception as e:
        print(f"Error in order management details: {e}")
        flash('Error loading order details', 'error')
        return redirect(url_for('order_management.order_management_dashboard'))

@order_management_bp.route('/order-management/<status>/export')
@login_required
def export_order_management(status):
    """Export all orders for a specific status as CSV - respects same filters as details page"""
    user_store = session.get('store')
    accessible_stores = get_accessible_stores(user_store)

    search_query = request.args.get('search', '').strip()
    store_filter = request.args.get('store', 'all')
    from_date = request.args.get('from_date', '').strip()
    to_date = request.args.get('to_date', '').strip()

    if store_filter != 'all' and store_filter not in accessible_stores:
        store_filter = 'all'

    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect(url_for('order_management.order_management_dashboard'))

        cursor = db.cursor(dictionary=True)

        # Determine stores to query
        if user_store == 'all' and store_filter == 'all':
            stores_to_query = accessible_stores
        elif user_store == 'all' and store_filter != 'all':
            stores_to_query = [store_filter]
        else:
            stores_to_query = [user_store]

        # Build WHERE conditions (same logic as details route)
        base_conditions = []
        query_params = []

        if status == 'Unknown':
            base_conditions.append("(spoc_status IS NULL OR spoc_status = '' OR spoc_status = 'Unknown')")
        else:
            base_conditions.append("spoc_status = %s")
            query_params.append(status)

        if from_date:
            try:
                datetime.strptime(from_date, '%Y-%m-%d')
                base_conditions.append("date >= %s")
                query_params.append(from_date)
            except ValueError:
                from_date = ''

        if to_date:
            try:
                datetime.strptime(to_date, '%Y-%m-%d')
                base_conditions.append("date <= %s")
                query_params.append(to_date)
            except ValueError:
                to_date = ''

        if search_query:
            search_conditions = [
                "client_name LIKE %s",
                "client_number LIKE %s",
                "order_invoice LIKE %s",
                "sgcode_invoice_details LIKE %s",
                "email LIKE %s",
                "kalki_expert LIKE %s",
                "rack LIKE %s"
            ]
            base_conditions.append(f"({' OR '.join(search_conditions)})")
            search_param = f"%{search_query}%"
            query_params.extend([search_param] * len(search_conditions))

        where_clause = f"WHERE {' AND '.join(base_conditions)}" if base_conditions else ""

        # Fetch ALL orders (no pagination)
        if len(stores_to_query) == 1:
            store = stores_to_query[0]
            orders_query = f"""
                SELECT id, '{store}' as store_source, date, client_name, client_number,
                       email, order_invoice, invoice_order_converted, sgcode_invoice_details,
                       category, sale_category, spoc_status, kalki_expert, rack, final_amount
                FROM {STORES[store]['table']} {where_clause}
                ORDER BY date DESC, id DESC
            """
            cursor.execute(orders_query, query_params)
        else:
            orders_template = f"""
                SELECT id, {{store_name}} as store_source, date, client_name, client_number,
                       email, order_invoice, invoice_order_converted, sgcode_invoice_details,
                       category, sale_category, spoc_status, kalki_expert, rack, final_amount
                FROM {{table}} {where_clause}
            """
            orders_union = build_union_query_for_all_stores(
                orders_template, stores_to_query, "ORDER BY date DESC, id DESC"
            )
            cursor.execute(orders_union, query_params * len(stores_to_query))

        orders = cursor.fetchall()
        db.close()

        # Build CSV in memory
        output = io.StringIO()
        writer = csv.writer(output)

        # Header row
        writer.writerow([
            'ID', 'Store', 'Date', 'Client Name', 'Client Number', 'Email',
            'Invoice', 'Invoice (Converted)', 'SGCode', 'Category', 'Sale Category',
            'Status', 'Kalki Expert', 'Rack', 'Final Amount'
        ])

        # Data rows
        for order in orders:
            store_display = STORES.get(order.get('store_source', ''), {}).get('display_name', order.get('store_source', ''))
            raw_date = order.get('date', '')
            if isinstance(raw_date, (datetime, date)):
                formatted_date = raw_date.strftime('%Y-%m-%d')
            else:
                formatted_date = str(raw_date) if raw_date else ''

            writer.writerow([
                order.get('id', ''),
                store_display,
                formatted_date,
                order.get('client_name', ''),
                order.get('client_number', ''),
                order.get('email', ''),
                order.get('order_invoice', ''),
                order.get('invoice_order_converted', ''),
                order.get('sgcode_invoice_details', ''),
                order.get('category', ''),
                order.get('sale_category', ''),
                order.get('spoc_status', ''),
                order.get('kalki_expert', ''),
                order.get('rack', ''),
                order.get('final_amount', ''),
            ])

        output.seek(0)
        filename = f"{status}_orders_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename="{filename}"'}
        )

    except Exception as e:
        print(f"Error exporting order management data: {e}")
        flash('Error exporting data', 'error')
        return redirect(url_for('order_management.order_management_details', status=status))


@order_management_bp.route('/api/search-orders')
@login_required
@safe_json_response
def search_orders():
    """Enhanced search orders across all accessible stores"""
    user_store = session.get('store')
    
    # Get parameters
    search_query = request.args.get('q', '').strip()
    store_filter = request.args.get('store_filter', 'all')
    
    if not search_query:
        return jsonify({'success': False, 'error': 'Search query is required'}), 400
    
    if len(search_query) < 2:
        return jsonify({'success': False, 'error': 'Search query must be at least 2 characters long'}), 400
    
    # Determine accessible stores
    accessible_stores = get_accessible_stores(user_store)
    
    # Determine which stores to search
    if user_store == 'all':
        if store_filter == 'all':
            stores_to_search = accessible_stores
        elif store_filter in accessible_stores:
            stores_to_search = [store_filter]
        else:
            stores_to_search = accessible_stores
    else:
        stores_to_search = [user_store]
    
    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        
        # Build search conditions
        search_conditions = [
            "client_name LIKE %s",
            "client_number LIKE %s", 
            "order_invoice LIKE %s",
            "sgcode_invoice_details LIKE %s",
            "invoice_order_converted LIKE %s",
            "kalki_expert LIKE %s",
            "email LIKE %s",
            "rack LIKE %s"
        ]
        
        search_param = f"%{search_query}%"
        query_params = [search_param] * len(search_conditions)
        
        if len(stores_to_search) == 1:
            # Single store search
            store = stores_to_search[0]
            query = f"""
                SELECT 
                    id,
                    image_link,
                    date,
                    order_invoice,
                    invoice_order_converted,
                    category,
                    sale_category,
                    spoc_status,
                    client_name,
                    client_number,
                    kalki_expert,
                    sgcode_invoice_details as sgcode,
                    final_amount,
                    email,
                    rack,
                    '{store}' as store_source
                FROM {STORES[store]['table']}
                WHERE {' OR '.join(search_conditions)}
                ORDER BY date DESC, id DESC
                LIMIT 100
            """
            
            cursor.execute(query, query_params)
            results = cursor.fetchall()
        else:
            # Multi-store search with UNION
            search_template = f"""
                SELECT 
                    id,
                    image_link,
                    date,
                    order_invoice,
                    invoice_order_converted,
                    category,
                    sale_category,
                    spoc_status,
                    client_name,
                    client_number,
                    kalki_expert,
                    sgcode_invoice_details as sgcode,
                    final_amount,
                    email,
                    rack,
                    {{store_name}} as store_source
                FROM {{table}}
                WHERE {' OR '.join(search_conditions)}
            """
            
            search_union = build_union_query_for_all_stores(
                search_template, 
                stores_to_search,
                "ORDER BY date DESC LIMIT 100"
            )
            
            cursor.execute(search_union, query_params * len(stores_to_search))
            results = cursor.fetchall()
        
        # Process results
        processed_results = []
        for result in results:
            # Add store display name
            result['store_display'] = STORES.get(result['store_source'], {}).get('display_name', result['store_source'].title())
            
            # Format date
            if result.get('date') and isinstance(result['date'], date):
                result['formatted_date'] = result['date'].strftime('%d/%m/%Y')
            else:
                result['formatted_date'] = 'N/A'
            
            # Handle image_link for thumbnail generation
            if result.get('image_link'):
                image_link = str(result['image_link']).strip()
                if image_link and not image_link.startswith(('http://', 'https://')):
                    if len(image_link) > 10 and not '/' in image_link:
                        result['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
                        result['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                    else:
                        result['image_thumbnail'] = None
                        result['image_full'] = None
                elif image_link.startswith(('http://', 'https://')):
                    result['image_thumbnail'] = image_link
                    result['image_full'] = image_link
                else:
                    result['image_thumbnail'] = None
                    result['image_full'] = None
            else:
                result['image_thumbnail'] = None
                result['image_full'] = None
            
            # Clean and format text fields
            text_fields = ['client_name', 'client_number', 'kalki_expert', 'sgcode',
                         'order_invoice', 'invoice_order_converted', 'category', 'spoc_status', 'email', 'rack']  
            
            for field in text_fields:
                if result.get(field) is not None:
                    if isinstance(result[field], str):
                        result[field] = result[field].strip()
                        if result[field] == '':
                            result[field] = None
                else:
                    result[field] = None
            
            # Fix client_number: convert numeric/scientific notation to plain string
            if result.get('client_number') is not None:
                try:
                    val = result['client_number']
                    if isinstance(val, (int, float)):
                        result['client_number'] = str(int(val))
                    elif isinstance(val, str) and ('e' in val.lower()):
                        result['client_number'] = str(int(float(val)))
                except (ValueError, TypeError, OverflowError):
                    result['client_number'] = str(result['client_number'])

            
            # Rename client_number to client_phone for frontend compatibility
            result['client_phone'] = result.get('client_number')
            
            # Format final_amount
            if result.get('final_amount') is not None:
                try:
                    result['formatted_amount'] = f"₹{float(result['final_amount']):,.2f}"
                except (ValueError, TypeError):
                    result['formatted_amount'] = 'N/A'
            else:
                result['formatted_amount'] = 'N/A'
            
            processed_results.append(result)
        
        db.close()
        
        # For user_store == 'all', don't group results by store (no bifurcation)
        if user_store == 'all':
            results_by_store = None  # No store bifurcation
        else:
            # Group results by store for individual store users
            results_by_store = {}
            for result in processed_results:
                store = result['store_source']
                if store not in results_by_store:
                    results_by_store[store] = {
                        'store_name': store,
                        'store_display': result['store_display'],
                        'results': [],
                        'count': 0
                    }
                results_by_store[store]['results'].append(result)
                results_by_store[store]['count'] += 1
        
        return jsonify({
            'success': True,
            'results': processed_results,
            'results_by_store': results_by_store,
            'count': len(processed_results),
            'query': search_query,
            'stores_searched': stores_to_search,
            'is_multi_store': len(stores_to_search) > 1,
            'message': f"Found {len(processed_results)} orders matching '{search_query}'" + 
                      (f" across {len(stores_to_search)} stores" if len(stores_to_search) > 1 else "")
        })
        
    except mysql.connector.Error as db_error:
        print(f"Database error in search_orders: {db_error}")
        return jsonify({'success': False, 'error': f'Database error: {str(db_error)}'}), 500
    except Exception as e:
        print(f"General error in search_orders: {e}")
        return jsonify({'success': False, 'error': f'Search failed: {str(e)}'}), 500

@order_management_bp.route('/api/order-management/summary')
@login_required
@safe_json_response
def get_order_management_summary():
    """Get summary statistics for order management dashboard - All accessible stores"""
    user_store = session.get('store')
    accessible_stores = get_accessible_stores(user_store)
    
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        
        if user_store == 'all':
            # Multi-store summary using UNION
            summary_template = """
                SELECT 
                    COUNT(*) as total_orders,
                    COALESCE(SUM(final_amount), 0) as total_value,
                    COUNT(CASE WHEN LOWER(COALESCE(spoc_status, '')) != 'shipped' THEN 1 END) as pending_orders,
                    COUNT(CASE WHEN LOWER(COALESCE(spoc_status, '')) = 'shipped' THEN 1 END) as shipped_orders,
                    COUNT(DISTINCT client_name) as unique_clients,
                    COUNT(DISTINCT kalki_expert) as unique_experts,
                    {store_name} as store_source
                FROM {table}
            """
            
            summary_union = build_union_query_for_all_stores(summary_template, accessible_stores, "")
            cursor.execute(summary_union)
            store_summaries = cursor.fetchall()
            
            # Aggregate across all stores
            summary = {
                'total_orders': sum(s['total_orders'] for s in store_summaries),
                'total_value': sum(s['total_value'] for s in store_summaries),
                'pending_orders': sum(s['pending_orders'] for s in store_summaries),
                'shipped_orders': sum(s['shipped_orders'] for s in store_summaries),
                'unique_clients': 0,  # Will be calculated separately for accuracy
                'unique_experts': 0,  # Will be calculated separately for accuracy
            }
            
            # Get unique clients and experts across all stores (more complex aggregation needed)
            unique_clients_union = build_union_query_for_all_stores(
                "SELECT DISTINCT client_name FROM {table} WHERE client_name IS NOT NULL AND client_name != ''",
                accessible_stores, ""
            )
            cursor.execute(f"SELECT COUNT(DISTINCT client_name) as unique_clients FROM ({unique_clients_union}) as clients")
            clients_result = cursor.fetchone()
            summary['unique_clients'] = clients_result['unique_clients'] if clients_result else 0
            
            unique_experts_union = build_union_query_for_all_stores(
                "SELECT DISTINCT kalki_expert FROM {table} WHERE kalki_expert IS NOT NULL AND kalki_expert != ''",
                accessible_stores, ""
            )
            cursor.execute(f"SELECT COUNT(DISTINCT kalki_expert) as unique_experts FROM ({unique_experts_union}) as experts")
            experts_result = cursor.fetchone()
            summary['unique_experts'] = experts_result['unique_experts'] if experts_result else 0
            
            # Get status breakdown across all stores - NO BIFURCATION
            status_template = """
                SELECT 
                    COALESCE(spoc_status, 'Unknown') as status,
                    COUNT(*) as count,
                    COALESCE(SUM(final_amount), 0) as amount
                FROM {table}
                GROUP BY spoc_status
            """
            
            status_union = build_union_query_for_all_stores(status_template, accessible_stores, "")
            cursor.execute(status_union)
            status_results = cursor.fetchall()
            
            # Aggregate status breakdown - NO STORE BIFURCATION
            status_aggregation = {}
            for result in status_results:
                status = result['status']
                if status not in status_aggregation:
                    status_aggregation[status] = {
                        'status': status,
                        'count': 0,
                        'amount': 0
                    }
                
                status_aggregation[status]['count'] += result['count']
                status_aggregation[status]['amount'] += result['amount']
            
            status_breakdown = list(status_aggregation.values())
            
        else:
            # Single store summary (existing logic)
            store = user_store
            query = f"""
                SELECT 
                    COUNT(*) as total_orders,
                    COALESCE(SUM(final_amount), 0) as total_value,
                    COUNT(CASE WHEN LOWER(COALESCE(spoc_status, '')) != 'shipped' THEN 1 END) as pending_orders,
                    COUNT(CASE WHEN LOWER(COALESCE(spoc_status, '')) = 'shipped' THEN 1 END) as shipped_orders,
                    COUNT(DISTINCT client_name) as unique_clients,
                    COUNT(DISTINCT kalki_expert) as unique_experts
                FROM {STORES[store]['table']}
            """
            
            cursor.execute(query)
            summary = cursor.fetchone()
            
            # Get spoc_status breakdown for single store
            status_query = f"""
                SELECT 
                    COALESCE(spoc_status, 'Unknown') as status,
                    COUNT(*) as count,
                    COALESCE(SUM(final_amount), 0) as amount
                FROM {STORES[store]['table']}
                GROUP BY spoc_status
                ORDER BY count DESC
            """
            
            cursor.execute(status_query)
            status_breakdown = cursor.fetchall()
        
        # Format the summary data
        if summary:
            summary['total_value_formatted'] = f"₹{summary['total_value']:,.2f}" if summary['total_value'] else "₹0.00"
            summary['avg_order_value'] = summary['total_value'] / summary['total_orders'] if summary['total_orders'] > 0 else 0
            summary['avg_order_value_formatted'] = f"₹{summary['avg_order_value']:,.2f}"
        
        # Format status breakdown
        for status in status_breakdown:
            status['amount_formatted'] = f"₹{status['amount']:,.2f}" if status['amount'] else "₹0.00"
            status['percentage'] = (status['count'] / summary['total_orders'] * 100) if summary['total_orders'] > 0 else 0
            status['status_display'] = status['status'].title() if status['status'] != 'Unknown' else 'Unknown Status'
        
        db.close()
        
        return jsonify({
            'success': True,
            'summary': summary,
            'status_breakdown': status_breakdown,
            'accessible_stores': accessible_stores,
            'is_multi_store': (user_store == 'all')
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@order_management_bp.route('/api/order-details/<int:order_id>')
@login_required
@safe_json_response
def get_order_details(order_id):
    """Get detailed information for a specific order"""
    user_store = session.get('store')
    
    # Get store parameter for multi-store users
    selected_store = request.args.get('store')
    
    # Determine which stores to search
    accessible_stores = get_accessible_stores(user_store)
    
    if selected_store and selected_store in accessible_stores:
        stores_to_search = [selected_store]
    else:
        stores_to_search = accessible_stores
    
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        order = None
        found_store = None
        
        # Search across accessible stores
        for store in stores_to_search:
            query = f"""
                SELECT *, '{store}' as store_source
                FROM {STORES[store]['table']}
                WHERE id = %s
            """
            
            cursor.execute(query, (order_id,))
            result = cursor.fetchone()
            
            if result:
                order = result
                found_store = store
                break
        
        if not order:
            return jsonify({'error': 'Order not found'}), 404
        
        # Process order data
        order['store_display'] = STORES.get(found_store, {}).get('display_name', found_store.title())
        
        if order.get('date') and isinstance(order['date'], date):
            order['formatted_date'] = order['date'].strftime('%Y-%m-%d')
        else:
            order['formatted_date'] = 'N/A'
        
        # Handle image_link
        if order.get('image_link'):
            image_link = str(order['image_link']).strip()
            if image_link and not image_link.startswith(('http://', 'https://')):
                if len(image_link) > 10:
                    order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w200"
                    order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
                else:
                    order['image_thumbnail'] = None
                    order['image_full'] = None
            else:
                order['image_thumbnail'] = image_link
                order['image_full'] = image_link
        else:
            order['image_thumbnail'] = None
            order['image_full'] = None
        
        # Handle None values
        from datetime import timedelta as _timedelta
        for key, value in order.items():
            if value is None:
                order[key] = ''
            elif isinstance(value, datetime):
                order[key] = value.strftime('%Y-%m-%d %H:%M:%S')
            elif isinstance(value, date):
                order[key] = value.strftime('%Y-%m-%d')
            elif isinstance(value, _timedelta):
                # MySQL TIME columns come back as timedelta
                total_seconds = int(value.total_seconds())
                hours, remainder = divmod(abs(total_seconds), 3600)
                minutes, seconds = divmod(remainder, 60)
                order[key] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"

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
        
        return jsonify({
            'success': True,
            'order': order,
            'store': found_store,
            'store_display': order['store_display']
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@order_management_bp.route('/api/update-order-status', methods=['POST'])
@login_required
@safe_json_response
def update_order_status():
    """Update order status across any accessible store"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    # Get request data
    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400
    
    order_id = data.get('order_id')
    new_status = data.get('new_status', '').strip()
    store_name = data.get('store')
    
    if not order_id or not new_status:
        return jsonify({'error': 'Order ID and new status are required'}), 400
    
    # Validate store access
    accessible_stores = get_accessible_stores(user_store)
    
    if store_name and store_name not in accessible_stores:
        return jsonify({'error': 'Access denied to this store'}), 403
    
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor(dictionary=True)
        
        # If store is specified, update directly
        if store_name:
            stores_to_check = [store_name]
        else:
            # Search across all accessible stores
            stores_to_check = accessible_stores
        
        updated_store = None
        
        for store in stores_to_check:
            # First, check if order exists in this store
            check_query = f"SELECT id, spoc_status FROM {STORES[store]['table']} WHERE id = %s"
            cursor.execute(check_query, (order_id,))
            existing_order = cursor.fetchone()
            
            if existing_order:
                # Update spoc_status (main update — always safe)
                update_query = f"UPDATE {STORES[store]['table']} SET spoc_status = %s WHERE id = %s"
                cursor.execute(update_query, (new_status, order_id))
                db.commit()

                # Set ready_for_trial_tymstmp ONCE (separate query, never blocks main update)
                if new_status == "Ready for Trial":
                    try:
                        ts_query = f"UPDATE {STORES[store]['table']} SET ready_for_trial_tymstmp = NOW() WHERE id = %s AND ready_for_trial_tymstmp IS NULL"
                        cursor.execute(ts_query, (order_id,))
                        db.commit()
                    except Exception as ts_err:
                        print(f"⚠️ ready_for_trial_tymstmp not set (column may not exist yet): {ts_err}")

                updated_store = store
                break
        
        if not updated_store:
            return jsonify({'error': 'Order not found in accessible stores'}), 404
        
        db.close()
        
        return jsonify({
            'success': True,
            'message': f'Order status updated to "{new_status}"',
            'order_id': order_id,
            'new_status': new_status,
            'store': updated_store,
            'store_display': STORES.get(updated_store, {}).get('display_name', updated_store.title())
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@order_management_bp.route('/api/bulk-update-status', methods=['POST'])
@login_required
@safe_json_response
def bulk_update_status():
    """Bulk update order status across accessible stores"""
    user_store = session.get('store')
    user_role = session.get('role')
    
    # Get request data
    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400
    
    order_updates = data.get('orders', [])  # List of {order_id, store, new_status}
    
    if not order_updates:
        return jsonify({'error': 'No orders to update'}), 400
    
    accessible_stores = get_accessible_stores(user_store)
    
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = db.cursor()
        
        updated_orders = []
        failed_orders = []
        
        for update_data in order_updates:
            order_id = update_data.get('order_id')
            store_name = update_data.get('store')
            new_status = update_data.get('new_status', '').strip()
            
            if not order_id or not new_status or not store_name:
                failed_orders.append({
                    'order_id': order_id,
                    'error': 'Missing required fields'
                })
                continue
            
            if store_name not in accessible_stores:
                failed_orders.append({
                    'order_id': order_id,
                    'error': 'Access denied to store'
                })
                continue
            
            try:
                # Update spoc_status (main update — always safe)
                update_query = f"UPDATE {STORES[store_name]['table']} SET spoc_status = %s WHERE id = %s"
                cursor.execute(update_query, (new_status, order_id))

                if cursor.rowcount > 0:
                    # Set ready_for_trial_tymstmp ONCE (separate query, never blocks main update)
                    if new_status == "Ready for Trial":
                        try:
                            ts_query = f"UPDATE {STORES[store_name]['table']} SET ready_for_trial_tymstmp = NOW() WHERE id = %s AND ready_for_trial_tymstmp IS NULL"
                            cursor.execute(ts_query, (order_id,))
                        except Exception as ts_err:
                            print(f"⚠️ ready_for_trial_tymstmp not set (column may not exist yet): {ts_err}")

                    updated_orders.append({
                        'order_id': order_id,
                        'store': store_name,
                        'new_status': new_status
                    })
                else:
                    failed_orders.append({
                        'order_id': order_id,
                        'error': 'Order not found'
                    })

            except Exception as e:
                failed_orders.append({
                    'order_id': order_id,
                    'error': str(e)
                })
        
        db.commit()
        db.close()
        
        return jsonify({
            'success': True,
            'updated_count': len(updated_orders),
            'failed_count': len(failed_orders),
            'updated_orders': updated_orders,
            'failed_orders': failed_orders,
            'message': f'Updated {len(updated_orders)} orders, {len(failed_orders)} failed'
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# Export the blueprint
__all__ = ['order_management_bp']
