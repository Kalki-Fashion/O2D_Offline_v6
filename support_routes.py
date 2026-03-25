# support_routes.py - Help & Support Ticket System for KALKI O2D
from flask import Blueprint, render_template, request, jsonify, session, current_app, send_from_directory
from datetime import datetime
from functools import wraps
from werkzeug.utils import secure_filename
import re
import os
import uuid
import smtplib
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv
import threading

load_dotenv()

# Create blueprint
support_bp = Blueprint('support', __name__, url_prefix='/support')

# File upload configuration
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'uploads', 'tickets')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'pdf', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt', 'zip'}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB max file size

# Ensure upload folder exists
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def get_file_icon(extension):
    """Get FontAwesome icon class for file type"""
    icon_map = {
        'pdf': 'fa-file-pdf',
        'doc': 'fa-file-word',
        'docx': 'fa-file-word',
        'xls': 'fa-file-excel',
        'xlsx': 'fa-file-excel',
        'csv': 'fa-file-csv',
        'txt': 'fa-file-alt',
        'zip': 'fa-file-archive',
        'png': 'fa-file-image',
        'jpg': 'fa-file-image',
        'jpeg': 'fa-file-image',
        'gif': 'fa-file-image'
    }
    return icon_map.get(extension.lower(), 'fa-file')

# Email configuration
EMAIL_CONFIG = {
    'smtp_server': os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
    'smtp_port': int(os.getenv('SMTP_PORT', 587)),
    'email': os.getenv('SMTP_EMAIL', 'your-email@gmail.com'),
    'password': os.getenv('SMTP_PASSWORD', 'your-app-password'),
    'from_name': 'KALKI O2D Support'
}

# Priority and status mappings
PRIORITY_COLORS = {
    'low': '#28a745',
    'medium': '#ffc107',
    'high': '#fd7e14',
    'urgent': '#dc3545'
}

STATUS_COLORS = {
    'open': '#007bff',
    'in_progress': '#17a2b8',
    'waiting': '#ffc107',
    'resolved': '#28a745',
    'closed': '#6c757d'
}

CATEGORIES = {
    'technical': 'Technical Issue',
    'account': 'Account Related',
    'billing': 'Billing & Payment',
    'feature_request': 'Feature Request',
    'bug_report': 'Bug Report',
    'other': 'Other'
}


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def login_required(f):
    """Decorator to require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Login required'}), 401
            return jsonify({'error': 'Login required'}), 401
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    """Decorator to require admin role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Login required'}), 401
        if session.get('role') != 'admin':
            return jsonify({'error': 'Admin access required'}), 403
        return f(*args, **kwargs)
    return decorated_function


def generate_ticket_number():
    """Generate unique ticket number"""
    db = get_db()
    cursor = db.cursor(dictionary=True)

    # Get today's date prefix
    date_prefix = datetime.now().strftime('%Y%m%d')

    # Get the last ticket number for today
    cursor.execute("""
        SELECT ticket_number FROM support_tickets
        WHERE ticket_number LIKE %s
        ORDER BY id DESC LIMIT 1
    """, (f'TKT-{date_prefix}%',))

    last_ticket = cursor.fetchone()
    db.close()

    if last_ticket:
        # Extract sequence number and increment
        last_seq = int(last_ticket['ticket_number'].split('-')[-1])
        new_seq = last_seq + 1
    else:
        new_seq = 1

    return f'TKT-{date_prefix}-{new_seq:04d}'


def extract_mentions(text):
    """Extract @email mentions from text"""
    # Pattern to match @email addresses
    pattern = r'@([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})'
    return re.findall(pattern, text)


