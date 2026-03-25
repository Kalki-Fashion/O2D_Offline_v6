# order_update.py - Order Update routes for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app
import mysql.connector
from datetime import datetime, date, timedelta
from auth_routes import login_required
import os
import uuid
import re
import smtplib
import threading
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


def extract_mentions(text):
    """Extract @email mentions from comment text"""
    pattern = r'@([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})'
    return re.findall(pattern, text)


# Create blueprint
order_update_bp = Blueprint('order_update', __name__)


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


# Bangalore store specific dropdowns
BANGALORE_DROPDOWNS = {
    'recd_status': ['Order PC', 'Out for trial', 'Outsource', 'Re-Alter', 'Re-Work', 'Received'],
    'alteration': ['Ajam Ansari', 'As It Is Stock', 'Firdous Khan', 'Nasibul', 'Nasimmul', 'Only Finishing', 'Order', 'Sahabuddin', 'Saree Fall-Bidding', 'Transfer Stock'],
    'master': ['Ajam Ansari', 'Firdous Khan', 'Imran', 'Nasibul', 'Nasimmul', 'Sahabuddin', 'Sajjad', 'Tabrez'],
    'master_2': ['Imran', 'Sajjad', 'Tabrez'],
    'rack': ['A1', 'A10', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'B1', 'B2', 'B3', 'B4', 'B5', 'C1', 'C2', 'C3', 'C4', 'C5', 'D1', 'D2', 'D3', 'D4', 'D5', 'E1', 'E2', 'E3', 'E4', 'E5', 'F1', 'F2', 'F3', 'F4', 'F5', 'G1', 'G2', 'G3', 'G4', 'G5', 'H1', 'H2', 'H3', 'H4', 'H5', 'Hanging 1', 'Hanging 2', 'Hanging 3', 'Hanging 4', 'Hanging 5', 'Hanging 6', 'I1', 'I2', 'I3', 'I4', 'I5', 'J1', 'J2', 'J3', 'J4', 'J5', 'Rack 1', 'Rack 2', 'Rack 3', 'Rack 4'],
    'shipped_by': ['Anjani delivery', 'Blue dart', 'Direct Delivery', 'Hand delivery', 'Home delivery', 'Maruti', 'Porter', 'Tirupati']
}


EMAIL_CONFIG = {
    'smtp_server': os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
    'smtp_port': int(os.getenv('SMTP_PORT', 587)),
    'email': os.getenv('SMTP_EMAIL', 'your-email@gmail.com'),
    'password': os.getenv('SMTP_PASSWORD', 'your-app-password'),
    'from_name': 'KALKI O2D'
}


def send_order_mention_notification(mentioned_email, mentioned_by_name, order_id, store_name, order_ref, client_name, comment_text, tags=''):
    """Send email notification when someone is @mentioned in an order comment"""
    try:
        base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
        order_link = f"{base_url}/order-update/{order_id}?store={store_name}"
        sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')
        preview = comment_text[:400] + ('...' if len(comment_text) > 400 else '')

        # Tags row
        tag_html = ''
        if tags:
            tag_list = [t.strip() for t in tags.split(',') if t.strip()]
            if tag_list:
                badges = ''.join(
                    f'<span style="background:#ede9fe;color:#5b21b6;padding:3px 10px;border-radius:20px;font-size:11px;font-weight:700;margin-right:4px;">#{t}</span>'
                    for t in tag_list
                )
                tag_html = f'''
              <tr>
                <td style="padding:10px 0;" colspan="2">
                  <p style="margin:0 0 6px;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Tags</p>
                  <div>{badges}</div>
                </td>
              </tr>'''

        # Client row
        client_html = ''
        if client_name:
            client_html = f'''
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;width:35%;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Client</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;font-weight:600;color:#111827;">{client_name}</p>
                </td>
              </tr>'''

        html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>You were mentioned</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">💬</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">You were mentioned!</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;"><strong style="color:#667eea;">{mentioned_by_name}</strong> tagged you in an order comment</p>
          </div>

          <!-- Order Details Card -->
          <div style="background:#f8f9fa;border-radius:12px;padding:24px;margin:0 0 24px;">
            <p style="margin:0 0 16px;font-size:12px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:1.5px;">Order Details</p>
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;width:35%;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Order Ref</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;font-weight:700;color:#667eea;">{order_ref}</p>
                </td>
              </tr>
              {client_html}
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Store</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <span style="background:#dbeafe;color:#1e40af;padding:4px 12px;border-radius:20px;font-size:12px;font-weight:700;">{store_name.title()}</span>
                </td>
              </tr>
              {tag_html}
            </table>
          </div>

          <!-- Comment Block -->
          <div style="margin:0 0 24px;">
            <p style="margin:0 0 10px;font-size:12px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:1.5px;">Comment</p>
            <div style="background:#f3f0ff;border-left:4px solid #667eea;border-radius:0 10px 10px 0;padding:18px 20px;">
              <p style="margin:0;font-size:14px;color:#374151;line-height:1.7;">{preview}</p>
            </div>
          </div>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{order_link}" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              View Order →
            </a>
          </div>

        </td></tr>

        <!-- Footer -->
        <tr><td style="background:#1a1a2e;border-radius:0 0 16px 16px;padding:24px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:13px;font-weight:600;color:#ffffff;">KALKI O2D · Order Management System</p>
          <p style="margin:0;font-size:11px;color:rgba(255,255,255,0.4);">Sent on {sent_at} · This is an automated message, please do not reply.</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'💬 [{order_ref}] {mentioned_by_name} mentioned you in a comment'
        msg['From'] = f"{EMAIL_CONFIG['from_name']} <{EMAIL_CONFIG['email']}>"
        msg['To'] = mentioned_email

        msg.attach(MIMEText(html_body, 'html'))

        with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'], timeout=30) as server:
            server.starttls()
            server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
            server.send_message(msg)
            print(f"[ORDER] Mention notification sent to: {mentioned_email}")

        return True
    except Exception as e:
        print(f"[ORDER ERROR] Failed to send mention notification to {mentioned_email}: {e}")
        return False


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
            return jsonify({'success': False, 'error': str(e), 'function': func.__name__}), 500
    wrapper.__name__ = func.__name__
    return wrapper


