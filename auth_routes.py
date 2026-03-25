# auth_routes.py - Authentication module for KALKI O2D with User Management System
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash, current_app
import mysql.connector
import bcrypt
import secrets
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from functools import wraps
import re
import os
from dotenv import load_dotenv

def _track_login(user_id, user_name, role, store):
    """Fire-and-forget session tracking — imported lazily to avoid circular import"""
    try:
        from user_activity_routes import record_session_login
        record_session_login(
            user_id, user_name, role, store,
            request.remote_addr,
            request.headers.get('User-Agent', '')
        )
    except Exception:
        pass

def _track_logout(user_id):
    try:
        from user_activity_routes import record_session_logout
        record_session_logout(user_id)
    except Exception:
        pass

# Load environment variables BEFORE using them
load_dotenv()

# Create blueprint
auth_bp = Blueprint('auth', __name__)


# Email configuration
EMAIL_CONFIG = {
    'smtp_server': os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
    'smtp_port': int(os.getenv('SMTP_PORT', 587)),
    'email': os.getenv('SMTP_EMAIL', 'your-email@gmail.com'),
    'password': os.getenv('SMTP_PASSWORD', 'your-app-password'),
    'from_name': 'KALKI O2D - Stores'
}

# Valid roles and stores
VALID_ROLES = ['admin', 'manager', 'staff', 'viewer', 'crm', 'crm_manager']
VALID_STORES = ['santacruz', 'ahmedabad', 'surat', 'indore', 'delhi',
                'pitampura', 'hyderabad', 'bangalore', 'kalaghoda', 'ludhiana', 'chennai', 'chhatarpur', 'all']

# Approval statuses
APPROVAL_PENDING = 'pending'
APPROVAL_APPROVED = 'approved'
APPROVAL_REJECTED = 'rejected'


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def _close_db(db):
    """Safely return a connection to the pool."""
    if db:
        try:
            db.close()
        except Exception:
            pass


def hash_password(password):
    """Hash password using bcrypt"""
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def verify_password(password, hashed):
    """Verify password against hash"""
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))