def create_in_app_notification(user_id, notification_type, title, message, ticket_number=None, ticket_id=None):
    """Create in-app notification for a user"""
    try:
        db = get_db()
        cursor = db.cursor()

        link = f"/support/ticket/{ticket_number}" if ticket_number else None
        icon_color = {
            'ticket_created': '#007bff',
            'ticket_assigned': '#17a2b8',
            'ticket_comment': '#667eea',
            'ticket_resolved': '#28a745',
            'ticket_status_change': '#ffc107'
        }.get(notification_type, '#667eea')

        cursor.execute("""
            INSERT INTO user_notifications
            (user_id, type, title, message, link, icon, icon_color, related_ticket_id, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (user_id, notification_type, title, message, link, 'ticket', icon_color, ticket_id, datetime.now()))

        notification_id = cursor.lastrowid
        db.commit()
        db.close()

        print(f"[SUPPORT NOTIFICATION] Created in-app notification for user {user_id}: {title}")
        return notification_id
    except Exception as e:
        print(f"[SUPPORT ERROR] Create in-app notification: {e}")
        return None


def send_webengage_support_notification(user_email, user_id, user_name, ticket_number, subject, event_type):
    """Send WebEngage push notification for support tickets"""
    try:
        import requests
        from datetime import datetime, timezone, timedelta

        webengage_license = os.getenv('WEBENGAGE_LICENSE_CODE')
        webengage_api_key = os.getenv('WEBENGAGE_API_KEY')

        if not webengage_license or not webengage_api_key:
            print("[SUPPORT] WebEngage credentials not configured - skipping")
            return False

        headers = {
            'Authorization': f'Bearer {webengage_api_key}',
            'Content-Type': 'application/json'
        }

        # Event type mapping for WebEngage
        event_title_map = {
            'ticket_created': f'New support ticket created - {ticket_number}',
            'ticket_assigned': f'Support ticket assigned - {ticket_number}',
            'ticket_comment': f'New comment on ticket - {ticket_number}',
            'ticket_resolved': f'Support ticket resolved - {ticket_number}',
            'ticket_status_change': f'Ticket status updated - {ticket_number}'
        }

        event_title = event_title_map.get(event_type, 'Support Ticket Update')

        # Event data with tags
        event_data = {
            'ticket_number': ticket_number,
            'ticket_subject': subject,
            'event_type': event_type,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'tags': [
                'support_ticket',
                f'support_{event_type}',
                f'ticket_{ticket_number}'
            ]
        }

        # WebEngage Event API endpoint
        url = f'https://api.webengage.com/v1/accounts/{webengage_license}/events'

        payload = {
            'cuid': user_email,
            'eventName': f'Support_{event_type.title().replace("_", "")}',
            'eventData': event_data,
            'eventTime': int(datetime.now(timezone.utc).timestamp() * 1000)
        }

        response = requests.post(url, json=payload, headers=headers, timeout=10)

        if response.status_code in [200, 201]:
            print(f"[SUPPORT WEBENGAGE] Event sent successfully: {event_type} for ticket {ticket_number} to {user_email}")
            return True
        else:
            print(f"[SUPPORT WEBENGAGE] Failed to send event: {response.status_code} - {response.text}")
            return False

    except Exception as e:
        print(f"[SUPPORT ERROR] Send WebEngage notification: {e}")
        return False


def send_mention_notification(mentioned_email, mentioned_by_name, ticket_number, ticket_subject, comment_text):
    """Send email notification when someone is mentioned"""
    try:
        base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
        ticket_link = f"{base_url}/support/ticket/{ticket_number}"
        sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')
        preview = comment_text[:400] + ('...' if len(comment_text) > 400 else '')

        html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>You were mentioned</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Help &amp; Support System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">💬</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">You were mentioned!</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;"><strong style="color:#667eea;">{mentioned_by_name}</strong> tagged you in a support ticket</p>
          </div>

          <!-- Ticket Details Card -->
          <div style="background:#f8f9fa;border-radius:12px;padding:24px;margin:0 0 24px;">
            <p style="margin:0 0 16px;font-size:12px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:1.5px;">Ticket Details</p>
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;width:35%;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Ticket No.</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;font-weight:700;color:#667eea;">{ticket_number}</p>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Subject</p>
                </td>
                <td style="padding:10px 0;">
                  <p style="margin:0;font-size:14px;color:#374151;">{ticket_subject}</p>
                </td>
              </tr>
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
            <a href="{ticket_link}" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              View Ticket →
            </a>
          </div>

        </td></tr>

        <!-- Footer -->
        <tr><td style="background:#1a1a2e;border-radius:0 0 16px 16px;padding:24px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:13px;font-weight:600;color:#ffffff;">KALKI O2D · Help &amp; Support System</p>
          <p style="margin:0;font-size:11px;color:rgba(255,255,255,0.4);">Sent on {sent_at} · This is an automated message, please do not reply.</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'💬 [{ticket_number}] {mentioned_by_name} mentioned you — {ticket_subject}'
        msg['From'] = f"{EMAIL_CONFIG['from_name']} <{EMAIL_CONFIG['email']}>"
        msg['To'] = mentioned_email

        msg.attach(MIMEText(html_body, 'html'))

        # Send in background so it doesn't block the response
        def _send_mention(m=msg, addr=mentioned_email):
            try:
                with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'], timeout=30) as server:
                    server.starttls()
                    server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
                    server.send_message(m)
                    print(f"[SUPPORT] Mention notification sent to: {addr}")
            except Exception as _e:
                print(f"[SUPPORT ERROR] Async mention email to {addr}: {_e}")
        threading.Thread(target=_send_mention, daemon=True).start()

        return True
    except Exception as e:
        print(f"[SUPPORT ERROR] Failed to send mention notification: {e}")
        return False


def send_ticket_notification(to_email, ticket_number, ticket_subject, notification_type, extra_info=None, to_user_id=None, ticket_id=None):
    """Send ticket status notification (email + in-app + push)"""
    try:
        base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
        ticket_link = f"{base_url}/support/ticket/{ticket_number}"

        # Map notification types to titles and messages
        notification_map = {
            'created': {
                'title': 'New Support Ticket Created',
                'message': 'Your support ticket has been created successfully. Our team will review it shortly.',
                'color': '#007bff',
                'app_title': 'Support Ticket Created',
                'app_message': f'Ticket {ticket_number} has been created',
                'webengage_event': 'ticket_created'
            },
            'assigned': {
                'title': 'Ticket Assigned to You',
                'message': 'A support ticket has been assigned to you for handling.',
                'color': '#17a2b8',
                'app_title': 'Ticket Assigned',
                'app_message': f'You have been assigned ticket {ticket_number}',
                'webengage_event': 'ticket_assigned'
            },
            'status_changed': {
                'title': 'Ticket Status Updated',
                'message': f'Your ticket status has been changed to: {extra_info}',
                'color': '#ffc107',
                'app_title': 'Status Updated',
                'app_message': f'Ticket {ticket_number} status: {extra_info}',
                'webengage_event': 'ticket_status_change'
            },
            'resolved': {
                'title': 'Ticket Resolved',
                'message': 'Your support ticket has been resolved. Please review and close if satisfied.',
                'color': '#28a745',
                'app_title': 'Ticket Resolved',
                'app_message': f'Ticket {ticket_number} has been resolved',
                'webengage_event': 'ticket_resolved'
            },
            'comment': {
                'title': 'New Comment on Your Ticket',
                'message': 'Someone added a new comment to your support ticket.',
                'color': '#667eea',
                'app_title': 'New Comment',
                'app_message': f'New comment on ticket {ticket_number}',
                'webengage_event': 'ticket_comment'
            }
        }

        notification_info = notification_map.get(notification_type, {
            'title': 'Ticket Update',
            'message': 'There\'s an update on your support ticket.',
            'color': '#6c757d',
            'app_title': 'Ticket Update',
            'app_message': f'Update on ticket {ticket_number}',
            'webengage_event': 'ticket_update'
        })

        color = notification_info['color']
        title = notification_info['title']
        message = notification_info['message']
        sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')

        # Per-type visual config
        type_style = {
            'created':        {'gradient': 'linear-gradient(135deg,#3b82f6 0%,#2563eb 100%)', 'icon': '🎫', 'emoji': '🎫', 'badge_bg': '#dbeafe', 'badge_color': '#1e40af'},
            'assigned':       {'gradient': 'linear-gradient(135deg,#0891b2 0%,#0e7490 100%)', 'icon': '📋', 'emoji': '📋', 'badge_bg': '#cffafe', 'badge_color': '#155e75'},
            'status_changed': {'gradient': 'linear-gradient(135deg,#f59e0b 0%,#d97706 100%)', 'icon': '🔄', 'emoji': '🔄', 'badge_bg': '#fef3c7', 'badge_color': '#92400e'},
            'resolved':       {'gradient': 'linear-gradient(135deg,#10b981 0%,#059669 100%)', 'icon': '✅', 'emoji': '✅', 'badge_bg': '#d1fae5', 'badge_color': '#065f46'},
            'comment':        {'gradient': 'linear-gradient(135deg,#667eea 0%,#764ba2 100%)', 'icon': '💬', 'emoji': '💬', 'badge_bg': '#ede9fe', 'badge_color': '#5b21b6'},
        }.get(notification_type, {
            'gradient': 'linear-gradient(135deg,#6b7280 0%,#4b5563 100%)', 'icon': '🔔', 'emoji': '🔔', 'badge_bg': '#f3f4f6', 'badge_color': '#374151'
        })

        gradient  = type_style['gradient']
        icon      = type_style['icon']
        emoji     = type_style['emoji']
        badge_bg  = type_style['badge_bg']
        badge_clr = type_style['badge_color']

        # Extra info row (e.g. new status value)
        extra_row = ''
        if extra_info:
            extra_row = f'''
              <tr>
                <td style="padding:10px 0;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Update</p>
                </td>
                <td style="padding:10px 0;">
                  <span style="background:{badge_bg};color:{badge_clr};padding:4px 12px;border-radius:20px;font-size:12px;font-weight:700;">{extra_info}</span>
                </td>
              </tr>'''

        # ===== EMAIL NOTIFICATION =====
        html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>{title}</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:{gradient};border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Help &amp; Support System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">{icon}</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">{title}</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;line-height:1.6;">{message}</p>
          </div>

          <!-- Ticket Details Card -->
          <div style="background:#f8f9fa;border-radius:12px;padding:24px;margin:0 0 28px;">
            <p style="margin:0 0 16px;font-size:12px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:1.5px;">Ticket Details</p>
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;width:35%;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Ticket No.</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;font-weight:700;color:#667eea;">{ticket_number}</p>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;{'border-bottom:1px solid #e5e7eb;' if extra_info else ''}">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Subject</p>
                </td>
                <td style="padding:10px 0;{'border-bottom:1px solid #e5e7eb;' if extra_info else ''}">
                  <p style="margin:0;font-size:14px;color:#374151;">{ticket_subject}</p>
                </td>
              </tr>
              {extra_row}
            </table>
          </div>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{ticket_link}" style="display:inline-block;background:{gradient};color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              View Ticket →
            </a>
          </div>

        </td></tr>

        <!-- Footer -->
        <tr><td style="background:#1a1a2e;border-radius:0 0 16px 16px;padding:24px 40px;text-align:center;">
          <p style="margin:0 0 4px;font-size:13px;font-weight:600;color:#ffffff;">KALKI O2D · Help &amp; Support System</p>
          <p style="margin:0;font-size:11px;color:rgba(255,255,255,0.4);">Sent on {sent_at} · This is an automated message, please do not reply.</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'{emoji} [{ticket_number}] {title}'
        msg['From'] = f"{EMAIL_CONFIG['from_name']} <{EMAIL_CONFIG['email']}>"
        msg['To'] = to_email

        html_part = MIMEText(html_body, 'html')
        msg.attach(html_part)

        # Send email in background so it doesn't block the response
        def _send_email(m=msg, addr=to_email):
            try:
                with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'], timeout=30) as server:
                    server.starttls()
                    server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
                    server.send_message(m)
                    print(f"[SUPPORT] Email notification sent to: {addr}")
            except Exception as _e:
                print(f"[SUPPORT ERROR] Async email send to {addr}: {_e}")
        threading.Thread(target=_send_email, daemon=True).start()

        # ===== IN-APP NOTIFICATION =====
        if to_user_id:
            create_in_app_notification(
                to_user_id,
                notification_info['webengage_event'],
                notification_info['app_title'],
                notification_info['app_message'],
                ticket_number,
                ticket_id
            )

        # ===== WEBENGAGE PUSH NOTIFICATION (in background) =====
        def send_webengage_async():
            try:
                send_webengage_support_notification(
                    to_email,
                    to_user_id,
                    '',
                    ticket_number,
                    ticket_subject,
                    notification_info['webengage_event']
                )
            except Exception as e:
                print(f"[SUPPORT ERROR] WebEngage async error: {e}")

        # Send WebEngage in background thread
        if to_user_id:
            threading.Thread(target=send_webengage_async, daemon=True).start()

        return True
    except Exception as e:
        print(f"[SUPPORT ERROR] Failed to send ticket notification: {e}")
        return False


# ===================== CC HELPER =====================

def notify_cc_users(cursor, ticket_id, ticket_number, ticket_subject,
                    notification_type, extra_info=None, exclude_ids=None):
    """Send a notification to every CC'd user on a ticket, skipping excluded IDs."""
    exclude_ids = set(exclude_ids or [])
    try:
        cursor.execute("""
            SELECT tc.user_id, u.email
            FROM ticket_cc tc
            JOIN users u ON tc.user_id = u.id
            WHERE tc.ticket_id = %s
        """, (ticket_id,))
        for cc in cursor.fetchall():
            if cc['user_id'] not in exclude_ids:
                try:
                    send_ticket_notification(
                        cc['email'], ticket_number, ticket_subject,
                        notification_type, extra_info,
                        to_user_id=cc['user_id'], ticket_id=ticket_id
                    )
                except Exception as e:
                    print(f"[SUPPORT ERROR] CC notify {cc['email']}: {e}")
    except Exception as e:
        print(f"[SUPPORT ERROR] notify_cc_users: {e}")


# ===================== ROUTES =====================

@support_bp.route('/')
@login_required
def support_page():
    """Render support page"""
    return render_template('support.html',
                         user_id=session.get('user_id'),
                         user_name=session.get('name'),
                         user_email=session.get('email'),
                         user_role=session.get('role'),
                         is_admin=session.get('role') == 'admin',
                         categories=CATEGORIES,
                         priority_colors=PRIORITY_COLORS,
                         status_colors=STATUS_COLORS)


@support_bp.route('/ticket/<ticket_number>')
@login_required
def view_ticket_page(ticket_number):
    """Render support page with specific ticket open"""
    return render_template('support.html',
                         user_id=session.get('user_id'),
                         user_name=session.get('name'),
                         user_email=session.get('email'),
                         user_role=session.get('role'),
                         is_admin=session.get('role') == 'admin',
                         categories=CATEGORIES,
                         priority_colors=PRIORITY_COLORS,
                         status_colors=STATUS_COLORS,
                         open_ticket=ticket_number)


@support_bp.route('/api/tickets', methods=['GET'])
@login_required
def get_tickets():
    """Get all tickets for current user (or all for admin)"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Filter parameters
        status = request.args.get('status', '')
        priority = request.args.get('priority', '')
        category = request.args.get('category', '')
        search = request.args.get('search', '')
        show_all = request.args.get('all', 'false') == 'true'

        # Base query
        if user_role == 'admin' and show_all:
            query = """
                SELECT t.*,
                       u.name as creator_name, u.email as creator_email,
                       a.name as assignee_name, a.email as assignee_email,
                       (SELECT COUNT(*) FROM ticket_comments WHERE ticket_id = t.id) as comment_count
                FROM support_tickets t
                LEFT JOIN users u ON t.user_id = u.id
                LEFT JOIN users a ON t.assigned_to = a.id
                WHERE 1=1
            """
            params = []
        else:
            query = """
                SELECT t.*,
                       u.name as creator_name, u.email as creator_email,
                       a.name as assignee_name, a.email as assignee_email,
                       (SELECT COUNT(*) FROM ticket_comments WHERE ticket_id = t.id) as comment_count
                FROM support_tickets t
                LEFT JOIN users u ON t.user_id = u.id
                LEFT JOIN users a ON t.assigned_to = a.id
                WHERE (t.user_id = %s OR t.assigned_to = %s)
            """
            params = [user_id, user_id]

        # Apply filters
        if status:
            query += " AND t.status = %s"
            params.append(status)

        if priority:
            query += " AND t.priority = %s"
            params.append(priority)

        if category:
            query += " AND t.category = %s"
            params.append(category)

        if search:
            query += " AND (t.ticket_number LIKE %s OR t.subject LIKE %s OR t.description LIKE %s)"
            search_param = f'%{search}%'
            params.extend([search_param, search_param, search_param])

        query += " ORDER BY t.created_at DESC"

        cursor.execute(query, params)
        tickets = cursor.fetchall()

        # Format dates
        for ticket in tickets:
            if ticket['created_at']:
                ticket['created_at'] = ticket['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            if ticket['updated_at']:
                ticket['updated_at'] = ticket['updated_at'].strftime('%Y-%m-%d %H:%M:%S')
            if ticket['resolved_at']:
                ticket['resolved_at'] = ticket['resolved_at'].strftime('%Y-%m-%d %H:%M:%S')
            if ticket['closed_at']:
                ticket['closed_at'] = ticket['closed_at'].strftime('%Y-%m-%d %H:%M:%S')

        db.close()

        return jsonify({
            'success': True,
            'tickets': tickets,
            'count': len(tickets)
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Get tickets: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets', methods=['POST'])
@login_required
def create_ticket():
    """Create a new support ticket"""
    try:
        data = request.get_json()

        subject = data.get('subject', '').strip()
        description = data.get('description', '').strip()
        priority = data.get('priority', 'medium')
        category = data.get('category', 'other')
        assigned_to = data.get('assigned_to')
        promise_date = data.get('promise_date')
        cc_users = [int(uid) for uid in data.get('cc_users', []) if str(uid).strip().lstrip('-').isdigit()]

        # Convert empty string to None for assigned_to
        if assigned_to == '' or assigned_to == 'null':
            assigned_to = None
        elif assigned_to:
            assigned_to = int(assigned_to)

        if not subject or not description:
            return jsonify({'error': 'Subject and description are required'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Generate ticket number
        ticket_number = generate_ticket_number()
        user_id = session.get('user_id')

        # Insert ticket with promise_date if provided
        if promise_date:
            cursor.execute("""
                INSERT INTO support_tickets
                (ticket_number, user_id, subject, description, priority, category, status, assigned_to, promise_date, promise_date_updated_at, promise_date_updated_by, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'open', %s, %s, %s, %s, %s)
            """, (ticket_number, user_id, subject, description, priority, category, assigned_to, promise_date, datetime.now(), user_id, datetime.now()))
        else:
            cursor.execute("""
                INSERT INTO support_tickets
                (ticket_number, user_id, subject, description, priority, category, status, assigned_to, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'open', %s, %s)
            """, (ticket_number, user_id, subject, description, priority, category, assigned_to, datetime.now()))

        ticket_id = cursor.lastrowid

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity (ticket_id, user_id, action, description, created_at)
            VALUES (%s, %s, 'created', 'Ticket created', %s)
        """, (ticket_id, user_id, datetime.now()))

        # Log promise date if set during creation
        if promise_date:
            cursor.execute("""
                INSERT INTO ticket_activity
                (ticket_id, user_id, action, new_value, description, created_at)
                VALUES (%s, %s, 'promise_date_update', %s, %s, %s)
            """, (ticket_id, user_id, promise_date,
                  f'Promise date set to {promise_date}', datetime.now()))

        # If ticket is assigned during creation, log it and notify the assignee
        if assigned_to:
            cursor.execute("SELECT name, email FROM users WHERE id = %s", (assigned_to,))
            assignee = cursor.fetchone()
            if assignee:
                # Log assignment activity
                cursor.execute("""
                    INSERT INTO ticket_activity
                    (ticket_id, user_id, action, new_value, description, created_at)
                    VALUES (%s, %s, 'assigned', %s, %s, %s)
                """, (ticket_id, user_id, assignee['name'],
                      f'Ticket assigned to {assignee["name"]}', datetime.now()))

                # Send notification to assignee (email + in-app + push)
                try:
                    send_ticket_notification(
                        assignee['email'],
                        ticket_number,
                        subject,
                        'assigned',
                        to_user_id=assigned_to,
                        ticket_id=ticket_id
                    )
                except Exception as e:
                    print(f"[SUPPORT ERROR] Failed to notify assignee: {e}")

        # Check for mentions in description
        mentions = extract_mentions(description)
        if mentions:
            for email in mentions:
                # Find user by email
                cursor.execute("SELECT id, name FROM users WHERE email = %s", (email,))
                mentioned_user = cursor.fetchone()
                if mentioned_user:
                    # Insert mention
                    cursor.execute("""
                        INSERT INTO ticket_mentions
                        (ticket_id, mentioned_user_id, mentioned_by_user_id, created_at)
                        VALUES (%s, %s, %s, %s)
                    """, (ticket_id, mentioned_user['id'], user_id, datetime.now()))

                    # Send notification
                    try:
                        send_mention_notification(
                            email,
                            session.get('name'),
                            ticket_number,
                            subject,
                            description
                        )
                        # Mark as notified
                        cursor.execute("""
                            UPDATE ticket_mentions
                            SET notified = TRUE, notified_at = %s
                            WHERE ticket_id = %s AND mentioned_user_id = %s
                        """, (datetime.now(), ticket_id, mentioned_user['id']))
                    except:
                        pass

        # Insert CC users
        for cc_uid in cc_users:
            try:
                cursor.execute("""
                    INSERT IGNORE INTO ticket_cc (ticket_id, user_id, added_by, created_at)
                    VALUES (%s, %s, %s, %s)
                """, (ticket_id, cc_uid, user_id, datetime.now()))
            except Exception as e:
                print(f"[SUPPORT ERROR] CC insert uid={cc_uid}: {e}")

        db.commit()

        # Send confirmation email to creator
        try:
            cursor.execute("SELECT id FROM users WHERE email = %s", (session.get('email'),))
            creator_user = cursor.fetchone()
            creator_user_id = creator_user['id'] if creator_user else None
            
            send_ticket_notification(
                session.get('email'),
                ticket_number,
                subject,
                'created',
                to_user_id=creator_user_id,
                ticket_id=ticket_id
            )
        except Exception as e:
            print(f"[SUPPORT ERROR] Failed to notify creator: {e}")

        # Notify all admins about new ticket
        try:
            cursor.execute("""
                SELECT id, email FROM users
                WHERE role = 'admin' AND is_active = 1 AND approval_status = 'approved'
            """)
            admins = cursor.fetchall()
            
            for admin in admins:
                try:
                    send_ticket_notification(
                        admin['email'],
                        ticket_number,
                        subject,
                        'created',
                        to_user_id=admin['id'],
                        ticket_id=ticket_id
                    )
                except Exception as e:
                    print(f"[SUPPORT ERROR] Failed to notify admin {admin['email']}: {e}")
        except Exception as e:
            print(f"[SUPPORT ERROR] Failed to get admins for notification: {e}")

        # Notify CC users (exclude creator already notified above)
        notify_cc_users(cursor, ticket_id, ticket_number, subject, 'created',
                        exclude_ids=[user_id])

        db.close()

        return jsonify({
            'success': True,
            'message': 'Ticket created successfully',
            'ticket_number': ticket_number,
            'ticket_id': ticket_id
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Create ticket: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>', methods=['GET'])
@login_required
def get_ticket(ticket_number):
    """Get single ticket details"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("""
            SELECT t.*,
                   u.name as creator_name, u.email as creator_email,
                   a.name as assignee_name, a.email as assignee_email
            FROM support_tickets t
            LEFT JOIN users u ON t.user_id = u.id
            LEFT JOIN users a ON t.assigned_to = a.id
            WHERE t.ticket_number = %s
        """, (ticket_number,))

        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        # Fetch CC users early (needed for both access check and response)
        cursor.execute("""
            SELECT u.id, u.name, u.email
            FROM ticket_cc tc
            JOIN users u ON tc.user_id = u.id
            WHERE tc.ticket_id = %s
            ORDER BY u.name
        """, (ticket['id'],))
        cc_users_list = cursor.fetchall()
        cc_user_ids = {u['id'] for u in cc_users_list}

        # Check access
        user_id = session.get('user_id')
        user_role = session.get('role')
        if user_role != 'admin' and ticket['user_id'] != user_id and ticket['assigned_to'] != user_id \
                and user_id not in cc_user_ids:
            # Check if user was mentioned
            cursor.execute("""
                SELECT id FROM ticket_mentions
                WHERE ticket_id = %s AND mentioned_user_id = %s
            """, (ticket['id'], user_id))
            if not cursor.fetchone():
                db.close()
                return jsonify({'error': 'Access denied'}), 403

        # Get comments
        cursor.execute("""
            SELECT c.*, u.name as user_name, u.email as user_email, u.role as user_role
            FROM ticket_comments c
            LEFT JOIN users u ON c.user_id = u.id
            WHERE c.ticket_id = %s
            ORDER BY c.created_at ASC
        """, (ticket['id'],))
        comments = cursor.fetchall()

        # Get reactions for each comment
        try:
            if comments:
                comment_ids = [c['id'] for c in comments]
                placeholders = ', '.join(['%s'] * len(comment_ids))
                cursor.execute(f"""
                    SELECT r.comment_id, r.emoji,
                           COUNT(*) as count,
                           SUM(CASE WHEN r.user_id = %s THEN 1 ELSE 0 END) as user_reacted
                    FROM comment_reactions r
                    WHERE r.comment_id IN ({placeholders})
                    GROUP BY r.comment_id, r.emoji
                    ORDER BY count DESC
                """, [user_id] + comment_ids)
                reaction_rows = cursor.fetchall()

                reactions_map = {}
                for row in reaction_rows:
                    cid = row['comment_id']
                    if cid not in reactions_map:
                        reactions_map[cid] = []
                    reactions_map[cid].append({
                        'emoji': row['emoji'],
                        'count': row['count'],
                        'user_reacted': bool(row['user_reacted'])
                    })

                for comment in comments:
                    comment['reactions'] = reactions_map.get(comment['id'], [])
            else:
                for comment in comments:
                    comment['reactions'] = []
        except Exception as rx_error:
            print(f"[SUPPORT WARNING] Could not load reactions: {rx_error}")
            for comment in comments:
                comment['reactions'] = []

        # Get activity log
        cursor.execute("""
            SELECT a.*, u.name as user_name
            FROM ticket_activity a
            LEFT JOIN users u ON a.user_id = u.id
            WHERE a.ticket_id = %s
            ORDER BY a.created_at DESC
            LIMIT 20
        """, (ticket['id'],))
        activities = cursor.fetchall()

        # Get mentions
        cursor.execute("""
            SELECT m.*, u.name as mentioned_name, u.email as mentioned_email
            FROM ticket_mentions m
            LEFT JOIN users u ON m.mentioned_user_id = u.id
            WHERE m.ticket_id = %s
        """, (ticket['id'],))
        mentions = cursor.fetchall()

        # Get attachments (handle case where table might not exist yet)
        attachments = []
        try:
            cursor.execute("""
                SELECT a.*, u.name as uploader_name
                FROM ticket_attachments a
                LEFT JOIN users u ON a.uploaded_by = u.id
                WHERE a.ticket_id = %s
                ORDER BY a.created_at DESC
            """, (ticket['id'],))
            attachments = cursor.fetchall()
            print(f"[SUPPORT] Found {len(attachments)} attachments for ticket {ticket['ticket_number']}")
        except Exception as att_error:
            print(f"[SUPPORT WARNING] Could not load attachments: {att_error}")
            attachments = []

        db.close()

        # Format dates
        if ticket['created_at']:
            ticket['created_at'] = ticket['created_at'].strftime('%Y-%m-%d %H:%M:%S')
        if ticket['updated_at']:
            ticket['updated_at'] = ticket['updated_at'].strftime('%Y-%m-%d %H:%M:%S')
        if ticket['resolved_at']:
            ticket['resolved_at'] = ticket['resolved_at'].strftime('%Y-%m-%d %H:%M:%S')
        if ticket['closed_at']:
            ticket['closed_at'] = ticket['closed_at'].strftime('%Y-%m-%d %H:%M:%S')

        for comment in comments:
            if comment['created_at']:
                comment['created_at'] = comment['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        for activity in activities:
            if activity['created_at']:
                activity['created_at'] = activity['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        # Format attachments
        for att in attachments:
            att['icon'] = get_file_icon(att['file_extension'])
            att['url'] = f'/support/api/attachments/{att["id"]}'
            att['size_formatted'] = format_file_size(att['file_size'])
            if att['created_at']:
                att['created_at'] = att['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            print(f"[SUPPORT] Formatted attachment: {att['original_filename']} (ID: {att['id']})")

        ticket['cc_users'] = [{'id': u['id'], 'name': u['name'], 'email': u['email']}
                               for u in cc_users_list]

        return jsonify({
            'success': True,
            'ticket': ticket,
            'comments': comments,
            'activities': activities,
            'mentions': mentions,
            'attachments': attachments
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Get ticket: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/comment', methods=['POST'])
@login_required
def add_comment(ticket_number):
    """Add a comment to a ticket"""
    try:
        data = request.get_json()
        comment_text = data.get('comment', '').strip()
        is_internal = data.get('is_internal', False)

        if not comment_text:
            return jsonify({'error': 'Comment is required'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("""
            SELECT t.*, u.email as creator_email
            FROM support_tickets t
            LEFT JOIN users u ON t.user_id = u.id
            WHERE t.ticket_number = %s
        """, (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_name = session.get('name')

        # Insert comment
        cursor.execute("""
            INSERT INTO ticket_comments (ticket_id, user_id, comment, is_internal, created_at)
            VALUES (%s, %s, %s, %s, %s)
        """, (ticket['id'], user_id, comment_text, is_internal, datetime.now()))

        comment_id = cursor.lastrowid

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity (ticket_id, user_id, action, description, created_at)
            VALUES (%s, %s, 'comment', 'Added a comment', %s)
        """, (ticket['id'], user_id, datetime.now()))

        # Check for mentions
        mentions = extract_mentions(comment_text)
        if mentions:
            for email in mentions:
                cursor.execute("SELECT id, name FROM users WHERE email = %s", (email,))
                mentioned_user = cursor.fetchone()
                if mentioned_user:
                    # Insert mention
                    cursor.execute("""
                        INSERT INTO ticket_mentions
                        (ticket_id, comment_id, mentioned_user_id, mentioned_by_user_id, created_at)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (ticket['id'], comment_id, mentioned_user['id'], user_id, datetime.now()))

                    # Send notification
                    try:
                        send_mention_notification(
                            email,
                            user_name,
                            ticket_number,
                            ticket['subject'],
                            comment_text
                        )
                        cursor.execute("""
                            UPDATE ticket_mentions
                            SET notified = TRUE, notified_at = %s
                            WHERE comment_id = %s AND mentioned_user_id = %s
                        """, (datetime.now(), comment_id, mentioned_user['id']))
                    except:
                        pass

        # ── Auto status change on comment ──────────────────────────────────
        current_status = ticket['status']
        auto_new_status = None

        if current_status == 'open':
            # Move to in_progress on the very first comment
            cursor.execute(
                "SELECT COUNT(*) as cnt FROM ticket_comments WHERE ticket_id = %s",
                (ticket['id'],)
            )
            if cursor.fetchone()['cnt'] == 1:          # just-inserted comment is the first
                auto_new_status = 'in_progress'

        elif current_status == 'waiting':
            # Re-activate a waiting ticket when anyone comments
            auto_new_status = 'in_progress'

        if auto_new_status:
            cursor.execute(
                "UPDATE support_tickets SET status = %s WHERE id = %s",
                (auto_new_status, ticket['id'])
            )
            cursor.execute("""
                INSERT INTO ticket_activity
                (ticket_id, user_id, action, old_value, new_value, description, created_at)
                VALUES (%s, %s, 'status_change', %s, %s, %s, %s)
            """, (ticket['id'], user_id, current_status, auto_new_status,
                  f'Auto-changed to {auto_new_status.replace("_", " ").title()} on new comment',
                  datetime.now()))
        # ───────────────────────────────────────────────────────────────────

        db.commit()

        # Notify ticket creator (if not internal and not self)
        if not is_internal and ticket['user_id'] != user_id:
            try:
                send_ticket_notification(
                    ticket['creator_email'],
                    ticket_number,
                    ticket['subject'],
                    'comment',
                    to_user_id=ticket['user_id'],
                    ticket_id=ticket['id']
                )
            except Exception as e:
                print(f"[SUPPORT ERROR] Failed to notify creator about comment: {e}")

        # Also notify assignee if different from creator
        if not is_internal and ticket['assigned_to'] and ticket['assigned_to'] != user_id and ticket['assigned_to'] != ticket['user_id']:
            try:
                cursor.execute("SELECT email FROM users WHERE id = %s", (ticket['assigned_to'],))
                assignee = cursor.fetchone()
                if assignee:
                    send_ticket_notification(
                        assignee['email'],
                        ticket_number,
                        ticket['subject'],
                        'comment',
                        to_user_id=ticket['assigned_to'],
                        ticket_id=ticket['id']
                    )
            except Exception as e:
                print(f"[SUPPORT ERROR] Failed to notify assignee about comment: {e}")

        # Notify CC users (skip the commenter, creator, and assignee who were already handled)
        if not is_internal:
            notify_cc_users(
                cursor, ticket['id'], ticket_number, ticket['subject'], 'comment',
                exclude_ids=[user_id, ticket['user_id'], ticket.get('assigned_to')]
            )

        db.close()

        return jsonify({
            'success': True,
            'message': 'Comment added successfully',
            'comment_id': comment_id
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Add comment: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/comments/<int:comment_id>/react', methods=['POST'])
@login_required
def toggle_reaction(comment_id):
    """Toggle an emoji reaction on a comment"""
    ALLOWED_EMOJIS = {'👍', '👎', '❤️', '😂', '😮', '😢', '🎉', '🔥'}
    try:
        data = request.get_json()
        emoji = data.get('emoji', '').strip()

        if emoji not in ALLOWED_EMOJIS:
            return jsonify({'error': 'Invalid emoji'}), 400

        user_id = session.get('user_id')

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Auto-create table if it doesn't exist
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS comment_reactions (
                id INT AUTO_INCREMENT PRIMARY KEY,
                comment_id INT NOT NULL,
                user_id INT NOT NULL,
                emoji VARCHAR(10) NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY unique_reaction (comment_id, user_id, emoji)
            )
        """)

        # Verify comment exists
        cursor.execute("SELECT id FROM ticket_comments WHERE id = %s", (comment_id,))
        if not cursor.fetchone():
            db.close()
            return jsonify({'error': 'Comment not found'}), 404

        # Toggle: remove if exists, add if not
        cursor.execute("""
            SELECT id FROM comment_reactions
            WHERE comment_id = %s AND user_id = %s AND emoji = %s
        """, (comment_id, user_id, emoji))
        existing = cursor.fetchone()

        if existing:
            cursor.execute("DELETE FROM comment_reactions WHERE id = %s", (existing['id'],))
            action = 'removed'
        else:
            cursor.execute("""
                INSERT INTO comment_reactions (comment_id, user_id, emoji, created_at)
                VALUES (%s, %s, %s, %s)
            """, (comment_id, user_id, emoji, datetime.now()))
            action = 'added'

        db.commit()

        # Return updated reaction counts for this comment
        cursor.execute("""
            SELECT emoji, COUNT(*) as count,
                   SUM(CASE WHEN user_id = %s THEN 1 ELSE 0 END) as user_reacted
            FROM comment_reactions
            WHERE comment_id = %s
            GROUP BY emoji
            ORDER BY count DESC
        """, (user_id, comment_id))
        reactions = cursor.fetchall()
        db.close()

        return jsonify({
            'success': True,
            'action': action,
            'reactions': [
                {'emoji': r['emoji'], 'count': r['count'], 'user_reacted': bool(r['user_reacted'])}
                for r in reactions
            ]
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Toggle reaction: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/status', methods=['PUT'])
@login_required
def update_ticket_status(ticket_number):
    """Update ticket status"""
    try:
        data = request.get_json()
        new_status = data.get('status', '').lower()

        valid_statuses = ['open', 'in_progress', 'waiting', 'resolved', 'closed']
        if new_status not in valid_statuses:
            return jsonify({'error': 'Invalid status'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("""
            SELECT t.*, u.email as creator_email
            FROM support_tickets t
            LEFT JOIN users u ON t.user_id = u.id
            WHERE t.ticket_number = %s
        """, (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Check permission
        if user_role != 'admin' and ticket['user_id'] != user_id and ticket['assigned_to'] != user_id:
            db.close()
            return jsonify({'error': 'Access denied'}), 403

        # Only the ticket raiser (creator) can close a ticket — not even admins
        if new_status == 'closed' and ticket['user_id'] != user_id:
            db.close()
            return jsonify({'error': 'Only the person who raised this ticket can close it'}), 403

        old_status = ticket['status']

        # Update status
        update_query = "UPDATE support_tickets SET status = %s"
        params = [new_status]

        if new_status == 'resolved':
            update_query += ", resolved_at = %s"
            params.append(datetime.now())
        elif new_status == 'closed':
            update_query += ", closed_at = %s"
            params.append(datetime.now())

        update_query += " WHERE ticket_number = %s"
        params.append(ticket_number)

        cursor.execute(update_query, params)

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity
            (ticket_id, user_id, action, old_value, new_value, description, created_at)
            VALUES (%s, %s, 'status_change', %s, %s, %s, %s)
        """, (ticket['id'], user_id, old_status, new_status,
              f'Status changed from {old_status} to {new_status}', datetime.now()))

        db.commit()

        # Notify creator
        try:
            notification_type = 'resolved' if new_status == 'resolved' else 'status_changed'
            send_ticket_notification(
                ticket['creator_email'],
                ticket_number,
                ticket['subject'],
                notification_type,
                new_status.replace('_', ' ').title(),
                to_user_id=ticket['user_id'],
                ticket_id=ticket['id']
            )
        except Exception as e:
            print(f"[SUPPORT ERROR] Failed to notify creator about status change: {e}")

        # Also notify assignee if different from creator
        if ticket['assigned_to'] and ticket['assigned_to'] != ticket['user_id']:
            try:
                cursor.execute("SELECT email FROM users WHERE id = %s", (ticket['assigned_to'],))
                assignee = cursor.fetchone()
                if assignee:
                    notification_type = 'resolved' if new_status == 'resolved' else 'status_changed'
                    send_ticket_notification(
                        assignee['email'],
                        ticket_number,
                        ticket['subject'],
                        notification_type,
                        new_status.replace('_', ' ').title(),
                        to_user_id=ticket['assigned_to'],
                        ticket_id=ticket['id']
                    )
            except Exception as e:
                print(f"[SUPPORT ERROR] Failed to notify assignee about status change: {e}")

        # Notify CC users about the status change
        cc_notification_type = 'resolved' if new_status == 'resolved' else 'status_changed'
        notify_cc_users(
            cursor, ticket['id'], ticket_number, ticket['subject'],
            cc_notification_type, new_status.replace('_', ' ').title(),
            exclude_ids=[ticket['user_id'], ticket.get('assigned_to')]
        )

        db.close()

        return jsonify({
            'success': True,
            'message': f'Ticket status updated to {new_status}'
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Update status: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/assign', methods=['PUT'])
@admin_required
def assign_ticket(ticket_number):
    """Assign ticket to a user (Admin only)"""
    try:
        data = request.get_json()
        assignee_id = data.get('assignee_id')

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("SELECT * FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        # Get assignee info
        assignee_email = None
        assignee_name = None
        if assignee_id:
            cursor.execute("SELECT email, name FROM users WHERE id = %s", (assignee_id,))
            assignee = cursor.fetchone()
            if assignee:
                assignee_email = assignee['email']
                assignee_name = assignee['name']

        # Update assignment
        cursor.execute("""
            UPDATE support_tickets SET assigned_to = %s WHERE ticket_number = %s
        """, (assignee_id, ticket_number))

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity
            (ticket_id, user_id, action, new_value, description, created_at)
            VALUES (%s, %s, 'assigned', %s, %s, %s)
        """, (ticket['id'], session.get('user_id'), assignee_name,
              f'Ticket assigned to {assignee_name}' if assignee_name else 'Ticket unassigned',
              datetime.now()))

        db.commit()

        # Notify assignee
        if assignee_email:
            try:
                send_ticket_notification(
                    assignee_email,
                    ticket_number,
                    ticket['subject'],
                    'assigned',
                    to_user_id=assignee_id,
                    ticket_id=ticket['id']
                )
            except Exception as e:
                print(f"[SUPPORT ERROR] Failed to notify assignee: {e}")

        db.close()

        return jsonify({
            'success': True,
            'message': f'Ticket assigned to {assignee_name}' if assignee_name else 'Ticket unassigned'
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Assign ticket: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>', methods=['DELETE'])
@admin_required
def delete_ticket(ticket_number):
    """Delete a ticket and all its related data (Admin only)"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT * FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        ticket_id = ticket['id']

        # Delete attachments from disk
        cursor.execute("SELECT file_path FROM ticket_attachments WHERE ticket_id = %s", (ticket_id,))
        attachments = cursor.fetchall()
        for att in attachments:
            try:
                if att['file_path'] and os.path.exists(att['file_path']):
                    os.remove(att['file_path'])
            except Exception:
                pass

        # Delete related records then the ticket
        cursor.execute("DELETE FROM ticket_attachments WHERE ticket_id = %s", (ticket_id,))
        cursor.execute("DELETE FROM ticket_activity WHERE ticket_id = %s", (ticket_id,))
        cursor.execute("DELETE FROM ticket_comments WHERE ticket_id = %s", (ticket_id,))
        cursor.execute("DELETE FROM support_tickets WHERE id = %s", (ticket_id,))

        db.commit()
        db.close()

        return jsonify({'success': True, 'message': f'Ticket {ticket_number} deleted successfully'})

    except Exception as e:
        print(f"[SUPPORT ERROR] Delete ticket: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/priority', methods=['PUT'])
@login_required
def update_ticket_priority(ticket_number):
    """Update ticket priority"""
    try:
        data = request.get_json()
        new_priority = data.get('priority', '').lower()

        valid_priorities = ['low', 'medium', 'high', 'urgent']
        if new_priority not in valid_priorities:
            return jsonify({'error': 'Invalid priority'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT * FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        if user_role != 'admin' and ticket['user_id'] != user_id:
            db.close()
            return jsonify({'error': 'Access denied'}), 403

        old_priority = ticket['priority']

        cursor.execute("""
            UPDATE support_tickets SET priority = %s WHERE ticket_number = %s
        """, (new_priority, ticket_number))

        cursor.execute("""
            INSERT INTO ticket_activity
            (ticket_id, user_id, action, old_value, new_value, description, created_at)
            VALUES (%s, %s, 'priority_change', %s, %s, %s, %s)
        """, (ticket['id'], user_id, old_priority, new_priority,
              f'Priority changed from {old_priority} to {new_priority}', datetime.now()))

        db.commit()
        db.close()

        return jsonify({
            'success': True,
            'message': f'Ticket priority updated to {new_priority}'
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Update priority: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/promise-date', methods=['PUT'])
@login_required
def update_promise_date(ticket_number):
    """Update promise date for a ticket (doer/admin/manager only)"""
    try:
        data = request.get_json()
        promise_date = data.get('promise_date')

        if not promise_date:
            return jsonify({'error': 'Promise date is required'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("SELECT * FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Check permission: only doer (assigned_to), admin, or manager can update
        can_update = (
            user_role in ['admin', 'manager'] or
            ticket['assigned_to'] == user_id
        )

        if not can_update:
            db.close()
            return jsonify({'error': 'Only assigned user, admin, or manager can update promise date'}), 403

        # Update promise date
        cursor.execute("""
            UPDATE support_tickets 
            SET promise_date = %s, promise_date_updated_at = %s, promise_date_updated_by = %s
            WHERE ticket_number = %s
        """, (promise_date, datetime.now(), user_id, ticket_number))

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity (ticket_id, user_id, action, new_value, description, created_at)
            VALUES (%s, %s, 'promise_date_update', %s, %s, %s)
        """, (ticket['id'], user_id, promise_date, f'Promise date set to {promise_date}', datetime.now()))

        db.commit()
        db.close()

        return jsonify({
            'success': True,
            'message': 'Promise date updated successfully'
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Update promise date: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/users/search', methods=['GET'])
@login_required
def search_users():
    """Search users for mentions"""
    try:
        query = request.args.get('q', '').strip()

        db = get_db()
        cursor = db.cursor(dictionary=True)

        if query and len(query) >= 1:
            cursor.execute("""
                SELECT id, name, email, role, store
                FROM users
                WHERE is_active = 1
                AND (name LIKE %s OR email LIKE %s)
                ORDER BY name
                LIMIT 20
            """, (f'%{query}%', f'%{query}%'))
        else:
            # Return all active users when no query
            cursor.execute("""
                SELECT id, name, email, role, store
                FROM users
                WHERE is_active = 1
                ORDER BY name
            """)

        users = cursor.fetchall()
        db.close()

        return jsonify({
            'success': True,
            'users': users
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Search users: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/attachments', methods=['POST'])
@login_required
def upload_attachment(ticket_number):
    """Upload file attachment to a ticket"""
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400

        file = request.files['file']
        comment_id = request.form.get('comment_id')

        if file.filename == '':
            return jsonify({'error': 'No file selected'}), 400

        if not allowed_file(file.filename):
            return jsonify({'error': f'File type not allowed. Allowed: {", ".join(ALLOWED_EXTENSIONS)}'}), 400

        # Check file size
        file.seek(0, 2)  # Seek to end
        file_size = file.tell()
        file.seek(0)  # Reset to beginning

        if file_size > MAX_FILE_SIZE:
            return jsonify({'error': f'File too large. Maximum size: {MAX_FILE_SIZE // (1024*1024)}MB'}), 400

        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("SELECT id, user_id FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Check access
        if user_role != 'admin' and ticket['user_id'] != user_id:
            cursor.execute("""
                SELECT id FROM ticket_mentions
                WHERE ticket_id = %s AND mentioned_user_id = %s
            """, (ticket['id'], user_id))
            if not cursor.fetchone():
                db.close()
                return jsonify({'error': 'Access denied'}), 403

        # Generate unique filename
        original_filename = secure_filename(file.filename)
        file_extension = original_filename.rsplit('.', 1)[1].lower() if '.' in original_filename else ''
        stored_filename = f"{uuid.uuid4().hex}_{datetime.now().strftime('%Y%m%d%H%M%S')}.{file_extension}"
        file_path = os.path.join(UPLOAD_FOLDER, stored_filename)

        # Save file
        file.save(file_path)

        # Get MIME type
        file_type = file.content_type or 'application/octet-stream'

        # Save to database
        cursor.execute("""
            INSERT INTO ticket_attachments
            (ticket_id, comment_id, uploaded_by, original_filename, stored_filename,
             file_path, file_type, file_size, file_extension, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (ticket['id'], comment_id, user_id, original_filename, stored_filename,
              file_path, file_type, file_size, file_extension, datetime.now()))

        attachment_id = cursor.lastrowid

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity (ticket_id, user_id, action, description, created_at)
            VALUES (%s, %s, 'attachment', %s, %s)
        """, (ticket['id'], user_id, f'Attached file: {original_filename}', datetime.now()))

        db.commit()
        print(f"[SUPPORT] Attachment uploaded successfully: {original_filename} (ID: {attachment_id}) for ticket {ticket_number}")
        db.close()

        return jsonify({
            'success': True,
            'message': 'File uploaded successfully',
            'attachment': {
                'id': attachment_id,
                'filename': original_filename,
                'size': file_size,
                'type': file_type,
                'extension': file_extension,
                'icon': get_file_icon(file_extension),
                'url': f'/support/api/attachments/{attachment_id}'
            }
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Upload attachment: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/attachments/<int:attachment_id>', methods=['GET'])
@login_required
def download_attachment(attachment_id):
    """Download/view an attachment"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get attachment with ticket info (including assignee for access check)
        cursor.execute("""
            SELECT a.*, t.user_id as ticket_owner_id,
                   t.assigned_to as ticket_assigned_to, t.ticket_number
            FROM ticket_attachments a
            JOIN support_tickets t ON a.ticket_id = t.id
            WHERE a.id = %s
        """, (attachment_id,))
        attachment = cursor.fetchone()

        if not attachment:
            db.close()
            return jsonify({'error': 'Attachment not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Check access — same rules as get_ticket:
        # admin, ticket creator, assignee, CC'd user, or mentioned user
        if user_role != 'admin' \
                and attachment['ticket_owner_id'] != user_id \
                and attachment['ticket_assigned_to'] != user_id:
            # Check CC
            cursor.execute("""
                SELECT id FROM ticket_cc
                WHERE ticket_id = %s AND user_id = %s
            """, (attachment['ticket_id'], user_id))
            if not cursor.fetchone():
                # Check mentions
                cursor.execute("""
                    SELECT id FROM ticket_mentions
                    WHERE ticket_id = %s AND mentioned_user_id = %s
                """, (attachment['ticket_id'], user_id))
                if not cursor.fetchone():
                    db.close()
                    return jsonify({'error': 'Access denied'}), 403

        db.close()

        # Check if file exists
        if not os.path.exists(attachment['file_path']):
            return jsonify({'error': 'File not found on server'}), 404

        # Determine if we should display inline or download
        inline_types = ['image/png', 'image/jpeg', 'image/gif', 'application/pdf']
        as_attachment = attachment['file_type'] not in inline_types

        return send_from_directory(
            UPLOAD_FOLDER,
            attachment['stored_filename'],
            download_name=attachment['original_filename'],
            as_attachment=as_attachment
        )

    except Exception as e:
        print(f"[SUPPORT ERROR] Download attachment: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/attachments/<int:attachment_id>', methods=['DELETE'])
@login_required
def delete_attachment(attachment_id):
    """Delete an attachment"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get attachment
        cursor.execute("""
            SELECT a.*, t.user_id as ticket_owner_id
            FROM ticket_attachments a
            JOIN support_tickets t ON a.ticket_id = t.id
            WHERE a.id = %s
        """, (attachment_id,))
        attachment = cursor.fetchone()

        if not attachment:
            db.close()
            return jsonify({'error': 'Attachment not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Only owner or admin can delete
        if user_role != 'admin' and attachment['uploaded_by'] != user_id:
            db.close()
            return jsonify({'error': 'Access denied'}), 403

        # Delete file from disk
        if os.path.exists(attachment['file_path']):
            os.remove(attachment['file_path'])

        # Delete from database
        cursor.execute("DELETE FROM ticket_attachments WHERE id = %s", (attachment_id,))

        # Log activity
        cursor.execute("""
            INSERT INTO ticket_activity (ticket_id, user_id, action, description, created_at)
            VALUES (%s, %s, 'attachment_deleted', %s, %s)
        """, (attachment['ticket_id'], user_id, f'Deleted file: {attachment["original_filename"]}', datetime.now()))

        db.commit()
        db.close()

        return jsonify({'success': True, 'message': 'Attachment deleted'})

    except Exception as e:
        print(f"[SUPPORT ERROR] Delete attachment: {e}")
        return jsonify({'error': str(e)}), 500


@support_bp.route('/api/tickets/<ticket_number>/attachments', methods=['GET'])
@login_required
def get_attachments(ticket_number):
    """Get all attachments for a ticket"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get ticket
        cursor.execute("SELECT id, user_id FROM support_tickets WHERE ticket_number = %s", (ticket_number,))
        ticket = cursor.fetchone()

        if not ticket:
            db.close()
            return jsonify({'error': 'Ticket not found'}), 404

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Check access
        if user_role != 'admin' and ticket['user_id'] != user_id:
            cursor.execute("""
                SELECT id FROM ticket_mentions
                WHERE ticket_id = %s AND mentioned_user_id = %s
            """, (ticket['id'], user_id))
            if not cursor.fetchone():
                db.close()
                return jsonify({'error': 'Access denied'}), 403

        # Get attachments
        cursor.execute("""
            SELECT a.*, u.name as uploader_name
            FROM ticket_attachments a
            LEFT JOIN users u ON a.uploaded_by = u.id
            WHERE a.ticket_id = %s
            ORDER BY a.created_at DESC
        """, (ticket['id'],))
        attachments = cursor.fetchall()

        db.close()

        # Format response
        for att in attachments:
            att['icon'] = get_file_icon(att['file_extension'])
            att['url'] = f'/support/api/attachments/{att["id"]}'
            att['size_formatted'] = format_file_size(att['file_size'])
            if att['created_at']:
                att['created_at'] = att['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({
            'success': True,
            'attachments': attachments
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Get attachments: {e}")
        return jsonify({'error': str(e)}), 500


def format_file_size(size_bytes):
    """Format file size in human readable format"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f} MB"


@support_bp.route('/api/stats', methods=['GET'])
@login_required
def get_stats():
    """Get support statistics"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        user_id = session.get('user_id')
        user_role = session.get('role')

        stats = {}

        if user_role == 'admin':
            # All tickets stats
            cursor.execute("SELECT COUNT(*) as count FROM support_tickets WHERE status = 'open'")
            stats['open'] = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM support_tickets WHERE status = 'in_progress'")
            stats['in_progress'] = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM support_tickets WHERE status = 'waiting'")
            stats['waiting'] = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM support_tickets WHERE status = 'resolved'")
            stats['resolved'] = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM support_tickets WHERE status = 'closed'")
            stats['closed'] = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM support_tickets")
            stats['total'] = cursor.fetchone()['count']

            # Assigned to me
            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets
                WHERE assigned_to = %s AND status NOT IN ('resolved', 'closed')
            """, (user_id,))
            stats['assigned_to_me'] = cursor.fetchone()['count']
        else:
            # User's tickets stats
            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets
                WHERE user_id = %s AND status = 'open'
            """, (user_id,))
            stats['open'] = cursor.fetchone()['count']

            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets
                WHERE user_id = %s AND status = 'in_progress'
            """, (user_id,))
            stats['in_progress'] = cursor.fetchone()['count']

            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets
                WHERE user_id = %s AND status = 'waiting'
            """, (user_id,))
            stats['waiting'] = cursor.fetchone()['count']

            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets
                WHERE user_id = %s AND status = 'resolved'
            """, (user_id,))
            stats['resolved'] = cursor.fetchone()['count']

            cursor.execute("""
                SELECT COUNT(*) as count FROM support_tickets WHERE user_id = %s
            """, (user_id,))
            stats['total'] = cursor.fetchone()['count']

        db.close()

        return jsonify({
            'success': True,
            'stats': stats
        })

    except Exception as e:
        print(f"[SUPPORT ERROR] Get stats: {e}")
        return jsonify({'error': str(e)}), 500


# ===================== INITIALIZE TABLES =====================

# Store DB config and pool for initialization
_db_config = None
_db_pool = None


# ============================================================================
# AUTO STATUS BACKGROUND THREAD
# ============================================================================

def _auto_waiting_checker():
    """
    Background daemon thread.
    Every hour it promotes stale open/in_progress tickets to 'waiting':
      - No comment has been posted for ≥ 24 hours
      - (If there are no comments, created_at is used as the reference)
    Only tickets that are NOT already resolved/closed are affected.
    """
    import mysql.connector

    # Small startup delay so the app finishes booting first
    time.sleep(90)

    while True:
        try:
            if not _db_config:
                time.sleep(3600)
                continue

            if _db_pool:
                db = _db_pool.get_connection()
            else:
                import mysql.connector as _mc
                db = _mc.connect(**_db_config)
            cursor = db.cursor(dictionary=True)

            cursor.execute("""
                SELECT
                    t.id,
                    t.ticket_number,
                    t.status,
                    t.user_id,
                    t.subject,
                    u.email AS creator_email,
                    t.assigned_to,
                    COALESCE(
                        (SELECT MAX(c.created_at)
                         FROM ticket_comments c
                         WHERE c.ticket_id = t.id),
                        t.created_at
                    ) AS last_comment_at
                FROM support_tickets t
                LEFT JOIN users u ON t.user_id = u.id
                WHERE t.status IN ('open', 'in_progress')
                  AND COALESCE(
                          (SELECT MAX(c2.created_at)
                           FROM ticket_comments c2
                           WHERE c2.ticket_id = t.id),
                          t.created_at
                      ) < NOW() - INTERVAL 1 DAY
            """)
            stale = cursor.fetchall()

            for ticket in stale:
                old_status = ticket['status']
                cursor.execute(
                    """UPDATE support_tickets
                       SET status = 'waiting'
                       WHERE id = %s AND status IN ('open', 'in_progress')""",
                    (ticket['id'],)
                )
                if cursor.rowcount > 0:
                    cursor.execute("""
                        INSERT INTO ticket_activity
                        (ticket_id, user_id, action, old_value, new_value, description, created_at)
                        VALUES (%s, NULL, 'status_change', %s, 'waiting', %s, %s)
                    """, (ticket['id'], old_status,
                          'Auto-moved to Waiting: no comment activity for 24+ hours',
                          datetime.now()))
                    print(f"[SUPPORT] Auto-waiting: {ticket['ticket_number']} "
                          f"({old_status} → waiting)")

            db.commit()
            db.close()

        except Exception as e:
            print(f"[SUPPORT] Auto-waiting checker error: {e}")

        # Check every hour
        time.sleep(3600)


# ============================================================================
# INITIALIZATION FUNCTION
# ============================================================================

def init_support_config(db_config, db_pool=None):
    """Initialize support system configuration"""
    global _db_config, _db_pool
    _db_config = db_config
    _db_pool = db_pool

    try:
        # Create uploads folder if it doesn't exist
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        print(f"[SUPPORT] Upload folder initialized: {UPLOAD_FOLDER}")
        
        # Verify email configuration
        if EMAIL_CONFIG['email'] and EMAIL_CONFIG['password']:
            print(f"[SUPPORT] Email notifications configured: {EMAIL_CONFIG['email']}")
        else:
            print("[SUPPORT WARNING] Email notifications not fully configured")
        
        # Test database connection
        try:
            from flask import current_app
            db = current_app.config['get_db']()
            if db:
                cursor = db.cursor()
                cursor.execute("SHOW TABLES LIKE 'support_tickets'")
                if cursor.fetchone():
                    print("[SUPPORT] Database tables verified")
                else:
                    print("[SUPPORT WARNING] Support tables not found - please run SQL setup")
                db.close()
        except Exception as db_error:
            print(f"[SUPPORT WARNING] Could not verify database: {db_error}")
        
        # Create ticket_cc table if it doesn't already exist
        try:
            _conn = _db_pool.get_connection() if _db_pool else __import__('mysql.connector', fromlist=['connect']).connect(**_db_config)
            _cur  = _conn.cursor()
            _cur.execute("""
                CREATE TABLE IF NOT EXISTS ticket_cc (
                    id         INT AUTO_INCREMENT PRIMARY KEY,
                    ticket_id  INT NOT NULL,
                    user_id    INT NOT NULL,
                    added_by   INT,
                    created_at DATETIME NOT NULL,
                    UNIQUE KEY unique_cc (ticket_id, user_id),
                    FOREIGN KEY (ticket_id) REFERENCES support_tickets(id) ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            _conn.commit()
            _conn.close()
            print("[SUPPORT] ticket_cc table ready")
        except Exception as _e:
            print(f"[SUPPORT WARNING] Could not create ticket_cc table: {_e}")

        # Ensure ticket_activity.user_id allows NULL (needed for system-generated rows)
        try:
            _conn = _db_pool.get_connection() if _db_pool else __import__('mysql.connector', fromlist=['connect']).connect(**_db_config)
            _cur  = _conn.cursor()
            _cur.execute("ALTER TABLE ticket_activity MODIFY user_id INT NULL")
            _conn.commit()
            _conn.close()
            print("[SUPPORT] ticket_activity.user_id set to nullable")
        except Exception as _e:
            # Silently ignore if already nullable or table doesn't exist yet
            pass

        # Start auto-waiting background thread (daemon, starts only once)
        t = threading.Thread(
            target=_auto_waiting_checker,
            name='support-auto-waiting',
            daemon=True
        )
        t.start()
        print("[SUPPORT] Auto-waiting checker started (runs every hour)")

        print("[SUPPORT] Configuration initialized successfully")
        return True

    except Exception as e:
        print(f"[SUPPORT ERROR] Initialization failed: {e}")
        return False


def init_support_tables():
    """Initialize support tables if they don't exist"""

    try:
        # Use stored config
        if not _db_config and not _db_pool:
            print("[SUPPORT] No database config - skipping table init")
            return False

        db = _db_pool.get_connection() if _db_pool else __import__('mysql.connector', fromlist=['connect']).connect(**_db_config)
        if not db:
            print("[SUPPORT] Could not connect to database")
            return False

        cursor = db.cursor()

        # Read and execute migration
        migration_path = os.path.join(os.path.dirname(__file__), 'migrations', 'create_support_tables.sql')

        if os.path.exists(migration_path):
            with open(migration_path, 'r') as f:
                sql = f.read()

            # Execute each statement
            for statement in sql.split(';'):
                statement = statement.strip()
                if statement and not statement.startswith('--'):
                    try:
                        cursor.execute(statement)
                    except Exception as e:
                        # Table might already exist
                        pass

            db.commit()
            print("[SUPPORT] Tables initialized successfully")
        else:
            print(f"[SUPPORT] Migration file not found: {migration_path}")

        db.close()
        return True

    except Exception as e:
        print(f"[SUPPORT ERROR] Init tables: {e}")
        return False


# Export
__all__ = ['support_bp', 'init_support_tables', 'init_support_config']
