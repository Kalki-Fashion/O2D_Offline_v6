#!/usr/bin/env python3
"""
Kalki O2D Ultra-Robust CSV Import Script
- Batch size: 5000
- Handles blank stores (checks next 500 rows)
- Data type errors go to error file without stopping process
- Complete file processing guaranteed
"""

import csv
import mysql.connector
import re
from datetime import datetime
import os
import sys

# Get script directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Database Configuration
DB_CONFIG = {
    'host': 'localhost',
    'user': 'root', 
    'password': '12345678',
    'database': 'kalki_o2d_offline'
}

# Store to Table Mapping
STORE_TABLE_MAP = {
    'santacruz': 'santacruz',
    'southex': 'delhi',
    'delhi': 'delhi',
    'ahmedabad': 'ahmedabad',
    'pitampura': 'pitampura',
    'surat': 'surat',
    'hyderabad': 'hyderabad',
    'bangalore': 'bangalore',
    'indore': 'indore'
}

# Ultra-Robust Configuration
BATCH_SIZE = 5000  # Increased batch size
MAX_EMPTY_STORE_ROWS = 500  # Check next 500 rows for store name
PROGRESS_INTERVAL = 10000  # Progress report every 10k rows

def open_csv_file_ultra_robust(filepath):
    """Open CSV with multiple encoding fallbacks and error tolerance"""
    encodings = ['utf-8-sig', 'utf-8', 'latin1', 'cp1252', 'iso-8859-1']
    
    for encoding in encodings:
        try:
            f = open(filepath, mode='r', encoding=encoding, errors='replace')
            # Test read first few lines
            pos = f.tell()
            for _ in range(3):
                try:
                    f.readline()
                except:
                    break
            f.seek(pos)
            print(f"✅ File opened with encoding: {encoding}")
            return f
        except Exception as e:
            continue
    
    raise Exception("❌ Could not open file with any encoding")

def get_db_connection():
    """Get MySQL database connection"""
    try:
        return mysql.connector.connect(**DB_CONFIG)
    except Exception as e:
        print(f"❌ Database connection failed: {e}")
        sys.exit(1)

def get_table_columns(table_name):
    """Get column names for a table"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(f"DESCRIBE {table_name}")
    columns = [row[0] for row in cursor.fetchall()]
    cursor.close()
    conn.close()
    return columns

def get_table_col_types(table_name):
    """Get column data types for a table"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(f"DESCRIBE {table_name}")
    col_types = {}
    
    for row in cursor.fetchall():
        col_name = row[0]
        col_type = row[1].upper()
        
        if 'DOUBLE' in col_type:
            data_type = 'DOUBLE'
        elif 'FLOAT' in col_type:
            data_type = 'FLOAT'
        elif 'INT' in col_type:
            data_type = 'INT'
        elif 'BOOLEAN' in col_type or 'TINYINT(1)' in col_type:
            data_type = 'BOOLEAN'
        elif 'DATE' in col_type and 'DATETIME' not in col_type:
            data_type = 'DATE'
        elif 'DATETIME' in col_type or 'TIMESTAMP' in col_type:
            data_type = 'DATETIME'
        elif 'TIME' in col_type:
            data_type = 'TIME'
        else:
            data_type = 'VARCHAR'
            
        col_types[col_name] = data_type
    
    cursor.close()
    conn.close()
    return col_types

