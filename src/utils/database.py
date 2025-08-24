"""
Database utility functions
Handles PostgreSQL connections and common database operations
"""

import os
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool
from contextlib import contextmanager
from typing import Dict, Any, Optional, List
import logging
from datetime import datetime
import json
from decimal import Decimal

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Database connection pool
db_pool = None


def init_db_pool():
    """Initialize database connection pool"""
    global db_pool
    if not db_pool:
        db_pool = SimpleConnectionPool(
            1, 20,
            os.environ.get('DATABASE_URL')
        )


@contextmanager
def get_db_connection():
    """Get database connection from pool"""
    init_db_pool()
    conn = db_pool.getconn()
    try:
        yield conn
    finally:
        db_pool.putconn(conn)


def get_or_create_user(conn, phone_number: str) -> Dict[str, Any]:
    """Get existing user or create new one"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    # Try to get existing user
    cursor.execute(
        "SELECT * FROM users WHERE phone_number = %s",
        (phone_number,)
    )
    user = cursor.fetchone()
    
    if user:
        # Update last active
        cursor.execute(
            "UPDATE users SET last_active_at = CURRENT_TIMESTAMP WHERE id = %s",
            (user['id'],)
        )
        conn.commit()
        return dict(user)
    
    # Create new user
    cursor.execute("""
        INSERT INTO users (phone_number, plan_type, monthly_receipt_limit)
        VALUES (%s, 'free', 5)
        RETURNING *
    """, (phone_number,))
    
    user = cursor.fetchone()
    conn.commit()
    
    logger.info(f"Created new user: {user['id']}")
    return dict(user)


def get_user_session(conn, user_id: str) -> Optional[Dict[str, Any]]:
    """Get active user session"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    cursor.execute("""
        SELECT * FROM user_sessions 
        WHERE user_id = %s 
        AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
        ORDER BY updated_at DESC
        LIMIT 1
    """, (user_id,))
    
    session = cursor.fetchone()
    return dict(session) if session else None


def update_user_session(conn, user_id: str, session_state: str, 
                       current_receipt_id: Optional[str] = None,
                       temp_data: Optional[Dict] = None) -> None:
    """Update or create user session"""
    cursor = conn.cursor()
    
    cursor.execute("""
        INSERT INTO user_sessions (user_id, session_state, current_receipt_id, temp_data)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE
        SET session_state = EXCLUDED.session_state,
            current_receipt_id = EXCLUDED.current_receipt_id,
            temp_data = EXCLUDED.temp_data,
            updated_at = CURRENT_TIMESTAMP
    """, (
        user_id,
        session_state,
        current_receipt_id,
        json.dumps(temp_data) if temp_data else None
    ))
    
    conn.commit()


def clear_user_session(conn, user_id: str) -> None:
    """Clear user session"""
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM user_sessions WHERE user_id = %s",
        (user_id,)
    )
    conn.commit()


def save_receipt(conn, receipt_data: Dict[str, Any]) -> str:
    """Save receipt to database"""
    cursor = conn.cursor()
    
    # Convert None values to SQL NULL
    for key in receipt_data:
        if receipt_data[key] == '':
            receipt_data[key] = None
    
    cursor.execute("""
        INSERT INTO receipts (
            user_id, receipt_number, merchant_name, receipt_date,
            subtotal, tax_amount, tip_amount, miscellaneous_amount,
            total_amount, currency, category_id, custom_category,
            notes, image_url, original_image_url, ocr_confidence,
            processing_time_ms
        ) VALUES (
            %(user_id)s, %(receipt_number)s, %(merchant_name)s, %(receipt_date)s,
            %(subtotal)s, %(tax_amount)s, %(tip_amount)s, %(miscellaneous_amount)s,
            %(total_amount)s, %(currency)s, %(category_id)s, %(custom_category)s,
            %(notes)s, %(image_url)s, %(original_image_url)s, %(ocr_confidence)s,
            %(processing_time_ms)s
        ) RETURNING id
    """, receipt_data)
    
    receipt_id = cursor.fetchone()[0]
    conn.commit()
    
    # Log processing history
    cursor.execute("""
        INSERT INTO processing_history (receipt_id, user_id, action, details)
        VALUES (%s, %s, 'save', %s)
    """, (
        receipt_id,
        receipt_data['user_id'],
        json.dumps({'source': 'whatsapp'})
    ))
    conn.commit()
    
    return str(receipt_id)


def update_receipt_category(conn, receipt_id: str, category_id: Optional[str] = None,
                           custom_category: Optional[str] = None) -> None:
    """Update receipt category"""
    cursor = conn.cursor()
    
    cursor.execute("""
        UPDATE receipts 
        SET category_id = %s, custom_category = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
    """, (category_id, custom_category, receipt_id))
    
    conn.commit()


def check_duplicate_receipt(conn, user_id: str, receipt_number: Optional[str]) -> Optional[Dict[str, Any]]:
    """Check if receipt is duplicate based on receipt number"""
    if not receipt_number:
        return None
    
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    cursor.execute("""
        SELECT id, merchant_name, receipt_date, total_amount
        FROM receipts
        WHERE user_id = %s 
        AND receipt_number = %s 
        AND is_duplicate = false
        ORDER BY created_at DESC
        LIMIT 1
    """, (user_id, receipt_number))
    
    duplicate = cursor.fetchone()
    return dict(duplicate) if duplicate else None


def get_receipt_by_id(conn, receipt_id: str) -> Optional[Dict[str, Any]]:
    """Get receipt by ID"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    cursor.execute("""
        SELECT r.*, c.name as category_name, c.display_name as category_display_name
        FROM receipts r
        LEFT JOIN categories c ON r.category_id = c.id
        WHERE r.id = %s
    """, (receipt_id,))
    
    receipt = cursor.fetchone()
    return dict(receipt) if receipt else None


def get_category_by_name(conn, category_name: str) -> Optional[Dict[str, Any]]:
    """Get category by name"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    cursor.execute(
        "SELECT * FROM categories WHERE name = %s AND is_active = true",
        (category_name,)
    )
    
    category = cursor.fetchone()
    return dict(category) if category else None


