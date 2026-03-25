from flask import Blueprint, render_template, jsonify, request, session, redirect, url_for
import mysql.connector
from datetime import datetime, timedelta
from functools import wraps
import random
import json
import os
from threading import Semaphore

# Optional Prophet import (safe fallback if not installed)
try:
    from prophet import Prophet
    import pandas as pd
    import numpy as np
    PROPHET_AVAILABLE = True
    print("✅ Prophet loaded successfully")
except ImportError:
    PROPHET_AVAILABLE = False
    print("⚠️ Prophet not available. Install with: pip install prophet pandas")

forecast_bp = Blueprint('forecast', __name__, template_folder='templates')

DB_CONFIG = None
DB_POOL = None
CALENDAR_EVENTS = None

# Limit concurrent Prophet forecasts to prevent memory pressure
prophet_semaphore = Semaphore(2)

def init_forecast_config(db_config, db_pool=None):
    global DB_CONFIG, DB_POOL, CALENDAR_EVENTS
    DB_CONFIG = db_config
    DB_POOL = db_pool
    
    # Load calendar events once at startup
    calendar_path = os.path.join(os.path.dirname(__file__), 'calendar_events.json')
    try:
        with open(calendar_path, 'r', encoding='utf-8') as f:
            CALENDAR_EVENTS = json.load(f)
        print("✅ Calendar events loaded successfully")
    except Exception as e:
        print(f"⚠️ Calendar events not found: {e}")
        CALENDAR_EVENTS = {}

def get_forecast_db():
    if DB_POOL:
        try:
            return DB_POOL.get_connection()
        except Exception as e:
            print(f"Forecast DB pool error: {e}")
            return None
    return None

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
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

@forecast_bp.route('/')
@login_required
def forecast_page():
    """Forecast page."""
    user_store = session.get('store')
    user_role = session.get('role')
    user_name = session.get('name', 'User')
    
    # Store selection
    if user_store == 'all':
        available_stores = {'all': 'All Stores'}
        available_stores.update(STORES)
        selected_store = request.args.get('store', 'all')
        if selected_store not in available_stores:
            selected_store = 'all'
    else:
        available_stores = {user_store: STORES.get(user_store, user_store.title())}
        selected_store = user_store
    
    # Default date range: last 90 days (recommended)
    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')
    
    return render_template(
        'forecast.html',
        default_start=start_date,
        default_end=end_date,
        user_store=user_store,
        user_role=user_role,
        user_name=user_name,
        available_stores=available_stores,
        selected_store=selected_store,
        is_admin=(user_store == 'all'),
        prophet_available=PROPHET_AVAILABLE
    )

def get_event_for_date(date_str):
    """Get event/season info for a specific date."""
    if not CALENDAR_EVENTS:
        return None
    
    date_obj = datetime.strptime(date_str, '%Y-%m-%d')
    year = str(date_obj.year)
    
    if year not in CALENDAR_EVENTS:
        return None
    
    # Festivals
    for festival in CALENDAR_EVENTS[year].get('festivals', []):
        if festival['date'] == date_str:
            return {'type': 'festival', 'category': festival['category'], 'name': festival['name']}
    
    # Seasons
    for season in CALENDAR_EVENTS[year].get('seasons', []):
        if season['start'] <= date_str <= season['end']:
            return {'type': 'season', 'category': season['category'], 'name': season['name']}
    
    return None

def calculate_event_impact(historical, event_category):
    """Calculate multiplier for event categories based on historical data."""
    if not historical or len(historical) < 30:
        defaults = {
            'major_festival': 1.4,
            'festival': 1.2,
            'national_holiday': 0.8,
            'wedding_season': 1.25,
            'festival_season': 1.15
        }
        return defaults.get(event_category, 1.0)
    
    event_dates = []
    normal_dates = []
    
    for item in historical:
        event = get_event_for_date(item['date'])
        if event and event['category'] == event_category:
            event_dates.append(item['walkins'])
        elif not event:
            normal_dates.append(item['walkins'])
    
    if not event_dates or not normal_dates:
        defaults = {
            'major_festival': 1.4,
            'festival': 1.2,
            'national_holiday': 0.8,
            'wedding_season': 1.25,
            'festival_season': 1.15
        }
        return defaults.get(event_category, 1.0)
    
    avg_event = sum(event_dates) / len(event_dates)
    avg_normal = sum(normal_dates) / len(normal_dates)
    
    if avg_normal == 0:
        return 1.0
    
    multiplier = avg_event / avg_normal
    return max(0.5, min(2.0, multiplier))

