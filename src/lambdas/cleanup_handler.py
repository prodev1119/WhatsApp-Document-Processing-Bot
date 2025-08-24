"""
Cleanup Handler Lambda Function
Removes expired files and cleans up old data
"""

import os
import logging
from datetime import datetime, timedelta
import boto3

from ..utils.database import get_db_connection
from ..utils.s3_utils import list_s3_objects, delete_s3_object, get_object_metadata

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3_client = boto3.client('s3')

RECEIPTS_BUCKET = os.environ.get('RECEIPTS_BUCKET')
REPORTS_BUCKET = os.environ.get('REPORTS_BUCKET')


def handler(event, context):
    """
    Main Lambda handler for cleanup tasks
    """
    try:
        # Clean up expired reports
        cleanup_expired_reports()
        
        # Clean up old receipt images (>90 days)
        cleanup_old_receipts()
        
        # Clean up expired sessions
        cleanup_expired_sessions()
        
        # Clean up orphaned S3 objects
        cleanup_orphaned_s3_objects()
        
        return {
            'statusCode': 200,
            'body': 'Cleanup completed successfully'
        }
        
    except Exception as e:
        logger.error(f"Error in cleanup handler: {str(e)}", exc_info=True)
        return {
            'statusCode': 500,
            'body': f'Cleanup failed: {str(e)}'
        }


def cleanup_expired_reports():
    """Clean up expired Excel reports from database and S3"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Get expired reports
        cursor.execute("""
            SELECT id, file_url 
            FROM excel_reports 
            WHERE expires_at < CURRENT_TIMESTAMP
        """)
        
        expired_reports = cursor.fetchall()
        
        for report_id, file_url in expired_reports:
            try:
                # Extract S3 key from URL
                if file_url and 's3.amazonaws.com' in file_url:
                    # Parse presigned URL to get bucket and key
                    parts = file_url.split('/')
                    bucket_index = parts.index(REPORTS_BUCKET)
                    key = '/'.join(parts[bucket_index + 1:]).split('?')[0]
                    
                    # Delete from S3
                    delete_s3_object(REPORTS_BUCKET, key)
                    logger.info(f"Deleted expired report from S3: {key}")
                
                # Delete from database
                cursor.execute("DELETE FROM excel_reports WHERE id = %s", (report_id,))
                
            except Exception as e:
                logger.error(f"Error deleting report {report_id}: {str(e)}")
        
        conn.commit()
        logger.info(f"Cleaned up {len(expired_reports)} expired reports")


def cleanup_old_receipts():
    """Clean up receipt images older than retention period"""
    retention_days = 90
    cutoff_date = datetime.now() - timedelta(days=retention_days)
    
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Get old receipts
        cursor.execute("""
            SELECT id, image_url, original_image_url 
            FROM receipts 
            WHERE created_at < %s
        """, (cutoff_date,))
        
        old_receipts = cursor.fetchall()
        
        for receipt_id, image_url, original_image_url in old_receipts:
            try:
                # Delete compressed image
                if image_url and image_url.startswith('s3://'):
                    bucket, key = image_url.replace('s3://', '').split('/', 1)
                    delete_s3_object(bucket, key)
                
                # Delete original image
                if original_image_url and original_image_url.startswith('s3://'):
                    bucket, key = original_image_url.replace('s3://', '').split('/', 1)
                    delete_s3_object(bucket, key)
                
                # Update database to remove image URLs
                cursor.execute("""
                    UPDATE receipts 
                    SET image_url = NULL, original_image_url = NULL 
                    WHERE id = %s
                """, (receipt_id,))
                
            except Exception as e:
                logger.error(f"Error cleaning receipt {receipt_id}: {str(e)}")
        
        conn.commit()
        logger.info(f"Cleaned up images for {len(old_receipts)} old receipts")


def cleanup_expired_sessions():
    """Clean up expired user sessions"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Delete expired sessions
        cursor.execute("""
            DELETE FROM user_sessions 
            WHERE expires_at < CURRENT_TIMESTAMP 
               OR updated_at < CURRENT_TIMESTAMP - INTERVAL '24 hours'
        """)
        
        deleted_count = cursor.rowcount
        conn.commit()
        
        logger.info(f"Cleaned up {deleted_count} expired sessions")


def cleanup_orphaned_s3_objects():
    """Clean up S3 objects that don't have database references"""
    try:
        # List all objects in receipts bucket
        receipt_objects = list_s3_objects(RECEIPTS_BUCKET, prefix='receipts/')
        
        with get_db_connection() as conn:
            cursor = conn.cursor()
            
            for obj_key in receipt_objects:
                s3_url = f"s3://{RECEIPTS_BUCKET}/{obj_key}"
                
                # Check if object is referenced in database
                cursor.execute("""
                    SELECT COUNT(*) FROM receipts 
                    WHERE image_url = %s OR original_image_url = %s
                """, (s3_url, s3_url))
                
                count = cursor.fetchone()[0]
                
                if count == 0:
                    # Check object age
                    metadata = get_object_metadata(RECEIPTS_BUCKET, obj_key)
                    last_modified = metadata.get('LastModified')
                    
                    if last_modified and (datetime.now(last_modified.tzinfo) - last_modified).days > 7:
                        # Delete orphaned object older than 7 days
                        delete_s3_object(RECEIPTS_BUCKET, obj_key)
                        logger.info(f"Deleted orphaned S3 object: {obj_key}")
        
    except Exception as e:
        logger.error(f"Error cleaning orphaned S3 objects: {str(e)}")