def get_all_categories(conn) -> List[Dict[str, Any]]:
    """Get all active categories"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    cursor.execute(
        "SELECT * FROM categories WHERE is_active = true ORDER BY sort_order"
    )
    
    return [dict(row) for row in cursor.fetchall()]


def get_user_monthly_summary(conn, user_id: str, year: int, month: int) -> Dict[str, Any]:
    """Get user's monthly receipt summary"""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    # Get totals by category
    cursor.execute("""
        SELECT 
            COALESCE(c.display_name, r.custom_category, 'Uncategorized') as category,
            COUNT(*) as count,
            SUM(r.total_amount) as total
        FROM receipts r
        LEFT JOIN categories c ON r.category_id = c.id
        WHERE r.user_id = %s
        AND EXTRACT(YEAR FROM r.receipt_date) = %s
        AND EXTRACT(MONTH FROM r.receipt_date) = %s
        AND r.is_duplicate = false
        GROUP BY COALESCE(c.display_name, r.custom_category, 'Uncategorized')
        ORDER BY total DESC
    """, (user_id, year, month))
    
    categories = [dict(row) for row in cursor.fetchall()]
    
    # Get weekly breakdown
    cursor.execute("""
        SELECT 
            EXTRACT(WEEK FROM receipt_date) - EXTRACT(WEEK FROM DATE_TRUNC('month', receipt_date)) + 1 as week,
            COUNT(*) as count,
            SUM(total_amount) as total
        FROM receipts
        WHERE user_id = %s
        AND EXTRACT(YEAR FROM receipt_date) = %s
        AND EXTRACT(MONTH FROM receipt_date) = %s
        AND is_duplicate = false
        GROUP BY week
        ORDER BY week
    """, (user_id, year, month))
    
    weeks = [dict(row) for row in cursor.fetchall()]
    
    # Get overall totals
    cursor.execute("""
        SELECT 
            COUNT(*) as receipt_count,
            SUM(total_amount) as total_amount,
            AVG(total_amount) as average_amount
        FROM receipts
        WHERE user_id = %s
        AND EXTRACT(YEAR FROM receipt_date) = %s
        AND EXTRACT(MONTH FROM receipt_date) = %s
        AND is_duplicate = false
    """, (user_id, year, month))
    
    totals = dict(cursor.fetchone())
    
    return {
        'totals': totals,
        'categories': categories,
        'weeks': weeks
    }


def mark_receipt_as_duplicate(conn, receipt_id: str, duplicate_of_id: str) -> None:
    """Mark receipt as duplicate"""
    cursor = conn.cursor()
    
    cursor.execute("""
        UPDATE receipts 
        SET is_duplicate = true, duplicate_of_id = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
    """, (duplicate_of_id, receipt_id))
    
    conn.commit()


def delete_receipt(conn, receipt_id: str) -> None:
    """Delete receipt"""
    cursor = conn.cursor()
    
    cursor.execute(
        "DELETE FROM receipts WHERE id = %s",
        (receipt_id,)
    )
    
    conn.commit()
