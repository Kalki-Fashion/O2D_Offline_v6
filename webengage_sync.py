"""
WebEngage Sync Integration Module

This module handles sending data to WebEngage when records are synced from
Google Sheets to the database.

Flow:
1. When sync_main_tab_to_db() syncs a record to DB
2. This module is called to send data to WebEngage:
   - Always send User Profile update
   - Always send "Walked In" event (every walk-in)
   - Conditionally send "Purchased" event (only if purchase detected)

Usage:
    from webengage_sync import process_webengage_sync

    # After syncing a record to DB:
    result = process_webengage_sync(mapped_data, store_name)
"""

import threading
from queue import Queue
import time
from datetime import datetime, timezone, timedelta

# Import WebEngage modules
import sys

try:
    from webengage_users import upsert_user_profile
    from webengage_events import send_walked_in_event, send_purchased_event, is_purchase_record
    WEBENGAGE_ENABLED = True
    print("[WebEngage Sync] Modules imported successfully - WEBENGAGE_ENABLED = True")
except Exception as e:
    print(f"[WebEngage Sync] Warning: Could not import WebEngage modules: {e}")
    WEBENGAGE_ENABLED = False

# =====================================================
# CONFIGURATION
# =====================================================

# Enable/disable WebEngage sync (can be toggled)
WEBENGAGE_SYNC_ENABLED = True

# Batch processing settings
BATCH_SIZE = 10  # Process in batches of 10
BATCH_DELAY_SECONDS = 0.5  # Delay between batches to avoid rate limits

# Retry settings
MAX_RETRIES = 2
RETRY_DELAY_SECONDS = 1

# IST timezone
IST = timezone(timedelta(hours=5, minutes=30))


# =====================================================
# SYNC FUNCTIONS
# =====================================================

def process_webengage_sync(data: dict, store_name: str = None) -> dict:
    """
    Process a single record and send to WebEngage.

    This function should be called after a record is successfully synced to the database.

    Args:
        data: The mapped data dictionary (same format as what's inserted into DB)
        store_name: The store name (e.g., "santacruz", "delhi")

    Returns:
        dict with success status and details of each API call
    """
    if not WEBENGAGE_ENABLED:
        print("[WebEngage Sync] SKIPPED - WebEngage modules not available")
        return {
            "success": False,
            "error": "WebEngage modules not available",
            "user_result": None,
            "walkin_result": None,
            "purchase_result": None
        }

    if not WEBENGAGE_SYNC_ENABLED:
        print("[WebEngage Sync] SKIPPED - WebEngage sync is disabled")
        return {
            "success": False,
            "error": "WebEngage sync is disabled",
            "user_result": None,
            "walkin_result": None,
            "purchase_result": None
        }

    # Validate required data
    client_number = data.get("client_number")
    if not client_number:
        print(f"[WebEngage Sync] SKIPPED - no client_number in record")
        return {
            "success": False,
            "error": "No client_number in record",
            "user_result": None,
            "walkin_result": None,
            "purchase_result": None
        }

    # Add store name to data if provided (create a copy to avoid modifying original)
    sync_data = dict(data)
    if store_name:
        sync_data["store"] = store_name

    results = {
        "success": True,
        "user_result": None,
        "walkin_result": None,
        "purchase_result": None,
        "errors": []
    }

    # 1. ALWAYS send User Profile update
    # NOTE: Using default argument binding (d=sync_data) to capture value, not reference
    try:
        current_data = sync_data
        user_result = _retry_api_call(lambda d=current_data: upsert_user_profile(d))
        results["user_result"] = user_result
        if not user_result.get("success"):
            results["errors"].append(f"User profile: {user_result.get('error')}")
            print(f"[WebEngage Sync] ❌ User Profile FAILED for {client_number}: {user_result.get('error')}")
    except Exception as e:
        results["errors"].append(f"User profile exception: {str(e)}")
        print(f"[WebEngage Sync] ❌ User Profile EXCEPTION for {client_number}: {e}")

    # 2. ALWAYS send "Walked In" event (every walk-in, purchase or not)
    # NOTE: Using default argument binding (d=sync_data) to capture value, not reference
    try:
        current_data = sync_data
        walkin_result = _retry_api_call(lambda d=current_data: send_walked_in_event(d))
        results["walkin_result"] = walkin_result
        if not walkin_result.get("success"):
            results["errors"].append(f"Walked In event: {walkin_result.get('error')}")
            print(f"[WebEngage Sync] ❌ Walked In event FAILED for {client_number}: {walkin_result.get('error')}")
    except Exception as e:
        results["errors"].append(f"Walked In event exception: {str(e)}")
        print(f"[WebEngage Sync] ❌ Walked In event EXCEPTION for {client_number}: {e}")

    # 3. CONDITIONALLY send "Purchased" event (only if purchase detected)
    # NOTE: Using default argument binding (d=sync_data) to capture value, not reference
    is_purchase = is_purchase_record(sync_data)
    if is_purchase:
        try:
            current_data = sync_data
            purchase_result = _retry_api_call(lambda d=current_data: send_purchased_event(d))
            results["purchase_result"] = purchase_result
            if not purchase_result.get("success"):
                results["errors"].append(f"Purchased event: {purchase_result.get('error')}")
                print(f"[WebEngage Sync] ❌ Purchased event FAILED for {client_number}: {purchase_result.get('error')}")
        except Exception as e:
            results["errors"].append(f"Purchased event exception: {str(e)}")
            print(f"[WebEngage Sync] ❌ Purchased event EXCEPTION for {client_number}: {e}")

    # Determine overall success
    results["success"] = len(results["errors"]) == 0
    return results


