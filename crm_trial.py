# crm_trial.py - CRM Trial routes for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app
import mysql.connector
from datetime import datetime, date
import math
from auth_routes import login_required
import os


# Create blueprint
crm_trial_bp = Blueprint('crm_trial', __name__)


# Store configuration - MUST match main app.py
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


def format_date_for_display(date_value):
    """Format database date (YYYY-MM-DD) to display format (01 Jan 2025)"""
    if date_value is None:
        return 'N/A'
    
    try:
        # If it's already a date object, format it directly
        if isinstance(date_value, date):
            return date_value.strftime('%d %b %Y')
        
        # If it's a datetime object, extract date and format
        elif isinstance(date_value, datetime):
            return date_value.strftime('%d %b %Y')
        
        # If it's a string, parse it first
        elif isinstance(date_value, str):
            date_str = date_value.strip()
            if not date_str or date_str.lower() in ['null', 'none', 'n/a', '']:
                return 'N/A'
            
            # Try parsing YYYY-MM-DD format (database format)
            try:
                parsed_date = datetime.strptime(date_str, '%Y-%m-%d')
                return parsed_date.strftime('%d %b %Y')
            except ValueError:
                # Try other formats as fallback
                try:
                    parsed_date = datetime.strptime(date_str, '%d/%m/%Y')
                    return parsed_date.strftime('%d %b %Y')
                except ValueError:
                    return date_str  # Return as-is if can't parse
        
        else:
            return 'N/A'
            
    except Exception as e:
        print(f"Date formatting error for {date_value}: {e}")
        return str(date_value) if date_value else 'N/A'


@crm_trial_bp.route('/crm-trial')
@login_required
def crm_trial():
    """CRM Trial page with orders table - spoc_status = 'trial' OR 'Ready for Trial' (case insensitive)"""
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
        return redirect(url_for('crm_trial.crm_trial'))
    
    # Get page from request args
    current_page = request.args.get('page', 1, type=int)
    per_page = 50
    search_query = request.args.get('search', '').strip()
    
    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return render_template('crm_trial.html',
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
                                 search_query=search_query)
        
        cursor = db.cursor(dictionary=True)
        
        # Build query with proper WHERE clause - spoc_status = 'trial' OR 'Ready for Trial' (case insensitive)
        table_name = STORES[selected_store]['table']
        where_conditions = ["(LOWER(spoc_status) = 'trial' OR LOWER(spoc_status) = 'ready for trial')"]
        search_params = []
        
        # Add search filter if there's a search query
        if search_query:
            search_fields = [
                "order_invoice", "invoice_order_converted", "client_number", 
                "sgcode_invoice_details", "client_name", "email"
            ]
            search_conditions = [f"`{field}` LIKE %s" for field in search_fields]
            where_conditions.append(f"({' OR '.join(search_conditions)})")
            search_param = f"%{search_query}%"
            search_params.extend([search_param] * len(search_fields))
        
        # Build WHERE clause
        where_clause = f" WHERE {' AND '.join(where_conditions)}"
        
        # Get total count - trial or Ready for Trial orders
        count_query = f"SELECT COUNT(*) as total FROM `{table_name}` {where_clause}"
        cursor.execute(count_query, search_params)
        count_result = cursor.fetchone()
        total_orders = count_result['total'] if count_result else 0
        
        # Calculate pagination
        total_pages = math.ceil(total_orders / per_page) if total_orders > 0 else 1
        current_page = max(1, min(current_page, total_pages))  # Ensure page is within valid range
        offset = (current_page - 1) * per_page
        
        # Get orders - only the specific columns we need
        orders_query = f"""
            SELECT id, image_link, date, order_invoice, invoice_order_converted, 
                   sgcode_invoice_details, spoc_status, client_name, client_number, edd, rack,
                   cust_will_pickup, cust_feedback, called_by_crm, calling_date
            FROM `{table_name}` 
            {where_clause}
            ORDER BY `date` DESC, `id` DESC 
            LIMIT %s OFFSET %s
        """
        cursor.execute(orders_query, search_params + [per_page, offset])
        orders = cursor.fetchall()
        
        # Process orders data
        for order in orders:
            # Format dates
            order['formatted_date'] = format_date_for_display(order.get('date'))
            order['formatted_edd'] = format_date_for_display(order.get('edd'))
            order['formatted_calling_date'] = format_date_for_display(order.get('calling_date'))
            
            # Process image links for Google Drive compatibility
            image_link = str(order.get('image_link', '')).strip()
            if image_link and not image_link.startswith(('http://', 'https://')) and len(image_link) > 10:
                order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w200"
                order['image_full'] = f"https://drive.google.com/file/d/{image_link}/view"
            else:
                order['image_thumbnail'] = image_link if image_link else None
                order['image_full'] = image_link if image_link else None


            # Clean up None values
            for key, value in order.items():
                if value is None:
                    order[key] = ''


        db.close()
        
        # Calculate pagination info
        has_prev = current_page > 1
        has_next = current_page < total_pages
        prev_num = current_page - 1 if has_prev else None
        next_num = current_page + 1 if has_next else None
        page_range = list(range(max(1, current_page - 2), min(total_pages, current_page + 2) + 1))
        
        return render_template('crm_trial.html',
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
                               search_query=search_query)
        
    except Exception as e:
        print(f"Error in crm_trial route: {e}")
        flash('Error loading CRM trial data', 'error')
        return render_template('crm_trial.html',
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
                             search_query=search_query)


