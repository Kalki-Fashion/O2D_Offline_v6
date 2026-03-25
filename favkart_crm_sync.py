"""
Favkart CRM Sync Integration Module

Sends order data to the Favkart CRM API whenever a record is
successfully synced from Google Sheets to the database.

API: POST https://crm.favkart.com/kalki/api/v1/CO2DOfflineOrders
Auth: X-Api-Key header

Usage:
    from favkart_crm_sync import send_to_favkart_crm

    result = send_to_favkart_crm(mapped_data, store_name)
"""

import os
import time
import requests
from dotenv import load_dotenv

load_dotenv()

# =====================================================
# CONFIGURATION
# =====================================================

CRM_API_URL = os.getenv("FAVKART_CRM_API_URL", "https://crm.favkart.com/kalki/api/v1/CO2DOfflineOrders")
CRM_API_KEY = os.getenv("FAVKART_CRM_API_KEY", "")

HEADERS = {
    "Content-Type": "application/json",
    "X-Api-Key": CRM_API_KEY,
}

# Enable/disable (mirrors WebEngage pattern so it can be toggled)
CRM_SYNC_ENABLED = True

# Retry settings — only for network/5xx errors, NOT 4xx validation failures
MAX_RETRIES = 2
RETRY_DELAY_SECONDS = 1

# Set to True to print the full payload for every record (useful while debugging enums)
DEBUG_PAYLOAD = True


# =====================================================
# HELPERS
# =====================================================

def _safe_str(value) -> str:
    """Return a clean string or empty string for falsy/placeholder values."""
    if value is None:
        return ""
    s = str(value).strip()
    if s in ("-", "N/A", "n/a", "undefined", "null", "None"):
        return ""
    return s


def _safe_int(value) -> int:
    """Return integer or 0."""
    try:
        return int(float(str(value).strip()))
    except (ValueError, TypeError):
        return 0


def _safe_number(value):
    """Return float or None."""
    if value is None or str(value).strip() in ("", "-", "N/A", "undefined"):
        return None
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return None


# =====================================================
# ENUM NORMALISERS
# Uses exact CRM API enum values. Pass-through with
# case-insensitive matching + fuzzy fallbacks.
# =====================================================

# --- finalStatus ---
# Valid values: "Convert", "Not Convert"
_FINAL_STATUS_MAP = {
    "convert bill":     "Convert",
    "convert":          "Convert",
    "converted":        "Convert",
    "invoiced":         "Convert",
    "purchased":        "Convert",
    "sold":             "Convert",
    "completed":        "Convert",
    "billed":           "Convert",
    "not convert":      "Not Convert",
    "not converted":    "Not Convert",
    "not completed":    "Not Convert",
    "cancelled":        "Not Convert",
    "canceled":         "Not Convert",
    "rejected":         "Not Convert",
    "returned":         "Not Convert",
}


def _normalize_final_status(raw: str) -> str:
    """Map to CRM finalStatus enum. Valid values: 'Convert', 'Not Convert'."""
    if not raw:
        return "Not Convert"

    lower = raw.strip().lower()

    if lower in _FINAL_STATUS_MAP:
        return _FINAL_STATUS_MAP[lower]

    if "not convert" in lower or "not complete" in lower:
        return "Not Convert"
    if "cancel" in lower or "reject" in lower or "return" in lower or "walk" in lower:
        return "Not Convert"
    if "convert" in lower or "invoice" in lower or "bill" in lower or "sold" in lower:
        return "Convert"

    print(f"[FavkartCRM] ⚠ Unknown finalStatus raw='{raw}' → sending 'Not Convert' (add to map if needed)")
    return "Not Convert"


# --- status ---
# Valid values: Processing, Cancelled, Refunded, Credit Note, More Client,
#               Direct Delivery, Marketing Bill, Convert bill, Exchange,
#               Void Bill, Others
_STATUS_CANONICAL = {v.lower(): v for v in [
    "Processing", "Cancelled", "Refunded", "Credit Note", "More Client",
    "Direct Delivery", "Marketing Bill", "Convert bill", "Exchange",
    "Void Bill", "Others",
]}


