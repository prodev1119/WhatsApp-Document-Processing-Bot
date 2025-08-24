"""
Monthly Reset Lambda Function
Resets user monthly receipt counts using DynamoDB
"""

import os
import logging
from datetime import datetime

from ..utils.dynamodb import reset_all_users_monthly_count, log_processing_history

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event, context):
    """
    Main Lambda handler for monthly reset
    Runs on the 1st of each month at midnight UTC
    """
    try:
        logger.info("Starting monthly reset process")
        
        # Reset all users' monthly receipt counts
        success = reset_all_users_monthly_count()
        
        if success:
            # Log the reset action
            log_processing_history(
                receipt_id='system',
                user_id='system',
                action='monthly_reset',
                details={
                    'reset_date': datetime.utcnow().isoformat(),
                    'month': datetime.utcnow().strftime('%Y-%m')
                }
            )
            
            logger.info("Monthly reset completed successfully")
            return {
                'statusCode': 200,
                'body': 'Monthly reset completed successfully'
            }
        else:
            raise Exception("Monthly reset failed")
        
    except Exception as e:
        logger.error(f"Error in monthly reset: {str(e)}", exc_info=True)
        
        # Log the error
        try:
            log_processing_history(
                receipt_id='system',
                user_id='system',
                action='monthly_reset_error',
                error_message=str(e)
            )
        except:
            pass
        
        return {
            'statusCode': 500,
            'body': f'Monthly reset failed: {str(e)}'
        }