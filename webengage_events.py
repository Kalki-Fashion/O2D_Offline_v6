from pathlib import Path
from dotenv import load_dotenv
import requests
import os
from datetime import datetime, timezone, timedelta, date

# =====================================================
# LOAD .env (WINDOWS SAFE)
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(dotenv_path=BASE_DIR / ".env")

# =====================================================
# CONFIG
# =====================================================

WEBENGAGE_LICENSE_CODE = os.getenv("WEBENGAGE_LICENSE_CODE")
WEBENGAGE_API_KEY = os.getenv("WEBENGAGE_API_KEY")

if not WEBENGAGE_LICENSE_CODE or not WEBENGAGE_API_KEY:
    raise RuntimeError("WebEngage credentials not set in .env file")

WEBENGAGE_EVENTS_URL = (
    f"https://api.webengage.com/v1/accounts/{WEBENGAGE_LICENSE_CODE}/events"
)

HEADERS = {
    "Authorization": f"Bearer {WEBENGAGE_API_KEY}",
    "Content-Type": "application/json",
}

# =====================================================
# HELPERS
# =====================================================

IST = timezone(timedelta(hours=5, minutes=30))


def _normalize_ampm_time(time_str):
    """
    Normalize AM/PM time formats to have consistent spacing.
    Handles: "1:05PM" -> "1:05 PM", "1:05 pm" -> "1:05 PM"
    """
    if not time_str:
        return time_str

    import re
    # Add space before AM/PM if missing (e.g., "1:05PM" -> "1:05 PM")
    time_str = re.sub(r'(\d)([AaPp][Mm])', r'\1 \2', time_str)
    # Normalize AM/PM to uppercase
    time_str = re.sub(r'([Aa][Mm])', 'AM', time_str)
    time_str = re.sub(r'([Pp][Mm])', 'PM', time_str)
    return time_str


def _to_epoch_ms(dt):
    """
    Convert date/datetime to epoch milliseconds for WebEngage Events API.
    This is ONLY for eventTime field.
    """
    if not dt:
        return None

    # Already epoch (int)
    if isinstance(dt, (int, float)):
        return int(dt)

    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return int(dt.timestamp() * 1000)

    if isinstance(dt, date):
        dt = datetime.combine(dt, datetime.min.time())
        dt = dt.replace(tzinfo=IST)
        return int(dt.timestamp() * 1000)

    if isinstance(dt, str):
        try:
            # Normalize AM/PM formatting
            clean_dt = _normalize_ampm_time(dt.split("+")[0].split("Z")[0].strip())

            # Try parsing various date/time formats
            # Month NAME formats and 12-hour AM/PM formats MUST come before 24-hour formats
            for fmt in [
                # Month NAME formats (Google Sheets often uses these: "03-May-2005", "01-Feb-2026")
                "%d-%b-%Y",  # 03-May-2005
                "%d %b %Y",  # 03 May 2005
                "%d-%B-%Y",  # 03-May-2005 (full month name)
                "%d %B %Y",  # 03 May 2005 (full month name)
                "%b %d, %Y",  # May 03, 2005
                "%B %d, %Y",  # May 03, 2005 (full month name)
                # 12-hour formats with AM/PM (Google Sheets often uses these)
                "%Y-%m-%d %I:%M:%S %p",
                "%Y-%m-%d %I:%M %p",
                "%d/%m/%Y %I:%M:%S %p",
                "%d/%m/%Y %I:%M %p",
                "%d-%m-%Y %I:%M:%S %p",
                "%d-%m-%Y %I:%M %p",
                # 24-hour formats
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y-%m-%d",
                "%d/%m/%Y %H:%M:%S",
                "%d/%m/%Y %H:%M",
                "%d/%m/%Y",
                "%d-%m-%Y",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%z",
            ]:
                try:
                    parsed = datetime.strptime(clean_dt, fmt)
                    parsed = parsed.replace(tzinfo=IST)
                    return int(parsed.timestamp() * 1000)
                except ValueError:
                    continue
            return None
        except Exception:
            return None

    return None


