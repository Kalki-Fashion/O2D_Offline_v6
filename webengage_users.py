from pathlib import Path
from dotenv import load_dotenv
import requests
import os
from datetime import datetime, timezone, timedelta

# =========================
# LOAD .env (WINDOWS SAFE)
# =========================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(dotenv_path=BASE_DIR / ".env")

# =========================
# CONFIG
# =========================

WEBENGAGE_LICENSE_CODE = os.getenv("WEBENGAGE_LICENSE_CODE")
WEBENGAGE_API_KEY = os.getenv("WEBENGAGE_API_KEY")

if not WEBENGAGE_LICENSE_CODE or not WEBENGAGE_API_KEY:
    raise RuntimeError("WebEngage credentials not set in .env file")

WEBENGAGE_USERS_URL = (
    f"https://api.webengage.com/v1/accounts/{WEBENGAGE_LICENSE_CODE}/users"
)

HEADERS = {
    "Authorization": f"Bearer {WEBENGAGE_API_KEY}",
    "Content-Type": "application/json",
}

# =========================
# HELPERS
# =========================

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


def _to_iso_with_offset(dt):
    """
    Convert date/datetime to ISO 8601 format with timezone offset (no colon).
    Format: 2025-08-19T15:45:00+0530 (WebEngage Users API requires this format)

    Note: WebEngage Users API requires yyyy-MM-ddTHH:mm:ssZ format where Z = timezone offset like +0530
    """
    if not dt:
        return None

    IST = timezone(timedelta(hours=5, minutes=30))

    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            # Assume IST if no timezone
            dt = dt.replace(tzinfo=IST)
        # Format with timezone offset (no colon) - strftime %z gives +0530
        return dt.strftime("%Y-%m-%dT%H:%M:%S%z")

    if isinstance(dt, str):
        # Skip placeholder values
        dt_stripped = dt.strip().lower()
        if dt_stripped in ['', '-', 'none', 'null', 'undefined', 'n/a', 'na', '--']:
            return None

        try:
            # Clean up the string - remove timezone info for parsing
            # Normalize AM/PM formatting first
            clean_dt = _normalize_ampm_time(dt.split("+")[0].split("Z")[0].strip())

            # Try parsing various date formats
            # 12-hour AM/PM formats MUST come before 24-hour formats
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
                "%d-%m-%Y %H:%M:%S",
                "%d-%m-%Y %H:%M",
                "%d-%m-%Y",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%z",
            ]:
                try:
                    parsed = datetime.strptime(clean_dt, fmt)
                    # Assume IST
                    parsed = parsed.replace(tzinfo=IST)
                    # Format with timezone offset (no colon)
                    return parsed.strftime("%Y-%m-%dT%H:%M:%S%z")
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
    # Remove any non-digit characters except +
    cleaned = ''.join(c for c in phone_str if c.isdigit() or c == '+')

    # If phone doesn't start with + or country code, assume India (+91)
    if cleaned and not cleaned.startswith('+'):
        if not cleaned.startswith('91') or len(cleaned) == 10:
            cleaned = '+91' + cleaned
        else:
            cleaned = '+' + cleaned

    return cleaned if cleaned else None


def _post_user(payload: dict):
    """Send user data to WebEngage API"""
    try:
        response = requests.post(
            WEBENGAGE_USERS_URL,
            headers=HEADERS,
            json=payload,
            timeout=8,
        )

        if not response.ok:
            raise Exception(
                f"WebEngage User API Error {response.status_code}: {response.text}"
            )

        return {"success": True, "response": response.json()}
    except requests.exceptions.Timeout:
        return {"success": False, "error": "Request timed out"}
    except Exception as e:
        print(f"[WebEngage Users] ❌ {payload.get('userId')}: {str(e)[:120]}")
        return {"success": False, "error": str(e)}


# =========================
# USER UPSERT (PHONE NUMBER = USER ID)
# =========================