def calculate_trend(data_list):
    """Calculate simple linear trend from data."""
    if len(data_list) < 7:
        return 0.0
    
    mid = len(data_list) // 2
    first_half_avg = sum(data_list[:mid]) / mid if mid > 0 else 0
    second_half_avg = sum(data_list[mid:]) / (len(data_list) - mid) if (len(data_list) - mid) > 0 else 0
    
    if first_half_avg == 0:
        return 0.0
    
    trend = (second_half_avg - first_half_avg) / first_half_avg
    return max(-0.25, min(0.25, trend))

def exponential_smoothing(data_series, alpha=0.3):
    """Apply exponential smoothing to reduce noise."""
    if not data_series:
        return []
    
    smoothed = [data_series[0]]
    for i in range(1, len(data_series)):
        smoothed_value = alpha * data_series[i] + (1 - alpha) * smoothed[i-1]
        smoothed.append(smoothed_value)
    
    return smoothed

def prophet_forecast_method(historical, forecast_days):
    """Generate forecast using Facebook Prophet (cross-platform, no SIGALRM)."""
    if not PROPHET_AVAILABLE:
        return None
    
    # Acquire concurrency permit
    if not prophet_semaphore.acquire(blocking=False):
        print("⚠️ Prophet: Too many concurrent requests")
        return None
    
    try:
        # Prepare data for Prophet
        df = pd.DataFrame(historical)
        df['ds'] = pd.to_datetime(df['date'])
        df['y'] = df['walkins'].astype(float)
        df = df[['ds', 'y']]
        
        # Prepare holidays from calendar_events
        holidays_list = []
        if CALENDAR_EVENTS:
            for year_str, year_data in CALENDAR_EVENTS.items():
                for festival in year_data.get('festivals', []):
                    holidays_list.append({
                        'ds': pd.to_datetime(festival['date']),
                        'holiday': festival['name'],
                        'lower_window': 0,
                        'upper_window': 1
                    })
        holidays_df = pd.DataFrame(holidays_list) if holidays_list else None
        
        # Initialize Prophet (suppress logs)
        import logging
        logging.getLogger('prophet').setLevel(logging.ERROR)
        
        model = Prophet(
            yearly_seasonality=True,
            weekly_seasonality=True,
            daily_seasonality=False,
            holidays=holidays_df,
            interval_width=0.95,
            changepoint_prior_scale=0.05,
            seasonality_prior_scale=10.0
        )
        
        # Fit and predict (no OS-specific signals; relies on semaphore to limit load)
        model.fit(df)
        future = model.make_future_dataframe(periods=forecast_days)
        forecast_result = model.predict(future)
        future_predictions = forecast_result.tail(forecast_days)
        
        # Format output
        prophet_forecast = []
        for _, row in future_predictions.iterrows():
            date_obj = row['ds']
            dow = date_obj.weekday()
            date_str = date_obj.strftime('%Y-%m-%d')
            event = get_event_for_date(date_str)
            
            prophet_forecast.append({
                'date': date_str,
                'day_of_week': date_obj.strftime('%A'),
                'walkins': max(0, round(row['yhat'])),
                'walkins_lower': max(0, round(row['yhat_lower'])),
                'walkins_upper': max(0, round(row['yhat_upper'])),
                'is_weekend': dow in [5, 6],
                'event_name': event['name'] if event else None,
                'confidence_interval': round(row['yhat_upper'] - row['yhat_lower']),
                'method': 'prophet'
            })
        
        return prophet_forecast
    
    except Exception as e:
        print(f"⚠️ Prophet error: {e}")
        return None
    finally:
        prophet_semaphore.release()