def _normalize_status(raw: str) -> str:
    """Map to CRM status enum. Falls back to 'Others' for unrecognised values."""
    if not raw:
        return "Others"

    lower = raw.strip().lower()

    if lower in _STATUS_CANONICAL:
        return _STATUS_CANONICAL[lower]

    if "cancel" in lower:
        return "Cancelled"
    if "refund" in lower:
        return "Refunded"
    if "credit" in lower:
        return "Credit Note"
    if "more client" in lower or "more_client" in lower:
        return "More Client"
    if "direct" in lower and "deliver" in lower:
        return "Direct Delivery"
    if "marketing" in lower:
        return "Marketing Bill"
    if "convert" in lower:
        return "Convert bill"
    if "exchange" in lower:
        return "Exchange"
    if "void" in lower:
        return "Void Bill"
    if "process" in lower:
        return "Processing"

    print(f"[FavkartCRM] ⚠ Unknown status raw='{raw}' → sending 'Others' (add to map if needed)")
    return "Others"


# --- source ---
# Valid values: OTR, HP, Supplier, TNA
_SOURCE_CANONICAL = {v.lower(): v for v in ["OTR", "HP", "Supplier", "TNA"]}


def _normalize_source(raw: str) -> str:
    """Map to CRM source enum. Valid values: 'OTR', 'HP', 'Supplier', 'TNA'."""
    if not raw:
        return "OTR"

    lower = raw.strip().lower()

    if lower in _SOURCE_CANONICAL:
        return _SOURCE_CANONICAL[lower]

    if "hp" == lower or "house" in lower or "party" in lower:
        return "HP"
    if "supplier" in lower or "sup" in lower:
        return "Supplier"
    if "tna" in lower or "transfer" in lower:
        return "TNA"

    print(f"[FavkartCRM] ⚠ Unknown source raw='{raw}' → sending 'OTR' (add to map if needed)")
    return "OTR"


# --- sPOCStatus ---
# Valid values (exact): Shipped, More Client, FALSE, Cancelled, Ready for Trial,
#   Credit Note, QC Pending, Refunded, Re-alteration, Exchange, Convert bill,
#   Void Bill, Trial, Store, Others, Given to OC, Order Form Pending, Re-Work,
#   Out For Trial, Order Confirmed, Alteration, Sold - Not Received,
#   Order Sent - Not Confirmed, Delivered, Order on Hold, Outsource,
#   Dispatched to Store, Online, TNA (Transfer Pending), Off The Rack, Transfer
_SPOC_STATUS_CANONICAL = {v.lower(): v for v in [
    "Shipped", "More Client", "FALSE", "Cancelled", "Ready for Trial",
    "Credit Note", "QC Pending", "Refunded", "Re-alteration", "Exchange",
    "Convert bill", "Void Bill", "Trial", "Store", "Others", "Given to OC",
    "Order Form Pending", "Re-Work", "Out For Trial", "Order Confirmed",
    "Alteration", "Sold - Not Received", "Order Sent - Not Confirmed",
    "Delivered", "Order on Hold", "Outsource", "Dispatched to Store",
    "Online", "TNA (Transfer Pending)", "Off The Rack", "Transfer",
]}


