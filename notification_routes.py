# notification_routes.py - Universal Notification System for KALKI O2D
from flask import Blueprint, request, jsonify, session, current_app
from datetime import datetime, timedelta
from functools import wraps
import threading
import time

# Create blueprint
notification_bp = Blueprint('notification', __name__, url_prefix='')

# ===================== NOTIFICATION CACHE =====================
# Caches /api/notifications response per user for NOTIF_CACHE_TTL seconds.
# This prevents pool exhaustion when multiple tabs poll simultaneously.
_notif_cache = {}
_notif_cache_lock = threading.Lock()
NOTIF_CACHE_TTL = 30  # seconds

def _get_cached(user_id):
    with _notif_cache_lock:
        entry = _notif_cache.get(user_id)
        if entry and (time.time() - entry['ts']) < NOTIF_CACHE_TTL:
            return entry['data']
    return None

def _set_cached(user_id, data):
    with _notif_cache_lock:
        _notif_cache[user_id] = {'ts': time.time(), 'data': data}

def _invalidate_cache(user_id):
    with _notif_cache_lock:
        _notif_cache.pop(user_id, None)


def get_db():
    """Get database connection from shared pool"""
    return current_app.config['get_db']()


def login_required(f):
    """Decorator to require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Login required'}), 401
        return f(*args, **kwargs)
    return decorated_function


# ===================== NOTIFICATION HELPER FUNCTIONS =====================

def create_notification(user_id, notification_type, title, message, link=None,
                       icon='bell', icon_color='#667eea', related_ticket_id=None,
                       related_user_id=None, expires_days=30):
    """Create a new notification for a user"""
    db = None
    try:
        db = get_db()
        if not db:
            return None
        cursor = db.cursor()

        expires_at = datetime.now() + timedelta(days=expires_days) if expires_days else None

        cursor.execute("""
            INSERT INTO user_notifications
            (user_id, type, title, message, link, icon, icon_color,
             related_ticket_id, related_user_id, expires_at, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (user_id, notification_type, title, message, link, icon, icon_color,
              related_ticket_id, related_user_id, expires_at, datetime.now()))

        notification_id = cursor.lastrowid
        db.commit()
        cursor.close()
        return notification_id
    except Exception as e:
        print(f"[NOTIFICATION ERROR] Create notification: {e}")
        return None
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