def _to_iso_datetime(dt):
    """
    Convert date/datetime to ISO 8601 format for eventData fields.
    Format: 2026-01-29T11:30:00+05:30
    Used for date/time fields in eventData (for proper display in WebEngage dashboard).
    """
    if not dt or _is_placeholder(dt):
        return None

    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    if isinstance(dt, date):
        dt = datetime.combine(dt, datetime.min.time())
        dt = dt.replace(tzinfo=IST)
        return dt.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    if isinstance(dt, str):
        dt_str = dt.strip()
        # Clean up the string - remove timezone info for parsing
        # Normalize AM/PM formatting first
        clean_dt = _normalize_ampm_time(dt_str.split("+")[0].split("Z")[0].strip())

        try:
            # Try various date/time formats
            # Month NAME formats and 12-hour AM/PM formats MUST come before 24-hour formats
            formats = [
                # Month NAME formats (Google Sheets often uses these: "03-May-2005", "01-Feb-2026")
                "%d-%b-%Y",  # 03-May-2005
                "%d %b %Y",  # 03 May 2005
                "%d-%B-%Y",  # 03-May-2005 (full month name)
                "%d %B %Y",  # 03 May 2005 (full month name)
                "%b %d, %Y",  # May 03, 2005
                "%B %d, %Y",  # May 03, 2005 (full month name)
                # 12-hour formats with AM/PM (Google Sheets often uses these)
                "%Y-%m-%d %I:%M:%S %p",
                "%Y-%m-%d %I:%M %p",
                "%d/%m/%Y %I:%M:%S %p",
                "%d/%m/%Y %I:%M %p",
                "%d-%m-%Y %I:%M:%S %p",
                "%d-%m-%Y %I:%M %p",
                # 24-hour formats
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y-%m-%d",
                "%d/%m/%Y %H:%M:%S",
                "%d/%m/%Y %H:%M",
                "%d/%m/%Y",
                "%d-%m-%Y %H:%M:%S",
                "%d-%m-%Y %H:%M",
                "%d-%m-%Y",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M",
            ]

            for fmt in formats:
                try:
                    parsed = datetime.strptime(clean_dt, fmt)
                    parsed = parsed.replace(tzinfo=IST)
                    return parsed.strftime("%Y-%m-%dT%H:%M:%S+05:30")
                except ValueError:
                    continue

            return None
        except Exception:
            return None

    return None


def _to_date_string(dt):
    """
    Convert to date-only string format: 2026-03-10
    Used for date-only fields in eventData.
    """
    if not dt or _is_placeholder(dt):
        return None

    if isinstance(dt, datetime):
        return dt.strftime("%Y-%m-%d")

    if isinstance(dt, date):
        return dt.strftime("%Y-%m-%d")

    if isinstance(dt, str):
        dt_str = dt.strip()
        # Clean up and get date part only
        clean_dt = dt_str.split("+")[0].split("Z")[0].strip()

        try:
            # Try various date formats (including month NAME formats)
            # Try full string first for month name formats, then date-only part
            formats = [
                # Month NAME formats (Google Sheets often uses these: "03-May-2005")
                "%d-%b-%Y",  # 03-May-2005
                "%d %b %Y",  # 03 May 2005
                "%d-%B-%Y",  # 03-May-2005 (full month name)
                "%d %B %Y",  # 03 May 2005 (full month name)
                "%b %d, %Y",  # May 03, 2005
                "%B %d, %Y",  # May 03, 2005 (full month name)
                # Numeric formats
                "%Y-%m-%d",
                "%d/%m/%Y",
                "%d-%m-%Y",
            ]

            # Try parsing the full cleaned string first (for month name formats)
            for fmt in formats:
                try:
                    parsed = datetime.strptime(clean_dt, fmt)
                    return parsed.strftime("%Y-%m-%d")
                except ValueError:
                    continue

            # If that fails, try date-only part (for formats with time component)
            date_part = clean_dt.split(" ")[0].split("T")[0]
            for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]:
                try:
                    parsed = datetime.strptime(date_part, fmt)
                    return parsed.strftime("%Y-%m-%d")
                except ValueError:
                    continue

            return None
        except Exception:
            return None

    return None


def _clean_phone_number(phone):
    """
    Clean and format phone number for userId
    Returns phone number with country code if not present
    """
    if not phone:
        return None

    phone_str = str(phone).strip()
    cleaned = ''.join(c for c in phone_str if c.isdigit() or c == '+')

    if cleaned and not cleaned.startswith('+'):
        if not cleaned.startswith('91') or len(cleaned) == 10:
            cleaned = '+91' + cleaned
        else:
            cleaned = '+' + cleaned

    return cleaned if cleaned else None


def _is_placeholder(value):
    """Check if a value is a placeholder that should be excluded."""
    if value is None:
        return True
    if isinstance(value, str):
        v_stripped = value.strip().lower()
        return v_stripped in ['', '-', 'none', 'null', 'undefined', 'n/a', 'na', '--']
    return False