def _get_field(data: dict, *field_names):
    """
    Get a field value from data dictionary, trying multiple possible field names.
    This handles case variations and different naming conventions.
    """
    for field in field_names:
        if field in data and data[field] is not None and str(data[field]).strip():
            val = data[field]
            # Skip placeholder values
            if str(val).strip().lower() in ['', '-', 'none', 'null', 'undefined', 'n/a', 'na', '--']:
                continue
            return val
    return None


def _capitalize_store_name(store_name):
    """
    Capitalize store name properly for store_city attribute.
    e.g., "santacruz" -> "Santacruz", "delhi" -> "Delhi"
    """
    if not store_name:
        return None
    return str(store_name).strip().title()


def upsert_user_profile(data: dict):
    """
    Create / Update WebEngage user profile

    userId = client_number / phone (MANDATORY)

    Matches the curl format:
    {
        "userId": "phone_number",
        "firstName": "...",
        "lastName": "...",
        "phone": "+91...",
        "birthDate": "1986-08-19T15:45:00+05:30",
        "email": "...",
        "gender": "female",
        "country": "India",
        "attributes": {
            "age_group": "36-45",
            "anniversary": "1986-08-19T15:45:00+05:30",
            ...
        }
    }

    Field Mapping from Offline Sheet:
    - firstName, lastName: split from client_name
    - phone: client_number
    - birthDate: dob
    - email: email
    - gender: Gender (note capital G in sheet)
    - country: country

    Custom Attributes:
    - age_group: age_group
    - anniversary: anniversary
    - marital_status: marital_status
    - user_city: city
    - store_city: store (store names are city names)
    - value_premium: value_premium
    - client_region: client_region
    - nbd_crr: nbd_crr
    - how_did_you_get_to_know_about_us: how_did_you_get_to_know_about_us
    - last_bill_value: final_amount or product_value
    - last_category_purchased: category
    - last_store_visit_date: date
    - occasion: occasion
    - final_status: final_status
    - purchase source: "Offline" (hardcoded for offline data)
    """

    # Get phone number as userId (primary identifier)
    client_number = _get_field(data, "client_number", "phone", "Phone", "mobile", "Mobile")

    if not client_number:
        print("[WebEngage Users] Error: No client_number or phone provided")
        return {"success": False, "error": "client_number (or phone) is required as userId"}

    # Clean and format phone number
    user_id = _clean_phone_number(client_number)
    if not user_id:
        print(f"[WebEngage Users] Error: Invalid phone number: {client_number}")
        return {"success": False, "error": f"Invalid phone number: {client_number}"}

    # Split client_name into firstName and lastName if not provided separately
    first_name = _get_field(data, "first_name", "firstName", "First_Name", "FirstName")
    last_name = _get_field(data, "last_name", "lastName", "Last_Name", "LastName")

    client_name = _get_field(data, "client_name", "Client_Name", "name", "Name", "customer_name")
    if not first_name and client_name:
        name_parts = str(client_name).strip().split(" ", 1)
        first_name = name_parts[0] if name_parts else None
        last_name = name_parts[1] if len(name_parts) > 1 else None

    # Get gender (handle case variations - sheet might have 'Gender' with capital G)
    gender_val = _get_field(data, "gender", "Gender", "GENDER", "sex", "Sex")
    if gender_val:
        gender_val = str(gender_val).strip().lower()
        # Normalize gender values
        if gender_val in ['m', 'male', 'man']:
            gender_val = 'male'
        elif gender_val in ['f', 'female', 'woman']:
            gender_val = 'female'
        elif gender_val in ['o', 'other', 'others']:
            gender_val = 'other'

    # Get store_city from store name (stores are named after cities)
    store_val = _get_field(data, "store", "store_city", "Store", "Store_City", "store_name")
    store_city = _capitalize_store_name(store_val)

    # Get user_city from city column
    user_city = _get_field(data, "city", "user_city", "City", "User_City", "client_city")
    if user_city:
        user_city = str(user_city).strip().title()

    # Get country
    country_val = _get_field(data, "country", "Country", "COUNTRY")
    if not country_val:
        country_val = "India"  # Default to India

    # Get DOB
    dob_val = _get_field(data, "dob", "DOB", "birthDate", "BirthDate", "birth_date", "date_of_birth")

    # Get email
    email_val = _get_field(data, "email", "Email", "EMAIL", "e_mail", "E_Mail")

    # Get last_bill_value - try multiple column names
    last_bill_value = _safe_number(
        _get_field(data, "last_bill_value", "final_amount", "Final_Amount", "product_value",
                   "Product_Value", "bill_value", "Bill_Value", "total_amount", "Total_Amount")
    )

    # Get last_category_purchased
    last_category = _get_field(data, "last_category_purchased", "category", "Category",
                               "product_category", "Product_Category")

    # Get last_store_visit_date from date column
    last_visit_date = _get_field(data, "last_store_visit_date", "date", "Date", "visit_date", "Visit_Date")

    # Build payload matching the curl format exactly
    payload = {
        # ===== PRIMARY ID =====
        "userId": user_id,

        # ===== SYSTEM FIELDS =====
        "firstName": first_name,
        "lastName": last_name,
        "phone": user_id,  # Phone with country code
        "birthDate": _to_iso_with_offset(dob_val),
        "email": email_val,
        "gender": gender_val,
        "country": country_val,

        # ===== CUSTOM ATTRIBUTES =====
        # NOTE: Attribute names MUST match exactly what's configured in WebEngage dashboard
        "attributes": {
            # User demographics
            "age_group": _get_field(data, "age_group", "Age_Group", "AGE_GROUP"),
            "anniversary_date": _to_iso_with_offset(_get_field(data, "anniversary", "Anniversary", "ANNIVERSARY")),
            "marital_status": _get_field(data, "marital_status", "Marital_Status", "MARITAL_STATUS"),
            "dob": _to_iso_with_offset(dob_val),  # Also as custom attribute (some WebEngage setups need this)

            # Location - WebEngage uses "user city" with space
            "user city": user_city,
            "store_city": store_city,

            # Customer classification
            "value_premium": _get_field(data, "value_premium", "Value_Premium", "VALUE_PREMIUM"),
            "client_region": _get_field(data, "client_region", "Client_Region", "CLIENT_REGION"),
            "nbd_crr": _get_field(data, "nbd_crr", "Nbd_Crr", "NBD_CRR"),
            "how_did_you_get_to_know_about_us": _get_field(data, "how_did_you_get_to_know_about_us",
                                                           "How_Did_You_Get_To_Know_About_Us"),

            # Purchase history - multiple name formats for compatibility
            "last_bill_value": last_bill_value,
            "Last_Bill_Value": last_bill_value,  # Also send with different case
            "last_category_purchased": last_category,
            "Last Category Puchased": last_category,  # Match WebEngage's exact spelling (note: Puchased not Purchased)
            "last_order_created_date": _to_iso_with_offset(last_visit_date),
            "last_store_visit_date": _to_iso_with_offset(last_visit_date),

            # Visit details
            "occasion": _get_field(data, "occasion", "Occasion", "OCCASION"),
            "final_status": _get_field(data, "final_status", "Final_Status", "FINAL_STATUS"),

            # Source - WebEngage uses "Purchase source" with capital P
            "Purchase source": "Offline",
            "source": "Offline",
        },
    }

    # Remove None values from attributes
    payload["attributes"] = {
        k: v for k, v in payload["attributes"].items() if v is not None
    }

    # Remove None values from top-level payload (except attributes)
    payload = {
        k: v for k, v in payload.items()
        if v is not None and (k == "attributes" or v != "")
    }

    # Ensure attributes key exists even if empty
    if "attributes" not in payload:
        payload["attributes"] = {}

    return _post_user(payload)


def _safe_number(value):
    """Safely convert value to number"""
    if value is None:
        return None
    try:
        num = float(value)
        # Return int if it's a whole number
        return int(num) if num == int(num) else num
    except (ValueError, TypeError):
        return None