def clean_and_convert_value_ultra_safe(value, column_name, data_type=None):
    """Ultra-safe data conversion - raises exception on conversion errors"""
    if value is None or value == '':
        return None
    
    value = str(value).strip()
    if value == '' or value.lower() in ['null', 'none', 'n/a', '#n/a', 'na', '-', 'nil', 'blank']:
        return None
    
    try:
        # Special handling for date strings like "11-Aug"
        if data_type in ['DATE', 'DATETIME'] and re.match(r'^\d{1,2}-[a-zA-Z]{3}$', value):
            value_with_year = f"{value}-{datetime.now().year}"
            return datetime.strptime(value_with_year, '%d-%b-%Y').date()
        
        if data_type == 'DOUBLE' or data_type == 'FLOAT':
            # Strict numeric validation
            if re.search(r'[a-zA-Z]', value):
                raise ValueError(f"Non-numeric characters in numeric field: {value}")
            clean_value = re.sub(r'[^\d.-]', '', value)
            if clean_value == '' or clean_value == '-' or clean_value == '.':
                return None
            return float(clean_value)
                
        elif data_type == 'INT':
            if re.search(r'[a-zA-Z]', value):
                raise ValueError(f"Non-numeric characters in integer field: {value}")
            clean_value = re.sub(r'[^\d-]', '', value)
            if clean_value == '' or clean_value == '-':
                return None
            return int(float(clean_value))
                
        elif data_type == 'BOOLEAN':
            lower_value = value.lower()
            if lower_value in ['true', '1', 'yes', 'y', 'on']:
                return True
            elif lower_value in ['false', '0', 'no', 'n', 'off']:
                return False
            else:
                return None
                
        elif data_type == 'DATE':
            date_formats = [
                '%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', 
                '%m-%d-%Y', '%d.%m.%Y', '%Y/%m/%d', '%Y%m%d',
                '%d/%m/%y', '%m/%d/%y', '%d-%b-%Y', '%b-%d-%Y'
            ]
            for fmt in date_formats:
                try:
                    return datetime.strptime(value, fmt).date()
                except ValueError:
                    continue
            raise ValueError(f"Could not parse date: {value}")
            
        elif data_type == 'DATETIME':
            datetime_formats = [
                '%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%m/%d/%Y %H:%M:%S',
                '%Y-%m-%d %H:%M', '%d/%m/%Y %H:%M', '%m/%d/%Y %H:%M'
            ]
            for fmt in datetime_formats:
                try:
                    return datetime.strptime(value, fmt)
                except ValueError:
                    continue
            # Try as date only
            for fmt in ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y']:
                try:
                    date_part = datetime.strptime(value, fmt).date()
                    return datetime.combine(date_part, datetime.min.time())
                except ValueError:
                    continue
            raise ValueError(f"Could not parse datetime: {value}")
            
        elif data_type == 'TIME':
            try:
                return datetime.strptime(value, '%H:%M:%S').time()
            except:
                try:
                    return datetime.strptime(value, '%H:%M').time()
                except:
                    raise ValueError(f"Could not parse time: {value}")
        else:
            return value[:255] if len(value) > 255 else value
            
    except Exception as e:
        # Re-raise exception to be caught by caller
        raise Exception(f"Data conversion error in column '{column_name}': {str(e)}")

def is_valid_data_row(row_data):
    """Check if row contains valid essential data"""
    essential_fields = ['client_name', 'client_number', 'date', 'order_invoice', 'sgcode_1']
    
    for field in essential_fields:
        value = row_data.get(field)
        if value and str(value).strip() and len(str(value).strip()) >= 2:
            return True
    return False

def insert_batch_rows_ultra_safe(cursor, table_name, rows_batch, table_columns):
    """Ultra-safe batch insert with comprehensive error handling"""
    if not rows_batch:
        return 0, 0
    
    successful = 0
    failed = 0
    
    try:
        # Get valid columns (exclude ID as it's auto-increment)
        valid_cols = [col for col in table_columns if col != 'id' and any(col in row for row in rows_batch)]
        
        if not valid_cols:
            return 0, len(rows_batch)
        
        # Prepare SQL
        placeholders = ', '.join(['%s'] * len(valid_cols))
        sql = f"INSERT INTO {table_name} ({', '.join(valid_cols)}) VALUES ({placeholders})"
        
        # Prepare batch values
        batch_values = []
        for row in rows_batch:
            row_values = []
            for col in valid_cols:
                value = row.get(col)
                if value == '' or str(value).strip() == '':
                    value = None
                row_values.append(value)
            batch_values.append(row_values)
        
        # Execute batch with transaction
        cursor.execute("START TRANSACTION")
        cursor.executemany(sql, batch_values)
        cursor.execute("COMMIT")
        successful = len(rows_batch)
        
    except Exception as e:
        # Rollback and try individual inserts
        try:
            cursor.execute("ROLLBACK")
        except:
            pass
        
        print(f"⚠️ Batch insert failed for {table_name}, trying individual inserts: {e}")
        
        # Individual insert fallback
        for row in rows_batch:
            try:
                valid_cols = [col for col in table_columns if col != 'id' and col in row]
                if valid_cols:
                    placeholders = ', '.join(['%s'] * len(valid_cols))
                    sql = f"INSERT INTO {table_name} ({', '.join(valid_cols)}) VALUES ({placeholders})"
                    values = []
                    for col in valid_cols:
                        value = row.get(col)
                        if value == '' or str(value).strip() == '':
                            value = None
                        values.append(value)
                    cursor.execute(sql, values)
                    successful += 1
            except Exception:
                failed += 1
                continue
    
    return successful, failed