def _safe_string(value):
    """Return string value only if it's not a placeholder, otherwise None."""
    if _is_placeholder(value):
        return None
    if isinstance(value, str):
        return value.strip()
    return str(value) if value is not None else None


def _safe_number(value):
    """Safely convert value to number"""
    if _is_placeholder(value):
        return None
    try:
        num = float(value)
        return int(num) if num == int(num) else num
    except (ValueError, TypeError):
        return None


def _safe_bool(value):
    """Convert value to boolean"""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v_stripped = value.strip().lower()
        # Return False for placeholder values
        if v_stripped in ['', '-', 'none', 'null', 'undefined', 'n/a', 'na', '--']:
            return False
        return v_stripped in ['true', 'yes', '1', 'y', 'on', 'checked']
    return False


def _clean_payload(data: dict):
    """
    Remove keys with None values, empty strings, and '-' placeholder values.
    Also removes lowercase occasion fields completely - only capitalized versions are kept.
    """
    # Lowercase keys that should NEVER be included in the payload
    # These are occasion/checkbox fields - only capitalized versions should be sent
    excluded_keys = {
        'sangeet', 'engagement', 'mehendi', 'reception', 'pheras',
        'haldi', 'cocktail', 'festive_pooja', 'trousseau',
        'sgcode_invoice_details', 'sync_status',
        # Also exclude any potential source data keys
        'client_number', 'phone', 'date',
    }

    cleaned = {}
    for k, v in data.items():
        # ALWAYS skip these lowercase keys
        if k.lower() in excluded_keys and k == k.lower():
            continue

        # Skip placeholder values (None, empty, '-', 'undefined', etc.)
        if _is_placeholder(v):
            continue

        # For booleans, include False values (they're meaningful)
        if isinstance(v, bool):
            cleaned[k] = v
            continue

        # For numbers, include 0 values (they're meaningful)
        if isinstance(v, (int, float)):
            cleaned[k] = v
            continue

        # For strings, only include non-empty, non-placeholder values
        if isinstance(v, str):
            cleaned[k] = v

    return cleaned


def _post_event(payload: dict):
    """Send event data to WebEngage API"""
    try:
        response = requests.post(
            WEBENGAGE_EVENTS_URL,
            headers=HEADERS,
            json=payload,
            timeout=8,
        )

        if not response.ok:
            raise Exception(
                f"WebEngage Event API Error {response.status_code}: {response.text}"
            )

        return {"success": True, "response": response.json()}
    except requests.exceptions.Timeout:
        return {"success": False, "error": "Request timed out"}
    except Exception as e:
        print(f"[WebEngage Events] ❌ {payload.get('userId')} {payload.get('eventName')}: {str(e)[:120]}")
        return {"success": False, "error": str(e)}


# =====================================================
# EVENTS
# =====================================================

