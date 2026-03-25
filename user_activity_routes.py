# user_activity_routes.py - User Activity Management for KALKI O2D
# Tracks all user actions, sessions, and provides advanced analytics

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, current_app, Response
from datetime import datetime, timedelta
from functools import wraps
import json
import csv
import io
import hashlib

user_activity_bp = Blueprint('user_activity', __name__)


def get_db():
    return current_app.config['get_db']()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            return redirect(url_for('auth.login'))
        if session.get('role') != 'admin':
            if request.is_json:
                return jsonify({'error': 'Admin access required'}), 403
            return redirect('/order-management')
        return f(*args, **kwargs)
    return decorated


# ===================== TABLE INIT =====================

def init_activity_tables():
    """Create user_sessions table and enhance activity_logs if needed"""
    db = get_db()
    if not db:
        print("[ACTIVITY] DB connection failed during table init")
        return False
    try:
        cursor = db.cursor()

        # user_sessions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_sessions (
                id INT AUTO_INCREMENT PRIMARY KEY,
                session_key VARCHAR(64) NOT NULL,
                user_id INT NOT NULL,
                user_name VARCHAR(100),
                role VARCHAR(50),
                store VARCHAR(50),
                login_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                logout_time DATETIME NULL,
                last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                ip_address VARCHAR(45),
                user_agent VARCHAR(500),
                is_active BOOLEAN DEFAULT TRUE,
                INDEX idx_user_id (user_id),
                INDEX idx_session_key (session_key),
                INDEX idx_is_active (is_active),
                INDEX idx_login_time (login_time)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)

        # Add extra columns to activity_logs if missing
        extra_cols = [
            ("session_key", "VARCHAR(64) NULL"),
            ("store", "VARCHAR(50) NULL"),
            ("role", "VARCHAR(50) NULL"),
            ("request_url", "VARCHAR(500) NULL"),
            ("request_method", "VARCHAR(10) NULL"),
            ("duration_ms", "INT NULL"),
        ]
        for col_name, col_def in extra_cols:
            try:
                cursor.execute(f"ALTER TABLE activity_logs ADD COLUMN {col_name} {col_def}")
            except Exception:
                pass  # Column already exists

        db.commit()
        print("[ACTIVITY] Tables ready")
        return True
    except Exception as e:
        print(f"[ACTIVITY] Table init error: {e}")
        return False
    finally:
        db.close()


# ===================== HELPERS =====================

def _get_session_key():
    """Generate a stable key from the Flask session id + user_id"""
    uid = session.get('user_id', '')
    raw = f"{uid}:{request.remote_addr}:{session.get('name', '')}"
    return hashlib.sha256(raw.encode()).hexdigest()[:64]


def record_session_login(user_id, user_name, role, store, ip, user_agent):
    """Called when user logs in — creates a new session record"""
    db = get_db()
    if not db:
        return
    try:
        key = hashlib.sha256(f"{user_id}:{ip}:{datetime.now().isoformat()}".encode()).hexdigest()[:64]
        cursor = db.cursor()
        # Mark any previous active sessions for this user as closed
        cursor.execute("""
            UPDATE user_sessions
            SET is_active = FALSE, logout_time = NOW()
            WHERE user_id = %s AND is_active = TRUE
        """, (user_id,))
        cursor.execute("""
            INSERT INTO user_sessions (session_key, user_id, user_name, role, store, ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (key, user_id, user_name, role, store, ip, user_agent[:500] if user_agent else ''))
        db.commit()
        # Store the key in Flask session so we can look it up later
        session['_act_session_key'] = key
    except Exception as e:
        print(f"[ACTIVITY] record_session_login error: {e}")
    finally:
        db.close()


def record_session_logout(user_id):
    """Called when user logs out"""
    db = get_db()
    if not db:
        return
    try:
        cursor = db.cursor()
        cursor.execute("""
            UPDATE user_sessions
            SET is_active = FALSE, logout_time = NOW()
            WHERE user_id = %s AND is_active = TRUE
        """, (user_id,))
        db.commit()
    except Exception as e:
        print(f"[ACTIVITY] record_session_logout error: {e}")
    finally:
        db.close()


def heartbeat_session(user_id):
    """Update last_seen for the active session"""
    db = get_db()
    if not db:
        return
    try:
        cursor = db.cursor()
        cursor.execute("""
            UPDATE user_sessions SET last_seen = NOW()
            WHERE user_id = %s AND is_active = TRUE
            ORDER BY login_time DESC LIMIT 1
        """, (user_id,))
        db.commit()
    except Exception:
        pass
    finally:
        db.close()


# ===================== HEARTBEAT API =====================

@user_activity_bp.route('/api/activity/heartbeat', methods=['POST'])
@login_required
def heartbeat():
    """Frontend pings this every 60s to mark user as online"""
    heartbeat_session(session['user_id'])
    return jsonify({'ok': True})


# ===================== MAIN PAGE =====================

@user_activity_bp.route('/activity')
@admin_required
def activity_page():
    return render_template('user_activity.html',
                           user_role=session.get('role'),
                           user_name=session.get('name'))


# ===================== OVERVIEW STATS =====================

@user_activity_bp.route('/api/activity/overview')
@admin_required
def activity_overview():
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        today = datetime.now().date()
        week_start = today - timedelta(days=today.weekday())

        # Total actions today
        cursor.execute("SELECT COUNT(*) AS cnt FROM activity_logs WHERE DATE(created_at) = %s", (today,))
        actions_today = cursor.fetchone()['cnt']

        # Total actions this week
        cursor.execute("SELECT COUNT(*) AS cnt FROM activity_logs WHERE created_at >= %s", (week_start,))
        actions_week = cursor.fetchone()['cnt']

        # Active users right now (last_seen within 5 minutes)
        cursor.execute("""
            SELECT COUNT(DISTINCT user_id) AS cnt FROM user_sessions
            WHERE is_active = TRUE AND last_seen >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)
        """)
        active_now = cursor.fetchone()['cnt']

        # Total users
        cursor.execute("SELECT COUNT(*) AS cnt FROM users WHERE is_active = 1")
        total_users = cursor.fetchone()['cnt']

        # Most active user today
        cursor.execute("""
            SELECT user_name, COUNT(*) AS cnt FROM activity_logs
            WHERE DATE(created_at) = %s
            GROUP BY user_name ORDER BY cnt DESC LIMIT 1
        """, (today,))
        top_row = cursor.fetchone()
        most_active = top_row['user_name'] if top_row else '—'
        most_active_count = top_row['cnt'] if top_row else 0

        # Peak hour today
        cursor.execute("""
            SELECT HOUR(created_at) AS hr, COUNT(*) AS cnt FROM activity_logs
            WHERE DATE(created_at) = %s
            GROUP BY hr ORDER BY cnt DESC LIMIT 1
        """, (today,))
        peak_row = cursor.fetchone()
        peak_hour = f"{peak_row['hr']:02d}:00" if peak_row else '—'

        # New logins today
        cursor.execute("""
            SELECT COUNT(*) AS cnt FROM user_sessions WHERE DATE(login_time) = %s
        """, (today,))
        logins_today = cursor.fetchone()['cnt']

        # Actions last 7 days trend
        cursor.execute("""
            SELECT DATE(created_at) AS day, COUNT(*) AS cnt
            FROM activity_logs
            WHERE created_at >= %s
            GROUP BY day ORDER BY day
        """, (week_start,))
        trend = [{'day': str(r['day']), 'count': r['cnt']} for r in cursor.fetchall()]

        return jsonify({
            'actions_today': actions_today,
            'actions_week': actions_week,
            'active_now': active_now,
            'total_users': total_users,
            'most_active': most_active,
            'most_active_count': most_active_count,
            'peak_hour': peak_hour,
            'logins_today': logins_today,
            'trend': trend,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== LIVE FEED =====================

@user_activity_bp.route('/api/activity/feed')
@admin_required
def activity_feed():
    """Latest N activity log entries for the live feed"""
    since_id = request.args.get('since_id', 0, type=int)
    limit = min(request.args.get('limit', 30, type=int), 100)

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        if since_id:
            cursor.execute("""
                SELECT id, user_name, role, store, action, entity_type, entity_id,
                       details, ip_address, created_at
                FROM activity_logs WHERE id > %s
                ORDER BY id DESC LIMIT %s
            """, (since_id, limit))
        else:
            cursor.execute("""
                SELECT id, user_name, role, store, action, entity_type, entity_id,
                       details, ip_address, created_at
                FROM activity_logs
                ORDER BY id DESC LIMIT %s
            """, (limit,))

        rows = cursor.fetchall()
        for r in rows:
            if r['created_at']:
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M:%S')
        return jsonify({'logs': rows})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== ADVANCED LOGS =====================

@user_activity_bp.route('/api/activity/logs')
@admin_required
def activity_logs():
    page = request.args.get('page', 1, type=int)
    per_page = min(request.args.get('per_page', 50, type=int), 200)
    offset = (page - 1) * per_page

    # Filters
    search     = request.args.get('search', '').strip()
    user_id    = request.args.get('user_id', '').strip()
    role       = request.args.get('role', '').strip()
    store      = request.args.get('store', '').strip()
    action     = request.args.get('action', '').strip()
    date_from  = request.args.get('date_from', '').strip()
    date_to    = request.args.get('date_to', '').strip()

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)

        base = "FROM activity_logs WHERE 1=1"
        params = []

        if search:
            base += " AND (user_name LIKE %s OR action LIKE %s OR details LIKE %s OR entity_type LIKE %s)"
            params += [f"%{search}%"] * 4
        if user_id:
            base += " AND user_id = %s"
            params.append(user_id)
        if role:
            base += " AND role = %s"
            params.append(role)
        if store:
            base += " AND store = %s"
            params.append(store)
        if action:
            base += " AND action LIKE %s"
            params.append(f"%{action}%")
        if date_from:
            base += " AND created_at >= %s"
            params.append(date_from)
        if date_to:
            base += " AND created_at <= %s"
            params.append(date_to + ' 23:59:59')

        cursor.execute(f"SELECT COUNT(*) AS total {base}", params)
        total = cursor.fetchone()['total']

        cursor.execute(
            f"SELECT id, user_id, user_name, role, store, action, entity_type, entity_id, "
            f"details, ip_address, user_agent, created_at {base} "
            f"ORDER BY created_at DESC LIMIT %s OFFSET %s",
            params + [per_page, offset]
        )
        rows = cursor.fetchall()
        for r in rows:
            if r['created_at']:
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            # Trim user_agent for display
            if r.get('user_agent'):
                r['user_agent'] = r['user_agent'][:120]

        return jsonify({
            'logs': rows,
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total,
                'pages': max(1, (total + per_page - 1) // per_page)
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== PER-USER ACTIVITY =====================

@user_activity_bp.route('/api/activity/user/<int:uid>')
@admin_required
def user_activity_detail(uid):
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)

        # User info
        cursor.execute("SELECT id, name, email, role, store, last_login, is_active FROM users WHERE id = %s", (uid,))
        user = cursor.fetchone()
        if not user:
            return jsonify({'error': 'User not found'}), 404
        if user['last_login']:
            user['last_login'] = user['last_login'].strftime('%Y-%m-%d %H:%M:%S')

        # Action summary (last 30 days)
        cursor.execute("""
            SELECT action, COUNT(*) AS cnt FROM activity_logs
            WHERE user_id = %s AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
            GROUP BY action ORDER BY cnt DESC LIMIT 15
        """, (uid,))
        action_summary = cursor.fetchall()

        # Daily activity (last 30 days)
        cursor.execute("""
            SELECT DATE(created_at) AS day, COUNT(*) AS cnt FROM activity_logs
            WHERE user_id = %s AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
            GROUP BY day ORDER BY day
        """, (uid,))
        daily = [{'day': str(r['day']), 'count': r['cnt']} for r in cursor.fetchall()]

        # Recent sessions
        cursor.execute("""
            SELECT id, login_time, logout_time, last_seen, ip_address, is_active,
                   TIMESTAMPDIFF(MINUTE, login_time, IFNULL(logout_time, NOW())) AS duration_min
            FROM user_sessions WHERE user_id = %s
            ORDER BY login_time DESC LIMIT 20
        """, (uid,))
        sessions = cursor.fetchall()
        for s in sessions:
            if s['login_time']:
                s['login_time'] = s['login_time'].strftime('%Y-%m-%d %H:%M:%S')
            if s['logout_time']:
                s['logout_time'] = s['logout_time'].strftime('%Y-%m-%d %H:%M:%S')
            if s['last_seen']:
                s['last_seen'] = s['last_seen'].strftime('%Y-%m-%d %H:%M:%S')

        # Recent logs
        cursor.execute("""
            SELECT id, action, entity_type, entity_id, details, ip_address, created_at
            FROM activity_logs WHERE user_id = %s
            ORDER BY created_at DESC LIMIT 50
        """, (uid,))
        recent_logs = cursor.fetchall()
        for r in recent_logs:
            if r['created_at']:
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({
            'user': user,
            'action_summary': action_summary,
            'daily_activity': daily,
            'sessions': sessions,
            'recent_logs': recent_logs,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== ACTIVE USERS =====================

@user_activity_bp.route('/api/activity/active-users')
@admin_required
def active_users():
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        # Users seen in last 5 minutes = online now
        cursor.execute("""
            SELECT s.user_id, s.user_name, s.role, s.store,
                   s.ip_address, s.login_time, s.last_seen,
                   TIMESTAMPDIFF(MINUTE, s.login_time, NOW()) AS session_minutes,
                   TIMESTAMPDIFF(SECOND, s.last_seen, NOW()) AS seconds_ago
            FROM user_sessions s
            WHERE s.is_active = TRUE
              AND s.last_seen >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)
            ORDER BY s.last_seen DESC
        """)
        online = cursor.fetchall()
        for u in online:
            if u['login_time']:
                u['login_time'] = u['login_time'].strftime('%Y-%m-%d %H:%M:%S')
            if u['last_seen']:
                u['last_seen'] = u['last_seen'].strftime('%Y-%m-%d %H:%M:%S')

        # Users seen 5–30 minutes ago = recently active
        cursor.execute("""
            SELECT s.user_id, s.user_name, s.role, s.store,
                   s.last_seen,
                   TIMESTAMPDIFF(MINUTE, s.last_seen, NOW()) AS minutes_ago
            FROM user_sessions s
            WHERE s.is_active = TRUE
              AND s.last_seen >= DATE_SUB(NOW(), INTERVAL 30 MINUTE)
              AND s.last_seen < DATE_SUB(NOW(), INTERVAL 5 MINUTE)
            ORDER BY s.last_seen DESC
        """)
        recent = cursor.fetchall()
        for u in recent:
            if u['last_seen']:
                u['last_seen'] = u['last_seen'].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({'online': online, 'recently_active': recent})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== SESSIONS LIST =====================

@user_activity_bp.route('/api/activity/sessions')
@admin_required
def sessions_list():
    page = request.args.get('page', 1, type=int)
    per_page = min(request.args.get('per_page', 50, type=int), 200)
    offset = (page - 1) * per_page
    user_id = request.args.get('user_id', '').strip()
    date_from = request.args.get('date_from', '').strip()
    date_to = request.args.get('date_to', '').strip()

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        base = "FROM user_sessions WHERE 1=1"
        params = []
        if user_id:
            base += " AND user_id = %s"
            params.append(user_id)
        if date_from:
            base += " AND login_time >= %s"
            params.append(date_from)
        if date_to:
            base += " AND login_time <= %s"
            params.append(date_to + ' 23:59:59')

        cursor.execute(f"SELECT COUNT(*) AS total {base}", params)
        total = cursor.fetchone()['total']

        cursor.execute(
            f"SELECT id, user_id, user_name, role, store, login_time, logout_time, last_seen, "
            f"ip_address, is_active, "
            f"TIMESTAMPDIFF(MINUTE, login_time, IFNULL(logout_time, NOW())) AS duration_min "
            f"{base} ORDER BY login_time DESC LIMIT %s OFFSET %s",
            params + [per_page, offset]
        )
        rows = cursor.fetchall()
        for r in rows:
            for col in ['login_time', 'logout_time', 'last_seen']:
                if r.get(col):
                    r[col] = r[col].strftime('%Y-%m-%d %H:%M:%S')

        return jsonify({
            'sessions': rows,
            'pagination': {
                'page': page, 'per_page': per_page,
                'total': total,
                'pages': max(1, (total + per_page - 1) // per_page)
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== HEATMAP =====================

@user_activity_bp.route('/api/activity/heatmap')
@admin_required
def activity_heatmap():
    """Returns activity count by day-of-week (0=Mon) and hour (0–23) for last 30 days"""
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT WEEKDAY(created_at) AS dow,
                   HOUR(created_at) AS hr,
                   COUNT(*) AS cnt
            FROM activity_logs
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
            GROUP BY dow, hr
        """)
        rows = cursor.fetchall()
        # Build 7x24 matrix
        matrix = [[0] * 24 for _ in range(7)]
        for r in rows:
            matrix[r['dow']][r['hr']] = r['cnt']
        days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        return jsonify({'matrix': matrix, 'days': days})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== CHARTS =====================

@user_activity_bp.route('/api/activity/hourly')
@admin_required
def hourly_activity():
    """Actions per hour for the last 24 hours"""
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT HOUR(created_at) AS hr, COUNT(*) AS cnt
            FROM activity_logs
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
            GROUP BY hr ORDER BY hr
        """)
        rows = cursor.fetchall()
        # Fill all 24 hours
        counts = {r['hr']: r['cnt'] for r in rows}
        labels = [f"{h:02d}:00" for h in range(24)]
        data = [counts.get(h, 0) for h in range(24)]
        return jsonify({'labels': labels, 'data': data})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


@user_activity_bp.route('/api/activity/top-actions')
@admin_required
def top_actions():
    """Top action types in last 7 days"""
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT action, COUNT(*) AS cnt FROM activity_logs
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)
            GROUP BY action ORDER BY cnt DESC LIMIT 12
        """)
        rows = cursor.fetchall()
        return jsonify({'actions': rows})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


@user_activity_bp.route('/api/activity/top-users')
@admin_required
def top_users():
    """Top users by action count for a given period"""
    period = request.args.get('period', 'today')  # today | week | month
    if period == 'today':
        where = "DATE(created_at) = CURDATE()"
    elif period == 'week':
        where = "created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)"
    else:
        where = "created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)"

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute(f"""
            SELECT user_name, role, store, COUNT(*) AS cnt FROM activity_logs
            WHERE {where}
            GROUP BY user_name, role, store ORDER BY cnt DESC LIMIT 10
        """)
        rows = cursor.fetchall()
        return jsonify({'users': rows})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