def standard_forecast_method(historical, forecast_days):
    """Existing exponential smoothing + trend + events method."""
    # Day-of-week buckets
    dow_walkins = {i: [] for i in range(7)}
    dow_more_clients = {i: [] for i in range(7)}
    dow_conversions = {i: [] for i in range(7)}
    dow_orders = {i: [] for i in range(7)}
    dow_revenue = {i: [] for i in range(7)}
    
    for item in historical:
        date_obj = datetime.strptime(item['date'], '%Y-%m-%d')
        dow = date_obj.weekday()
        dow_walkins[dow].append(item['walkins'])
        dow_more_clients[dow].append(item['more_clients'])
        dow_conversions[dow].append(item['conversions'])
        dow_orders[dow].append(item['orders'])
        dow_revenue[dow].append(item['revenue'])
    
    # Smoothing
    smooth_dow_walkins = {i: exponential_smoothing(v) if v else [0] for i, v in dow_walkins.items()}
    smooth_dow_more_clients = {i: exponential_smoothing(v) if v else [0] for i, v in dow_more_clients.items()}
    smooth_dow_conversions = {i: exponential_smoothing(v) if v else [0] for i, v in dow_conversions.items()}
    smooth_dow_orders = {i: exponential_smoothing(v) if v else [0] for i, v in dow_orders.items()}
    smooth_dow_revenue = {i: exponential_smoothing(v) if v else [0] for i, v in dow_revenue.items()}
    
    # Averages from smoothed series
    avg_walkins = {i: (sum(v) / len(v) if v else 0) for i, v in smooth_dow_walkins.items()}
    avg_more_clients = {i: (sum(v) / len(v) if v else 0) for i, v in smooth_dow_more_clients.items()}
    avg_conversions = {i: (sum(v) / len(v) if v else 0) for i, v in smooth_dow_conversions.items()}
    avg_orders = {i: (sum(v) / len(v) if v else 0) for i, v in smooth_dow_orders.items()}
    avg_revenue = {i: (sum(v) / len(v) if v else 0) for i, v in smooth_dow_revenue.items()}
    
    # Trends
    recent_window = min(21, len(historical))
    recent_data = historical[-recent_window:]
    
    walkins_trend = calculate_trend([d['walkins'] for d in recent_data])
    more_clients_trend = calculate_trend([d['more_clients'] for d in recent_data])
    conversions_trend = calculate_trend([d['conversions'] for d in recent_data])
    orders_trend = calculate_trend([d['orders'] for d in recent_data])
    revenue_trend = calculate_trend([d['revenue'] for d in recent_data])
    
    # Event multipliers
    event_multipliers = {}
    for category in ['major_festival', 'festival', 'national_holiday', 'wedding_season', 'festival_season']:
        event_multipliers[category] = calculate_event_impact(historical, category)
    
    # Forecast generation
    forecast = []
    last_date = datetime.strptime(historical[-1]['date'], '%Y-%m-%d')
    random.seed(42)
    
    for i in range(1, forecast_days + 1):
        forecast_date = last_date + timedelta(days=i)
        dow = forecast_date.weekday()
        date_str = forecast_date.strftime('%Y-%m-%d')
        
        event = get_event_for_date(date_str)
        event_multiplier = event_multipliers.get(event['category'], 1.0) if event else 1.0
        
        trend_weight = min(1.0, i / 30.0)
        
        trend_factor_walkins = 1 + (walkins_trend * trend_weight)
        trend_factor_more_clients = 1 + (more_clients_trend * trend_weight)
        trend_factor_conversions = 1 + (conversions_trend * trend_weight)
        trend_factor_orders = 1 + (orders_trend * trend_weight)
        trend_factor_revenue = 1 + (revenue_trend * trend_weight)
        
        daily_variation = random.uniform(0.92, 1.08)
        
        pred_walkins = max(0, round(avg_walkins[dow] * trend_factor_walkins * event_multiplier * daily_variation))
        pred_more_clients = max(0, round(avg_more_clients[dow] * trend_factor_more_clients * event_multiplier * daily_variation))
        pred_conversions = max(0, round(avg_conversions[dow] * trend_factor_conversions * event_multiplier * daily_variation))
        pred_orders = max(0, round(avg_orders[dow] * trend_factor_orders * event_multiplier * daily_variation))
        pred_revenue = max(0, round(avg_revenue[dow] * trend_factor_revenue * event_multiplier * daily_variation))
        
        # Consistency: conversions + more_clients <= walkins
        if pred_conversions + pred_more_clients > pred_walkins:
            total = pred_conversions + pred_more_clients
            if total > 0:
                ratio = pred_conversions / total
                pred_conversions = round(pred_walkins * ratio)
                pred_more_clients = pred_walkins - pred_conversions
            else:
                pred_conversions = pred_walkins // 2
                pred_more_clients = pred_walkins - pred_conversions
        
        pred_conv_rate = (pred_conversions / pred_walkins * 100) if pred_walkins > 0 else 0
        
        forecast.append({
            'date': date_str,
            'day_of_week': forecast_date.strftime('%A'),
            'walkins': pred_walkins,
            'more_clients': pred_more_clients,
            'conversions': pred_conversions,
            'orders': pred_orders,
            'revenue': pred_revenue,
            'conversion_rate': round(pred_conv_rate, 2),
            'is_weekend': dow in [5, 6],
            'event_name': event['name'] if event else None,
            'event_multiplier': round(event_multiplier, 2) if event else None,
            'method': 'standard'
        })
    
    return forecast

