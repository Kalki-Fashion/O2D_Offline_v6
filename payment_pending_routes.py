# payment_pending_routes.py - Payment Pending View for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app
import mysql.connector
from datetime import datetime, date
import math
from auth_routes import login_required
import os

# Create blueprint
payment_pending_bp = Blueprint('payment_pending', __name__)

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
    'ludhiana': {'table': 'ludhiana', 'display_name': 'Ludhiana'}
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


@payment_pending_bp.route('/payment-pending')
@login_required
def payment_pending_dashboard():
    """Payment pending dashboard - shows customers with pending payments"""
    user_store = session.get('store')
    user_role = session.get('role')

    accessible_stores = get_accessible_stores(user_store)

    # Get filter parameters
    store_filter = request.args.get('store_filter', 'all')
    search_query = request.args.get('search', '').strip()
    sort_by = request.args.get('sort', 'pending_amt_desc')
    date_from = request.args.get('date_from', '').strip()
    date_to = request.args.get('date_to', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = 30

    # Validate store filter
    if store_filter != 'all' and store_filter not in accessible_stores:
        store_filter = 'all'

    # Validate date filters (must be YYYY-MM-DD)
    import re as _re
    _date_re = _re.compile(r'^\d{4}-\d{2}-\d{2}$')
    if date_from and not _date_re.match(date_from):
        date_from = ''
    if date_to and not _date_re.match(date_to):
        date_to = ''

    # Determine which stores to query
    if user_store == 'all' and store_filter != 'all':
        stores_to_query = [store_filter]
    elif user_store == 'all':
        stores_to_query = accessible_stores
    else:
        stores_to_query = [user_store]

    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect('/order-management')

        cursor = db.cursor(dictionary=True)

        # Build conditions for pending payment
        # Use computed pending (final_amount - advance_amt) as the reliable source.
        # Also keep orders where stored pending_amt is positive and <= final_amount
        # (i.e. the stored value is at least logically consistent).
        base_conditions = """
            (
                (final_amount IS NOT NULL AND final_amount > COALESCE(advance_amt, 0))
                OR (pending_amt IS NOT NULL AND pending_amt > 0
                    AND (final_amount IS NULL OR pending_amt <= final_amount))
            )
        """

        # Search & date conditions
        search_params = []
        if search_query:
            search_clause = """ AND (
                client_name LIKE %s OR
                client_number LIKE %s OR
                order_invoice LIKE %s OR
                email LIKE %s OR
                sgcode_invoice_details LIKE %s OR
                kalki_expert LIKE %s
            )"""
            base_conditions += search_clause
            search_param = f"%{search_query}%"
            search_params = [search_param] * 6

        if date_from:
            base_conditions += " AND date >= %s"
            search_params.append(date_from)
        if date_to:
            base_conditions += " AND date <= %s"
            search_params.append(date_to)

        # Sort mapping — sort by computed pending (final - advance) to prevent
        # corrupted pending_amt values from pushing bad records to the top.
        sort_map = {
            'pending_amt_desc': '(COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) DESC',
            'pending_amt_asc': '(COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) ASC',
            'final_amount_desc': 'final_amount DESC',
            'final_amount_asc': 'final_amount ASC',
            'date_desc': 'date DESC',
            'date_asc': 'date ASC',
            'client_name_asc': 'client_name ASC',
            'client_name_desc': 'client_name DESC',
        }
        order_clause = sort_map.get(sort_by, '(COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) DESC')

        # --- Summary stats across all queried stores ---
        total_pending_amount = 0
        total_pending_orders = 0
        total_final_amount = 0
        total_advance_amount = 0
        store_wise_summary = {}

        for store in stores_to_query:
            table = STORES[store]['table']
            # Use computed pending (final_amount - advance_amt) for reliable aggregation.
            # This avoids inflated totals caused by corrupted pending_amt values.
            summary_query = f"""
                SELECT
                    COUNT(*) as order_count,
                    COALESCE(SUM(
                        GREATEST(0,
                            COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)
                        )
                    ), 0) as sum_pending,
                    COALESCE(SUM(final_amount), 0) as sum_final,
                    COALESCE(SUM(advance_amt), 0) as sum_advance
                FROM `{table}`
                WHERE {base_conditions}
            """
            cursor.execute(summary_query, search_params)
            result = cursor.fetchone()

            store_count = result['order_count'] if result else 0
            store_pending = float(result['sum_pending']) if result else 0
            store_final = float(result['sum_final']) if result else 0
            store_advance = float(result['sum_advance']) if result else 0

            total_pending_orders += store_count
            total_pending_amount += store_pending
            total_final_amount += store_final
            total_advance_amount += store_advance

            store_wise_summary[store] = {
                'display_name': STORES[store]['display_name'],
                'order_count': store_count,
                'pending_amount': store_pending
            }

        # --- Paginated orders query ---
        total_pages = math.ceil(total_pending_orders / per_page) if total_pending_orders > 0 else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * per_page

        orders = []

        if len(stores_to_query) == 1:
            store = stores_to_query[0]
            table = STORES[store]['table']
            orders_query = f"""
                SELECT
                    id, date, edd, client_name, client_number, email,
                    order_invoice, invoice_order_converted,
                    sgcode_invoice_details, category, sale_category,
                    product_value, disc_amt, courier_charges,
                    extra_charges, extra_charges_amount,
                    advance_amt, pending_amt, final_amount, return_amt,
                    payment_verified, spoc_status, status,
                    kalki_expert, stylist, image_link, rack,
                    shipped_by, tracking_no, ship_date,
                    remarks, store,
                    '{store}' as store_source,
                    GREATEST(0, COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) as computed_pending_amt
                FROM `{table}`
                WHERE {base_conditions}
                ORDER BY {order_clause}
                LIMIT %s OFFSET %s
            """
            cursor.execute(orders_query, search_params + [per_page, offset])
            orders = cursor.fetchall()
        else:
            # Multi-store UNION query
            union_parts = []
            all_params = []
            for store in stores_to_query:
                table = STORES[store]['table']
                part = f"""
                    (SELECT
                        id, date, edd, client_name, client_number, email,
                        order_invoice, invoice_order_converted,
                        sgcode_invoice_details, category, sale_category,
                        product_value, disc_amt, courier_charges,
                        extra_charges, extra_charges_amount,
                        advance_amt, pending_amt, final_amount, return_amt,
                        payment_verified, spoc_status, status,
                        kalki_expert, stylist, image_link, rack,
                        shipped_by, tracking_no, ship_date,
                        remarks, store,
                        '{store}' as store_source,
                        GREATEST(0, COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) as computed_pending_amt
                    FROM `{table}`
                    WHERE {base_conditions})
                """
                union_parts.append(part)
                all_params.extend(search_params)

            union_query = " UNION ALL ".join(union_parts)
            full_query = f"""
                SELECT * FROM ({union_query}) AS combined
                ORDER BY {order_clause}
                LIMIT %s OFFSET %s
            """
            all_params.extend([per_page, offset])
            cursor.execute(full_query, all_params)
            orders = cursor.fetchall()

        # Process orders
        for order in orders:
            # Store display name
            order['store_display'] = STORES.get(order.get('store_source', ''), {}).get('display_name', order.get('store_source', '').title())

            # Format dates
            if order.get('date') and isinstance(order['date'], (date, datetime)):
                order['formatted_date'] = order['date'].strftime('%d %b %Y')
            else:
                order['formatted_date'] = 'N/A'

            if order.get('edd') and isinstance(order['edd'], (date, datetime)):
                order['formatted_edd'] = order['edd'].strftime('%d %b %Y')
            else:
                order['formatted_edd'] = 'N/A'

            if order.get('ship_date') and isinstance(order['ship_date'], (date, datetime)):
                order['formatted_ship_date'] = order['ship_date'].strftime('%d %b %Y')
            else:
                order['formatted_ship_date'] = 'N/A'

            # --- Compute reliable pending and detect data inconsistencies ---
            try:
                final_val = float(order.get('final_amount') or 0)
                advance_val = float(order.get('advance_amt') or 0)
                stored_pending = float(order.get('pending_amt') or 0)
                computed_pending = max(0.0, final_val - advance_val)

                # Flag as inconsistent if stored pending deviates significantly
                # from computed (final - advance), e.g. 20%+ difference when
                # both final and advance are available.
                if final_val > 0 and stored_pending > 0:
                    ratio = stored_pending / computed_pending if computed_pending > 0 else float('inf')
                    order['data_inconsistent'] = ratio > 1.2 or ratio < 0.8 or stored_pending > final_val
                else:
                    order['data_inconsistent'] = False

                # Always use computed pending for display — it is the mathematically
                # correct value (what the customer still owes).
                order['display_pending_amt'] = computed_pending
            except (ValueError, TypeError):
                order['display_pending_amt'] = order.get('pending_amt') or 0
                order['data_inconsistent'] = False

            # Use extra_charges_amount (manually entered) if available and
            # extra_charges (sheet-synced) looks unreasonably large.
            try:
                ec_synced = float(order.get('extra_charges') or 0)
                ec_manual = order.get('extra_charges_amount')
                pv = float(order.get('product_value') or 0)
                # If the sheet-synced extra_charges is more than 10× the product
                # value or > 1 crore, it is almost certainly corrupted data.
                if pv > 0 and ec_synced > max(pv * 10, 1_00_00_000):
                    order['extra_charges_display'] = ec_manual  # may be None
                else:
                    order['extra_charges_display'] = order.get('extra_charges')
            except (ValueError, TypeError):
                order['extra_charges_display'] = order.get('extra_charges')

            # Format amounts
            for amt_field in ['product_value', 'final_amount', 'advance_amt', 'pending_amt', 'return_amt', 'disc_amt', 'courier_charges', 'extra_charges']:
                val = order.get(amt_field)
                if val is not None:
                    try:
                        order[f'{amt_field}_formatted'] = f"\u20b9{float(val):,.0f}"
                    except (ValueError, TypeError):
                        order[f'{amt_field}_formatted'] = 'N/A'
                else:
                    order[f'{amt_field}_formatted'] = 'N/A'

            # Format computed/display pending amount
            try:
                order['display_pending_amt_formatted'] = f"\u20b9{float(order['display_pending_amt']):,.0f}"
            except (ValueError, TypeError):
                order['display_pending_amt_formatted'] = order.get('pending_amt_formatted', 'N/A')

            # Format extra_charges_display
            try:
                ec_disp = order.get('extra_charges_display')
                if ec_disp is not None and ec_disp != '':
                    order['extra_charges_display_formatted'] = f"\u20b9{float(ec_disp):,.0f}"
                else:
                    order['extra_charges_display_formatted'] = 'N/A'
            except (ValueError, TypeError):
                order['extra_charges_display_formatted'] = 'N/A'

            # Payment verified status
            pv = order.get('payment_verified', '')
            if pv and str(pv).strip().lower() in ['yes', 'true', '1']:
                order['payment_verified_display'] = 'Verified'
                order['payment_verified_class'] = 'verified'
            else:
                order['payment_verified_display'] = 'Not Verified'
                order['payment_verified_class'] = 'not-verified'

            # Image handling
            if order.get('image_link'):
                image_link = str(order['image_link']).strip()
                if image_link and not image_link.startswith(('http://', 'https://')):
                    if len(image_link) > 10:
                        order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w50"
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

            # Handle None values for display
            for key, value in order.items():
                if value is None:
                    order[key] = ''
                elif isinstance(value, (datetime, date)):
                    order[key] = value.strftime('%Y-%m-%d')

        db.close()

        # Pagination info
        has_prev = page > 1
        has_next = page < total_pages
        prev_num = page - 1 if has_prev else None
        next_num = page + 1 if has_next else None

        page_range = list(range(max(1, page - 2), min(total_pages, page + 2) + 1))

        # Average pending
        avg_pending = total_pending_amount / total_pending_orders if total_pending_orders > 0 else 0

        # Collection rate
        collection_rate = (total_advance_amount / total_final_amount * 100) if total_final_amount > 0 else 0

        return render_template('payment_pending.html',
                             orders=orders,
                             total_pending_orders=total_pending_orders,
                             total_pending_amount=total_pending_amount,
                             total_final_amount=total_final_amount,
                             total_advance_amount=total_advance_amount,
                             avg_pending=avg_pending,
                             collection_rate=collection_rate,
                             store_wise_summary=store_wise_summary,
                             accessible_stores=accessible_stores,
                             user_store=user_store,
                             user_role=user_role,
                             store_filter=store_filter,
                             search_query=search_query,
                             sort_by=sort_by,
                             date_from=date_from,
                             date_to=date_to,
                             current_page=page,
                             total_pages=total_pages,
                             per_page=per_page,
                             has_prev=has_prev,
                             has_next=has_next,
                             prev_num=prev_num,
                             next_num=next_num,
                             page_range=page_range,
                             is_multi_store=(user_store == 'all'),
                             stores_config=STORES)

    except Exception as e:
        print(f"Error in payment pending dashboard: {e}")
        import traceback
        traceback.print_exc()
        flash('Error loading payment pending data', 'error')
        return redirect('/order-management')


@payment_pending_bp.route('/api/payment-pending/summary')
@login_required
@safe_json_response
def payment_pending_summary_api():
    """API endpoint for payment pending summary data"""
    user_store = session.get('store')
    accessible_stores = get_accessible_stores(user_store)
    store_filter = request.args.get('store_filter', 'all')

    if store_filter != 'all' and store_filter in accessible_stores:
        stores_to_query = [store_filter]
    else:
        stores_to_query = accessible_stores

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500

    cursor = db.cursor(dictionary=True)

    summary = {
        'total_orders': 0,
        'total_pending': 0,
        'total_final': 0,
        'total_advance': 0,
        'stores': {}
    }

    for store in stores_to_query:
        table = STORES[store]['table']
        query = f"""
            SELECT
                COUNT(*) as cnt,
                COALESCE(SUM(
                    GREATEST(0, COALESCE(final_amount, 0) - COALESCE(advance_amt, 0))
                ), 0) as sum_pending,
                COALESCE(SUM(final_amount), 0) as sum_final,
                COALESCE(SUM(advance_amt), 0) as sum_advance
            FROM `{table}`
            WHERE (
                (final_amount IS NOT NULL AND final_amount > COALESCE(advance_amt, 0))
                OR (pending_amt IS NOT NULL AND pending_amt > 0
                    AND (final_amount IS NULL OR pending_amt <= final_amount))
            )
        """
        cursor.execute(query)
        result = cursor.fetchone()

        cnt = result['cnt'] if result else 0
        pending = float(result['sum_pending']) if result else 0
        final = float(result['sum_final']) if result else 0
        advance = float(result['sum_advance']) if result else 0

        summary['total_orders'] += cnt
        summary['total_pending'] += pending
        summary['total_final'] += final
        summary['total_advance'] += advance
        summary['stores'][store] = {
            'display_name': STORES[store]['display_name'],
            'count': cnt,
            'pending': pending
        }

    db.close()

    summary['avg_pending'] = summary['total_pending'] / summary['total_orders'] if summary['total_orders'] > 0 else 0
    summary['collection_rate'] = (summary['total_advance'] / summary['total_final'] * 100) if summary['total_final'] > 0 else 0

    return jsonify({'success': True, 'summary': summary})


@payment_pending_bp.route('/api/payment-pending/export-csv')
@login_required
@safe_json_response
def payment_pending_export_csv():
    """Export payment pending data to CSV"""
    import csv
    import io
    from flask import make_response

    user_store = session.get('store')
    accessible_stores = get_accessible_stores(user_store)
    store_filter = request.args.get('store_filter', 'all')
    search_query = request.args.get('search', '').strip()
    date_from_csv = request.args.get('date_from', '').strip()
    date_to_csv = request.args.get('date_to', '').strip()

    import re as _re2
    _date_re2 = _re2.compile(r'^\d{4}-\d{2}-\d{2}$')
    if date_from_csv and not _date_re2.match(date_from_csv):
        date_from_csv = ''
    if date_to_csv and not _date_re2.match(date_to_csv):
        date_to_csv = ''

    if store_filter != 'all' and store_filter in accessible_stores:
        stores_to_query = [store_filter]
    else:
        stores_to_query = accessible_stores

    db = get_db()
    if not db:
        return jsonify({'success': False, 'error': 'Database connection failed'}), 500

    cursor = db.cursor(dictionary=True)

    base_conditions = """(
        (final_amount IS NOT NULL AND final_amount > COALESCE(advance_amt, 0))
        OR (pending_amt IS NOT NULL AND pending_amt > 0
            AND (final_amount IS NULL OR pending_amt <= final_amount))
    )"""
    search_params = []
    if search_query:
        base_conditions += """ AND (
            client_name LIKE %s OR client_number LIKE %s OR
            order_invoice LIKE %s OR email LIKE %s
        )"""
        search_param = f"%{search_query}%"
        search_params = [search_param] * 4
    if date_from_csv:
        base_conditions += " AND date >= %s"
        search_params.append(date_from_csv)
    if date_to_csv:
        base_conditions += " AND date <= %s"
        search_params.append(date_to_csv)

    all_data = []
    for store in stores_to_query:
        table = STORES[store]['table']
        query = f"""
            SELECT
                '{STORES[store]['display_name']}' as store_name,
                date, client_name, client_number, email,
                order_invoice, sgcode_invoice_details, category,
                kalki_expert, product_value, final_amount,
                advance_amt,
                GREATEST(0, COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) as pending_amt,
                payment_verified, spoc_status, status, edd, ship_date, remarks
            FROM `{table}`
            WHERE {base_conditions}
            ORDER BY (COALESCE(final_amount, 0) - COALESCE(advance_amt, 0)) DESC
        """
        cursor.execute(query, search_params)
        all_data.extend(cursor.fetchall())

    db.close()

    if not all_data:
        return jsonify({'success': False, 'error': 'No data to export'}), 404

    output = io.StringIO()
    fieldnames = list(all_data[0].keys())
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()

    for row in all_data:
        clean_row = {}
        for key, value in row.items():
            if value is None:
                clean_row[key] = ''
            elif isinstance(value, (date, datetime)):
                clean_row[key] = value.strftime('%Y-%m-%d')
            else:
                clean_row[key] = str(value)
        writer.writerow(clean_row)

    csv_content = output.getvalue()
    output.close()

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f'payment_pending_{timestamp}.csv'

    response = make_response(csv_content)
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# Export the blueprint
__all__ = ['payment_pending_bp']