@crm_trial_bp.route('/api/crm-trial/update/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def update_crm_trial_order(order_id):
    """Update CRM trial order fields"""
    user_store = session.get('store')
    data = request.get_json()


    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400


    store = data.get('store')
    if not store or store not in STORES:
        return jsonify({'success': False, 'error': 'Invalid store'}), 400


    # Check access permissions
    if user_store != 'all' and user_store != store:
        return jsonify({'success': False, 'error': 'Access denied to this store'}), 403


    try:
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'Database connection failed'}), 500


        cursor = db.cursor(dictionary=True)


        # First get current order data for comparison - trial or Ready for Trial (case insensitive)
        query = f"""
            SELECT * FROM {STORES[store]['table']} 
            WHERE id = %s AND (LOWER(spoc_status) = 'trial' OR LOWER(spoc_status) = 'ready for trial')
        """
        cursor.execute(query, (order_id,))
        current_order = cursor.fetchone()


        if not current_order:
            return jsonify({'success': False, 'error': 'Trial order not found'}), 404


        # Updatable fields for CRM trial
        updatable_fields = ['cust_will_pickup', 'cust_feedback', 'called_by_crm', 'calling_date']


        update_fields = []
        update_values = []
        changes_made = []


        for field in updatable_fields:
            if field in data:
                new_value = data[field]
                old_value = current_order.get(field)


                # Handle empty strings
                if new_value == '':
                    new_value = None


                # Compare values properly
                if old_value != new_value:
                    update_fields.append(f"{field} = %s")
                    update_values.append(new_value)
                    changes_made.append({
                        'field': field,
                        'old_value': old_value,
                        'new_value': new_value
                    })


        if not update_fields:
            return jsonify({'success': True, 'message': 'No changes to update'})


        # Add updated timestamp
        update_fields.append("updated_at = NOW()")


        # Execute update - trial or Ready for Trial (case insensitive)
        update_query = f"""
            UPDATE {STORES[store]['table']} 
            SET {', '.join(update_fields)} 
            WHERE id = %s AND (LOWER(spoc_status) = 'trial' OR LOWER(spoc_status) = 'ready for trial')
        """
        update_values.append(order_id)
        cursor.execute(update_query, update_values)


        if cursor.rowcount > 0:
            db.commit()
            db.close()
            return jsonify({
                'success': True,
                'message': f'CRM trial order updated successfully. {len(changes_made)} field(s) changed.',
                'changes_count': len(changes_made)
            })
        else:
            db.close()
            return jsonify({'success': False, 'error': 'No changes were made'}), 400


    except Exception as e:
        print(f"Error updating CRM trial order: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# Export the blueprint
__all__ = ['crm_trial_bp']
