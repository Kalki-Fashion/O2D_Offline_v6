from flask import Blueprint, render_template, jsonify, request, session, redirect, url_for
from datetime import datetime, timedelta
from functools import wraps

# Blueprint setup
dashboard_bp = Blueprint('dashboard', __name__, template_folder='templates', static_folder='static')

DB_CONFIG = None
DB_POOL = None

def init_dashboard_config(db_config, db_pool=None):
    global DB_CONFIG, DB_POOL
    DB_CONFIG = db_config
    DB_POOL = db_pool

def get_dashboard_db():
    if DB_POOL:
        try:
            return DB_POOL.get_connection()
        except Exception as e:
            print(f"Dashboard DB pool error: {e}")
            return None
    return None

# Store list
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

def login_required(f):
    """Decorator to require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

def get_default_date_range():
    """Get default 30-day date range"""
    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
    return start_date, end_date

def build_filter_conditions(exclude_filter=None):
    """Build WHERE conditions based on request filters"""
    filters = {}
    where_conditions = []
    params = []
    
    spoc_filter = request.args.get('spoc_status')
    category_filter = request.args.get('sale_category') 
    status_filter = request.args.get('status')
    source_filter = request.args.get('source')
    
    if spoc_filter and exclude_filter != 'spoc_status':
        if spoc_filter != 'Unknown':
            where_conditions.append("spoc_status = %s")
            params.append(spoc_filter)
        else:
            where_conditions.append("(spoc_status IS NULL OR spoc_status = '')")
        filters['spoc_status'] = spoc_filter
        
    if category_filter and exclude_filter != 'sale_category':
        if category_filter != 'Unknown':
            where_conditions.append("sale_category = %s")
            params.append(category_filter)
        else:
            where_conditions.append("(sale_category IS NULL OR sale_category = '')")
        filters['sale_category'] = category_filter
        
    if status_filter and exclude_filter != 'status':
        if status_filter != 'Unknown':
            where_conditions.append("status = %s")
            params.append(status_filter)
        else:
            where_conditions.append("(status IS NULL OR status = '')")
        filters['status'] = status_filter
        
    if source_filter and exclude_filter != 'source':
        if source_filter != 'Unknown':
            where_conditions.append("source = %s")
            params.append(source_filter)
        else:
            where_conditions.append("(source IS NULL OR source = '')")
        filters['source'] = source_filter
    
    return where_conditions, params, filters

def get_store_tables(selected_store):
    """Get list of store tables to query"""
    if selected_store == 'all':
        return list(STORES.keys())
    else:
        return [selected_store]

@dashboard_bp.route('/')
@login_required
def dashboard():
    """Dashboard page with store selection for admin"""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')
    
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
    else:
        # Regular user can only see their store
        available_stores = {user_store: STORES.get(user_store, user_store.title())}
        selected_store = user_store
    
    # Default date range last 30 days
    default_start, default_end = get_default_date_range()
    
    return render_template(
        'dashboard.html', 
        default_start=default_start, 
        default_end=default_end,
        user_store=user_store,
        user_role=user_role,
        user_name=user_name,
        available_stores=available_stores,
        selected_store=selected_store,
        is_admin=(user_store == 'all')
    )

@dashboard_bp.route('/api/kpi_summary')
@login_required
def kpi_summary():
    """Get KPI summary data with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    # Get store parameter
    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    # Validate store access
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions()
    
    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        # Get list of tables to query
        store_tables = get_store_tables(selected_store)

        total_orders = 0
        total_revenue = 0

        # Query each store table
        for table in store_tables:
            query = f"SELECT COUNT(*) AS total_orders FROM `{table}` WHERE {where_clause}"
            cursor.execute(query, all_params)
            total_orders += cursor.fetchone()['total_orders']

            query = f"SELECT COALESCE(SUM(final_amount), 0) AS total_revenue FROM `{table}` WHERE {where_clause} AND final_amount IS NOT NULL"
            cursor.execute(query, all_params)
            total_revenue += cursor.fetchone()['total_revenue']

        cursor.close()

        return jsonify({
            'total_orders': total_orders,
            'total_revenue': float(total_revenue) if total_revenue else 0,
            'active_filters': active_filters,
            'date_range': {'start': start_date, 'end': end_date},
            'store': selected_store,
            'stores_count': len(store_tables)
        })

    except Exception as e:
        print(f"KPI Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/spoc_status_distribution')
@login_required
def spoc_status_distribution():
    """Get SPOC status distribution with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions(exclude_filter='spoc_status')

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        store_tables = get_store_tables(selected_store)

        # Aggregate data from all stores
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT
                    CASE
                        WHEN spoc_status IS NULL OR spoc_status = '' THEN 'Unknown'
                        ELSE spoc_status
                    END AS spoc_status,
                    COUNT(*) AS count
                FROM `{table}`
                WHERE {where_clause}
                GROUP BY spoc_status
            """
            cursor.execute(query, all_params)
            results = cursor.fetchall()

            for row in results:
                status = row['spoc_status']
                count = row['count']
                if status in aggregated_data:
                    aggregated_data[status] += count
                else:
                    aggregated_data[status] = count

        cursor.close()

        # Convert to list format
        data = [{'spoc_status': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)

        return jsonify(data)

    except Exception as e:
        print(f"SPOC Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/sale_category_distribution')
@login_required
def sale_category_distribution():
    """Get sale category distribution with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions(exclude_filter='sale_category')

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        store_tables = get_store_tables(selected_store)
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT
                    CASE
                        WHEN sale_category IS NULL OR sale_category = '' THEN 'Unknown'
                        ELSE sale_category
                    END AS sale_category,
                    COUNT(*) AS count
                FROM `{table}`
                WHERE {where_clause}
                GROUP BY sale_category
            """
            cursor.execute(query, all_params)
            results = cursor.fetchall()

            for row in results:
                category = row['sale_category']
                count = row['count']
                if category in aggregated_data:
                    aggregated_data[category] += count
                else:
                    aggregated_data[category] = count

        cursor.close()

        data = [{'sale_category': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)

        return jsonify(data)

    except Exception as e:
        print(f"Category Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/status_distribution')
@login_required
def status_distribution():
    """Get status distribution with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions(exclude_filter='status')

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        store_tables = get_store_tables(selected_store)
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT
                    CASE
                        WHEN status IS NULL OR status = '' THEN 'Unknown'
                        ELSE status
                    END AS status,
                    COUNT(*) AS count
                FROM `{table}`
                WHERE {where_clause}
                GROUP BY status
            """
            cursor.execute(query, all_params)
            results = cursor.fetchall()

            for row in results:
                status = row['status']
                count = row['count']
                if status in aggregated_data:
                    aggregated_data[status] += count
                else:
                    aggregated_data[status] = count

        cursor.close()

        data = [{'status': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)

        return jsonify(data)

    except Exception as e:
        print(f"Status Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/source_distribution')
@login_required
def source_distribution():
    """Get source distribution with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions(exclude_filter='source')

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        store_tables = get_store_tables(selected_store)
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT
                    CASE
                        WHEN source IS NULL OR source = '' THEN 'Unknown'
                        ELSE source
                    END AS source,
                    COUNT(*) AS count
                FROM `{table}`
                WHERE {where_clause}
                GROUP BY source
            """
            cursor.execute(query, all_params)
            results = cursor.fetchall()

            for row in results:
                source = row['source']
                count = row['count']
                if source in aggregated_data:
                    aggregated_data[source] += count
                else:
                    aggregated_data[source] = count

        cursor.close()

        data = [{'source': k, 'count': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['count'], reverse=True)

        return jsonify(data)

    except Exception as e:
        print(f"Source Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/order_trends')
@login_required
def order_trends():
    """Get order trends with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        start_date, end_date = get_default_date_range()

    filter_conditions, filter_params, active_filters = build_filter_conditions()

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        base_conditions = ["date BETWEEN %s AND %s"]
        base_params = [start_date, end_date]

        all_conditions = base_conditions + filter_conditions
        all_params = base_params + filter_params
        where_clause = " AND ".join(all_conditions)

        store_tables = get_store_tables(selected_store)
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT DATE(date) AS order_date,
                       COUNT(*) AS orders
                FROM `{table}`
                WHERE {where_clause}
                GROUP BY order_date
            """
            cursor.execute(query, all_params)
            results = cursor.fetchall()

            for row in results:
                date_str = row['order_date'].strftime('%Y-%m-%d') if row['order_date'] else None
                if date_str:
                    if date_str in aggregated_data:
                        aggregated_data[date_str] += row['orders']
                    else:
                        aggregated_data[date_str] = row['orders']

        cursor.close()

        # Convert to list and sort by date
        data = [{'order_date': k, 'orders': v} for k, v in aggregated_data.items()]
        data.sort(key=lambda x: x['order_date'])

        return jsonify(data)

    except Exception as e:
        print(f"Trends Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass

@dashboard_bp.route('/api/staff_performance')
@login_required
def api_staff_performance():
    """Get staff performance with multi-store support"""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized - store info missing'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized access to this store'}), 403

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

    db = get_dashboard_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 503

    try:
        cursor = db.cursor(dictionary=True)

        store_tables = get_store_tables(selected_store)
        aggregated_data = {}

        for table in store_tables:
            query = f"""
                SELECT
                    kalki_expert,
                    SUM(CASE
                        WHEN LOWER(COALESCE(final_status, '')) = 'converted'
                        THEN 1 ELSE 0
                    END) AS converted,
                    SUM(CASE
                        WHEN LOWER(COALESCE(final_status, '')) = 'not converted'
                        OR LOWER(COALESCE(final_status, '')) = 'not_converted'
                        OR (final_status IS NOT NULL AND LOWER(final_status) NOT IN ('converted', ''))
                        THEN 1 ELSE 0
                    END) AS not_converted,
                    COUNT(*) AS total_orders
                FROM `{table}`
                WHERE date BETWEEN %s AND %s
                AND kalki_expert IS NOT NULL
                AND kalki_expert != ''
                GROUP BY kalki_expert
            """
            cursor.execute(query, (start_date, end_date))
            results = cursor.fetchall()

            for row in results:
                expert = row['kalki_expert']
                if expert in aggregated_data:
                    aggregated_data[expert]['converted'] += row['converted']
                    aggregated_data[expert]['not_converted'] += row['not_converted']
                    aggregated_data[expert]['total_orders'] += row['total_orders']
                else:
                    aggregated_data[expert] = {
                        'kalki_expert': expert,
                        'converted': row['converted'],
                        'not_converted': row['not_converted'],
                        'total_orders': row['total_orders']
                    }

        cursor.close()

        data = list(aggregated_data.values())
        data.sort(key=lambda x: x['converted'], reverse=True)
        data = data[:30]

        return jsonify(data)

    except Exception as e:
        print(f"Staff Performance Error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@dashboard_bp.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Not Found'}), 404

@dashboard_bp.errorhandler(500)
def internal_error(error):
    return jsonify({'error': 'Internal Server Error'}), 500