def process_webengage_batch(records: list, store_name: str = None) -> dict:
    """
    Process multiple records in batch for WebEngage sync.

    Args:
        records: List of mapped data dictionaries
        store_name: The store name

    Returns:
        dict with batch processing results
    """
    if not WEBENGAGE_ENABLED or not WEBENGAGE_SYNC_ENABLED:
        return {
            "success": False,
            "processed": 0,
            "failed": len(records),
            "errors": ["WebEngage sync not available or disabled"]
        }

    if not records:
        return {
            "success": True,
            "processed": 0,
            "failed": 0,
            "errors": []
        }

    total = len(records)
    processed = 0
    failed = 0
    errors = []

    print(f"[WebEngage Sync] Starting batch processing of {total} records for {store_name or 'unknown store'}")

    # Process in smaller batches
    for i in range(0, total, BATCH_SIZE):
        batch = records[i:i + BATCH_SIZE]
        batch_num = (i // BATCH_SIZE) + 1
        total_batches = (total + BATCH_SIZE - 1) // BATCH_SIZE

        print(f"[WebEngage Sync] Processing batch {batch_num}/{total_batches} ({len(batch)} records)")

        for record in batch:
            try:
                result = process_webengage_sync(record, store_name)
                if result.get("success"):
                    processed += 1
                else:
                    failed += 1
                    if result.get("errors"):
                        errors.extend(result["errors"][:2])  # Limit errors per record
            except Exception as e:
                failed += 1
                errors.append(f"Record processing error: {str(e)}")
                print(f"[WebEngage Sync] Record error: {e}")

        # Delay between batches to avoid rate limits
        if i + BATCH_SIZE < total:
            time.sleep(BATCH_DELAY_SECONDS)

    print(f"[WebEngage Sync] Batch complete: {processed} processed, {failed} failed out of {total}")

    return {
        "success": failed == 0,
        "processed": processed,
        "failed": failed,
        "total": total,
        "errors": errors[:20]  # Limit total errors returned
    }


def process_webengage_batch_deduplicated(records: list, store_name: str = None) -> dict:
    """
    Process multiple records with DEDUPLICATION for WebEngage sync.

    This function intelligently handles multiple products from the same customer:
    - User Profile: Sent ONCE per unique client_number
    - Walked In event: Sent ONCE per unique client + date + time_in combination
    - Purchased event: Sent for EACH product/record (one per row)

    This prevents duplicate User Profile and Walked In events when a customer
    buys multiple products in one visit.

    Args:
        records: List of mapped data dictionaries
        store_name: The store name

    Returns:
        dict with batch processing results
    """
    if not WEBENGAGE_ENABLED or not WEBENGAGE_SYNC_ENABLED:
        return {
            "success": False,
            "processed": 0,
            "failed": len(records),
            "errors": ["WebEngage sync not available or disabled"]
        }

    if not records:
        return {
            "success": True,
            "processed": 0,
            "failed": 0,
            "errors": []
        }

    total = len(records)
    errors = []

    # Track what we've already sent to avoid duplicates
    user_profiles_sent = set()  # client_numbers that have had User Profile sent
    walkin_events_sent = set()  # (client_number, date, time_in) tuples that have had Walked In sent

    # Counters
    user_profile_count = 0
    walkin_count = 0
    purchase_count = 0
    purchase_failed = 0

    print(f"[WebEngage Sync] Starting batch: {total} records for {store_name or 'unknown store'}")

    for idx, record in enumerate(records):
        client_number = record.get("client_number")
        if not client_number:
            errors.append(f"Record {idx}: No client_number")
            continue

        # Add store name to data
        sync_data = dict(record)
        if store_name:
            sync_data["store"] = store_name

        # Create unique keys for deduplication
        date_val = record.get("date", "")
        time_in_val = record.get("time_in", "")
        walkin_key = (client_number, date_val, time_in_val)

        # 1. USER PROFILE - Send only ONCE per unique client_number
        if client_number not in user_profiles_sent:
            try:
                current_data = sync_data
                user_result = _retry_api_call(lambda d=current_data: upsert_user_profile(d))
                if user_result.get("success"):
                    user_profiles_sent.add(client_number)
                    user_profile_count += 1
                else:
                    errors.append(f"User profile {client_number}: {user_result.get('error')}")
                    print(f"[WebEngage Sync] ❌ User Profile FAILED for {client_number}")
            except Exception as e:
                errors.append(f"User profile {client_number}: {str(e)}")
                print(f"[WebEngage Sync] ❌ User Profile EXCEPTION for {client_number}: {e}")

        # 2. WALKED IN EVENT - Send only ONCE per unique client + date + time_in
        if walkin_key not in walkin_events_sent:
            try:
                current_data = sync_data
                walkin_result = _retry_api_call(lambda d=current_data: send_walked_in_event(d))
                if walkin_result.get("success"):
                    walkin_events_sent.add(walkin_key)
                    walkin_count += 1
                else:
                    errors.append(f"Walked In {client_number}: {walkin_result.get('error')}")
                    print(f"[WebEngage Sync] ❌ Walked In FAILED for {client_number}")
            except Exception as e:
                errors.append(f"Walked In {client_number}: {str(e)}")
                print(f"[WebEngage Sync] ❌ Walked In EXCEPTION for {client_number}: {e}")

        # 3. PURCHASED EVENT - Send for EACH product (no deduplication)
        if is_purchase_record(sync_data):
            try:
                current_data = sync_data
                purchase_result = _retry_api_call(lambda d=current_data: send_purchased_event(d))
                if purchase_result.get("success"):
                    purchase_count += 1
                else:
                    purchase_failed += 1
                    errors.append(f"Purchased {client_number}: {purchase_result.get('error')}")
                    print(f"[WebEngage Sync] ❌ Purchased FAILED for {client_number}")
            except Exception as e:
                purchase_failed += 1
                errors.append(f"Purchased {client_number}: {str(e)}")
                print(f"[WebEngage Sync] ❌ Purchased EXCEPTION for {client_number}: {e}")

    # Summary
    print(f"[WebEngage Sync] Done: {total} records | Profiles: {user_profile_count} | Walk-ins: {walkin_count} | Purchases: {purchase_count} | Errors: {len(errors)}")

    return {
        "success": len(errors) == 0,
        "total_records": total,
        "user_profiles_sent": user_profile_count,
        "walkin_events_sent": walkin_count,
        "purchase_events_sent": purchase_count,
        "purchase_events_failed": purchase_failed,
        "errors": errors[:20]
    }


def _retry_api_call(api_func, max_retries: int = MAX_RETRIES) -> dict:
    """
    Retry an API call with exponential backoff.

    Args:
        api_func: Function to call (should return dict with "success" key)
        max_retries: Maximum number of retries

    Returns:
        Result from the API function
    """
    last_result = None

    for attempt in range(max_retries + 1):
        try:
            result = api_func()
            last_result = result

            if result.get("success"):
                return result

            # If not successful, decide whether to retry
            error = result.get("error", "")
            if "timeout" in str(error).lower() or "rate" in str(error).lower():
                if attempt < max_retries:
                    wait_time = RETRY_DELAY_SECONDS * (2 ** attempt)
                    print(f"[WebEngage Sync] Retry {attempt + 1}/{max_retries} after {wait_time}s")
                    time.sleep(wait_time)
                    continue

            # Non-retryable error
            return result

        except Exception as e:
            last_result = {"success": False, "error": str(e)}
            if attempt < max_retries:
                wait_time = RETRY_DELAY_SECONDS * (2 ** attempt)
                print(f"[WebEngage Sync] Exception, retry {attempt + 1}/{max_retries} after {wait_time}s: {e}")
                time.sleep(wait_time)
            else:
                print(f"[WebEngage Sync] All retries failed: {e}")

    return last_result or {"success": False, "error": "All retries failed"}


# =====================================================
# ASYNC PROCESSING (Background Thread)
# =====================================================

# Queue for async processing
_webengage_queue = Queue()
_worker_thread = None
_worker_running = False


def queue_webengage_sync(data: dict, store_name: str = None):
    """
    Queue a record for async WebEngage sync processing.

    This adds the record to a background queue that processes WebEngage
    API calls asynchronously, so it doesn't block the main sync process.

    Args:
        data: The mapped data dictionary
        store_name: The store name
    """
    global _worker_thread, _worker_running

    if not WEBENGAGE_ENABLED or not WEBENGAGE_SYNC_ENABLED:
        return

    # Start worker thread if not running
    if not _worker_running:
        _start_worker_thread()

    # Add to queue
    _webengage_queue.put({"data": data, "store_name": store_name})


def _start_worker_thread():
    """Start the background worker thread for processing WebEngage queue."""
    global _worker_thread, _worker_running

    if _worker_running:
        return

    _worker_running = True
    _worker_thread = threading.Thread(target=_worker_loop, daemon=True)
    _worker_thread.start()
    print("[WebEngage Sync] Background worker thread started")


def _worker_loop():
    """Background worker loop that processes the WebEngage queue."""
    global _worker_running

    print("[WebEngage Sync] Worker loop started")

    while _worker_running:
        try:
            # Get item from queue with timeout
            try:
                item = _webengage_queue.get(timeout=5)
            except:
                continue

            if item is None:
                continue

            data = item.get("data")
            store_name = item.get("store_name")

            if data:
                try:
                    process_webengage_sync(data, store_name)
                except Exception as e:
                    print(f"[WebEngage Sync] Worker error: {e}")

            _webengage_queue.task_done()

            # Small delay to prevent overwhelming the API
            time.sleep(0.1)

        except Exception as e:
            print(f"[WebEngage Sync] Worker loop error: {e}")
            time.sleep(1)

    print("[WebEngage Sync] Worker loop stopped")


def stop_worker_thread():
    """Stop the background worker thread."""
    global _worker_running
    _worker_running = False
    print("[WebEngage Sync] Worker thread stop requested")


def get_queue_size() -> int:
    """Get the current size of the WebEngage sync queue."""
    return _webengage_queue.qsize()


# =====================================================
# SYNC CONTROL
# =====================================================

def enable_webengage_sync():
    """Enable WebEngage sync."""
    global WEBENGAGE_SYNC_ENABLED
    WEBENGAGE_SYNC_ENABLED = True
    print("[WebEngage Sync] Sync ENABLED")


def disable_webengage_sync():
    """Disable WebEngage sync."""
    global WEBENGAGE_SYNC_ENABLED
    WEBENGAGE_SYNC_ENABLED = False
    print("[WebEngage Sync] Sync DISABLED")


def is_webengage_sync_enabled() -> bool:
    """Check if WebEngage sync is enabled."""
    return WEBENGAGE_ENABLED and WEBENGAGE_SYNC_ENABLED


def get_sync_status() -> dict:
    """Get current WebEngage sync status."""
    return {
        "webengage_available": WEBENGAGE_ENABLED,
        "sync_enabled": WEBENGAGE_SYNC_ENABLED,
        "queue_size": get_queue_size(),
        "worker_running": _worker_running
    }