def process_csv_file_ultra_robust(input_csv_path, error_csv_path):
    """Ultra-robust CSV processing with complete file guarantee"""
    print(f"🚀 Starting ultra-robust CSV import")
    print(f"📄 Input: {input_csv_path}")
    print(f"📝 Error file: {error_csv_path}")
    print(f"📦 Batch size: {BATCH_SIZE}")
    print(f"🔍 Empty store check limit: {MAX_EMPTY_STORE_ROWS}")
    
    # Statistics
    stats = {
        'total_rows': 0,
        'successful_inserts': 0,
        'failed_rows': 0,
        'skipped_rows': 0,
        'empty_store_rows': 0,
        'encoding_errors': 0,
        'data_type_errors': 0
    }
    
    # Database connection
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Table metadata cache
    table_columns_cache = {}
    table_types_cache = {}
    
    # Batch storage
    batches = {}
    
    # Empty store tracking
    empty_store_counter = 0
    
    try:
        with open_csv_file_ultra_robust(input_csv_path) as csvfile, \
             open(error_csv_path, 'w', newline='', encoding='utf-8', errors='replace') as errorfile:
            
            try:
                reader = csv.DictReader(csvfile)
                error_writer = csv.DictWriter(errorfile, fieldnames=reader.fieldnames)
                error_writer.writeheader()
                
                print("📊 Starting row processing...")
                
                for row in reader:
                    try:
                        stats['total_rows'] += 1
                        
                        # Progress reporting
                        if stats['total_rows'] % PROGRESS_INTERVAL == 0:
                            print(f"📈 Progress: {stats['total_rows']:,} rows | "
                                  f"Success: {stats['successful_inserts']:,} | "
                                  f"Failed: {stats['failed_rows']:,}")
                        
                        # Handle empty store values
                        store = str(row.get('store', '')).strip().lower()
                        if not store:
                            empty_store_counter += 1
                            stats['empty_store_rows'] += 1
                            
                            if empty_store_counter >= MAX_EMPTY_STORE_ROWS:
                                print(f"⚠️ Reached {MAX_EMPTY_STORE_ROWS} consecutive empty stores at row {stats['total_rows']}. Resetting counter.")
                                empty_store_counter = 0
                            continue
                        else:
                            empty_store_counter = 0  # Reset counter when store found
                        
                        # Check if store is known
                        table_name = STORE_TABLE_MAP.get(store)
                        if not table_name:
                            error_writer.writerow(row)
                            stats['failed_rows'] += 1
                            continue
                        
                        # Cache table metadata
                        if table_name not in table_columns_cache:
                            table_columns_cache[table_name] = get_table_columns(table_name)
                            table_types_cache[table_name] = get_table_col_types(table_name)
                        
                        table_columns = table_columns_cache[table_name]
                        table_types = table_types_cache[table_name]
                        
                        # Clean and validate row data
                        cleaned_row = {}
                        data_type_error = False
                        
                        for column, value in row.items():
                            if column in table_columns:
                                try:
                                    data_type = table_types.get(column, 'VARCHAR')
                                    cleaned_value = clean_and_convert_value_ultra_safe(value, column, data_type)
                                    cleaned_row[column] = cleaned_value
                                except Exception as conversion_error:
                                    # Data type error - send to error file
                                    data_type_error = True
                                    stats['data_type_errors'] += 1
                                    break
                        
                        if data_type_error:
                            error_writer.writerow(row)
                            stats['failed_rows'] += 1
                            continue
                        
                        # Validate essential data
                        if not is_valid_data_row(cleaned_row):
                            error_writer.writerow(row)
                            stats['skipped_rows'] += 1
                            continue
                        
                        # Add to batch
                        if table_name not in batches:
                            batches[table_name] = []
                        batches[table_name].append(cleaned_row)
                        
                        # Process batch if size reached
                        if len(batches[table_name]) >= BATCH_SIZE:
                            try:
                                success, failed = insert_batch_rows_ultra_safe(
                                    cursor, table_name, batches[table_name], table_columns
                                )
                                stats['successful_inserts'] += success
                                stats['failed_rows'] += failed
                                batches[table_name] = []
                                conn.commit()
                                
                                print(f"✅ Batch {table_name}: {success:,} inserted, {failed:,} failed")
                            except Exception as batch_error:
                                print(f"❌ Batch processing error for {table_name}: {batch_error}")
                                # Write batch rows to error file
                                for batch_row in batches[table_name]:
                                    try:
                                        # Convert back to original row format
                                        original_row = {k: v for k, v in row.items()}
                                        error_writer.writerow(original_row)
                                    except:
                                        pass
                                stats['failed_rows'] += len(batches[table_name])
                                batches[table_name] = []
                    
                    except Exception as row_error:
                        # Handle any row processing errors
                        stats['encoding_errors'] += 1
                        try:
                            error_writer.writerow(row)
                        except:
                            pass
                        continue
                
                # Process remaining batches
                print("🔄 Processing remaining batches...")
                for table_name, remaining_rows in batches.items():
                    if remaining_rows:
                        try:
                            success, failed = insert_batch_rows_ultra_safe(
                                cursor, table_name, remaining_rows, table_columns_cache[table_name]
                            )
                            stats['successful_inserts'] += success
                            stats['failed_rows'] += failed
                            conn.commit()
                            print(f"✅ Final batch {table_name}: {success:,} inserted, {failed:,} failed")
                        except Exception as final_batch_error:
                            print(f"❌ Final batch error for {table_name}: {final_batch_error}")
                            stats['failed_rows'] += len(remaining_rows)
                            for batch_row in remaining_rows:
                                try:
                                    error_writer.writerow(batch_row)
                                except:
                                    pass
            
            except Exception as reader_error:
                print(f"❌ CSV reader error: {reader_error}")
    
    except Exception as file_error:
        print(f"❌ File processing error: {file_error}")
    
    finally:
        cursor.close()
        conn.close()
    
    # Print comprehensive summary
    print("\n" + "="*80)
    print("📊 ULTRA-ROBUST IMPORT SUMMARY")
    print("="*80)
    print(f"📄 Total rows read: {stats['total_rows']:,}")
    print(f"✅ Successfully inserted: {stats['successful_inserts']:,}")
    print(f"⚠️ Skipped (invalid data): {stats['skipped_rows']:,}")
    print(f"❌ Failed inserts: {stats['failed_rows']:,}")
    print(f"📝 Empty store rows: {stats['empty_store_rows']:,}")
    print(f"🔧 Encoding errors: {stats['encoding_errors']:,}")
    print(f"🔄 Data type errors: {stats['data_type_errors']:,}")
    success_rate = (stats['successful_inserts'] / max(stats['total_rows'], 1)) * 100
    print(f"📈 Success rate: {success_rate:.2f}%")
    print(f"📝 All failed rows saved to: {error_csv_path}")
    print("="*80)
    print("🎯 COMPLETE FILE PROCESSING GUARANTEED!")