def validate_email(email):
    """Validate email format"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None


def validate_password(password):
    """Validate password strength"""
    if len(password) < 6:
        return False, "Password must be at least 6 characters long"
    if not re.search(r'[A-Za-z]', password):
        return False, "Password must contain at least one letter"
    if not re.search(r'[0-9]', password):
        return False, "Password must contain at least one number"
    return True, "Password is valid"


def generate_temp_password():
    """Generate a temporary password"""
    import string
    import random
    chars = string.ascii_letters + string.digits
    return ''.join(random.choice(chars) for _ in range(10))


def send_email(to_email, subject, html_body):
    """Send email using SMTP"""
    try:
        print(f"[EMAIL] Attempting to send email to: {to_email}")
        print(f"[EMAIL] SMTP Server: {EMAIL_CONFIG['smtp_server']}:{EMAIL_CONFIG['smtp_port']}")
        print(f"[EMAIL] From: {EMAIL_CONFIG['email']}")

        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = f"{EMAIL_CONFIG['from_name']} <{EMAIL_CONFIG['email']}>"
        msg['To'] = to_email

        html_part = MIMEText(html_body, 'html')
        msg.attach(html_part)

        with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'], timeout=30) as server:
            server.set_debuglevel(1)  # Enable debug output
            print(f"[EMAIL] Connected to SMTP server")
            server.starttls()
            print(f"[EMAIL] TLS started")
            server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
            print(f"[EMAIL] Logged in successfully")
            server.send_message(msg)
            print(f"[EMAIL] Message sent successfully to {to_email}")

        return True
    except smtplib.SMTPAuthenticationError as e:
        print(f"[EMAIL ERROR] Authentication failed: {e}")
        print(f"[EMAIL ERROR] Check your email/password in .env file")
        return False
    except smtplib.SMTPConnectError as e:
        print(f"[EMAIL ERROR] Connection failed: {e}")
        print(f"[EMAIL ERROR] Check SMTP server and port in .env file")
        return False
    except smtplib.SMTPException as e:
        print(f"[EMAIL ERROR] SMTP error: {e}")
        return False
    except Exception as e:
        print(f"[EMAIL ERROR] General error: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        return False


def send_reset_email(email, token, name):
    """Send password reset email"""
    base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
    reset_link = f"{base_url}/auth/reset-password?token={token}"
    sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>Password Reset</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px 0;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;background:#ede9fe;border-radius:50%;width:64px;height:64px;line-height:64px;font-size:28px;margin-bottom:16px;">🔐</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">Password Reset Request</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;">We received a request to reset your password</p>
          </div>

          <p style="margin:0 0 20px;font-size:15px;color:#374151;line-height:1.6;">Hi <strong>{name}</strong>,</p>
          <p style="margin:0 0 28px;font-size:15px;color:#374151;line-height:1.6;">
            Someone requested a password reset for your KALKI O2D account. Click the button below to create a new password. This link is valid for <strong>1 hour</strong>.
          </p>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{reset_link}" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              Reset My Password →
            </a>
          </div>

          <!-- Fallback link -->
          <div style="background:#f8f9fa;border-radius:10px;padding:16px;margin:24px 0;">
            <p style="margin:0 0 6px;font-size:12px;font-weight:600;color:#6b7280;text-transform:uppercase;letter-spacing:1px;">Or copy this link</p>
            <p style="margin:0;font-size:12px;color:#667eea;word-break:break-all;line-height:1.5;">{reset_link}</p>
          </div>

          <!-- Warning -->
          <div style="background:#fff7ed;border-left:4px solid #f59e0b;border-radius:0 8px 8px 0;padding:14px 16px;margin:24px 0;">
            <p style="margin:0;font-size:13px;color:#92400e;line-height:1.5;">
              ⚠️ <strong>Didn't request this?</strong> You can safely ignore this email. Your password will not change unless you click the link above.
            </p>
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
    return send_email(email, '🔐 KALKI O2D — Password Reset Request', html_body)


def send_approval_notification(email, name, approved=True, reason=None):
    """Send account approval/rejection notification"""
    base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
    sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')

    if approved:
        header_gradient = "linear-gradient(135deg,#10b981 0%,#059669 100%)"
        status_icon = "✅"
        status_label = "Account Approved"
        status_color = "#065f46"
        status_bg = "#d1fae5"
        status_border = "#6ee7b7"
        body_text = f"Great news, <strong>{name}</strong>! Your KALKI O2D account has been <strong>approved</strong> by an administrator. You now have full access to the Order Management System."
        action_html = f"""
          <div style="text-align:center;margin:32px 0;">
            <a href="{base_url}/auth/login" style="display:inline-block;background:linear-gradient(135deg,#10b981 0%,#059669 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              Login to Your Account →
            </a>
          </div>"""
        extra_html = ""
    else:
        header_gradient = "linear-gradient(135deg,#ef4444 0%,#dc2626 100%)"
        status_icon = "❌"
        status_label = "Account Rejected"
        status_color = "#7f1d1d"
        status_bg = "#fee2e2"
        status_border = "#fca5a5"
        body_text = f"Hi <strong>{name}</strong>, we regret to inform you that your KALKI O2D account registration has been <strong>rejected</strong> by an administrator."
        action_html = ""
        extra_html = f"""
          <div style="background:#fff7ed;border-left:4px solid #f59e0b;border-radius:0 8px 8px 0;padding:16px;margin:24px 0;">
            <p style="margin:0 0 6px;font-size:12px;font-weight:700;color:#92400e;text-transform:uppercase;letter-spacing:1px;">Reason</p>
            <p style="margin:0;font-size:14px;color:#92400e;line-height:1.5;">{reason or 'No specific reason provided.'}</p>
          </div>
          <p style="font-size:14px;color:#6b7280;line-height:1.6;">
            If you believe this is a mistake or have questions, please reach out to your system administrator directly.
          </p>"""

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>Account {status_label}</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:{header_gradient};border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px 0;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Status Badge -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">{status_icon}</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">{status_label}</h2>
          </div>

          <!-- Status Card -->
          <div style="background:{status_bg};border:1px solid {status_border};border-radius:12px;padding:20px 24px;margin:0 0 24px;">
            <p style="margin:0;font-size:15px;color:{status_color};line-height:1.7;">{body_text}</p>
          </div>

          {action_html}
          {extra_html}

          <!-- Account Info -->
          <div style="background:#f8f9fa;border-radius:10px;padding:16px 20px;margin:24px 0;">
            <p style="margin:0 0 4px;font-size:12px;font-weight:600;color:#6b7280;text-transform:uppercase;letter-spacing:1px;">Your Account</p>
            <p style="margin:0;font-size:14px;color:#374151;">{email}</p>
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
    return send_email(email, f'{"✅" if approved else "❌"} KALKI O2D — Account {status_label}', html_body)


def send_password_reset_by_admin(email, name, temp_password):
    """Send password reset notification by admin"""
    base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
    sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>Password Reset by Admin</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#f59e0b 0%,#d97706 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px 0;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.7);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">🔑</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">Password Reset by Admin</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;">An administrator has reset your account password</p>
          </div>

          <p style="margin:0 0 24px;font-size:15px;color:#374151;line-height:1.7;">Hi <strong>{name}</strong>, your KALKI O2D account password has been reset by an administrator. Use the temporary password below to log in and then change it immediately.</p>

          <!-- Temp Password Card -->
          <div style="background:linear-gradient(135deg,#fef3c7 0%,#fde68a 100%);border:1px solid #fcd34d;border-radius:12px;padding:24px;text-align:center;margin:24px 0;">
            <p style="margin:0 0 8px;font-size:12px;font-weight:700;color:#92400e;text-transform:uppercase;letter-spacing:2px;">Your Temporary Password</p>
            <p style="margin:0;font-size:28px;font-weight:800;color:#1a1a2e;letter-spacing:4px;font-family:'Courier New',Courier,monospace;">{temp_password}</p>
          </div>

          <!-- Warning -->
          <div style="background:#fff7ed;border-left:4px solid #f59e0b;border-radius:0 8px 8px 0;padding:14px 16px;margin:24px 0;">
            <p style="margin:0;font-size:13px;color:#92400e;line-height:1.5;">
              ⚠️ <strong>Security Notice:</strong> Please change this temporary password immediately after logging in. Do not share this password with anyone.
            </p>
          </div>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{base_url}/auth/login" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              Login Now →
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
    return send_email(email, '🔑 KALKI O2D — Your Password Has Been Reset', html_body)


def get_admin_emails():
    """Get all active admin user emails"""
    db = None
    try:
        db = get_db()
        if not db:
            return []

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT email, name FROM users
            WHERE role = 'admin' AND is_active = 1 AND approval_status = 'approved'
        """)
        admins = cursor.fetchall()
        cursor.close()
        return admins
    except Exception as e:
        print(f"Error getting admin emails: {e}")
        return []
    finally:
        _close_db(db)