def _normalize_spoc_status(raw: str) -> str:
    """Map to CRM sPOCStatus enum. Falls back to 'Others' for unrecognised values."""
    if not raw:
        return "Others"

    lower = raw.strip().lower()

    if lower in _SPOC_STATUS_CANONICAL:
        return _SPOC_STATUS_CANONICAL[lower]

    # Fuzzy fallbacks
    if "cancel" in lower:
        return "Cancelled"
    if "dispatch" in lower and "store" in lower:
        return "Dispatched to Store"
    if "ship" in lower:
        return "Shipped"
    if "deliver" in lower:
        return "Delivered"
    if "credit" in lower:
        return "Credit Note"
    if "refund" in lower:
        return "Refunded"
    if "exchange" in lower:
        return "Exchange"
    if "void" in lower:
        return "Void Bill"
    if "convert" in lower:
        return "Convert bill"
    if "qc" in lower:
        return "QC Pending"
    if "re-alter" in lower or "realteration" in lower or "re alter" in lower:
        return "Re-alteration"
    if "alteration" in lower:
        return "Alteration"
    if "out for trial" in lower:
        return "Out For Trial"
    if "ready" in lower and "trial" in lower:
        return "Ready for Trial"
    if "trial" in lower:
        return "Trial"
    if "order form" in lower:
        return "Order Form Pending"
    if "order confirmed" in lower or "order_confirmed" in lower:
        return "Order Confirmed"
    if "order on hold" in lower or "on hold" in lower:
        return "Order on Hold"
    if "order sent" in lower:
        return "Order Sent - Not Confirmed"
    if "sold" in lower and "not" in lower:
        return "Sold - Not Received"
    if "given to oc" in lower or "given_to_oc" in lower:
        return "Given to OC"
    if "re-work" in lower or "rework" in lower:
        return "Re-Work"
    if "outsource" in lower:
        return "Outsource"
    if "more client" in lower:
        return "More Client"
    if "store" in lower:
        return "Store"
    if "online" in lower:
        return "Online"
    if "tna" in lower:
        return "TNA (Transfer Pending)"
    if "off the rack" in lower or "otr" in lower:
        return "Off The Rack"
    if "transfer" in lower:
        return "Transfer"
    if lower in ("false", "0", "no"):
        return "FALSE"

    print(f"[FavkartCRM] ⚠ Unknown sPOCStatus raw='{raw}' → sending 'Others' (add to map if needed)")
    return "Others"


# =====================================================
# PAYLOAD BUILDER
# =====================================================

def _build_payload(data: dict, store_name: str) -> dict:
    """Map internal DB field names to the Favkart CRM API payload."""
    client_name = _safe_str(data.get("client_name"))
    store = _safe_str(store_name or data.get("store", ""))

    # Format order date as YYYY-MM-DD
    raw_date = data.get("date")
    order_date = ""
    if raw_date:
        try:
            from datetime import date, datetime
            if isinstance(raw_date, (date, datetime)):
                order_date = raw_date.strftime("%Y-%m-%d")
            else:
                s = str(raw_date).strip()
                for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
                    try:
                        order_date = datetime.strptime(s, fmt).strftime("%Y-%m-%d")
                        break
                    except ValueError:
                        continue
                if not order_date:
                    order_date = s
        except Exception:
            order_date = str(raw_date)

    final_amount = _safe_number(data.get("final_amount"))

    raw_final_status = _safe_str(data.get("final_status"))
    raw_status       = _safe_str(data.get("status"))
    raw_source       = _safe_str(data.get("source"))
    raw_spoc         = _safe_str(data.get("spoc_status"))
    norm_final_status = _normalize_final_status(raw_final_status)
    norm_status       = _normalize_status(raw_status)
    norm_source       = _normalize_source(raw_source)
    norm_spoc         = _normalize_spoc_status(raw_spoc)

    if DEBUG_PAYLOAD:
        print(
            f"[FavkartCRM][DEBUG] {data.get('client_number')} | "
            f"finalStatus: '{raw_final_status}'→'{norm_final_status}' | "
            f"status: '{raw_status}'→'{norm_status}' | "
            f"source: '{raw_source}'→'{norm_source}' | "
            f"sPOCStatus: '{raw_spoc}'→'{norm_spoc}'"
        )

    payload = {
        "name":                   client_name,
        "clientName":             client_name,
        "clientNumber":           _safe_str(data.get("client_number")),
        "store":                  store,
        "orderDate":              order_date,
        "kalkiExpert":            _safe_str(data.get("kalki_expert")),
        "stylist":                _safe_str(data.get("stylist")),
        "country":                _safe_str(data.get("country")) or "India",
        "city":                   _safe_str(data.get("city")),
        "clientRegion":           _safe_str(data.get("client_region")),
        "clientVisit":            _safe_int(data.get("client_visit")),
        "saleCategory":           _safe_str(data.get("sale_category")),
        "nBDCRR":                 _safe_str(data.get("nbd_crr")),
        "sGCode1":                _safe_str(data.get("sgcode_1")),
        "sGCode2":                _safe_str(data.get("sgcode_2")),
        "sGCode3":                _safe_str(data.get("sgcode_3")),
        "sGCode4":                _safe_str(data.get("sgcode_4")),
        "finalStatus":            norm_final_status,
        "status":                 norm_status,
        "orderInvoice":           _safe_str(data.get("order_invoice")),
        "invoiceOrderConverted":  _safe_str(data.get("invoice_order_converted")),
        "sGCodeInvoiceDetails":   _safe_str(data.get("sgcode_invoice_details")),
        "source":                 norm_source,
        "sPOCStatus":             norm_spoc,
        "finalAmount":            final_amount if final_amount is not None else 0,
    }
    return payload