def send_walked_in_event(data: dict):
    """
    Send "Walked In" event to WebEngage

    This event should be triggered EVERY TIME a customer walks in,
    regardless of whether they make a purchase or not.

    userId = client_number / phone (MANDATORY)

    Matches the curl format:
    {
        "userId": "phone_number",
        "eventName": "Walked In",
        "eventTime": "2026-01-29T11:30:00+05:30",
        "eventData": {
            "time_in": "2026-01-29T11:00:00+05:30",
            "time_out": "2026-01-29T12:15:00+05:30",
            "kalki_expert": "Riya Sharma",
            "stylist": "Ananya",
            ...
        }
    }
    """
    # Get phone number as userId
    client_number = data.get("client_number") or data.get("phone")

    if not client_number:
        print("[WebEngage Events] Error: No client_number or phone provided for Walked In event")
        return {"success": False, "error": "client_number (or phone) is required as userId"}

    user_id = _clean_phone_number(client_number)
    if not user_id:
        print(f"[WebEngage Events] Error: Invalid phone number: {client_number}")
        return {"success": False, "error": f"Invalid phone number: {client_number}"}

    # IMPORTANT: eventTime MUST be epoch milliseconds (integer) for WebEngage Events API
    # ISO format does NOT work for eventTime - only epoch ms works
    event_time = None
    if data.get("date") and data.get("time_in"):
        event_time = _to_epoch_ms(f"{data.get('date')} {data.get('time_in')}")
    elif data.get("date"):
        event_time = _to_epoch_ms(data.get("date"))

    # Fallback to current time in epoch milliseconds if parsing failed
    if not event_time:
        event_time = int(datetime.now(IST).timestamp() * 1000)

    # Build time_in and time_out in ISO format for eventData (for proper date display)
    time_in = None
    time_out = None
    if data.get("date"):
        if data.get("time_in"):
            time_in = _to_iso_datetime(f"{data.get('date')} {data.get('time_in')}")
        if data.get("time_out"):
            time_out = _to_iso_datetime(f"{data.get('date')} {data.get('time_out')}")

    # Build event data matching the curl format
    # Date/time fields use ISO format for proper display in WebEngage dashboard
    # Using _safe_string() for all string fields to filter out placeholder values (-, undefined, etc.)
    event_data = {
        # Time fields (ISO format for eventData)
        "time_in": time_in,
        "time_out": time_out,

        # Store and location
        "store": _safe_string(data.get("store")),
        "city": _safe_string(data.get("city")),

        # Store staff
        "kalki_expert": _safe_string(data.get("kalki_expert")),
        "stylist": _safe_string(data.get("stylist")),

        # Visit context
        "head_count": _safe_number(data.get("head_count")),
        "Floor": _safe_number(data.get("floor")),
        "sale_category": _safe_string(data.get("sale_category")),
        "purpose": _safe_string(data.get("purpose")),
        "occasion": _safe_string(data.get("occasion")),
        "occasion_date": _to_date_string(data.get("occasion_date")),

        # Occasion flags (boolean checkboxes) - ONLY capitalized versions
        # Use capitalized key if present (even if False), otherwise check lowercase
        "Sangeet": _safe_bool(data["Sangeet"] if "Sangeet" in data else data.get("sangeet")),
        "Engagement": _safe_bool(data["Engagement"] if "Engagement" in data else data.get("engagement")),
        "Mehendi": _safe_bool(data["Mehendi"] if "Mehendi" in data else data.get("mehendi")),
        "Reception": _safe_bool(data["Reception"] if "Reception" in data else data.get("reception")),
        "Pheras": _safe_bool(data["Pheras"] if "Pheras" in data else data.get("pheras")),
        "Haldi": _safe_bool(data["Haldi"] if "Haldi" in data else data.get("haldi")),
        "Cocktail": _safe_bool(data["Cocktail"] if "Cocktail" in data else data.get("cocktail")),
        "Festive/Pooja": _safe_bool(data["Festive/Pooja"] if "Festive/Pooja" in data else data.get("festive_pooja")),
        "Trousseau": _safe_bool(data["Trousseau"] if "Trousseau" in data else data.get("trousseau")),

        # Sales intelligence
        "client_visit": _safe_string(data.get("client_visit")),
        "advice_status": _safe_string(data.get("advice_status")),
        "reason": _safe_string(data.get("reason")),
        "potential_status": _safe_string(data.get("potential_status")),
        "potential_date": _to_date_string(data.get("potential_date")),

        # Design codes shown
        "sgcode_1": _safe_string(data.get("sgcode_1")),
        "sgcode_2": _safe_string(data.get("sgcode_2")),
        "sgcode_3": _safe_string(data.get("sgcode_3")),
        "sgcode_4": _safe_string(data.get("sgcode_4")),

        # Outcome
        "remarks": _safe_string(data.get("remarks")),
        "final_status": _safe_string(data.get("final_status")) or "No Purchase",
    }

    payload = {
        "userId": user_id,
        "eventName": "Walked In",
        "eventTime": event_time,
        "eventData": _clean_payload(event_data),
    }

    return _post_event(payload)


