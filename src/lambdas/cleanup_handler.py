"""
Cleanup Handler Lambda Function
Removes expired files and cleans up old data from DynamoDB and S3
"""

import os
import logging
from datetime import datetime, timedelta
import boto3
from botocore.exceptions import ClientError

from ..utils.dynamodb import get_user_reports, log_processing_history

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize AWS clients
s3_client = boto3.client('s3')
dynamodb = boto3.resource('dynamodb')

# Environment variables
RECEIPTS_BUCKET = os.environ.get('RECEIPTS_BUCKET')
REPORTS_BUCKET = os.environ.get('REPORTS_BUCKET')
REPORTS_TABLE = os.environ.get('REPORTS_TABLE')


def handler(event, context):
    """
    Main Lambda handler for cleanup tasks
    Runs daily to clean up expired data
    """
    try:
        logger.info("Starting cleanup process")
        
        cleanup_stats = {
            'expired_reports': 0,
            'old_receipts': 0,
            'orphaned_objects': 0
        }
        
        # Clean up expired reports (TTL should handle this automatically, but let's be thorough)
        cleanup_stats['expired_reports'] = cleanup_expired_reports()
        
        # Clean up old receipt images (>90 days)
        cleanup_stats['old_receipts'] = cleanup_old_receipt_images()
        
        # Clean up orphaned S3 objects
        cleanup_stats['orphaned_objects'] = cleanup_orphaned_s3_objects()
        
        # Log cleanup statistics
        log_processing_history(
            receipt_id='system',
            user_id='system',
            action='daily_cleanup',
            details=cleanup_stats
        )
        
        logger.info(f"Cleanup completed: {cleanup_stats}")
        
        return {
            'statusCode': 200,
            'body': f'Cleanup completed successfully: {cleanup_stats}'
        }
        
    except Exception as e:
        logger.error(f"Error in cleanup handler: {str(e)}", exc_info=True)
        
        # Log the error
        try:
            log_processing_history(
                receipt_id='system',
                user_id='system',
                action='cleanup_error',
                error_message=str(e)
            )
        except:
            pass
        
        return {
            'statusCode': 500,
            'body': f'Cleanup failed: {str(e)}'
        }


def cleanup_expired_reports() -> int:
    """
    Clean up expired Excel reports from S3
    DynamoDB TTL should handle database cleanup automatically
    """
    cleanup_count = 0
    
    try:
        # List objects in reports bucket
        paginator = s3_client.get_paginator('list_objects_v2')
        
        for page in paginator.paginate(Bucket=REPORTS_BUCKET, Prefix='reports/'):
            if 'Contents' not in page:
                continue
            
            for obj in page['Contents']:
                try:
                    # Check if object is older than 7 days (our report expiry)
                    last_modified = obj['LastModified']
                    age_days = (datetime.now(last_modified.tzinfo) - last_modified).days
                    
                    if age_days > 7:  # Reports expire after 7 days
                        # Delete the object
                        s3_client.delete_object(Bucket=REPORTS_BUCKET, Key=obj['Key'])
                        cleanup_count += 1
                        logger.info(f"Deleted expired report: {obj['Key']}")
                        
                except Exception as e:
                    logger.error(f"Error deleting report {obj['Key']}: {e}")
        
        logger.info(f"Cleaned up {cleanup_count} expired reports")
        return cleanup_count
        
    except Exception as e:
        logger.error(f"Error in cleanup_expired_reports: {e}")
        return cleanup_count


def cleanup_old_receipt_images() -> int:
    """
    Clean up receipt images older than 90 days
    """
    cleanup_count = 0
    retention_days = 90
    
    try:
        # List objects in receipts bucket
        paginator = s3_client.get_paginator('list_objects_v2')
        cutoff_date = datetime.now() - timedelta(days=retention_days)
        
        for page in paginator.paginate(Bucket=RECEIPTS_BUCKET, Prefix='receipts/'):
            if 'Contents' not in page:
                continue
            
            for obj in page['Contents']:
                try:
                    # Check if object is older than retention period
                    last_modified = obj['LastModified']
                    
                    if last_modified.replace(tzinfo=None) < cutoff_date:
                        # Delete the object
                        s3_client.delete_object(Bucket=RECEIPTS_BUCKET, Key=obj['Key'])
                        cleanup_count += 1
                        logger.info(f"Deleted old receipt image: {obj['Key']}")
                        
                except Exception as e:
                    logger.error(f"Error deleting receipt image {obj['Key']}: {e}")
        
        logger.info(f"Cleaned up {cleanup_count} old receipt images")
        return cleanup_count
        
    except Exception as e:
        logger.error(f"Error in cleanup_old_receipt_images: {e}")
        return cleanup_count


def cleanup_orphaned_s3_objects() -> int:
    """
    Clean up S3 objects that might be orphaned
    This is a safety net for objects that weren't properly cleaned up
    """
    cleanup_count = 0
    
    try:
        # Clean up temporary or failed upload objects
        # Look for objects older than 1 day that might be from failed uploads
        paginator = s3_client.get_paginator('list_objects_v2')
        cutoff_date = datetime.now() - timedelta(days=1)
        
        for bucket in [RECEIPTS_BUCKET, REPORTS_BUCKET]:
            if not bucket:
                continue
                
            try:
                for page in paginator.paginate(Bucket=bucket):
                    if 'Contents' not in page:
                        continue
                    
                    for obj in page['Contents']:
                        try:
                            # Look for objects that might be temporary or failed uploads
                            key = obj['Key']
                            last_modified = obj['LastModified']
                            
                            # Check for temporary files or incomplete uploads
                            is_temp = (
                                key.endswith('.tmp') or
                                key.endswith('.part') or
                                'temp/' in key or
                                'tmp/' in key
                            )
                            
                            if is_temp and last_modified.replace(tzinfo=None) < cutoff_date:
                                # Delete temporary/orphaned object
                                s3_client.delete_object(Bucket=bucket, Key=key)
                                cleanup_count += 1
                                logger.info(f"Deleted orphaned object: {bucket}/{key}")
                                
                        except Exception as e:
                            logger.error(f"Error checking object {obj['Key']}: {e}")
                            
            except ClientError as e:
                if e.response['Error']['Code'] != 'NoSuchBucket':
                    logger.error(f"Error accessing bucket {bucket}: {e}")
        
        logger.info(f"Cleaned up {cleanup_count} orphaned objects")
        return cleanup_count
        
    except Exception as e:
        logger.error(f"Error in cleanup_orphaned_s3_objects: {e}")
        return cleanup_count


def cleanup_old_processing_history() -> int:
    """
    Clean up old processing history entries (older than 90 days)
    This helps keep the processing history table manageable
    """
    cleanup_count = 0
    
    try:
        # Note: This would require a scan operation which can be expensive
        # Consider implementing this only if processing history grows too large
        # For now, we'll rely on DynamoDB TTL if configured
        
        logger.info("Processing history cleanup skipped (using TTL)")
        return cleanup_count
        
    except Exception as e:
        logger.error(f"Error in cleanup_old_processing_history: {e}")
        return cleanup_count