def send_new_user_approval_request(user_name, user_email, user_role, user_store):
    """Send notification to all admins about new user registration requiring approval"""
    admins = get_admin_emails()
    if not admins:
        print("No admins found to notify about new user registration")
        return False

    base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
    approval_link = f"{base_url}/auth/users"

    sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')
    store_display = 'All Stores' if user_store == 'all' else user_store.title()

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>New User Approval Request</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px 0;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;font-size:40px;margin-bottom:12px;">👤</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">New User Approval Required</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;">A new user is waiting for your review</p>
          </div>

          <!-- Alert Banner -->
          <div style="background:linear-gradient(135deg,#ede9fe 0%,#ddd6fe 100%);border-radius:12px;padding:16px 20px;margin:0 0 24px;text-align:center;">
            <p style="margin:0;font-size:14px;font-weight:600;color:#5b21b6;">⚡ Action Required — Please review and approve or reject this registration.</p>
          </div>

          <!-- User Details Card -->
          <div style="background:#f8f9fa;border-radius:12px;padding:24px;margin:0 0 24px;">
            <p style="margin:0 0 16px;font-size:12px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:1.5px;">User Details</p>
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;width:40%;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Full Name</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;font-weight:600;color:#111827;">{user_name}</p>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Email</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:14px;color:#374151;">{user_email}</p>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Requested Role</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <span style="background:#ede9fe;color:#5b21b6;padding:4px 12px;border-radius:20px;font-size:12px;font-weight:700;">{user_role.title()}</span>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Store Access</p>
                </td>
                <td style="padding:10px 0;border-bottom:1px solid #e5e7eb;">
                  <span style="background:#dbeafe;color:#1e40af;padding:4px 12px;border-radius:20px;font-size:12px;font-weight:700;">{store_display}</span>
                </td>
              </tr>
              <tr>
                <td style="padding:10px 0;">
                  <p style="margin:0;font-size:12px;font-weight:600;color:#9ca3af;text-transform:uppercase;letter-spacing:0.5px;">Registered At</p>
                </td>
                <td style="padding:10px 0;">
                  <p style="margin:0;font-size:14px;color:#374151;">{sent_at}</p>
                </td>
              </tr>
            </table>
          </div>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{approval_link}" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              Review &amp; Approve User →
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

    success_count = 0
    for admin in admins:
        if send_email(admin['email'], f'👤 KALKI O2D — New User Approval Request: {user_name}', html_body):
            success_count += 1
            print(f"[NOTIFICATION] Sent approval request notification to admin: {admin['email']}")
        else:
            print(f"[NOTIFICATION] Failed to send notification to admin: {admin['email']}")

    return success_count > 0


def send_email_verification(email, name, token):
    """Send email address verification link to a newly registered user"""
    base_url = os.getenv('APP_URL', 'https://orders.kalkifashion.in:5008')
    verify_link = f"{base_url}/auth/verify-email?token={token}"
    sent_at = datetime.now().strftime('%d %b %Y, %I:%M %p')

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>Verify Your Email</title></head>
<body style="margin:0;padding:0;background:#f0f2f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f2f5;padding:40px 16px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:16px 16px 0 0;padding:36px 40px;text-align:center;">
          <p style="margin:0 0 4px 0;font-size:11px;font-weight:700;letter-spacing:3px;color:rgba(255,255,255,0.6);text-transform:uppercase;">Order Management System</p>
          <h1 style="margin:0;font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">KALKI O2D</h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="background:#ffffff;padding:40px;">

          <!-- Icon + Title -->
          <div style="text-align:center;margin-bottom:28px;">
            <div style="display:inline-block;background:#ede9fe;border-radius:50%;width:64px;height:64px;line-height:64px;font-size:28px;margin-bottom:16px;">✉️</div>
            <h2 style="margin:0;font-size:22px;font-weight:700;color:#1a1a2e;">Verify Your Email Address</h2>
            <p style="margin:8px 0 0;font-size:14px;color:#6b7280;">One quick step before your account can be reviewed</p>
          </div>

          <p style="margin:0 0 20px;font-size:15px;color:#374151;line-height:1.6;">Hi <strong>{name}</strong>,</p>
          <p style="margin:0 0 28px;font-size:15px;color:#374151;line-height:1.6;">
            Thank you for registering with KALKI O2D. To confirm that this email address belongs to you, please click the button below. The link is valid for <strong>24 hours</strong>.
          </p>

          <!-- CTA Button -->
          <div style="text-align:center;margin:32px 0;">
            <a href="{verify_link}" style="display:inline-block;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:50px;letter-spacing:0.3px;">
              Verify My Email →
            </a>
          </div>

          <!-- Fallback link -->
          <div style="background:#f8f9fa;border-radius:10px;padding:16px;margin:24px 0;">
            <p style="margin:0 0 6px;font-size:12px;font-weight:600;color:#6b7280;text-transform:uppercase;letter-spacing:1px;">Or copy this link</p>
            <p style="margin:0;font-size:12px;color:#667eea;word-break:break-all;line-height:1.5;">{verify_link}</p>
          </div>

          <!-- Info note -->
          <div style="background:#eff6ff;border-left:4px solid #3b82f6;border-radius:0 8px 8px 0;padding:14px 16px;margin:24px 0;">
            <p style="margin:0;font-size:13px;color:#1e40af;line-height:1.5;">
              ℹ️ After verifying your email, an administrator will review your account. You'll receive another email once your account is approved.
            </p>
          </div>

          <!-- Warning -->
          <div style="background:#fff7ed;border-left:4px solid #f59e0b;border-radius:0 8px 8px 0;padding:14px 16px;margin:24px 0;">
            <p style="margin:0;font-size:13px;color:#92400e;line-height:1.5;">
              ⚠️ <strong>Didn't register?</strong> You can safely ignore this email. No account will be activated without email verification.
            </p>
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
    return send_email(email, '✉️ KALKI O2D — Verify Your Email Address', html_body)


# ===================== EMAIL TEST ENDPOINT =====================

@auth_bp.route('/test-email', methods=['GET', 'POST'])
def test_email_config():
    """Test email configuration - accessible without login for debugging"""
    if request.method == 'GET':
        # Show current config (hide password)
        return jsonify({
            'smtp_server': EMAIL_CONFIG['smtp_server'],
            'smtp_port': EMAIL_CONFIG['smtp_port'],
            'from_email': EMAIL_CONFIG['email'],
            'password_set': bool(EMAIL_CONFIG['password'] and EMAIL_CONFIG['password'] != 'your-app-password-here'),
            'instructions': 'POST to this endpoint with {"to_email": "your@email.com"} to send a test email'
        })

    # POST - Send test email
    try:
        data = request.get_json() or {}
        to_email = data.get('to_email', EMAIL_CONFIG['email'])

        print(f"\n{'='*50}")
        print(f"[EMAIL TEST] Starting email test...")
        print(f"[EMAIL TEST] To: {to_email}")
        print(f"[EMAIL TEST] SMTP: {EMAIL_CONFIG['smtp_server']}:{EMAIL_CONFIG['smtp_port']}")
        print(f"[EMAIL TEST] From: {EMAIL_CONFIG['email']}")
        print(f"{'='*50}\n")

        html_body = f"""
        <html>
            <body>
                <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
                    <h2 style="color: #667eea;">KALKI O2D - Email Test</h2>
                    <p>This is a test email to verify your SMTP configuration is working correctly.</p>
                    <div style="background: #d4edda; padding: 15px; border-radius: 8px; margin: 20px 0;">
                        <strong style="color: #155724;">Success!</strong>
                        <p style="color: #155724; margin: 5px 0 0 0;">Your email configuration is working properly.</p>
                    </div>
                    <p><strong>Configuration Details:</strong></p>
                    <ul>
                        <li>SMTP Server: {EMAIL_CONFIG['smtp_server']}</li>
                        <li>Port: {EMAIL_CONFIG['smtp_port']}</li>
                        <li>From: {EMAIL_CONFIG['email']}</li>
                    </ul>
                    <hr style="margin: 20px 0; border: none; border-top: 1px solid #eee;">
                    <p style="color: #666; font-size: 12px;">KALKI O2D - Stores Management System</p>
                </div>
            </body>
        </html>
        """

        success = send_email(to_email, 'KALKI O2D - Email Test', html_body)

        if success:
            return jsonify({
                'success': True,
                'message': f'Test email sent successfully to {to_email}',
                'details': 'Check your inbox (and spam folder)'
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to send email. Check console for detailed error logs.',
                'troubleshooting': [
                    'Check SMTP server address (for Google Workspace, use smtp.gmail.com)',
                    'Verify App Password is correct (16 characters, no spaces)',
                    'Ensure 2FA is enabled on your Google account',
                    'Check if "Less secure app access" is needed (not for App Passwords)',
                    'Try port 465 with SSL instead of 587 with TLS'
                ]
            }), 500

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


# ===================== DECORATORS =====================

def login_required(f):
    """Decorator to require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    """Decorator to require admin role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))

        if session.get('role') != 'admin':
            if request.is_json:
                return jsonify({'error': 'Admin access required'}), 403
            flash('Admin access required', 'error')
            return redirect('/order-management')
        return f(*args, **kwargs)
    return decorated_function


def manager_required(f):
    """Decorator to require manager or admin role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))

        if session.get('role') not in ['admin', 'manager']:
            if request.is_json:
                return jsonify({'error': 'Manager access required'}), 403
            flash('Manager access required', 'error')
            return redirect('/order-management')
        return f(*args, **kwargs)
    return decorated_function


def console_access_required(f):
    """Decorator to require console access (admin or manager only)"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))

        role = session.get('role')

        # Only admin and manager can access console
        if role not in ['admin', 'manager']:
            if request.is_json:
                return jsonify({'error': 'Console access denied. Only Admin and Manager can access this page.'}), 403
            flash('Console access denied. Only Admin and Manager can access this page.', 'error')
            return redirect('/order-management')

        return f(*args, **kwargs)
    return decorated_function


# ===================== AUTH ROUTES =====================

@auth_bp.route('/login')
def login():
    """Login page"""
    if 'user_id' in session:
        return redirect('/order-management')
    return render_template('auth/login.html')


