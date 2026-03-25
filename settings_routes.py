# settings_routes.py - Settings module for KALKI O2D Management System
# Handles user preferences, application settings, and activity logging

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, current_app
from datetime import datetime, timedelta
from functools import wraps
import json
import os

# Create blueprint
settings_bp = Blueprint('settings', __name__)


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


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
            return redirect('/order-management')
        return f(*args, **kwargs)
    return decorated_function


def log_activity(user_id, user_name, action, entity_type=None, entity_id=None, details=None):
    """Log user activity for audit trail"""
    try:
        db = get_db()
        if not db:
            return False

        cursor = db.cursor()
        ip_address = request.remote_addr
        user_agent = request.headers.get('User-Agent', '')[:500]

        cursor.execute("""
            INSERT INTO activity_logs (user_id, user_name, action, entity_type, entity_id, details, ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (user_id, user_name, action, entity_type, entity_id, details, ip_address, user_agent))

        db.commit()
        db.close()
        return True
    except Exception as e:
        print(f"Error logging activity: {e}")
        return False


# ===================== SETTINGS PAGE ROUTES =====================

@settings_bp.route('/settings')
@login_required
def settings_page():
    """Main settings page"""
    user_role = session.get('role', 'viewer')
    user_store = session.get('store', '')

    return render_template('settings.html',
                          user_role=user_role,
                          user_store=user_store,
                          is_admin=(user_role == 'admin'))


# ===================== USER SETTINGS API =====================

@settings_bp.route('/api/settings/user', methods=['GET'])
@login_required
def get_user_settings():
    """Get current user's settings"""
    try:
        user_id = session.get('user_id')

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Get user settings
        cursor.execute("""
            SELECT * FROM user_settings WHERE user_id = %s
        """, (user_id,))

        settings = cursor.fetchone()
        db.close()

        if not settings:
            # Return default settings if none exist
            return jsonify({
                'success': True,
                'settings': get_default_user_settings()
            })

        # Remove internal fields
        if 'id' in settings:
            del settings['id']
        if 'user_id' in settings:
            del settings['user_id']

        return jsonify({
            'success': True,
            'settings': settings
        })

    except Exception as e:
        print(f"Error getting user settings: {e}")
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/user', methods=['POST'])
@login_required
def update_user_settings():
    """Update current user's settings"""
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}

        if not data:
            return jsonify({'error': 'No settings provided'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Check if user settings exist
        cursor.execute("SELECT id FROM user_settings WHERE user_id = %s", (user_id,))
        existing = cursor.fetchone()

        # Allowed fields for update
        allowed_fields = [
            'theme', 'sidebar_collapsed', 'items_per_page', 'date_format',
            'time_format', 'timezone', 'email_notifications', 'order_alerts',
            'sync_alerts', 'daily_digest', 'default_dashboard_view',
            'default_date_range', 'show_revenue', 'show_trends',
            'default_order_sort', 'auto_refresh', 'auto_refresh_interval',
            'default_export_format', 'include_headers'
        ]

        # Filter data to only allowed fields
        filtered_data = {k: v for k, v in data.items() if k in allowed_fields}

        if not filtered_data:
            return jsonify({'error': 'No valid settings provided'}), 400

        if existing:
            # Update existing settings
            set_clause = ', '.join([f"{k} = %s" for k in filtered_data.keys()])
            values = list(filtered_data.values()) + [user_id]

            cursor.execute(f"""
                UPDATE user_settings SET {set_clause}, updated_at = NOW()
                WHERE user_id = %s
            """, values)
        else:
            # Insert new settings
            filtered_data['user_id'] = user_id
            columns = ', '.join(filtered_data.keys())
            placeholders = ', '.join(['%s'] * len(filtered_data))

            cursor.execute(f"""
                INSERT INTO user_settings ({columns})
                VALUES ({placeholders})
            """, list(filtered_data.values()))

        db.commit()
        db.close()

        # Log activity
        log_activity(user_id, session.get('name'), 'settings_update',
                    'user_settings', user_id, f"Updated {len(filtered_data)} settings")

        return jsonify({
            'success': True,
            'message': 'Settings updated successfully'
        })

    except Exception as e:
        print(f"Error updating user settings: {e}")
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/user/reset', methods=['POST'])
@login_required
def reset_user_settings():
    """Reset user settings to defaults"""
    try:
        user_id = session.get('user_id')

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor()
        cursor.execute("DELETE FROM user_settings WHERE user_id = %s", (user_id,))
        db.commit()
        db.close()

        log_activity(user_id, session.get('name'), 'settings_reset',
                    'user_settings', user_id, 'Reset to defaults')

        return jsonify({
            'success': True,
            'message': 'Settings reset to defaults',
            'settings': get_default_user_settings()
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== APPLICATION SETTINGS API (Admin Only) =====================

@settings_bp.route('/api/settings/app', methods=['GET'])
@login_required
def get_app_settings():
    """Get all application settings"""
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Get all app settings
        cursor.execute("""
            SELECT setting_key, setting_value, setting_type, category, description, is_editable
            FROM app_settings
            ORDER BY category, setting_key
        """)

        settings_list = cursor.fetchall()
        db.close()

        # Group by category
        settings_by_category = {}
        for setting in settings_list:
            category = setting['category']
            if category not in settings_by_category:
                settings_by_category[category] = []
            settings_by_category[category].append(setting)

        return jsonify({
            'success': True,
            'settings': settings_by_category,
            'is_admin': session.get('role') == 'admin'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/app', methods=['POST'])
@admin_required
def update_app_settings():
    """Update application settings (Admin only)"""
    try:
        data = request.get_json() or {}

        if not data:
            return jsonify({'error': 'No settings provided'}), 400

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        updated_count = 0

        for key, value in data.items():
            # Check if setting exists and is editable
            cursor.execute("""
                SELECT id, is_editable FROM app_settings WHERE setting_key = %s
            """, (key,))

            setting = cursor.fetchone()
            if not setting:
                continue

            if not setting['is_editable']:
                continue

            # Update the setting
            cursor.execute("""
                UPDATE app_settings
                SET setting_value = %s, updated_by = %s, updated_at = NOW()
                WHERE setting_key = %s
            """, (str(value), session.get('user_id'), key))

            updated_count += 1

        db.commit()
        db.close()

        log_activity(session.get('user_id'), session.get('name'),
                    'app_settings_update', 'app_settings', None,
                    f"Updated {updated_count} application settings")

        return jsonify({
            'success': True,
            'message': f'Updated {updated_count} settings',
            'updated_count': updated_count
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/app/<key>', methods=['GET'])
@login_required
def get_app_setting(key):
    """Get a specific application setting"""
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT setting_key, setting_value, setting_type, description
            FROM app_settings WHERE setting_key = %s
        """, (key,))

        setting = cursor.fetchone()
        db.close()

        if not setting:
            return jsonify({'error': 'Setting not found'}), 404

        return jsonify({
            'success': True,
            'setting': setting
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== ACTIVITY LOGS API =====================

@settings_bp.route('/api/settings/activity-logs', methods=['GET'])
@admin_required
def get_activity_logs():
    """Get activity logs (Admin only)"""
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 50, type=int)
        action_filter = request.args.get('action', '')
        user_filter = request.args.get('user_id', '', type=str)
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')

        per_page = min(per_page, 100)  # Max 100 per page
        offset = (page - 1) * per_page

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Build query with filters
        query = "SELECT * FROM activity_logs WHERE 1=1"
        count_query = "SELECT COUNT(*) as total FROM activity_logs WHERE 1=1"
        params = []

        if action_filter:
            query += " AND action LIKE %s"
            count_query += " AND action LIKE %s"
            params.append(f"%{action_filter}%")

        if user_filter:
            query += " AND user_id = %s"
            count_query += " AND user_id = %s"
            params.append(user_filter)

        if date_from:
            query += " AND created_at >= %s"
            count_query += " AND created_at >= %s"
            params.append(date_from)

        if date_to:
            query += " AND created_at <= %s"
            count_query += " AND created_at <= %s"
            params.append(date_to + ' 23:59:59')

        # Get total count
        cursor.execute(count_query, params)
        total = cursor.fetchone()['total']

        # Get paginated logs
        query += " ORDER BY created_at DESC LIMIT %s OFFSET %s"
        params.extend([per_page, offset])

        cursor.execute(query, params)
        logs = cursor.fetchall()
        db.close()

        # Format timestamps
        for log in logs:
            if log['created_at']:
                log['created_at'] = log['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({
            'success': True,
            'logs': logs,
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total,
                'pages': (total + per_page - 1) // per_page
            }
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/activity-logs/clear', methods=['POST'])
@admin_required
def clear_activity_logs():
    """Clear old activity logs (Admin only)"""
    try:
        data = request.get_json() or {}
        days = data.get('days', 90)  # Default: clear logs older than 90 days

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor()
        cutoff_date = datetime.now() - timedelta(days=days)

        cursor.execute("""
            DELETE FROM activity_logs WHERE created_at < %s
        """, (cutoff_date,))

        deleted_count = cursor.rowcount
        db.commit()
        db.close()

        log_activity(session.get('user_id'), session.get('name'),
                    'logs_cleared', 'activity_logs', None,
                    f"Cleared {deleted_count} logs older than {days} days")

        return jsonify({
            'success': True,
            'message': f'Cleared {deleted_count} logs older than {days} days',
            'deleted_count': deleted_count
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== SYSTEM INFO API =====================

@settings_bp.route('/api/settings/system-info', methods=['GET'])
@admin_required
def get_system_info():
    """Get system information (Admin only)"""
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Get database statistics
        cursor.execute("SELECT COUNT(*) as total_users FROM users")
        total_users = cursor.fetchone()['total_users']

        cursor.execute("SELECT COUNT(*) as active_users FROM users WHERE is_active = 1")
        active_users = cursor.fetchone()['active_users']

        cursor.execute("SELECT COUNT(*) as pending_users FROM users WHERE approval_status = 'pending'")
        pending_users = cursor.fetchone()['pending_users']

        # Get store order counts
        from sync_and_bulk_routes import STORES_CONFIG
        store_stats = {}
        total_orders = 0

        for store in STORES_CONFIG.keys():
            try:
                cursor.execute(f"SELECT COUNT(*) as count FROM `{store}`")
                count = cursor.fetchone()['count']
                store_stats[store] = count
                total_orders += count
            except:
                store_stats[store] = 0

        # Get activity log count
        cursor.execute("SELECT COUNT(*) as log_count FROM activity_logs")
        log_count = cursor.fetchone()['log_count']

        db.close()

        # System environment info
        system_info = {
            'app_version': '2.0.0',
            'python_version': f"{__import__('sys').version_info.major}.{__import__('sys').version_info.minor}.{__import__('sys').version_info.micro}",
            'flask_version': current_app.name,
            'database': {
                'host': os.getenv('DB_HOST', 'localhost'),
                'name': os.getenv('DB_NAME', 'o2d_offline_test_1'),
                'pool_size': 32
            },
            'users': {
                'total': total_users,
                'active': active_users,
                'pending': pending_users
            },
            'orders': {
                'total': total_orders,
                'by_store': store_stats
            },
            'activity_logs': log_count,
            'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }

        return jsonify({
            'success': True,
            'system_info': system_info
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== DATABASE MANAGEMENT API (Admin Only) =====================

@settings_bp.route('/api/settings/db/optimize', methods=['POST'])
@admin_required
def optimize_database():
    """Optimize database tables (Admin only)"""
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor()

        from sync_and_bulk_routes import STORES_CONFIG
        tables = list(STORES_CONFIG.keys()) + ['users', 'user_settings', 'app_settings', 'activity_logs']

        optimized = []
        for table in tables:
            try:
                cursor.execute(f"OPTIMIZE TABLE `{table}`")
                optimized.append(table)
            except Exception as e:
                print(f"Error optimizing {table}: {e}")

        db.close()

        log_activity(session.get('user_id'), session.get('name'),
                    'db_optimize', 'database', None,
                    f"Optimized {len(optimized)} tables")

        return jsonify({
            'success': True,
            'message': f'Optimized {len(optimized)} tables',
            'tables': optimized
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/db/backup-info', methods=['GET'])
@admin_required
def get_backup_info():
    """Get database backup information (Admin only)"""
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Get table sizes
        cursor.execute("""
            SELECT
                table_name,
                ROUND(data_length / 1024 / 1024, 2) as data_size_mb,
                ROUND(index_length / 1024 / 1024, 2) as index_size_mb,
                table_rows
            FROM information_schema.tables
            WHERE table_schema = DATABASE()
            ORDER BY data_length DESC
        """)

        tables = cursor.fetchall()
        db.close()

        total_size = sum(t['data_size_mb'] or 0 for t in tables)

        return jsonify({
            'success': True,
            'backup_info': {
                'tables': tables,
                'total_size_mb': round(total_size, 2),
                'table_count': len(tables)
            }
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== STORE CONFIGURATION API =====================

@settings_bp.route('/api/settings/stores', methods=['GET'])
@login_required
def get_store_configs():
    """Get store configurations"""
    try:
        from sync_and_bulk_routes import STORES_CONFIG

        stores = []
        for store_name, config in STORES_CONFIG.items():
            stores.append({
                'name': store_name,
                'display_name': store_name.replace('_', ' ').title(),
                'sheet_id': config.get('sheet_id', ''),
                'configured': bool(config.get('sheet_id'))
            })

        return jsonify({
            'success': True,
            'stores': stores
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== EXPORT/IMPORT SETTINGS =====================

@settings_bp.route('/api/settings/export', methods=['GET'])
@login_required
def export_user_settings():
    """Export user settings as JSON"""
    try:
        user_id = session.get('user_id')

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT * FROM user_settings WHERE user_id = %s", (user_id,))
        settings = cursor.fetchone()
        db.close()

        if not settings:
            settings = get_default_user_settings()
        else:
            # Remove internal fields
            for field in ['id', 'user_id', 'created_at', 'updated_at']:
                if field in settings:
                    del settings[field]

        return jsonify({
            'success': True,
            'settings': settings,
            'exported_at': datetime.now().isoformat()
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@settings_bp.route('/api/settings/import', methods=['POST'])
@login_required
def import_user_settings():
    """Import user settings from JSON"""
    try:
        data = request.get_json() or {}
        settings = data.get('settings', {})

        if not settings:
            return jsonify({'error': 'No settings provided'}), 400

        # Use the update endpoint logic
        user_id = session.get('user_id')

        db = get_db()
        if not db:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = db.cursor(dictionary=True)

        # Check if settings exist
        cursor.execute("SELECT id FROM user_settings WHERE user_id = %s", (user_id,))
        existing = cursor.fetchone()

        allowed_fields = [
            'theme', 'sidebar_collapsed', 'items_per_page', 'date_format',
            'time_format', 'timezone', 'email_notifications', 'order_alerts',
            'sync_alerts', 'daily_digest', 'default_dashboard_view',
            'default_date_range', 'show_revenue', 'show_trends',
            'default_order_sort', 'auto_refresh', 'auto_refresh_interval',
            'default_export_format', 'include_headers'
        ]

        filtered_data = {k: v for k, v in settings.items() if k in allowed_fields}

        if existing:
            set_clause = ', '.join([f"{k} = %s" for k in filtered_data.keys()])
            values = list(filtered_data.values()) + [user_id]
            cursor.execute(f"UPDATE user_settings SET {set_clause}, updated_at = NOW() WHERE user_id = %s", values)
        else:
            filtered_data['user_id'] = user_id
            columns = ', '.join(filtered_data.keys())
            placeholders = ', '.join(['%s'] * len(filtered_data))
            cursor.execute(f"INSERT INTO user_settings ({columns}) VALUES ({placeholders})", list(filtered_data.values()))

        db.commit()
        db.close()

        log_activity(user_id, session.get('name'), 'settings_import',
                    'user_settings', user_id, f"Imported {len(filtered_data)} settings")

        return jsonify({
            'success': True,
            'message': f'Imported {len(filtered_data)} settings'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===================== HELPER FUNCTIONS =====================

def get_default_user_settings():
    """Return default user settings"""
    return {
        'theme': 'light',
        'sidebar_collapsed': False,
        'items_per_page': 50,
        'date_format': 'YYYY-MM-DD',
        'time_format': '24h',
        'timezone': 'Asia/Kolkata',
        'email_notifications': True,
        'order_alerts': True,
        'sync_alerts': False,
        'daily_digest': False,
        'default_dashboard_view': 'overview',
        'default_date_range': 30,
        'show_revenue': True,
        'show_trends': True,
        'default_order_sort': 'date_desc',
        'auto_refresh': False,
        'auto_refresh_interval': 60,
        'default_export_format': 'csv',
        'include_headers': True
    }


def init_settings_tables():
    """Initialize settings tables if they don't exist"""
    try:
        db = get_db()
        if not db:
            print("[SETTINGS] Could not connect to database")
            return False

        cursor = db.cursor()

        # Check if tables exist
        cursor.execute("""
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = DATABASE()
            AND table_name IN ('user_settings', 'app_settings', 'activity_logs')
        """)

        result = cursor.fetchone()
        existing_tables = result[0] if result else 0

        if existing_tables < 3:
            print("[SETTINGS] Some settings tables missing. Please run the migration script.")
            print("[SETTINGS] Migration file: migrations/create_settings_tables.sql")

        db.close()
        return existing_tables == 3

    except Exception as e:
        print(f"[SETTINGS] Error checking tables: {e}")
        return False


# Export for use in main app
__all__ = ['settings_bp', 'log_activity', 'init_settings_tables']