# =====================================================
# CORE SEND FUNCTION
# =====================================================

def send_to_favkart_crm(data: dict, store_name: str = None) -> dict:
    """
    Send a single record to the Favkart CRM API.

    Returns:
        dict with keys: success (bool), status_code (int|None), error (str|None)
    """
    if not CRM_SYNC_ENABLED:
        return {"success": False, "error": "Favkart CRM sync is disabled"}

    if not CRM_API_KEY:
        return {"success": False, "error": "FAVKART_CRM_API_KEY not configured"}

    client_number = data.get("client_number")
    if not client_number:
        return {"success": False, "error": "No client_number in record"}

    payload = _build_payload(data, store_name)

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = requests.post(
                CRM_API_URL,
                headers=HEADERS,
                json=payload,
                timeout=10,
            )
            if response.ok:
                print(f"[FavkartCRM] ✅ Sent for {client_number} (HTTP {response.status_code})")
                return {"success": True, "status_code": response.status_code}
            else:
                error_msg = f"HTTP {response.status_code}: {response.text[:300]}"
                print(f"[FavkartCRM] ❌ Failed for {client_number}: {error_msg}")
                # Don't retry 4xx — it's a validation error, retrying won't help
                if 400 <= response.status_code < 500:
                    return {"success": False, "status_code": response.status_code, "error": error_msg}
                # Retry on 5xx / transient errors
                if attempt < MAX_RETRIES:
                    wait = RETRY_DELAY_SECONDS * (2 ** attempt)
                    print(f"[FavkartCRM] Retrying in {wait}s (attempt {attempt + 1}/{MAX_RETRIES})...")
                    time.sleep(wait)
                    continue
                return {"success": False, "status_code": response.status_code, "error": error_msg}

        except requests.exceptions.Timeout:
            error_msg = "Request timed out"
            print(f"[FavkartCRM] ⏱ Timeout for {client_number} (attempt {attempt + 1})")
        except requests.exceptions.ConnectionError as e:
            error_msg = f"Connection error: {e}"
            print(f"[FavkartCRM] 🔌 Connection error for {client_number} (attempt {attempt + 1})")
        except Exception as e:
            error_msg = str(e)
            print(f"[FavkartCRM] 💥 Exception for {client_number}: {e}")

        if attempt < MAX_RETRIES:
            time.sleep(RETRY_DELAY_SECONDS * (2 ** attempt))

    return {"success": False, "error": error_msg}


# =====================================================
# BATCH SEND
# =====================================================

def send_batch_to_favkart_crm(records: list, store_name: str = None) -> dict:
    """Send a batch of records to the Favkart CRM API."""
    if not records:
        return {"success": True, "sent": 0, "failed": 0, "errors": []}

    sent = 0
    failed = 0
    errors = []

    for record in records:
        result = send_to_favkart_crm(record, store_name)
        if result.get("success"):
            sent += 1
        else:
            failed += 1
            errors.append(f"{record.get('client_number', 'unknown')}: {result.get('error', 'unknown error')}")

    print(f"[FavkartCRM] Batch done: {sent} sent, {failed} failed out of {len(records)}")
    return {
        "success": failed == 0,
        "sent": sent,
        "failed": failed,
        "total": len(records),
        "errors": errors[:20],
    }


# =====================================================
# TOGGLE HELPERS
# =====================================================

def enable_crm_sync():
    global CRM_SYNC_ENABLED
    CRM_SYNC_ENABLED = True
    print("[FavkartCRM] Sync ENABLED")


def disable_crm_sync():
    global CRM_SYNC_ENABLED
    CRM_SYNC_ENABLED = False
    print("[FavkartCRM] Sync DISABLED")


def is_crm_sync_enabled() -> bool:
    return CRM_SYNC_ENABLED and bool(CRM_API_KEY)