def create_bulk_notifications(user_ids, notification_type, title, message, link=None,
                             icon='bell', icon_color='#667eea', related_ticket_id=None):
    """Create notifications for multiple users at once"""
    db = None
    try:
        db = get_db()
        if not db:
            return False
        cursor = db.cursor()

        expires_at = datetime.now() + timedelta(days=30)
        now = datetime.now()

        values = [(uid, notification_type, title, message, link, icon, icon_color,
                   related_ticket_id, expires_at, now) for uid in user_ids]

        cursor.executemany("""
            INSERT INTO user_notifications
            (user_id, type, title, message, link, icon, icon_color,
             related_ticket_id, expires_at, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, values)

        db.commit()
        cursor.close()
        return True
    except Exception as e:
        print(f"[NOTIFICATION ERROR] Bulk create: {e}")
        return False
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


def get_time_ago(date_str):
    """Convert datetime string to 'time ago' format"""
    try:
        dt = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
        now = datetime.now()
        diff = now - dt

        seconds = diff.total_seconds()

        if seconds < 60:
            return 'Just now'
        elif seconds < 3600:
            minutes = int(seconds / 60)
            return f'{minutes}m ago'
        elif seconds < 86400:
            hours = int(seconds / 3600)
            return f'{hours}h ago'
        elif seconds < 604800:
            days = int(seconds / 86400)
            return f'{days}d ago'
        else:
            return dt.strftime('%b %d')
    except:
        return ''


# ===================== API ROUTES =====================

@notification_bp.route('/api/notifications', methods=['GET'])
def get_notifications():
    """Get all notifications for current user"""
    # Return empty data silently when not authenticated (avoids 401 log spam from expired sessions)
    if 'user_id' not in session:
        return jsonify({'success': True, 'notifications': [], 'unread_count': 0,
                        'pending_approvals': 0, 'total_count': 0})
    user_id = session.get('user_id')
    user_role = session.get('role')

    # Return cached response if fresh (avoids pool exhaustion from rapid polling)
    cached = _get_cached(user_id)
    if cached:
        return jsonify(cached)

    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor(dictionary=True)

        # Single query: fetch notifications + compute unread count in one shot
        cursor.execute("""
            SELECT *,
                   SUM(CASE WHEN is_read = FALSE THEN 1 ELSE 0 END)
                       OVER () AS _total_unread
            FROM user_notifications
            WHERE user_id = %s
            AND (expires_at IS NULL OR expires_at > NOW())
            ORDER BY created_at DESC
            LIMIT 50
        """, (user_id,))
        notifications = cursor.fetchall()

        # Extract unread count from window function (0 if no rows)
        unread_count = int(notifications[0]['_total_unread']) if notifications else 0

        # Format dates and strip internal column
        for n in notifications:
            n.pop('_total_unread', None)
            if n['created_at']:
                n['created_at'] = n['created_at'].strftime('%Y-%m-%d %H:%M:%S')
                n['time_ago'] = get_time_ago(n['created_at'])
            if n['read_at']:
                n['read_at'] = n['read_at'].strftime('%Y-%m-%d %H:%M:%S')

        # For admin: get pending approvals count
        pending_approvals = 0
        if user_role == 'admin':
            cursor.execute("""
                SELECT COUNT(*) as count FROM users
                WHERE approval_status = 'pending' AND is_active = 1
            """)
            pending_approvals = cursor.fetchone()['count']

        cursor.close()

        response_data = {
            'success': True,
            'notifications': notifications,
            'unread_count': unread_count,
            'pending_approvals': pending_approvals,
            'total_count': len(notifications)
        }
        _set_cached(user_id, response_data)
        return jsonify(response_data)

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Get notifications: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@notification_bp.route('/api/notifications/unread-count', methods=['GET'])
@login_required
def get_unread_count():
    """Get unread notification count for badge"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor(dictionary=True)

        user_id = session.get('user_id')
        user_role = session.get('role')

        # Get unread notifications count
        cursor.execute("""
            SELECT COUNT(*) as count FROM user_notifications
            WHERE user_id = %s AND is_read = FALSE
            AND (expires_at IS NULL OR expires_at > NOW())
        """, (user_id,))
        unread_count = cursor.fetchone()['count']

        # For admin: add pending approvals
        pending_approvals = 0
        if user_role == 'admin':
            cursor.execute("""
                SELECT COUNT(*) as count FROM users
                WHERE approval_status = 'pending' AND is_active = 1
            """)
            pending_approvals = cursor.fetchone()['count']

        cursor.close()

        return jsonify({
            'success': True,
            'unread_count': unread_count,
            'pending_approvals': pending_approvals,
            'total_badge_count': unread_count + pending_approvals
        })

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Get unread count: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@notification_bp.route('/api/notifications/<int:notification_id>/read', methods=['PUT'])
@login_required
def mark_as_read(notification_id):
    """Mark a notification as read"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor()

        user_id = session.get('user_id')

        cursor.execute("""
            UPDATE user_notifications
            SET is_read = TRUE, read_at = %s
            WHERE id = %s AND user_id = %s
        """, (datetime.now(), notification_id, user_id))

        db.commit()
        cursor.close()
        _invalidate_cache(user_id)

        return jsonify({'success': True, 'message': 'Notification marked as read'})

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Mark as read: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@notification_bp.route('/api/notifications/mark-all-read', methods=['PUT'])
@login_required
def mark_all_as_read():
    """Mark all notifications as read"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor()

        user_id = session.get('user_id')

        cursor.execute("""
            UPDATE user_notifications
            SET is_read = TRUE, read_at = %s
            WHERE user_id = %s AND is_read = FALSE
        """, (datetime.now(), user_id))

        db.commit()
        cursor.close()
        _invalidate_cache(user_id)

        return jsonify({'success': True, 'message': 'All notifications marked as read'})

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Mark all as read: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@notification_bp.route('/api/notifications/<int:notification_id>', methods=['DELETE'])
@login_required
def delete_notification(notification_id):
    """Delete a notification"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor()

        user_id = session.get('user_id')

        cursor.execute("""
            DELETE FROM user_notifications
            WHERE id = %s AND user_id = %s
        """, (notification_id, user_id))

        db.commit()
        cursor.close()
        _invalidate_cache(user_id)

        return jsonify({'success': True, 'message': 'Notification deleted'})

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Delete notification: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


@notification_bp.route('/api/notifications/clear-all', methods=['DELETE'])
@login_required
def clear_all_notifications():
    """Clear all notifications for current user"""
    db = None
    try:
        db = get_db()
        if not db:
            return jsonify({'error': 'Database unavailable'}), 503
        cursor = db.cursor()

        user_id = session.get('user_id')

        cursor.execute("""
            DELETE FROM user_notifications
            WHERE user_id = %s
        """, (user_id,))

        db.commit()
        cursor.close()
        _invalidate_cache(user_id)

        return jsonify({'success': True, 'message': 'All notifications cleared'})

    except Exception as e:
        print(f"[NOTIFICATION ERROR] Clear all: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass
