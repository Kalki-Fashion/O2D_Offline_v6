# support_analytics_routes.py - Ticket Analytics & Dashboard
from flask import Blueprint, render_template, request, jsonify, session, current_app
from datetime import datetime, timedelta
from functools import wraps
import json

# Create blueprint
analytics_bp = Blueprint('analytics', __name__, url_prefix='/analytics')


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


def admin_or_manager_required(f):
    """Decorator to require admin or manager role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Login required'}), 401
        user_role = session.get('role')
        if user_role not in ['admin', 'manager']:
            return jsonify({'error': 'Admin or Manager access required'}), 403
        return f(*args, **kwargs)
    return decorated_function


# ===================== ROUTES =====================

@analytics_bp.route('/dashboard')
@login_required
def analytics_dashboard():
    """Render analytics dashboard"""
    return render_template('support_analytics.html',
                         user_id=session.get('user_id'),
                         user_name=session.get('name'),
                         user_email=session.get('email'),
                         user_role=session.get('role'),
                         user_store=session.get('store'),
                         is_admin=session.get('role') == 'admin',
                         is_manager=session.get('role') == 'manager')


@analytics_bp.route('/api/stats/overview', methods=['GET'])
@login_required
def get_overview_stats():
    """Get overall ticket statistics"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        user_id = session.get('user_id')
        user_role = session.get('role')
        user_store = session.get('store')

        # Build query based on role
        if user_role == 'admin':
            # Admin sees all tickets
            query = "SELECT * FROM support_tickets"
            params = []
        elif user_role == 'manager':
            # Manager sees tickets for their store
            query = "SELECT t.* FROM support_tickets t JOIN users u ON t.user_id = u.id OR t.assigned_to = u.id WHERE u.store = %s"
            params = [user_store]
        else:
            # Regular user sees their own tickets and assigned tickets
            query = "SELECT * FROM support_tickets WHERE user_id = %s OR assigned_to = %s"
            params = [user_id, user_id]

        cursor.execute(query, params)
        tickets = cursor.fetchall()

        # Calculate stats
        total = len(tickets)
        open_count = sum(1 for t in tickets if t['status'] == 'open')
        in_progress = sum(1 for t in tickets if t['status'] == 'in_progress')
        waiting = sum(1 for t in tickets if t['status'] == 'waiting')
        resolved = sum(1 for t in tickets if t['status'] == 'resolved')
        closed = sum(1 for t in tickets if t['status'] == 'closed')

        # Calculate priority breakdown
        priority_breakdown = {}
        for priority in ['low', 'medium', 'high', 'urgent']:
            priority_breakdown[priority] = sum(1 for t in tickets if t['priority'] == priority)

        # Calculate average resolution time (in hours)
        avg_resolution_time = 0
        resolved_tickets = [t for t in tickets if t['resolved_at']]
        if resolved_tickets:
            total_time = sum(
                (t['resolved_at'] - t['created_at']).total_seconds() / 3600
                for t in resolved_tickets
            )
            avg_resolution_time = round(total_time / len(resolved_tickets), 2)

        # Overdue tickets (resolved_at > promise_date)
        overdue = sum(1 for t in tickets 
                     if t['promise_date'] and t['resolved_at'] and t['resolved_at'] > t['promise_date'])

        db.close()

        return jsonify({
            'success': True,
            'stats': {
                'total': total,
                'open': open_count,
                'in_progress': in_progress,
                'waiting': waiting,
                'resolved': resolved,
                'closed': closed,
                'avg_resolution_time': avg_resolution_time,
                'overdue': overdue,
                'priority_breakdown': priority_breakdown
            }
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get overview stats: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/store-wise', methods=['GET'])
@admin_or_manager_required
def get_store_wise_stats():
    """Get ticket statistics broken down by store"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get all unique stores from users who have created tickets
        cursor.execute("""
            SELECT DISTINCT u.store, COUNT(t.id) as ticket_count,
                   SUM(CASE WHEN t.status = 'open' THEN 1 ELSE 0 END) as open_count,
                   SUM(CASE WHEN t.status = 'in_progress' THEN 1 ELSE 0 END) as in_progress_count,
                   SUM(CASE WHEN t.status = 'resolved' THEN 1 ELSE 0 END) as resolved_count,
                   SUM(CASE WHEN t.status = 'closed' THEN 1 ELSE 0 END) as closed_count,
                   AVG(CASE WHEN t.resolved_at IS NOT NULL 
                       THEN TIMESTAMPDIFF(HOUR, t.created_at, t.resolved_at) 
                       ELSE NULL END) as avg_resolution_hours,
                   SUM(CASE WHEN t.priority = 'urgent' THEN 1 ELSE 0 END) as urgent_count,
                   SUM(CASE WHEN t.priority = 'high' THEN 1 ELSE 0 END) as high_priority_count
            FROM support_tickets t
            JOIN users u ON t.user_id = u.id
            GROUP BY u.store
            ORDER BY ticket_count DESC
        """)
        
        store_stats = cursor.fetchall()

        # Format the data
        for stat in store_stats:
            stat['avg_resolution_hours'] = round(stat['avg_resolution_hours'], 2) if stat['avg_resolution_hours'] else 0

        db.close()

        return jsonify({
            'success': True,
            'store_stats': store_stats
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get store-wise stats: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/doer-wise', methods=['GET'])
@admin_or_manager_required
def get_doer_wise_stats():
    """Get ticket statistics broken down by assigned person (doer)"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get stats for all users who have tickets assigned to them
        cursor.execute("""
            SELECT u.id, u.name, u.email, 
                   CASE WHEN u.role IS NULL OR u.role = '' OR u.role = 'undefined' 
                        THEN 'staff' 
                        ELSE u.role 
                   END as role, u.store,
                   COUNT(t.id) as assigned_count,
                   SUM(CASE WHEN t.status = 'open' THEN 1 ELSE 0 END) as open_count,
                   SUM(CASE WHEN t.status = 'in_progress' THEN 1 ELSE 0 END) as in_progress_count,
                   SUM(CASE WHEN t.status = 'resolved' THEN 1 ELSE 0 END) as resolved_count,
                   SUM(CASE WHEN t.status = 'closed' THEN 1 ELSE 0 END) as closed_count,
                   AVG(CASE WHEN t.resolved_at IS NOT NULL 
                       THEN TIMESTAMPDIFF(HOUR, t.created_at, t.resolved_at) 
                       ELSE NULL END) as avg_resolution_hours,
                   SUM(CASE WHEN t.status NOT IN ('resolved', 'closed') AND t.id IS NOT NULL THEN 1 ELSE 0 END) as overdue_count,
                   SUM(CASE WHEN t.priority = 'urgent' THEN 1 ELSE 0 END) as urgent_count,
                   SUM(CASE WHEN t.priority = 'high' THEN 1 ELSE 0 END) as high_priority_count
            FROM support_tickets t
            RIGHT JOIN users u ON t.assigned_to = u.id
            WHERE u.is_active = 1
            GROUP BY u.id, u.name, u.email, u.role, u.store
            ORDER BY assigned_count DESC
        """)
        
        doer_stats = cursor.fetchall()

        # Format the data
        for stat in doer_stats:
            if stat['assigned_count'] == 0:
                stat['avg_resolution_hours'] = 0
            else:
                stat['avg_resolution_hours'] = round(stat['avg_resolution_hours'], 2) if stat['avg_resolution_hours'] else 0

        db.close()

        return jsonify({
            'success': True,
            'doer_stats': doer_stats
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get doer-wise stats: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/raiser-wise', methods=['GET'])
@admin_or_manager_required
def get_raiser_wise_stats():
    """Get ticket statistics broken down by ticket raiser (creator)"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get stats for all users who have created tickets
        cursor.execute("""
            SELECT u.id, u.name, u.email, u.store,
                   COUNT(t.id) as created_count,
                   SUM(CASE WHEN t.status = 'open' THEN 1 ELSE 0 END) as open_count,
                   SUM(CASE WHEN t.status = 'in_progress' THEN 1 ELSE 0 END) as in_progress_count,
                   SUM(CASE WHEN t.status = 'resolved' THEN 1 ELSE 0 END) as resolved_count,
                   SUM(CASE WHEN t.status = 'closed' THEN 1 ELSE 0 END) as closed_count,
                   SUM(CASE WHEN t.priority = 'urgent' THEN 1 ELSE 0 END) as urgent_count,
                   SUM(CASE WHEN t.priority = 'high' THEN 1 ELSE 0 END) as high_priority_count,
                   SUM(CASE WHEN t.category = 'technical' THEN 1 ELSE 0 END) as technical_count,
                   SUM(CASE WHEN t.category = 'bug_report' THEN 1 ELSE 0 END) as bug_count
            FROM support_tickets t
            JOIN users u ON t.user_id = u.id
            GROUP BY u.id, u.name, u.email, u.store
            ORDER BY created_count DESC
        """)
        
        raiser_stats = cursor.fetchall()

        db.close()

        return jsonify({
            'success': True,
            'raiser_stats': raiser_stats
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get raiser-wise stats: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/trend', methods=['GET'])
@login_required
def get_ticket_trend():
    """Get ticket creation and resolution trends over time"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get data for last 30 days
        cursor.execute("""
            SELECT DATE(created_at) as date,
                   COUNT(*) as created_count,
                   SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) as resolved_count,
                   SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) as closed_count
            FROM support_tickets
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
            GROUP BY DATE(created_at)
            ORDER BY date ASC
        """)
        
        trend_data = cursor.fetchall()

        # Format dates
        for item in trend_data:
            item['date'] = item['date'].strftime('%Y-%m-%d')

        db.close()

        return jsonify({
            'success': True,
            'trend': trend_data
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get ticket trend: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/category-breakdown', methods=['GET'])
@login_required
def get_category_breakdown():
    """Get ticket breakdown by category"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute("""
            SELECT category,
                   COUNT(*) as count,
                   SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) as resolved,
                   SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) as open,
                   AVG(CASE WHEN resolved_at IS NOT NULL 
                       THEN TIMESTAMPDIFF(HOUR, created_at, resolved_at) 
                       ELSE NULL END) as avg_resolution_hours
            FROM support_tickets
            GROUP BY category
        """)
        
        categories = cursor.fetchall()

        for cat in categories:
            cat['avg_resolution_hours'] = round(cat['avg_resolution_hours'], 2) if cat['avg_resolution_hours'] else 0

        db.close()

        return jsonify({
            'success': True,
            'categories': categories
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get category breakdown: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/priority-breakdown', methods=['GET'])
@login_required
def get_priority_breakdown():
    """Get ticket breakdown by priority"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute("""
            SELECT priority,
                   COUNT(*) as count,
                   SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) as resolved,
                   SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) as open,
                   AVG(CASE WHEN resolved_at IS NOT NULL 
                       THEN TIMESTAMPDIFF(HOUR, created_at, resolved_at) 
                       ELSE NULL END) as avg_resolution_hours
            FROM support_tickets
            GROUP BY priority
            ORDER BY FIELD(priority, 'urgent', 'high', 'medium', 'low')
        """)
        
        priorities = cursor.fetchall()

        for pri in priorities:
            pri['avg_resolution_hours'] = round(pri['avg_resolution_hours'], 2) if pri['avg_resolution_hours'] else 0

        db.close()

        return jsonify({
            'success': True,
            'priorities': priorities
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get priority breakdown: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/sla-performance', methods=['GET'])
@admin_or_manager_required
def get_sla_performance():
    """Get SLA (Service Level Agreement) performance metrics"""
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get tickets with promise dates
        cursor.execute("""
            SELECT 
                COUNT(*) as total_with_promise,
                SUM(CASE WHEN resolved_at IS NULL THEN 1 ELSE 0 END) as pending,
                SUM(CASE WHEN resolved_at IS NOT NULL AND resolved_at <= promise_date THEN 1 ELSE 0 END) as met,
                SUM(CASE WHEN resolved_at IS NOT NULL AND resolved_at > promise_date THEN 1 ELSE 0 END) as breached,
                ROUND(SUM(CASE WHEN resolved_at IS NOT NULL AND resolved_at <= promise_date THEN 1 ELSE 0 END) / 
                      SUM(CASE WHEN resolved_at IS NOT NULL THEN 1 ELSE 0 END) * 100, 2) as sla_compliance_percent
            FROM support_tickets
            WHERE promise_date IS NOT NULL
        """)
        
        sla_data = cursor.fetchone()

        db.close()

        return jsonify({
            'success': True,
            'sla': sla_data
        })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Get SLA performance: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/tickets/<ticket_number>/promise-date', methods=['PUT'])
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
        print(f"[ANALYTICS ERROR] Update promise date: {e}")
        return jsonify({'error': str(e)}), 500


@analytics_bp.route('/api/stats/export', methods=['GET'])
@admin_or_manager_required
def export_analytics():
    """Export analytics data as JSON/CSV"""
    try:
        export_format = request.args.get('format', 'json')  # json or csv
        
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Get comprehensive data
        cursor.execute("""
            SELECT t.*, u.name as creator_name, u.store as creator_store,
                   a.name as assignee_name, a.store as assignee_store
            FROM support_tickets t
            LEFT JOIN users u ON t.user_id = u.id
            LEFT JOIN users a ON t.assigned_to = a.id
            ORDER BY t.created_at DESC
        """)
        
        tickets = cursor.fetchall()

        # Format dates
        for ticket in tickets:
            for date_field in ['created_at', 'updated_at', 'resolved_at', 'closed_at', 'promise_date', 'promise_date_updated_at']:
                if ticket[date_field]:
                    ticket[date_field] = ticket[date_field].strftime('%Y-%m-%d %H:%M:%S')

        db.close()

        if export_format == 'csv':
            import csv
            import io
            from flask import make_response

            output = io.StringIO()
            if tickets:
                writer = csv.DictWriter(output, fieldnames=tickets[0].keys())
                writer.writeheader()
                writer.writerows(tickets)

            response = make_response(output.getvalue())
            response.headers["Content-Disposition"] = "attachment; filename=support_analytics.csv"
            response.headers["Content-Type"] = "text/csv"
            return response
        else:
            return jsonify({
                'success': True,
                'data': tickets
            })

    except Exception as e:
        print(f"[ANALYTICS ERROR] Export analytics: {e}")
        return jsonify({'error': str(e)}), 500


# Export
__all__ = ['analytics_bp']