@user_activity_bp.route('/api/activity/daily-trend')
@admin_required
def daily_trend():
    """Daily action count for last N days"""
    days = min(request.args.get('days', 30, type=int), 90)
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute("""
            SELECT DATE(created_at) AS day, COUNT(*) AS cnt FROM activity_logs
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL %s DAY)
            GROUP BY day ORDER BY day
        """, (days,))
        rows = cursor.fetchall()
        return jsonify({'trend': [{'day': str(r['day']), 'count': r['cnt']} for r in rows]})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== USER LIST (for filter dropdowns) =====================

@user_activity_bp.route('/api/activity/user-list')
@admin_required
def user_list():
    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT id, name, role, store FROM users WHERE is_active = 1 ORDER BY name")
        users = cursor.fetchall()
        return jsonify({'users': users})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# ===================== EXPORT =====================

@user_activity_bp.route('/api/activity/export')
@admin_required
def export_logs():
    """Export activity logs as CSV"""
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    user_id = request.args.get('user_id', '')
    action = request.args.get('action', '')

    db = get_db()
    if not db:
        return jsonify({'error': 'DB error'}), 500
    try:
        cursor = db.cursor(dictionary=True)
        base = "FROM activity_logs WHERE 1=1"
        params = []
        if user_id:
            base += " AND user_id = %s"
            params.append(user_id)
        if action:
            base += " AND action LIKE %s"
            params.append(f"%{action}%")
        if date_from:
            base += " AND created_at >= %s"
            params.append(date_from)
        if date_to:
            base += " AND created_at <= %s"
            params.append(date_to + ' 23:59:59')

        cursor.execute(
            f"SELECT id, user_id, user_name, role, store, action, entity_type, entity_id, "
            f"details, ip_address, created_at {base} ORDER BY created_at DESC LIMIT 50000",
            params
        )
        rows = cursor.fetchall()

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=[
            'id', 'user_id', 'user_name', 'role', 'store', 'action',
            'entity_type', 'entity_id', 'details', 'ip_address', 'created_at'
        ])
        writer.writeheader()
        for r in rows:
            if r['created_at']:
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            writer.writerow(r)

        fname = f"activity_logs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename={fname}'}
        )
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


# Export helpers for use in auth_routes
__all__ = ['user_activity_bp', 'init_activity_tables', 'record_session_login', 'record_session_logout', 'heartbeat_session']