def get_dropdown_options(store_name):
    """Get dropdown options from database for all select fields"""
    all_dropdown_fields = {
        'status': [],
        'source': [],
        'order_form_filled': [],
        'recd_status': [],
        'alteration': [],
        'master': [],
        'master_2': [],
        'rack': [],
        'shipped_by': [],
        'oc': [],
        'spoc_status': []
    }
    
    # Bangalore-specific: Use hardcoded values for certain fields
    if store_name.lower() == 'bangalore':
        BANGALORE_SPECIFIC = {
            'recd_status': ['Order PC', 'Out for trial', 'Outsource', 'Re-Alter', 'Re-Work', 'Received'],
            'alteration': ['DELETE'] + ['Ajam Ansari', 'As It Is Stock', 'Firdous Khan', 'Nasibul', 'Nasimmul', 'Only Finishing', 'Order', 'Sahabuddin', 'Saree Fall-Bidding', 'Transfer Stock'],
            'master': ['Ajam Ansari', 'Firdous Khan', 'Imran', 'Nasibul', 'Nasimmul', 'Sahabuddin', 'Sajjad', 'Tabrez'],
            'master_2': ['Imran', 'Sajjad', 'Tabrez'],
            'rack': ['DELETE'] + ['A1', 'A10', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'B1', 'B2', 'B3', 'B4', 'B5', 'C1', 'C2', 'C3', 'C4', 'C5', 'D1', 'D2', 'D3', 'D4', 'D5', 'E1', 'E2', 'E3', 'E4', 'E5', 'F1', 'F2', 'F3', 'F4', 'F5', 'G1', 'G2', 'G3', 'G4', 'G5', 'H1', 'H2', 'H3', 'H4', 'H5', 'Hanging 1', 'Hanging 2', 'Hanging 3', 'Hanging 4', 'Hanging 5', 'Hanging 6', 'I1', 'I2', 'I3', 'I4', 'I5', 'J1', 'J2', 'J3', 'J4', 'J5', 'Rack 1', 'Rack 2', 'Rack 3', 'Rack 4'],
            'shipped_by': ['DELETE'] + ['Anjani delivery', 'Blue dart', 'Direct Delivery', 'Hand delivery', 'Home delivery', 'Maruti', 'Porter', 'Tirupati']
        }
        
        try:
            db = get_db()
            if db:
                cursor = db.cursor()
                table_name = STORES[store_name]['table']
                
                # Get dynamic values for other fields from database
                dynamic_fields = {
                    'status': f"SELECT DISTINCT status FROM {table_name} WHERE status IS NOT NULL AND status != '' ORDER BY status",
                    'source': f"SELECT DISTINCT source FROM {table_name} WHERE source IS NOT NULL AND source != '' ORDER BY source",
                    'order_form_filled': f"SELECT DISTINCT order_form_filled FROM {table_name} WHERE order_form_filled IS NOT NULL AND order_form_filled != '' ORDER BY order_form_filled",
                    'oc': f"SELECT DISTINCT oc FROM {table_name} WHERE oc IS NOT NULL AND oc != '' ORDER BY oc",
                    'spoc_status': f"SELECT DISTINCT spoc_status FROM {table_name} WHERE spoc_status IS NOT NULL AND spoc_status != '' ORDER BY spoc_status"
                }
                
                for field, query in dynamic_fields.items():
                    try:
                        cursor.execute(query)
                        results = cursor.fetchall()
                        all_dropdown_fields[field] = [row[0] for row in results if row[0]]
                    except Exception as e:
                        print(f"Error fetching {field} for Bangalore: {e}")
                
                db.close()
        except Exception as e:
            print(f"Error getting dynamic Bangalore dropdowns: {e}")
        
        # Merge Bangalore-specific hardcoded values
        all_dropdown_fields.update(BANGALORE_SPECIFIC)
        
        # Add static fallbacks for empty dynamic fields
        static_fallbacks = {
            'status': ['pending', 'inprogress', 'completed', 'cancelled'],
            'source': ['walk-in', 'online', 'phone', 'referral', 'store'],
            'order_form_filled': ['yes', 'no', 'partial'],
            'oc': ['pending', 'approved', 'rejected'],
            'spoc_status': ['trial', 'approved', 'rejected', 'pending', 'inprogress'],
            'journey_stage': ['Browsing', 'Trial Room', 'Alteration', 'Billing', 'Delivered', 'Cancelled', 'Not Converted']  # ← ADDED
        }

        
        for field, fallback in static_fallbacks.items():
            if not all_dropdown_fields.get(field):
                all_dropdown_fields[field] = fallback
        
        return all_dropdown_fields
    
    # Existing logic for all other stores (unchanged)
    try:
        db = get_db()
        if not db:
            return get_static_fallbacks()
        
        cursor = db.cursor()
        table_name = STORES[store_name]['table']
        
        # Define fields that should have dynamic dropdowns
        dropdown_fields = {
            'status': f"SELECT DISTINCT status FROM {table_name} WHERE status IS NOT NULL AND status != '' ORDER BY status",
            'source': f"SELECT DISTINCT source FROM {table_name} WHERE source IS NOT NULL AND source != '' ORDER BY source",
            'order_form_filled': f"SELECT DISTINCT order_form_filled FROM {table_name} WHERE order_form_filled IS NOT NULL AND order_form_filled != '' ORDER BY order_form_filled",
            'recd_status': f"SELECT DISTINCT recd_status FROM {table_name} WHERE recd_status IS NOT NULL AND recd_status != '' ORDER BY recd_status",
            'alteration': f"SELECT DISTINCT alteration FROM {table_name} WHERE alteration IS NOT NULL AND alteration != '' ORDER BY alteration",
            'master': f"SELECT DISTINCT master FROM {table_name} WHERE master IS NOT NULL AND master != '' ORDER BY master",
            'master_2': f"SELECT DISTINCT master_2 FROM {table_name} WHERE master_2 IS NOT NULL AND master_2 != '' ORDER BY master_2",
            'rack': f"SELECT DISTINCT rack FROM {table_name} WHERE rack IS NOT NULL AND rack != '' ORDER BY rack",
            'shipped_by': f"SELECT DISTINCT shipped_by FROM {table_name} WHERE shipped_by IS NOT NULL AND shipped_by != '' ORDER BY shipped_by",
            'oc': f"SELECT DISTINCT oc FROM {table_name} WHERE oc IS NOT NULL AND oc != '' ORDER BY oc",
            'spoc_status': f"SELECT DISTINCT spoc_status FROM {table_name} WHERE spoc_status IS NOT NULL AND spoc_status != '' ORDER BY spoc_status"
        }
        
        # Execute queries to get distinct values
        for field, query in dropdown_fields.items():
            try:
                cursor.execute(query)
                results = cursor.fetchall()
                all_dropdown_fields[field] = [row[0] for row in results if row[0]]
            except Exception as e:
                print(f"Error fetching {field} options: {e}")
        
        # Add static fallback options if no data found
        static_fallbacks = {
            'status': ['pending', 'inprogress', 'completed', 'cancelled'],
            'source': ['walk-in', 'online', 'phone', 'referral', 'store'],
            'order_form_filled': ['yes', 'no', 'partial'],
            'recd_status': ['received', 'pending', 'rejected'],
            'alteration': ['pending', 'inprogress', 'completed'],
            'master': ['master1', 'master_2', 'master3'],
            'master_2': ['mastera', 'masterb', 'masterc'],
            'rack': ['racka', 'rackb', 'rackc', 'rackd'],
            'shipped_by': ['dhl', 'fedex', 'bluedart', 'dtdc', 'self'],
            'oc': ['pending', 'approved', 'rejected'],
            'spoc_status': ['trial', 'approved', 'rejected', 'pending', 'inprogress'],
            'journey_stage': ['Browsing', 'Trial Room', 'Alteration', 'Billing', 'Delivered', 'Cancelled', 'Not Converted']
        }
        
        for field, static_options in static_fallbacks.items():
            if not all_dropdown_fields.get(field):
                all_dropdown_fields[field] = static_options
        
        # Add DELETE option to specific fields
        fields_with_delete = ['alteration', 'rack', 'shipped_by']
        for field in fields_with_delete:
            if field in all_dropdown_fields and 'DELETE' not in all_dropdown_fields[field]:
                all_dropdown_fields[field].insert(0, 'DELETE')
        
        db.close()
        return all_dropdown_fields
        
    except Exception as e:
        print(f"Error getting dropdown options: {e}")
        return get_static_fallbacks()


def get_static_fallbacks():
    """Return complete static fallback options"""
    return {
        'status': ['pending', 'inprogress', 'completed', 'cancelled'],
        'source': ['walk-in', 'online', 'phone', 'referral', 'store'],
        'order_form_filled': ['yes', 'no', 'partial'],
        'recd_status': ['received', 'pending', 'rejected'],
        'alteration': ['DELETE', 'pending', 'inprogress', 'completed'],
        'master': ['master1', 'master_2', 'master3'],
        'master_2': ['mastera', 'masterb', 'masterc'],
        'rack': ['DELETE', 'racka', 'rackb', 'rackc', 'rackd'],
        'shipped_by': ['DELETE', 'dhl', 'fedex', 'bluedart', 'dtdc', 'self'],
        'oc': ['pending', 'approved', 'rejected'],
        'spoc_status': ['trial', 'approved', 'rejected', 'pending', 'inprogress'],
        'journey_stage': ['Browsing', 'Trial Room', 'Alteration', 'Billing', 'Delivered', 'Cancelled', 'Not Converted']

    }


def log_timeline_event(order_id, store_name, action_type, field_name=None, old_value=None, new_value=None, description=None, session_id=None):
    """Log timeline event for order changes with session grouping"""
    try:
        db = get_db()
        if not db:
            return False
        
        cursor = db.cursor()
        
        # Get user info from session
        user_name = session.get('name', 'Unknown User')
        user_email = session.get('email', 'unknown@kalki.com')
        user_id = session.get('user_id')
        
        query = """
            INSERT INTO order_timeline 
            (order_id, store_name, action_type, field_name, old_value, new_value, description, user_id, user_name, user_email, session_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        
        cursor.execute(query, (
            order_id,
            store_name,
            action_type,
            field_name,
            str(old_value) if old_value is not None else None,
            str(new_value) if new_value is not None else None,
            description,
            user_id,
            user_name,
            user_email,
            session_id
        ))
        
        db.commit()
        db.close()
        return True
        
    except Exception as e:
        print(f"Error logging timeline event: {e}")
        return False


@order_update_bp.route('/order-update/<int:order_id>')
@login_required
def order_update_page(order_id):
    """Order update page - Not accessible by viewers"""
    user_store = session.get('store')
    user_role = session.get('role')

    # Viewers cannot access order update page
    if user_role == 'viewer':
        flash('Access denied. Viewers cannot update orders.', 'error')
        return redirect(url_for('order_management.order_management_dashboard'))

    # Get store parameter
    if user_store == 'all':
        available_stores = list(STORES.keys())
        selected_store = request.args.get('store', available_stores[0])
    else:
        available_stores = [user_store]
        selected_store = user_store
    
    # Validate store access
    if selected_store not in STORES:
        flash('Invalid store access', 'error')
        return redirect(url_for('order_management.order_management_dashboard'))
    
    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect(url_for('order_management.order_management_dashboard'))
        
        cursor = db.cursor(dictionary=True)
        
        # Get order details
        query = f"SELECT * FROM {STORES[selected_store]['table']} WHERE id = %s"
        cursor.execute(query, (order_id,))
        order = cursor.fetchone()
        
        if not order:
            flash('Order not found', 'error')
            db.close()
            return redirect(url_for('order_management.order_management_dashboard'))
        
        # Process order data
        for key, value in order.items():
            if value is None:
                order[key] = ''
            elif isinstance(value, (datetime, date)):
                if isinstance(value, datetime):
                    order[key] = value.strftime('%Y-%m-%d %H:%M:%S')
                else:
                    order[key] = value.strftime('%Y-%m-%d')
        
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

        # Handle image_link
        if order.get('image_link'):
            image_link = str(order['image_link']).strip()
            if image_link and not image_link.startswith(('http://', 'https://')):
                if len(image_link) > 10:
                    order['image_thumbnail'] = f"https://drive.google.com/thumbnail?id={image_link}&sz=w400"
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
        
        # Get dropdown options dynamically
        dropdown_options = get_dropdown_options(selected_store)
        
        db.close()
        
        return render_template(
            'order_update.html',
            order=order,
            dropdown_options=dropdown_options,
            selected_store=selected_store,
            available_stores=available_stores,
            user_store=user_store,
            user_role=user_role
        )
        
    except Exception as e:
        print(f"Error in order update page: {e}")
        flash('Error loading order details', 'error')
        return redirect(url_for('order_management.order_management_dashboard'))


@order_update_bp.route('/api/order-update/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def update_order(order_id):
    """Update order details with automatic SPOC status cascading logic"""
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
        
        # First get current order data for comparison
        query = f"SELECT * FROM {STORES[store]['table']} WHERE id = %s"
        cursor.execute(query, (order_id,))
        current_order = cursor.fetchone()
        
        if not current_order:
            return jsonify({'success': False, 'error': 'Order not found'}), 404
        
        # Complete updatable fields list - ADDED sg_code
        updatable_fields = [
            'status', 'source', 'order_form_filled', 'recd_status', 'receiving_date', 'alteration',
            'alt_date', 'master', 'master_2', 'rack', 'shipped_by', 'ship_date', 'tracking_no',
            'oc', 'piece_perfect', 'piece_incomplete', 'out_for_delivery', 'if_fail_remark', 'spoc_status', 'qc',
            'extra_charges_description', 'extra_charges_amount', 'karigar_name', 'karigar_amount','realter_1', 'realter_2', 'realter_3',
            'petty_courier_charges', 'order_invoice', 'invoice_order_converted', 'edd', 'real_date',
            'advance_amt', 'pending_amt', 'final_amount', 'sgcode_invoice_details', 'category',
            'division', 'sale_category', 'client_number', 'sg_code', 'journey_stage', 'pin_code',
            'state'
        ]
        
        # Fields that are standalone and don't trigger SPOC logic or validation
        standalone_fields = [
            'extra_charges_description', 'extra_charges_amount', 'karigar_name', 'karigar_amount', 'realter_1', 'realter_2', 'realter_3',
            'petty_courier_charges', 'order_invoice', 'invoice_order_converted', 'edd', 'real_date',
            'advance_amt', 'pending_amt', 'final_amount', 'sgcode_invoice_details', 'category',
            'division', 'sale_category', 'client_number', 'sg_code', 'journey_stage', 'pin_code',
            'state'
        ]

        # Numeric fields that must store NULL instead of empty string
        numeric_fields = {
            'extra_charges_amount', 'karigar_amount', 'petty_courier_charges',
            'advance_amt', 'pending_amt', 'final_amount'
        }
        
        # NEW: Fields that can be explicitly cleared to NULL
        clearable_fields = {
            'recd_status', 'receiving_date', 'piece_perfect', 'piece_incomplete', 'alteration', 'master',
            'master_2', 'alt_date', 'if_fail_remark', 'rack', 'out_for_delivery',
            'shipped_by', 'ship_date', 'tracking_no','realter_1', 'realter_2', 'realter_3'
        }
        
        update_fields = []
        update_values = []
        changes_made = []
        
        # Get current user name for rack_user auto-fill
        current_user = session.get('name', 'Unknown User')
        
        # Check if this is a standalone-only update (no workflow fields being updated)
        is_standalone_update = all(field in standalone_fields for field in data.keys() if field in updatable_fields)
        
        for field in updatable_fields:
            if field in data:
                input_value = data[field]
                
                # Handle explicit clearing for specified fields (empty string/delete → NULL)
                if field in clearable_fields and (not input_value or input_value.strip() == '' or input_value == 'DELETE'):
                    new_value = None
                    display_value = 'DELETED'
                    is_intentional_clear = True
                elif input_value == 'DELETE':
                    new_value = None
                    display_value = 'DELETED'
                    is_intentional_clear = True
                else:
                    new_value = input_value
                    display_value = input_value
                    is_intentional_clear = False


                # Convert empty strings to NULL for numeric fields
                if field in numeric_fields and isinstance(new_value, str) and new_value.strip() == '':
                    new_value = None
                
                # Skip empty values EXCEPT for:
                # 1. Standalone fields (can always be cleared)
                # 2. Intentional clearing of clearable fields
                if not new_value and field not in standalone_fields and not is_intentional_clear:
                    continue
                
                old_value = current_order.get(field)
                
                # Compare values properly
                if old_value is None:
                    old_str = None
                else:
                    old_str = str(old_value).strip() if isinstance(old_value, str) else str(old_value)
                
                if new_value is None:
                    new_str = None
                else:
                    new_str = str(new_value).strip() if isinstance(new_value, str) else str(new_value)
                
                if old_str != new_str:
                    update_fields.append(f"{field} = %s")
                    update_values.append(new_value)
                    changes_made.append({
                        'field': field,
                        'old_value': old_value,
                        'new_value': display_value if input_value == 'DELETE' or is_intentional_clear else new_value
                    })
                    
                    # Auto-fill rack_user when rack is updated (but not when deleted)
                    if field == 'rack' and new_value is not None and new_value != 'DELETE':
                        update_fields.append('rack_user = %s')
                        update_values.append(current_user)
                        changes_made.append({
                            'field': 'rack_user',
                            'old_value': current_order.get('rack_user'),
                            'new_value': current_user
                        })
        
        auto_spoc_status = None

        if not is_standalone_update:  # ONLY apply if this is NOT a standalone-only update
            # Determine final state of key fields (current values + any updates)
            final_source = data.get('source') if 'source' in data else current_order.get('source')
            final_status = data.get('status') if 'status' in data else current_order.get('status')
            final_recd_status = data.get('recd_status') if 'recd_status' in data else current_order.get('recd_status')
            final_receiving_date = data.get('receiving_date') if 'receiving_date' in data else current_order.get('receiving_date')
            final_alteration = data.get('alteration') if 'alteration' in data else current_order.get('alteration')
            final_alt_date = data.get('alt_date') if 'alt_date' in data else current_order.get('alt_date')
            final_qc = data.get('qc') if 'qc' in data else current_order.get('qc')
            final_shipped_by = data.get('shipped_by') if 'shipped_by' in data else current_order.get('shipped_by')
            final_ship_date = data.get('ship_date') if 'ship_date' in data else current_order.get('ship_date')

            # Check if source is being explicitly changed in this request
            source_being_changed = 'source' in data and data.get('source') != current_order.get('source')

            validation_error = None

            # --- PRIORITY RULE: When source is explicitly changed to HP/Supplier, set SPOC status immediately ---
            # This takes highest priority and skips other rules
            source_priority_applied = False
            if source_being_changed and final_source:
                source_lower = str(final_source).lower().strip()
                if source_lower in ['hp', 'home production', 'homeproduction', 'home-production', 'supplier']:
                    auto_spoc_status = "Order Form Pending"
                    source_priority_applied = True

            # --- RULE 1: Re-Work / Re-alteration - Clear fields and set SPOC status ---
            if not source_priority_applied and final_recd_status:
                recd_lower = str(final_recd_status).lower().strip().replace(' ', '').replace('-', '')
                if recd_lower in ['rework', 'realteration', 'realter']:
                    # Clear the specified fields
                    fields_to_clear = ['alteration', 'alt_date', 'qc', 'rack', 'shipped_by', 'ship_date', 'master', 'master_2', 'receiving_date']
                    for clear_field in fields_to_clear:
                        # Only clear if not already in update list
                        if clear_field not in [c['field'] for c in changes_made]:
                            update_fields.append(f"{clear_field} = NULL")
                            changes_made.append({
                                'field': clear_field,
                                'old_value': current_order.get(clear_field),
                                'new_value': None
                            })
                    
                    # Set SPOC status based on selection
                    if recd_lower == 'rework':
                        auto_spoc_status = "Re-Work"
                    elif recd_lower in ['realter', 'realteration']:
                        auto_spoc_status = "Re-alteration"
            
            # --- RULE 2: Order PC → Given to OC ---
            if final_recd_status:
                recd_lower = str(final_recd_status).lower().strip().replace(' ', '').replace('-', '')
                if recd_lower in ['orderpc', 'order-pc', 'orderpc']:
                    auto_spoc_status = "Given to OC"
                    # Require Piece Perfect and Piece Incomplete when setting Order PC
                    final_piece_perfect = data.get('piece_perfect') if 'piece_perfect' in data else current_order.get('piece_perfect')
                    final_piece_incomplete = data.get('piece_incomplete') if 'piece_incomplete' in data else current_order.get('piece_incomplete')
                    if not final_piece_perfect or not str(final_piece_perfect).strip():
                        validation_error = 'Piece Perfect is required when Receiving Status is "Order PC"'
                    elif not final_piece_incomplete or not str(final_piece_incomplete).strip():
                        validation_error = 'Piece Incomplete is required when Receiving Status is "Order PC"'

            # --- RULE 3: Received → Alteration → QC Pending (RENAMED FROM QC) ---
            if final_recd_status:
                recd_lower = str(final_recd_status).lower().strip()
                if recd_lower == 'received':
                    auto_spoc_status = "Alteration"
                    if final_alteration and str(final_alteration).strip() and str(final_alteration).upper() != 'DELETE':
                        auto_spoc_status = "QC Pending"  # RENAMED FROM "QC"
            
            # --- RULE 4: QC Done → Ready for Trial (RENAMED FROM Trial) with validation ---
            if final_qc:
                qc_lower = str(final_qc).lower().strip()
                if 'qc done' in qc_lower or qc_lower == 'done':
                    # Validate prerequisites
                    if not final_recd_status or not str(final_recd_status).strip():
                        validation_error = "Receiving Status is required before marking QC as Done"
                    elif not final_receiving_date:
                        validation_error = "Receiving Date is required before marking QC as Done"
                    elif not final_alteration or not str(final_alteration).strip():
                        validation_error = "Alteration value is required before marking QC as Done"
                    elif not final_alt_date:
                        validation_error = "Alteration Date is required before marking QC as Done"
                    else:
                        auto_spoc_status = "Ready for Trial"  # RENAMED FROM "Trial"
            
            # --- RULE 5: Out for Trial - Clear rack, set SPOC status ---
            if final_recd_status:
                recd_lower = str(final_recd_status).lower().strip().replace(' ', '').replace('-', '')
                if recd_lower in ['outfortrial', 'out-for-trial', 'outfor trial']:
                    # Clear rack when out for trial
                    if 'rack' not in [c['field'] for c in changes_made]:
                        update_fields.append('rack = NULL')
                        changes_made.append({
                            'field': 'rack',
                            'old_value': current_order.get('rack'),
                            'new_value': None
                        })
                    auto_spoc_status = "Out For Trial"
            
            ## Outsource
            if final_recd_status:
                recd_lower = str(final_recd_status).lower().strip().replace(' ', '').replace('-', '')
                if recd_lower in ['outsource']:
                    auto_spoc_status = "Outsource"
            
            # --- RULE 6: Shipped requires shipped_by, ship_date ---
            if final_shipped_by and str(final_shipped_by).strip() and str(final_shipped_by).upper() != 'DELETE':
                if not final_ship_date:
                    validation_error = "Shipped Date is required to mark as Shipped"
                else:
                    auto_spoc_status = "Shipped"
            
            # --- Status-based overrides ---
            if final_status:
                status_lower = str(final_status).lower().strip()
                status_mapping = {
                    'cancelled': 'Cancelled',
                    'convert bill': 'Convert Bill',
                    'more client': 'More Client',
                    'refunded': 'Refunded',
                    'void bill': 'Void Bill',
                    'exchange': 'Exchange',
                    'credit note': 'Credit Note'
                }
                if status_lower in status_mapping:
                    auto_spoc_status = status_mapping[status_lower]
            
            # --- FALLBACK: Source-based SPOC Status if no specific rule matched ---
            if auto_spoc_status is None:
                if final_source:
                    source_lower = str(final_source).lower().strip()
                    if source_lower in ['hp', 'home production', 'homeproduction', 'home-production']:
                        auto_spoc_status = "Order Form Pending"
                    elif source_lower == 'supplier':
                        auto_spoc_status = "Order Form Pending"
                    elif source_lower in ['store', 'otr']:
                        auto_spoc_status = "Sold - Not Received"
                    elif source_lower in ['sold - not received', 'sold-not-received']:
                        auto_spoc_status = "Sold - Not Received"
                
                # Check for "Dispatched to Store" SPOC status - treat like Home Production/Supplier
                current_spoc = current_order.get('spoc_status')
                if current_spoc and auto_spoc_status is None:
                    spoc_lower = str(current_spoc).lower().strip().replace(' ', '').replace('-', '')
                    if spoc_lower in ['dispatchedtostore', 'dispatched-to-store']:
                        # Keep the status as is if no other rule overrides it
                        auto_spoc_status = "Dispatched to Store"
                
                # Direct Delivery override
                if final_status:
                    status_lower = str(final_status).lower().strip()
                    if status_lower == 'direct delivery':
                        auto_spoc_status = "Shipped"
                    else:
                        # If no specific status match and we have a source-based status, keep it
                        if auto_spoc_status is None:
                            auto_spoc_status = "FALSE"
            
            # --- Validation check before proceeding ---
            if validation_error:
                db.close()
                return jsonify({
                    'success': False, 
                    'error': validation_error,
                    'validation_failed': True
                }), 400
            
            # --- Apply automatic SPOC status update if determined ---
            if auto_spoc_status:
                current_spoc = current_order.get('spoc_status')
                if auto_spoc_status != current_spoc:
                    # Remove any existing spoc_status update from changes
                    if 'spoc_status' in data:
                        changes_made = [c for c in changes_made if c['field'] != 'spoc_status']
                        spoc_indices = [i for i, field in enumerate(update_fields) if 'spoc_status' in field]
                        for idx in reversed(spoc_indices):
                            update_fields.pop(idx)
                            update_values.pop(idx)
                    
                    # Add new spoc_status update
                    update_fields.append('spoc_status = %s')
                    update_values.append(auto_spoc_status)
                    changes_made.append({
                        'field': 'spoc_status',
                        'old_value': current_spoc,
                        'new_value': auto_spoc_status
                    })

        if not update_fields:
            db.close()
            return jsonify({'success': True, 'message': 'No changes to update'})
        
        # Add updated timestamp
        update_fields.append('updated_at = NOW()')
        
        # Execute update
        update_query = f"UPDATE {STORES[store]['table']} SET {', '.join(update_fields)} WHERE id = %s"
        update_values.append(order_id)
        cursor.execute(update_query, update_values)
        
        if cursor.rowcount > 0:
            db.commit()

            # --- Set ready_for_trial_tymstmp ONCE (separate query, never blocks main update) ---
            if auto_spoc_status == "Ready for Trial" and not current_order.get('ready_for_trial_tymstmp'):
                try:
                    ts_query = f"UPDATE {STORES[store]['table']} SET ready_for_trial_tymstmp = NOW() WHERE id = %s AND ready_for_trial_tymstmp IS NULL"
                    cursor.execute(ts_query, (order_id,))
                    db.commit()
                except Exception as ts_err:
                    print(f"⚠️ ready_for_trial_tymstmp not set (column may not exist yet): {ts_err}")

            # Generate session ID for this batch update
            update_session_id = str(uuid.uuid4())

            # Log timeline events for each field change with the same session ID
            for change in changes_made:
                log_timeline_event(
                    order_id=order_id,
                    store_name=store,
                    action_type='field_update',
                    field_name=change['field'],
                    old_value=change['old_value'],
                    new_value=change['new_value'],
                    description=f"Updated {change['field'].replace('_', ' ').title()}",
                    session_id=update_session_id
                )
            
            db.close()
            return jsonify({
                'success': True,
                'message': f'Order updated successfully. {len(changes_made)} field(s) changed.',
                'changes_count': len(changes_made)
            })
        else:
            db.close()
            return jsonify({'success': False, 'error': 'No changes were made'}), 400
            
    except Exception as e:
        print(f"Error updating order: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@order_update_bp.route('/api/order-out-for-trial/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def mark_out_for_trial(order_id):
    """Mark order as Out for Trial - dedicated endpoint for button"""
    user_store = session.get('store')
    data = request.get_json()
    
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
        
        # Get current order data
        query = f"SELECT * FROM {STORES[store]['table']} WHERE id = %s"
        cursor.execute(query, (order_id,))
        current_order = cursor.fetchone()
        
        if not current_order:
            return jsonify({'success': False, 'error': 'Order not found'}), 404
        
        # Update recd_status to "Out for Trial" and clear rack
        update_query = f"""
            UPDATE {STORES[store]['table']} 
            SET recd_status = 'Out for trial', 
                rack = NULL, 
                rack_user = NULL,
                spoc_status = 'Out For Trial',
                updated_at = NOW()
            WHERE id = %s
        """
        cursor.execute(update_query, (order_id,))
        
        if cursor.rowcount > 0:
            db.commit()
            
            # Generate session ID for this batch update
            update_session_id = str(uuid.uuid4())
            
            # Log timeline events
            log_timeline_event(
                order_id=order_id,
                store_name=store,
                action_type='field_update',
                field_name='recd_status',
                old_value=current_order.get('recd_status'),
                new_value='Out for trial',
                description='Marked as Out for Trial',
                session_id=update_session_id
            )
            
            if current_order.get('rack'):
                log_timeline_event(
                    order_id=order_id,
                    store_name=store,
                    action_type='field_update',
                    field_name='rack',
                    old_value=current_order.get('rack'),
                    new_value=None,
                    description='Rack cleared (Out for Trial)',
                    session_id=update_session_id
                )
            
            log_timeline_event(
                order_id=order_id,
                store_name=store,
                action_type='field_update',
                field_name='spoc_status',
                old_value=current_order.get('spoc_status'),
                new_value='Out For Trial',
                description='SPOC Status updated to Out For Trial',
                session_id=update_session_id
            )
            
            db.close()
            return jsonify({
                'success': True,
                'message': 'Order marked as Out for Trial successfully',
                'changes_count': 3
            })
        else:
            db.close()
            return jsonify({'success': False, 'error': 'No changes were made'}), 400
            
    except Exception as e:
        print(f"Error marking out for trial: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500
@order_update_bp.route('/api/alteration-done/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def mark_alteration_done(order_id):
    """Mark alteration as done and proceed SPOC status"""
    user_store = session.get('store')
    data = request.get_json()
    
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
        
        # Get current order data
        query = f"SELECT * FROM {STORES[store]['table']} WHERE id = %s"
        cursor.execute(query, (order_id,))
        current_order = cursor.fetchone()
        
        if not current_order:
            return jsonify({'success': False, 'error': 'Order not found'}), 404
        
        # Validate current SPOC status is "Alteration"
        if current_order.get('spoc_status') != 'Alteration':
            return jsonify({'success': False, 'error': 'This action is only available when SPOC status is "Alteration"'}), 400
        
        # Validate required fields before proceeding
        validation_errors = []
        if not current_order.get('recd_status') or not str(current_order.get('recd_status')).strip():
            validation_errors.append('Receiving Status is required')
        if not current_order.get('receiving_date'):
            validation_errors.append('Receiving Date is required')
        if not current_order.get('alteration') or not str(current_order.get('alteration')).strip():
            validation_errors.append('Alteration value is required')
        if not current_order.get('alt_date'):
            validation_errors.append('Alteration Date is required')
        
        if validation_errors:
            return jsonify({
                'success': False, 
                'error': 'Required fields missing: ' + ', '.join(validation_errors)
            }), 400
        
        # Proceed SPOC status to "QC Pending" (next step in workflow)
        new_spoc_status = "QC Pending"
        
        update_query = f"""
            UPDATE {STORES[store]['table']} 
            SET spoc_status = %s,
                updated_at = NOW()
            WHERE id = %s
        """
        cursor.execute(update_query, (new_spoc_status, order_id))
        
        if cursor.rowcount > 0:
            db.commit()
            
            # Generate session ID for this update
            update_session_id = str(uuid.uuid4())
            
            # Log timeline event
            log_timeline_event(
                order_id=order_id,
                store_name=store,
                action_type='field_update',
                field_name='spoc_status',
                old_value=current_order.get('spoc_status'),
                new_value=new_spoc_status,
                description='Alteration marked as done',
                session_id=update_session_id
            )
            
            db.close()
            return jsonify({
                'success': True,
                'message': 'Alteration marked as done successfully',
                'new_spoc_status': new_spoc_status,
                'changes_count': 1
            })
        else:
            db.close()
            return jsonify({'success': False, 'error': 'No changes were made'}), 400
            
    except Exception as e:
        print(f"Error marking alteration as done: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500
    
@order_update_bp.route('/api/order-hold/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def mark_order_hold(order_id):
    """Mark order as on hold"""
    user_store = session.get('store')
    data = request.get_json()
    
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
        
        # Get current order data
        query = f"SELECT * FROM {STORES[store]['table']} WHERE id = %s"
        cursor.execute(query, (order_id,))
        current_order = cursor.fetchone()
        
        if not current_order:
            return jsonify({'success': False, 'error': 'Order not found'}), 404
        
        # Validate source (only for HP, Home Production, Supplier)
        order_source = str(current_order.get('source', '')).lower()
        allowed_sources = ['hp', 'home production', 'supplier']
        if order_source not in allowed_sources:
            return jsonify({'success': False, 'error': 'Hold functionality only available for HP/Home Production/Supplier orders'}), 400
        
        # Set SPOC status to "Order on Hold"
        new_spoc_status = "Order on Hold"
        
        update_query = f"""
            UPDATE {STORES[store]['table']} 
            SET spoc_status = %s,
                updated_at = NOW()
            WHERE id = %s
        """
        cursor.execute(update_query, (new_spoc_status, order_id))
        
        if cursor.rowcount > 0:
            db.commit()
            
            # Generate session ID for this update
            update_session_id = str(uuid.uuid4())
            
            # Log timeline event
            log_timeline_event(
                order_id=order_id,
                store_name=store,
                action_type='field_update',
                field_name='spoc_status',
                old_value=current_order.get('spoc_status'),
                new_value=new_spoc_status,
                description='Order marked as on hold',
                session_id=update_session_id
            )
            
            db.close()
            return jsonify({
                'success': True,
                'message': 'Order marked as on hold successfully',
                'new_spoc_status': new_spoc_status,
                'changes_count': 1
            })
        else:
            db.close()
            return jsonify({'success': False, 'error': 'No changes were made'}), 400
            
    except Exception as e:
        print(f"Error marking order as hold: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@order_update_bp.route('/api/order-users/search', methods=['GET'])
@login_required
def search_order_users():
    """Search users for @mention autocomplete — mirrors /support/api/users/search"""
    try:
        query = request.args.get('q', '').strip()
        db = get_db()
        if not db:
            return jsonify({'success': False, 'error': 'DB error'}), 500
        cursor = db.cursor(dictionary=True)
        if not query or len(query) < 2:
            cursor.execute("""
                SELECT id, name, email, role, store
                FROM users
                WHERE is_active = 1
                ORDER BY name
                LIMIT 100
            """)
        else:
            cursor.execute("""
                SELECT id, name, email, role, store
                FROM users
                WHERE is_active = 1
                AND (name LIKE %s OR email LIKE %s)
                LIMIT 10
            """, (f'%{query}%', f'%{query}%'))
        users = cursor.fetchall()
        db.close()
        return jsonify({'success': True, 'users': users})
    except Exception as e:
        print(f"Error searching users for mention: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@order_update_bp.route('/api/order-comment/<int:order_id>', methods=['POST'])
@login_required
@safe_json_response
def add_order_comment(order_id):
    """Add comment to order"""
    user_store = session.get('store')
    data = request.get_json()
    
    if not data or not data.get('comment'):
        return jsonify({'success': False, 'error': 'Comment is required'}), 400
    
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
        
        cursor = db.cursor()
        
        # Get user info from session
        user_name = session.get('name', 'Unknown User')
        user_email = session.get('email', 'unknown@kalki.com')
        user_id = session.get('user_id')
        
        # Get tags from payload (comma-separated string)
        tags = data.get('tags', '') or ''

        # Insert comment — try with tags column first, fall back if column missing
        try:
            query = """
                INSERT INTO order_comments
                (order_id, store_name, comment, user_id, user_name, user_email, tags)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (order_id, store, data['comment'], user_id, user_name, user_email, tags))
        except Exception:
            # tags column may not exist yet — insert without it
            query = """
                INSERT INTO order_comments
                (order_id, store_name, comment, user_id, user_name, user_email)
                VALUES (%s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (order_id, store, data['comment'], user_id, user_name, user_email))
        db.commit()

        # Close the insert cursor before opening new ones on the same connection
        cursor.close()

        # Extract @email mentions for notifications
        mentioned_emails = extract_mentions(data['comment'])
        order_ref = f"Order #{order_id}"
        client_name = ''
        mentioned_user_ids = []

        if mentioned_emails:
            # Step 1: Get order reference — failure here must NOT block notifications
            try:
                table_name = STORES[store]['table']
                ref_cur = db.cursor(dictionary=True)
                ref_cur.execute(
                    f"SELECT client_name, sg_code FROM `{table_name}` WHERE id = %s", (order_id,)
                )
                order_info = ref_cur.fetchone() or {}
                ref_cur.close()
                order_ref = order_info.get('sg_code') or f"Order #{order_id}"
                client_name = order_info.get('client_name') or ''
            except Exception as e:
                print(f"[ORDER MENTION] Could not fetch order ref for order {order_id}: {e}")

            # Step 2: Resolve mentioned emails to user IDs — independent of step 1
            try:
                user_cur = db.cursor(dictionary=True)
                for email in set(mentioned_emails):
                    user_cur.execute(
                        "SELECT id FROM users WHERE email = %s AND is_active = 1", (email,)
                    )
                    user_row = user_cur.fetchone()
                    if user_row:
                        mentioned_user_ids.append(user_row['id'])
                user_cur.close()
            except Exception as e:
                print(f"[ORDER MENTION] Error resolving email to user IDs for order {order_id}: {e}")

        # Step 3: Insert in-app notifications for mentioned users
        if mentioned_user_ids:
            try:
                notif_cur = db.cursor()
                order_link = f"/order-update/{order_id}?store={store}"
                notif_title = f"You were mentioned in order {order_ref}"
                notif_msg = (
                    f"{user_name} mentioned you: "
                    f"{data['comment'][:150]}{'...' if len(data['comment']) > 150 else ''}"
                )
                expires_at = datetime.now() + timedelta(days=30)
                now = datetime.now()
                for uid in mentioned_user_ids:
                    notif_cur.execute("""
                        INSERT INTO user_notifications
                        (user_id, type, title, message, link, icon, icon_color,
                         related_user_id, expires_at, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (uid, 'order_mention', notif_title, notif_msg, order_link,
                          'at', '#667eea', user_id, expires_at, now))
                notif_cur.close()
                db.commit()
                print(f"[ORDER MENTION] Created {len(mentioned_user_ids)} notification(s) for order {order_id}")
            except Exception as e:
                print(f"[ORDER MENTION] Error inserting notifications for order {order_id}: {e}")

        # Log timeline event - just show the comment without extra words
        log_timeline_event(
            order_id=order_id,
            store_name=store,
            action_type='comment_added',
            description=f"{data['comment'][:100]}..."
        )

        db.close()

        # Send email notifications in background threads (non-blocking)
        for email in set(mentioned_emails):
            threading.Thread(
                target=send_order_mention_notification,
                args=(email, user_name, order_id, store, order_ref, client_name, data['comment'], tags),
                daemon=True
            ).start()

        return jsonify({'success': True, 'message': 'Comment added successfully'})
        
    except Exception as e:
        print(f"Error adding comment: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@order_update_bp.route('/api/order-timeline/<int:order_id>')
@login_required
@safe_json_response
def get_order_timeline(order_id):
    """Get order timeline with grouped updates - FIXED field name display"""
    user_store = session.get('store')
    store = request.args.get('store')
    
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
        
        # Get timeline events with session grouping
        query = """
            SELECT action_type, field_name, old_value, new_value, description, 
                   user_name, user_email, created_at, session_id
            FROM order_timeline
            WHERE order_id = %s AND store_name = %s
            ORDER BY created_at DESC, session_id DESC
            LIMIT 100
        """
        cursor.execute(query, (order_id, store))
        raw_timeline = cursor.fetchall()
        
        # Format date and handle None values
        for event in raw_timeline:
            if event['created_at']:
                event['formatted_date'] = event['created_at'].strftime('%Y-%m-%d %H:%M')
            # Convert None to empty string for proper display
            if event.get('old_value') is None:
                event['old_value'] = ''
            if event.get('new_value') is None:
                event['new_value'] = ''
        
        # Group events by session_id
        formatted_timeline = []
        session_groups = {}
        
        for event in raw_timeline:
            sid = event.get('session_id')
            if sid and event['action_type'] == 'field_update':
                if sid not in session_groups:
                    session_groups[sid] = []
                session_groups[sid].append(event)
            else:
                # Single event (comment, status change, etc.)
                formatted_timeline.append(event)
        
        # Format grouped events
        for sid, group_events in session_groups.items():
            if len(group_events) > 1:
                # Multiple field updates - create grouped entry
                main_event = group_events[0]
                formatted_event = {
                    'action_type': 'order_updated',
                    'user_name': main_event['user_name'],
                    'created_at': main_event['created_at'],
                    'formatted_date': main_event['formatted_date'],
                    'description': f"Updated {len(group_events)} fields",
                    'field_updates': [
                        {
                            'field_name': e['field_name'],  # Keep the original field name for mapping
                            'old_value': e['old_value'] if e['old_value'] else '',
                            'new_value': e['new_value'] if e['new_value'] else ''
                        } for e in group_events
                    ]
                }
                formatted_timeline.append(formatted_event)
            else:
                # Single event
                single_event = group_events[0]
                formatted_timeline.append(single_event)
        
        # Sort by created_at descending
        formatted_timeline.sort(key=lambda x: x.get('created_at') or datetime.min, reverse=True)
        
        db.close()
        return jsonify({'success': True, 'timeline': formatted_timeline})
        
    except Exception as e:
        print(f"Error getting timeline: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@order_update_bp.route('/api/order-comments/<int:order_id>')
@login_required
@safe_json_response
def get_order_comments(order_id):
    """Get order comments"""
    user_store = session.get('store')
    store = request.args.get('store')
    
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
        
        # Get comments — try with tags column, fall back without it
        try:
            query = """
                SELECT comment, user_name, user_email, created_at, updated_at, tags
                FROM order_comments
                WHERE order_id = %s AND store_name = %s AND is_deleted = FALSE
                ORDER BY created_at DESC
            """
            cursor.execute(query, (order_id, store))
        except Exception:
            query = """
                SELECT comment, user_name, user_email, created_at, updated_at
                FROM order_comments
                WHERE order_id = %s AND store_name = %s AND is_deleted = FALSE
                ORDER BY created_at DESC
            """
            cursor.execute(query, (order_id, store))
        comments = cursor.fetchall()

        # Format dates
        for comment in comments:
            if comment['created_at']:
                comment['formatted_date'] = comment['created_at'].strftime('%Y-%m-%d %H:%M')
            comment.setdefault('tags', '')

        db.close()
        return jsonify({'success': True, 'comments': comments})
        
    except Exception as e:
        print(f"Error getting comments: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500