def send_purchased_event(data: dict):
    """
    Send "Purchased" event to WebEngage

    This event should be triggered ONLY when a customer makes a purchase.
    Check for order_invoice or final_status indicating a purchase.

    userId = client_number / phone (MANDATORY)

    Matches the curl format:
    {
        "userId": "phone_number",
        "eventName": "Purchased",
        "eventTime": "2026-01-29T14:45:00+05:30",
        "eventData": {
            "final_status": "Completed",
            "cn_ref_invoice": "CN-REF-1023",
            "order_invoice": "INV-88901",
            ...
        }
    }
    """
    # Get phone number as userId
    client_number = data.get("client_number") or data.get("phone")

    if not client_number:
        print("[WebEngage Events] Error: No client_number or phone provided for Purchased event")
        return {"success": False, "error": "client_number (or phone) is required as userId"}

    user_id = _clean_phone_number(client_number)
    if not user_id:
        print(f"[WebEngage Events] Error: Invalid phone number: {client_number}")
        return {"success": False, "error": f"Invalid phone number: {client_number}"}

    # IMPORTANT: eventTime MUST be epoch milliseconds (integer) for WebEngage Events API
    # ISO format does NOT work for eventTime - only epoch ms works
    # Use time_out as the purchase time (when customer checked out)
    event_time = None
    if data.get("date") and data.get("time_out"):
        event_time = _to_epoch_ms(f"{data.get('date')} {data.get('time_out')}")
    elif data.get("date"):
        event_time = _to_epoch_ms(data.get("date"))

    # Fallback to current time in epoch milliseconds if parsing failed
    if not event_time:
        event_time = int(datetime.now(IST).timestamp() * 1000)

    # Build event data matching the curl format
    # eventTime = epoch milliseconds (integer) - REQUIRED for Events API
    # eventData fields = ISO/string format for display
    # Using _safe_string() for all string fields to filter out placeholder values (-, undefined, etc.)
    event_data = {
        "final_status": _safe_string(data.get("final_status")) or "Completed",

        # Store and location
        "store": _safe_string(data.get("store")),
        "city": _safe_string(data.get("city")),

        # Invoice details
        "cn_ref_invoice": _safe_string(data.get("cn_ref_invoice")),
        "order_invoice": _safe_string(data.get("order_invoice")),
        "invoice_order_converted": _safe_string(data.get("invoice_order_converted")),

        # Product info
        "SGcode_invoice_details": _safe_string(data.get("sgcode_invoice_details") or data.get("SGcode_invoice_details")),
        "category": _safe_string(data.get("category")),
        "image_link": _safe_string(data.get("image_link")),

        # Financials
        "product_value": _safe_number(data.get("product_value")),
        "disc_amt": _safe_number(data.get("disc_amt")),
        "discount_approved_by": _safe_string(data.get("discount_approved_by")),
        "courier_charges": _safe_number(data.get("courier_charges")),
        "extra_charges": _safe_number(data.get("extra_charges")),
        "return_amt": _safe_number(data.get("return_amt")),
        "cn_amt_used": _safe_number(data.get("cn_amt_used")),
        "advance_amt": _safe_number(data.get("advance_amt")),
        "pending_amt": _safe_number(data.get("pending_amt")),
        "final_amount": _safe_number(data.get("final_amount")),

        # Dates - in date string format for proper display
        "edd": _to_date_string(data.get("edd")),
        "client_date": _to_date_string(data.get("client_date") or data.get("date")),

        # Operations
        "order_type": _safe_string(data.get("order_type")),
        "payment_verified": _safe_string(data.get("payment_verified")),
        "status": _safe_string(data.get("status")),
        "source": _safe_string(data.get("source")),
        "oc": _safe_string(data.get("oc")),
        "difference_date": _safe_number(data.get("difference_date")),
        "flags": _safe_string(data.get("flags")),
        "spoc_status": _safe_string(data.get("spoc_status")),
        "Sync_Status": _safe_string(data.get("sync_status")) or "Synced",
    }

    payload = {
        "userId": user_id,
        "eventName": "Purchased",
        "eventTime": event_time,
        "eventData": _clean_payload(event_data),
    }

    return _post_event(payload)


def is_purchase_record(data: dict) -> bool:
    """
    Determine if a record represents a purchase.

    Returns True if:
    - order_invoice is present and not empty
    - OR final_status indicates a purchase (e.g., "Convert", "Completed", etc.)
    """
    # Check if order_invoice exists
    order_invoice = data.get("order_invoice")
    if order_invoice and str(order_invoice).strip() and str(order_invoice).strip() != '-':
        return True

    # Check final_status for purchase indicators
    final_status = data.get("final_status")
    if final_status:
        status_lower = str(final_status).strip().lower()

        # EXCLUDE negative statuses first (these are NOT purchases)
        negative_indicators = [
            "not convert",
            "no convert",
            "not completed",
            "not purchase",
            "cancelled",
            "canceled",
            "failed",
            "rejected",
            "returned",
            "follow-up",
            "follow up",
            "browsing",
            "pending",
        ]
        for neg in negative_indicators:
            if neg in status_lower:
                return False

        # Check for positive purchase indicators
        purchase_indicators = [
            "convert",
            "completed",
            "purchase",
            "bought",
            "sold",
            "invoiced",
        ]
        for indicator in purchase_indicators:
            if indicator in status_lower:
                return True

    # Check if there's a final_amount > 0 (indicates purchase)
    final_amount = data.get("final_amount")
    if final_amount:
        try:
            if float(final_amount) > 0:
                return True
        except (ValueError, TypeError):
            pass

    return False