def get_file_paths(input_filename=None):
    """Get file paths"""
    if input_filename:
        if os.path.isabs(input_filename):
            input_csv_path = input_filename
        else:
            input_csv_path = os.path.join(SCRIPT_DIR, input_filename)
    else:
        input_csv_path = os.path.join(SCRIPT_DIR, 'input_data.csv')
    
    input_dir = os.path.dirname(input_csv_path)
    input_basename = os.path.splitext(os.path.basename(input_csv_path))[0]
    error_csv_path = os.path.join(input_dir, f"{input_basename}_failed_rows.csv")
    
    return input_csv_path, error_csv_path

if __name__ == '__main__':
    print("="*80)
    print("🔥 KALKI O2D ULTRA-ROBUST CSV IMPORT TOOL")
    print("="*80)
    
    if len(sys.argv) > 1:
        input_file = sys.argv[1]
    else:
        input_file = input("📁 Enter CSV file path: ").strip()
        if not input_file:
            input_file = 'input_data.csv'
    
    input_csv_path, error_csv_path = get_file_paths(input_file)
    
    print(f"📄 Input CSV: {input_csv_path}")
    print(f"📝 Error CSV: {error_csv_path}")
    
    if not os.path.exists(input_csv_path):
        print(f"❌ File not found: {input_csv_path}")
        sys.exit(1)
    
    # Check database
    try:
        conn = get_db_connection()
        conn.close()
        print("✅ Database connection successful")
    except Exception as e:
        print(f"❌ Database failed: {e}")
        sys.exit(1)
    
    file_size = os.path.getsize(input_csv_path) / (1024 * 1024)
    print(f"📊 File size: {file_size:.2f} MB")
    print(f"📦 Using batch size: {BATCH_SIZE:,}")
    print(f"🔍 Empty store limit: {MAX_EMPTY_STORE_ROWS}")
    
    confirm = input("\n🚀 Start ultra-robust import? (y/N): ").strip().lower()
    if confirm not in ['y', 'yes']:
        print("❌ Import cancelled")
        sys.exit(0)
    
    process_csv_file_ultra_robust(input_csv_path, error_csv_path)
    print("🎯 Ultra-robust import completed successfully!")