@forecast_bp.route('/api/forecast_data')
@login_required
def api_forecast_data():
    """Generate comprehensive business forecast with optional Prophet mode."""
    user_store = session.get('store')
    if not user_store:
        return jsonify({'error': 'Unauthorized'}), 403

    selected_store = request.args.get('store', 'all' if user_store == 'all' else user_store)
    if user_store != 'all' and selected_store != user_store:
        return jsonify({'error': 'Unauthorized'}), 403
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    forecast_days = int(request.args.get('forecast_days', 14))
    forecast_mode = request.args.get('mode', 'standard')  # 'standard' or 'prophet'
    
    if forecast_days > 120:
        forecast_days = 120
    
    if not start_date or not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')

    db = get_forecast_db()
    if not db:
        return jsonify({'error': 'Database connection failed'}), 500

    try:
        cursor = db.cursor(dictionary=True)
        
        if selected_store == 'all':
            from sync_and_bulk_routes import STORES_CONFIG
            store_tables = list(STORES_CONFIG.keys())
        else:
            store_tables = [selected_store]
        
        daily_data = {}
        staff_data = {}
        
        # Staff filter: last 30 days only (active staff)
        last_30_days_start = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
        last_30_days_end = datetime.now().strftime('%Y-%m-%d')
        
        for table in store_tables:
            # Daily metrics
            query = f"""
                SELECT 
                    DATE(date) AS order_date,
                    COUNT(DISTINCT client_number) AS total_walkins,
                    COUNT(DISTINCT CASE WHEN LOWER(COALESCE(spoc_status, '')) = 'more client' THEN client_number END) AS more_clients,
                    COUNT(DISTINCT CASE WHEN (spoc_status IS NULL OR LOWER(spoc_status) != 'more client') THEN client_number END) AS conversions,
                    COUNT(*) AS total_orders,
                    COALESCE(SUM(final_amount), 0) AS revenue
                FROM `{table}`
                WHERE date BETWEEN %s AND %s
                AND client_number IS NOT NULL AND client_number != ''
                GROUP BY order_date
            """
            cursor.execute(query, (start_date, end_date))
            results = cursor.fetchall()
            
            for row in results:
                date_str = row['order_date'].strftime('%Y-%m-%d')
                if date_str in daily_data:
                    daily_data[date_str]['walkins'] += row['total_walkins']
                    daily_data[date_str]['more_clients'] += row['more_clients']
                    daily_data[date_str]['conversions'] += row['conversions']
                    daily_data[date_str]['orders'] += row['total_orders']
                    daily_data[date_str]['revenue'] += float(row['revenue'])
                else:
                    daily_data[date_str] = {
                        'date': date_str,
                        'walkins': row['total_walkins'],
                        'more_clients': row['more_clients'],
                        'conversions': row['conversions'],
                        'orders': row['total_orders'],
                        'revenue': float(row['revenue'])
                    }
            
            # Staff performance in last 30 days
            staff_query = f"""
                SELECT 
                    kalki_expert,
                    final_status,
                    COUNT(*) AS count
                FROM `{table}`
                WHERE date BETWEEN %s AND %s
                AND kalki_expert IS NOT NULL AND kalki_expert != ''
                AND final_status IS NOT NULL AND final_status != ''
                GROUP BY kalki_expert, final_status
            """
            cursor.execute(staff_query, (last_30_days_start, last_30_days_end))
            staff_results = cursor.fetchall()
            
            for row in staff_results:
                expert = row['kalki_expert']
                expert_key = f"{expert} ({table.capitalize()})" if selected_store == 'all' else expert
                status = row['final_status']
                count = row['count']
                
                if expert_key not in staff_data:
                    staff_data[expert_key] = {}
                staff_data[expert_key][status] = staff_data[expert_key].get(status, 0) + count

        cursor.close()
        db.close()
        
        historical = sorted(daily_data.values(), key=lambda x: x['date'])
        
        # Minimum 28 days for reliable weekly patterns
        if len(historical) < 28:
            return jsonify({'error': 'Insufficient data. Need at least 28 days (4 weeks) of historical data.'}), 400
        
        # Choose forecasting method
        if forecast_mode == 'prophet' and PROPHET_AVAILABLE:
            print(f"🔮 Using Prophet AI forecast for {forecast_days} days")
            forecast = prophet_forecast_method(historical, forecast_days)
            if forecast is None:
                print("⚠️ Prophet failed, falling back to standard method")
                forecast = standard_forecast_method(historical, forecast_days)
        else:
            print(f"📊 Using Standard forecast for {forecast_days} days")
            forecast = standard_forecast_method(historical, forecast_days)
        
        # If Prophet produced only walkins, infer other metrics from historical ratios
        if forecast and forecast[0].get('method') == 'prophet':
            hist_walkins = sum(d['walkins'] for d in historical)
            hist_conversions = sum(d['conversions'] for d in historical)
            hist_more_clients = sum(d['more_clients'] for d in historical)
            hist_revenue = sum(d['revenue'] for d in historical)
            
            conv_ratio = hist_conversions / hist_walkins if hist_walkins > 0 else 0.5
            more_ratio = hist_more_clients / hist_walkins if hist_walkins > 0 else 0.3
            revenue_per_walkin = hist_revenue / hist_walkins if hist_walkins > 0 else 1000
            
            for f in forecast:
                f['conversions'] = round(f['walkins'] * conv_ratio)
                f['more_clients'] = round(f['walkins'] * more_ratio)
                f['orders'] = f['conversions']  # approximate
                f['revenue'] = round(f['walkins'] * revenue_per_walkin)
                f['conversion_rate'] = round(conv_ratio * 100, 2)
        
        # Staff forecast (last 30 days pace × forecast days)
        staff_forecast = []
        for expert, statuses in staff_data.items():
            total = sum(statuses.values())
            avg_daily = total / 30
            predicted_period = round(avg_daily * forecast_days)
            status_proportions = {status: (count / total) for status, count in statuses.items()}
            predicted_by_status = {status: round(predicted_period * prop) for status, prop in status_proportions.items()}
            staff_forecast.append({
                'kalki_expert': expert,
                'historical_total': total,
                'predicted_total': predicted_period,
                'predicted_by_status': predicted_by_status
            })
        staff_forecast.sort(key=lambda x: x['predicted_total'], reverse=True)
        
        # Metrics
        total_hist_walkins = sum(d['walkins'] for d in historical)
        total_hist_conversions = sum(d['conversions'] for d in historical)
        hist_conversion_rate = (total_hist_conversions / total_hist_walkins * 100) if total_hist_walkins > 0 else 0
        
        forecast_total_walkins = sum(f['walkins'] for f in forecast)
        forecast_total_conversions = sum(f.get('conversions', 0) for f in forecast)
        forecast_conversion_rate = (forecast_total_conversions / forecast_total_walkins * 100) if forecast_total_walkins > 0 else 0
        
        return jsonify({
            'historical': historical,
            'forecast': forecast,
            'staff_forecast': staff_forecast[:30],
            'forecast_days': forecast_days,
            'forecast_method': forecast[0].get('method', 'standard') if forecast else 'standard',
            'metrics': {
                'historical': {
                    'total_walkins': total_hist_walkins,
                    'total_conversions': total_hist_conversions,
                    'total_more_clients': sum(d['more_clients'] for d in historical),
                    'total_orders': sum(d['orders'] for d in historical),
                    'total_revenue': round(sum(d['revenue'] for d in historical)),
                    'conversion_rate': round(hist_conversion_rate, 2),
                    'avg_daily_walkins': round(total_hist_walkins / len(historical)),
                    'avg_daily_revenue': round(sum(d['revenue'] for d in historical) / len(historical))
                },
                'forecast': {
                    'total_walkins': forecast_total_walkins,
                    'total_conversions': forecast_total_conversions,
                    'total_more_clients': sum(f.get('more_clients', 0) for f in forecast),
                    'total_orders': sum(f.get('orders', 0) for f in forecast),
                    'total_revenue': round(sum(f.get('revenue', 0) for f in forecast)),
                    'conversion_rate': round(forecast_conversion_rate, 2),
                    'avg_daily_walkins': round(forecast_total_walkins / forecast_days),
                    'avg_daily_revenue': round(sum(f.get('revenue', 0) for f in forecast) / forecast_days)
                }
            }
        })

    except Exception as e:
        print(f"Forecast Error: {e}")
        import traceback
        traceback.print_exc()
        if db:
            db.close()
        return jsonify({'error': str(e)}), 500
