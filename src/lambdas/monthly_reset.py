"""
Monthly Reset Lambda Function
Resets user monthly receipt counts
"""

import os
import logging
from datetime import datetime

from ..utils.database import get_db_connection

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event, context):
    """
    Main Lambda handler for monthly reset
    Runs on the 1st of each month at midnight
    """
    try:
        # Reset all users' monthly receipt counts
        reset_count = reset_monthly_counts()
        
        # Log the reset
        log_monthly_reset(reset_count)
        
        return {
            'statusCode': 200,
            'body': f'Successfully reset {reset_count} users monthly counts'
        }
        
    except Exception as e:
        logger.error(f"Error in monthly reset: {str(e)}", exc_info=True)
        return {
            'statusCode': 500,
            'body': f'Monthly reset failed: {str(e)}'
        }


def reset_monthly_counts():
    """Reset monthly receipt counts for all users"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Reset counts for all active users
        cursor.execute("""
            UPDATE users 
            SET receipts_used_this_month = 0 
            WHERE is_active = true
            RETURNING id
        """)
        
        reset_users = cursor.fetchall()
        reset_count = len(reset_users)
        
        # Log the reset in processing history
        for user_id, in reset_users:
            cursor.execute("""
                INSERT INTO processing_history (user_id, action, details)
                VALUES (%s, 'monthly_reset', %s)
            """, (
                user_id,
                {'month': datetime.now().strftime('%Y-%m')}
            ))
        
        conn.commit()
        
        logger.info(f"Reset monthly counts for {reset_count} users")
        return reset_count


def log_monthly_reset(reset_count):
    """Log monthly reset statistics"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Get previous month statistics
        cursor.execute("""
            SELECT 
                COUNT(DISTINCT user_id) as active_users,
                COUNT(*) as total_receipts,
                SUM(total_amount) as total_amount,
                AVG(total_amount) as avg_amount
            FROM receipts
            WHERE EXTRACT(YEAR FROM receipt_date) = EXTRACT(YEAR FROM CURRENT_DATE - INTERVAL '1 month')
              AND EXTRACT(MONTH FROM receipt_date) = EXTRACT(MONTH FROM CURRENT_DATE - INTERVAL '1 month')
              AND is_duplicate = false
        """)
        
        stats = cursor.fetchone()
        
        logger.info(f"""
        Monthly Reset Statistics:
        - Users reset: {reset_count}
        - Previous month active users: {stats[0]}
        - Previous month receipts: {stats[1]}
        - Previous month total: ${stats[2]:.2f if stats[2] else 0}
        - Previous month average: ${stats[3]:.2f if stats[3] else 0}
        """)