@auth_bp.route('/login', methods=['POST'])
def login_post():
    """Handle login submission"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        email = data.get('email', '').strip().lower()
        password = data.get('password', '')

        if not email or not password:
            return jsonify({'error': 'Email and password are required'}), 400

        if not validate_email(email):
            return jsonify({'error': 'Invalid email format'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email, password, role, store, is_active, approval_status
            FROM users
            WHERE email = %s
        """, (email,))

        user = cursor.fetchone()
        cursor.close()

        if not user or not verify_password(password, user['password']):
            return jsonify({'error': 'Invalid email or password'}), 401

        # Check approval status
        approval_status = user.get('approval_status', 'approved')
        if approval_status == 'pending':
            return jsonify({'error': 'Your account is pending approval. Please wait for admin approval.'}), 403

        if approval_status == 'rejected':
            return jsonify({'error': 'Your account has been rejected. Please contact admin.'}), 403

        # Check if user is active
        if not user['is_active']:
            return jsonify({'error': 'Your account has been deactivated. Please contact admin.'}), 403

        # Update last login
        cursor2 = db.cursor()
        cursor2.execute("UPDATE users SET last_login = %s WHERE id = %s",
                        (datetime.now(), user['id']))
        cursor2.close()
        db.commit()

        # Set session
        session.permanent = True
        session['user_id'] = user['id']
        session['name'] = user['name']
        session['email'] = user['email']
        session['role'] = user['role']
        session['store'] = user['store']

        # Track session for activity management
        _track_login(user['id'], user['name'], user['role'], user['store'])

        # Determine redirect URL based on role
        user_role = user['role']
        if user_role == 'crm':
            redirect_url = '/asp-app/sc-leads'
        elif user_role == 'crm_manager':
            redirect_url = '/asp-app'
        else:
            redirect_url = '/order-management'

        # Handle response based on request type
        if request.is_json:
            return jsonify({
                'success': True,
                'message': 'Login successful',
                'redirect': redirect_url,
                'user': {
                    'name': user['name'],
                    'email': user['email'],
                    'role': user['role'],
                    'store': user['store']
                }
            })
        else:
            return redirect(redirect_url)

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/register')
def register():
    """Registration page"""
    if 'user_id' in session:
        return redirect('/order-management')
    return render_template('auth/register.html')


@auth_bp.route('/register', methods=['POST'])
def register_post():
    """Handle registration submission - requires admin approval"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        name = data.get('name', '').strip()
        email = data.get('email', '').strip().lower()
        password = data.get('password', '')
        confirm_password = data.get('confirm_password', '')
        role = data.get('role', 'staff')
        store = data.get('store', 'santacruz')

        # Validation
        if not all([name, email, password, confirm_password]):
            return jsonify({'error': 'All fields are required'}), 400

        if len(name) < 2:
            return jsonify({'error': 'Name must be at least 2 characters'}), 400

        if not validate_email(email):
            return jsonify({'error': 'Invalid email format'}), 400

        if password != confirm_password:
            return jsonify({'error': 'Passwords do not match'}), 400

        is_valid, password_msg = validate_password(password)
        if not is_valid:
            return jsonify({'error': password_msg}), 400

        if role not in VALID_ROLES:
            return jsonify({'error': 'Invalid role'}), 400

        if store not in VALID_STORES:
            return jsonify({'error': 'Invalid store'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor()

        # Check if email already exists
        cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cursor.fetchone():
            cursor.close()
            return jsonify({'error': 'Email already registered'}), 400

        # Hash password and create user with pending approval + unverified email
        hashed_password = hash_password(password)
        verification_token = secrets.token_urlsafe(32)
        verification_expires = datetime.now() + timedelta(hours=24)

        cursor.execute("""
            INSERT INTO users (name, email, password, role, store, is_active, approval_status,
                               email_verified, email_verification_token, email_verification_expires,
                               created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (name, email, hashed_password, role, store, False, APPROVAL_PENDING,
              False, verification_token, verification_expires, datetime.now()))

        db.commit()
        cursor.close()

        # Send verification email to the user (admin notified only after verification)
        try:
            send_email_verification(email, name, verification_token)
            print(f"[REGISTRATION] New user '{name}' registered, verification email sent to {email}")
        except Exception as verify_error:
            print(f"[REGISTRATION] Failed to send verification email: {verify_error}")

        return jsonify({
            'success': True,
            'message': 'Registration successful! Please check your email to verify your address before your account can be reviewed.'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/verify-email')
def verify_email():
    """Handle email verification link click"""
    db = None
    try:
        token = request.args.get('token', '').strip()
        if not token:
            return render_template('auth/verify_email.html', error='invalid')

        db = get_db()
        if not db:
            return render_template('auth/verify_email.html', error='invalid')

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email, role, store, email_verification_expires, email_verified
            FROM users
            WHERE email_verification_token = %s AND approval_status = %s
        """, (token, APPROVAL_PENDING))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return render_template('auth/verify_email.html', error='invalid')

        if user['email_verified']:
            cursor.close()
            return render_template('auth/verify_email.html', error='invalid')

        if datetime.now() > user['email_verification_expires']:
            cursor.close()
            return render_template('auth/verify_email.html', error='expired', email=user['email'])

        # Mark email as verified and clear token
        cursor.execute("""
            UPDATE users
            SET email_verified = TRUE,
                email_verification_token = NULL,
                email_verification_expires = NULL
            WHERE id = %s
        """, (user['id'],))
        db.commit()
        cursor.close()

        # Now notify admins that a verified user is waiting for approval
        try:
            send_new_user_approval_request(user['name'], user['email'], user['role'], user['store'])
            print(f"[VERIFY EMAIL] User '{user['name']}' verified email, admins notified")
        except Exception as notify_error:
            print(f"[VERIFY EMAIL] Failed to notify admins: {notify_error}")

        return render_template('auth/verify_email.html', success=True)

    except Exception as e:
        print(f"[VERIFY EMAIL] Error: {e}")
        return render_template('auth/verify_email.html', error='invalid')
    finally:
        _close_db(db)


@auth_bp.route('/resend-verification', methods=['POST'])
def resend_verification():
    """Resend the email verification link"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        email = data.get('email', '').strip().lower()

        if not email or not validate_email(email):
            return jsonify({'error': 'Valid email address is required'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email_verified, approval_status
            FROM users
            WHERE email = %s
        """, (email,))
        user = cursor.fetchone()

        if not user or user['email_verified'] or user['approval_status'] != APPROVAL_PENDING:
            cursor.close()
            # Generic response to avoid email enumeration
            return jsonify({'success': True, 'message': 'If your email is pending verification, a new link has been sent.'})

        new_token = secrets.token_urlsafe(32)
        new_expires = datetime.now() + timedelta(hours=24)

        cursor.execute("""
            UPDATE users
            SET email_verification_token = %s,
                email_verification_expires = %s
            WHERE id = %s
        """, (new_token, new_expires, user['id']))
        db.commit()
        cursor.close()

        try:
            send_email_verification(email, user['name'], new_token)
            print(f"[RESEND VERIFY] Resent verification email to {email}")
        except Exception as send_error:
            print(f"[RESEND VERIFY] Failed to send verification email: {send_error}")

        return jsonify({'success': True, 'message': 'A new verification link has been sent to your email.'})

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/forgot-password')
def forgot_password():
    """Forgot password page"""
    if 'user_id' in session:
        return redirect('/order-management')
    return render_template('auth/forgot_password.html')


@auth_bp.route('/forgot-password', methods=['POST'])
def forgot_password_post():
    """Handle forgot password submission"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        email = data.get('email', '').strip().lower()

        if not email:
            return jsonify({'error': 'Email is required'}), 400

        if not validate_email(email):
            return jsonify({'error': 'Invalid email format'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT id, name, email FROM users WHERE email = %s AND is_active = TRUE", (email,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({
                'success': True,
                'message': 'If your email is registered, you will receive a reset link shortly.'
            })

        # Generate reset token
        reset_token = secrets.token_urlsafe(32)
        expires_at = datetime.now() + timedelta(hours=1)

        cursor.execute("""
            UPDATE users
            SET reset_token = %s, reset_token_expires = %s
            WHERE id = %s
        """, (reset_token, expires_at, user['id']))

        db.commit()
        cursor.close()

        if send_reset_email(user['email'], reset_token, user['name']):
            return jsonify({
                'success': True,
                'message': 'Password reset link sent to your email.'
            })
        else:
            return jsonify({'error': 'Failed to send reset email. Please try again.'}), 500

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/reset-password')
def reset_password():
    """Reset password page"""
    token = request.args.get('token')
    if not token:
        flash('Invalid reset link', 'error')
        return redirect(url_for('auth.login'))

    db = None
    try:
        db = get_db()
        if not db:
            flash('Database connection failed', 'error')
            return redirect(url_for('auth.login'))

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email FROM users
            WHERE reset_token = %s AND reset_token_expires > %s AND is_active = TRUE
        """, (token, datetime.now()))

        user = cursor.fetchone()
        cursor.close()

        if not user:
            flash('Invalid or expired reset link', 'error')
            return redirect(url_for('auth.login'))

        return render_template('auth/reset_password.html', token=token, user=user)
    finally:
        _close_db(db)


@auth_bp.route('/reset-password', methods=['POST'])
def reset_password_post():
    """Handle reset password submission"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        token = data.get('token')
        password = data.get('password', '')
        confirm_password = data.get('confirm_password', '')

        if not all([token, password, confirm_password]):
            return jsonify({'error': 'All fields are required'}), 400

        if password != confirm_password:
            return jsonify({'error': 'Passwords do not match'}), 400

        is_valid, password_msg = validate_password(password)
        if not is_valid:
            return jsonify({'error': password_msg}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id FROM users
            WHERE reset_token = %s AND reset_token_expires > %s AND is_active = TRUE
        """, (token, datetime.now()))

        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'Invalid or expired reset link'}), 400

        hashed_password = hash_password(password)
        cursor.execute("""
            UPDATE users
            SET password = %s, reset_token = NULL, reset_token_expires = NULL
            WHERE id = %s
        """, (hashed_password, user['id']))

        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': 'Password reset successful! You can now login with your new password.'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/logout')
def logout():
    """Logout user"""
    _track_logout(session.get('user_id'))
    session.clear()
    flash('You have been logged out successfully', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/profile')
@login_required
def profile():
    """User profile page"""
    return render_template('auth/profile.html')


@auth_bp.route('/change-password', methods=['POST'])
@login_required
def change_password():
    """Change password for logged in user"""
    db = None
    try:
        data = request.get_json() if request.is_json else request.form
        current_password = data.get('current_password', '')
        new_password = data.get('new_password', '')
        confirm_password = data.get('confirm_password', '')

        if not all([current_password, new_password, confirm_password]):
            return jsonify({'error': 'All fields are required'}), 400

        if new_password != confirm_password:
            return jsonify({'error': 'New passwords do not match'}), 400

        is_valid, password_msg = validate_password(new_password)
        if not is_valid:
            return jsonify({'error': password_msg}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT password FROM users WHERE id = %s", (session['user_id'],))
        user = cursor.fetchone()

        if not user or not verify_password(current_password, user['password']):
            cursor.close()
            return jsonify({'error': 'Current password is incorrect'}), 400

        hashed_password = hash_password(new_password)
        cursor.execute("UPDATE users SET password = %s WHERE id = %s",
                       (hashed_password, session['user_id']))

        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': 'Password changed successfully'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


# ===================== USER MANAGEMENT ROUTES (Admin Only) =====================

@auth_bp.route('/users')
@admin_required
def manage_users():
    """User management page"""
    return render_template('auth/manage_users.html')


@auth_bp.route('/users/list')
@admin_required
def list_users():
    """List all users (API)"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email, role, store, is_active, approval_status,
                   created_at, last_login, approved_by, approved_at
            FROM users
            ORDER BY created_at DESC
        """)
        users = cursor.fetchall()
        cursor.close()

        # Convert datetime objects to strings
        for user in users:
            if user['created_at']:
                user['created_at'] = user['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            if user['last_login']:
                user['last_login'] = user['last_login'].strftime('%Y-%m-%d %H:%M:%S')
            if user['approved_at']:
                user['approved_at'] = user['approved_at'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({'success': True, 'users': users})

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/pending')
@admin_required
def list_pending_users():
    """List pending approval users (API)"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, name, email, role, store, created_at
            FROM users
            WHERE approval_status = 'pending'
            ORDER BY created_at ASC
        """)
        users = cursor.fetchall()
        cursor.close()

        for user in users:
            if user['created_at']:
                user['created_at'] = user['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({'success': True, 'users': users, 'count': len(users)})

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/pending/count')
@login_required
def get_pending_users_count():
    """Get count of pending approval users (for notification badge)"""
    db = None
    try:
        # Only admins see the count
        if session.get('role') != 'admin':
            return jsonify({'success': True, 'count': 0})

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT COUNT(*) as count FROM users WHERE approval_status = 'pending'")
        result = cursor.fetchone()
        cursor.close()

        return jsonify({
            'success': True,
            'count': result['count'] if result else 0
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/notifications')
@login_required
def get_notifications():
    """Get all notifications for current user"""
    db = None
    try:
        notifications = []

        # Admin notifications
        if session.get('role') == 'admin':
            db = get_db()
            if db:
                cursor = db.cursor(dictionary=True)

                # Pending users
                cursor.execute("SELECT COUNT(*) as count FROM users WHERE approval_status = 'pending'")
                pending_result = cursor.fetchone()
                pending_count = pending_result['count'] if pending_result else 0

                if pending_count > 0:
                    notifications.append({
                        'type': 'approval',
                        'title': 'Pending Approvals',
                        'message': f'{pending_count} user(s) waiting for approval',
                        'count': pending_count,
                        'link': '/auth/users',
                        'icon': 'user-clock',
                        'color': 'warning'
                    })

                # Recent registrations (last 24 hours)
                cursor.execute("""
                    SELECT COUNT(*) as count FROM users
                    WHERE created_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
                    AND approval_status = 'pending'
                """)
                recent_result = cursor.fetchone()
                recent_count = recent_result['count'] if recent_result else 0

                if recent_count > 0:
                    notifications.append({
                        'type': 'new_registration',
                        'title': 'New Registrations',
                        'message': f'{recent_count} new registration(s) in last 24 hours',
                        'count': recent_count,
                        'link': '/auth/users',
                        'icon': 'user-plus',
                        'color': 'info'
                    })

                cursor.close()

        return jsonify({
            'success': True,
            'notifications': notifications,
            'total_count': sum(n.get('count', 0) for n in notifications)
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/create', methods=['POST'])
@admin_required
def create_user():
    """Create a new user (Admin only)"""
    db = None
    try:
        data = request.get_json()
        name = data.get('name', '').strip()
        email = data.get('email', '').strip().lower()
        password = data.get('password', '')
        role = data.get('role', 'staff')
        store = data.get('store', 'santacruz')

        if not all([name, email, password]):
            return jsonify({'error': 'Name, email, and password are required'}), 400

        if not validate_email(email):
            return jsonify({'error': 'Invalid email format'}), 400

        is_valid, password_msg = validate_password(password)
        if not is_valid:
            return jsonify({'error': password_msg}), 400

        if role not in VALID_ROLES:
            return jsonify({'error': 'Invalid role'}), 400

        if store not in VALID_STORES:
            return jsonify({'error': 'Invalid store'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor()

        cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cursor.fetchone():
            cursor.close()
            return jsonify({'error': 'Email already registered'}), 400

        hashed_password = hash_password(password)
        cursor.execute("""
            INSERT INTO users (name, email, password, role, store, is_active, approval_status,
                             approved_by, approved_at, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (name, email, hashed_password, role, store, True, APPROVAL_APPROVED,
              session['user_id'], datetime.now(), datetime.now()))

        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': 'User created successfully'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/approve', methods=['POST'])
@admin_required
def approve_user(user_id):
    """Approve a pending user"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Get user info
        cursor.execute("SELECT id, name, email, approval_status FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        if user['approval_status'] != 'pending':
            cursor.close()
            return jsonify({'error': 'User is not pending approval'}), 400

        # Approve user
        cursor.execute("""
            UPDATE users
            SET approval_status = %s, is_active = TRUE, approved_by = %s, approved_at = %s
            WHERE id = %s
        """, (APPROVAL_APPROVED, session['user_id'], datetime.now(), user_id))

        db.commit()
        cursor.close()

        # Send notification email to user
        try:
            print(f"[APPROVAL] Sending approval notification to: {user['email']}")
            if send_approval_notification(user['email'], user['name'], approved=True):
                print(f"[APPROVAL] Notification sent successfully to {user['email']}")
            else:
                print(f"[APPROVAL] Failed to send notification to {user['email']}")
        except Exception as email_error:
            print(f"[APPROVAL] Email error: {email_error}")

        return jsonify({
            'success': True,
            'message': f"User '{user['name']}' has been approved and notified via email"
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/reject', methods=['POST'])
@admin_required
def reject_user(user_id):
    """Reject a pending user"""
    db = None
    try:
        data = request.get_json() or {}
        reason = data.get('reason', 'No reason provided')

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT id, name, email, approval_status FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        if user['approval_status'] != 'pending':
            cursor.close()
            return jsonify({'error': 'User is not pending approval'}), 400

        cursor.execute("""
            UPDATE users
            SET approval_status = %s, is_active = FALSE
            WHERE id = %s
        """, (APPROVAL_REJECTED, user_id))

        db.commit()
        cursor.close()

        # Send rejection notification email to user
        try:
            print(f"[REJECTION] Sending rejection notification to: {user['email']}")
            if send_approval_notification(user['email'], user['name'], approved=False, reason=reason):
                print(f"[REJECTION] Notification sent successfully to {user['email']}")
            else:
                print(f"[REJECTION] Failed to send notification to {user['email']}")
        except Exception as email_error:
            print(f"[REJECTION] Email error: {email_error}")

        return jsonify({
            'success': True,
            'message': f"User '{user['name']}' has been rejected and notified via email"
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/activate', methods=['POST'])
@admin_required
def activate_user(user_id):
    """Activate a user"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT id, name, is_active FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        if user['is_active']:
            cursor.close()
            return jsonify({'error': 'User is already active'}), 400

        cursor.execute("UPDATE users SET is_active = TRUE WHERE id = %s", (user_id,))
        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': f"User '{user['name']}' has been activated"
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/deactivate', methods=['POST'])
@admin_required
def deactivate_user(user_id):
    """Deactivate a user"""
    db = None
    try:
        # Prevent self-deactivation
        if user_id == session.get('user_id'):
            return jsonify({'error': 'You cannot deactivate your own account'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT id, name, is_active FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        if not user['is_active']:
            cursor.close()
            return jsonify({'error': 'User is already inactive'}), 400

        cursor.execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user_id,))
        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': f"User '{user['name']}' has been deactivated"
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/reset-password', methods=['POST'])
@admin_required
def admin_reset_password(user_id):
    """Reset user password by admin"""
    db = None
    try:
        data = request.get_json() or {}
        new_password = data.get('password', '')

        # If no password provided, generate a temporary one
        if not new_password:
            new_password = generate_temp_password()
        else:
            is_valid, password_msg = validate_password(new_password)
            if not is_valid:
                return jsonify({'error': password_msg}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT id, name, email FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        hashed_password = hash_password(new_password)
        cursor.execute("UPDATE users SET password = %s WHERE id = %s", (hashed_password, user_id))
        db.commit()
        cursor.close()

        # Send email with new password
        send_password_reset_by_admin(user['email'], user['name'], new_password)

        return jsonify({
            'success': True,
            'message': f"Password reset for '{user['name']}'. New password sent to their email.",
            'temp_password': new_password  # For admin to see if needed
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/update', methods=['POST'])
@admin_required
def update_user(user_id):
    """Update user details"""
    db = None
    try:
        data = request.get_json()
        name = data.get('name', '').strip()
        email = data.get('email', '').strip().lower()
        role = data.get('role')
        store = data.get('store')

        if not name or not email:
            return jsonify({'error': 'Name and email are required'}), 400

        if not validate_email(email):
            return jsonify({'error': 'Invalid email format'}), 400

        if role and role not in VALID_ROLES:
            return jsonify({'error': 'Invalid role'}), 400

        if store and store not in VALID_STORES:
            return jsonify({'error': 'Invalid store'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Check if user exists
        cursor.execute("SELECT id, email FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        # Check if email is already used by another user
        if email != user['email']:
            cursor.execute("SELECT id FROM users WHERE email = %s AND id != %s", (email, user_id))
            if cursor.fetchone():
                cursor.close()
                return jsonify({'error': 'Email already in use by another user'}), 400

        # Build update query
        update_fields = ['name = %s', 'email = %s']
        update_values = [name, email]

        if role:
            update_fields.append('role = %s')
            update_values.append(role)

        if store:
            update_fields.append('store = %s')
            update_values.append(store)

        update_values.append(user_id)

        cursor.execute(f"""
            UPDATE users
            SET {', '.join(update_fields)}
            WHERE id = %s
        """, tuple(update_values))

        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': 'User updated successfully'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


@auth_bp.route('/users/<int:user_id>/delete', methods=['DELETE'])
@admin_required
def delete_user(user_id):
    """Delete a user"""
    db = None
    try:
        # Prevent self-deletion
        if user_id == session.get('user_id'):
            return jsonify({'error': 'You cannot delete your own account'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        cursor.execute("SELECT id, name, role FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()

        if not user:
            cursor.close()
            return jsonify({'error': 'User not found'}), 404

        cursor.execute("DELETE FROM users WHERE id = %s", (user_id,))
        db.commit()
        cursor.close()

        return jsonify({
            'success': True,
            'message': f"User '{user['name']}' has been deleted"
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _close_db(db)


# Export decorators for use in main app
__all__ = ['auth_bp', 'login_required', 'admin_required', 'manager_required', 'console_access_required']
