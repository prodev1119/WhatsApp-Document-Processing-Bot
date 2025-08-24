"""
DynamoDB utility functions for WhatsApp Document Processing Bot
Replaces PostgreSQL with DynamoDB for better serverless compatibility and cost efficiency
"""

import os
import json
import logging
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, asdict
import boto3
from botocore.exceptions import ClientError
from boto3.dynamodb.conditions import Key, Attr

logger = logging.getLogger(__name__)

# Initialize DynamoDB resource
dynamodb = boto3.resource('dynamodb', region_name=os.environ.get('REGION', 'us-east-1'))

# Table references
users_table = dynamodb.Table(os.environ.get('USERS_TABLE'))
receipts_table = dynamodb.Table(os.environ.get('RECEIPTS_TABLE'))
sessions_table = dynamodb.Table(os.environ.get('SESSIONS_TABLE'))
processing_history_table = dynamodb.Table(os.environ.get('PROCESSING_HISTORY_TABLE'))
reports_table = dynamodb.Table(os.environ.get('REPORTS_TABLE'))
categories_table = dynamodb.Table(os.environ.get('CATEGORIES_TABLE'))


@dataclass
class User:
    phone_number: str
    whatsapp_id: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    plan_type: str = 'free'
    monthly_receipt_limit: int = 5
    receipts_used_this_month: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    last_active_at: Optional[str] = None
    is_active: bool = True


@dataclass
class Receipt:
    receipt_id: str
    user_id: str
    receipt_number: Optional[str] = None
    merchant_name: Optional[str] = None
    receipt_date: Optional[str] = None
    subtotal: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    tip_amount: Optional[Decimal] = None
    miscellaneous_amount: Optional[Decimal] = None
    total_amount: Optional[Decimal] = None
    currency: str = 'USD'
    category_id: Optional[str] = None
    custom_category: Optional[str] = None
    notes: Optional[str] = None
    image_url: Optional[str] = None
    original_image_url: Optional[str] = None
    ocr_confidence: Optional[Decimal] = None
    processing_time_ms: Optional[int] = None
    is_duplicate: bool = False
    duplicate_of_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


@dataclass
class UserSession:
    user_id: str
    session_state: str
    current_receipt_id: Optional[str] = None
    temp_data: Optional[Dict] = None
    expires_at: Optional[int] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DynamoDBHelper:
    """Helper class for DynamoDB operations"""
    
    @staticmethod
    def decimal_to_float(obj):
        """Convert Decimal objects to float for JSON serialization"""
        if isinstance(obj, Decimal):
            return float(obj)
        elif isinstance(obj, dict):
            return {k: DynamoDBHelper.decimal_to_float(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [DynamoDBHelper.decimal_to_float(v) for v in obj]
        return obj

    @staticmethod
    def float_to_decimal(obj):
        """Convert float objects to Decimal for DynamoDB storage"""
        if isinstance(obj, float):
            return Decimal(str(obj))
        elif isinstance(obj, dict):
            return {k: DynamoDBHelper.float_to_decimal(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [DynamoDBHelper.float_to_decimal(v) for v in obj]
        return obj

    @staticmethod
    def get_timestamp():
        """Get current timestamp in ISO format"""
        return datetime.utcnow().isoformat()

    @staticmethod
    def get_ttl_timestamp(days=30):
        """Get TTL timestamp for DynamoDB (Unix timestamp)"""
        return int((datetime.utcnow() + timedelta(days=days)).timestamp())


# User Management Functions
def get_or_create_user(phone_number: str, whatsapp_id: str = None, 
                      first_name: str = None, last_name: str = None) -> User:
    """Get existing user or create new one"""
    try:
        # Try to get existing user
        response = users_table.get_item(Key={'phone_number': phone_number})
        
        if 'Item' in response:
            user_data = response['Item']
            # Update last active and any new info
            update_expression = "SET last_active_at = :last_active"
            expression_values = {':last_active': DynamoDBHelper.get_timestamp()}
            
            if whatsapp_id and user_data.get('whatsapp_id') != whatsapp_id:
                update_expression += ", whatsapp_id = :whatsapp_id"
                expression_values[':whatsapp_id'] = whatsapp_id
            
            if first_name and user_data.get('first_name') != first_name:
                update_expression += ", first_name = :first_name"
                expression_values[':first_name'] = first_name
            
            if last_name and user_data.get('last_name') != last_name:
                update_expression += ", last_name = :last_name"
                expression_values[':last_name'] = last_name
            
            users_table.update_item(
                Key={'phone_number': phone_number},
                UpdateExpression=update_expression,
                ExpressionAttributeValues=expression_values
            )
            
            # Return updated user data
            user_data.update(expression_values)
            return User(**{k: v for k, v in user_data.items() if k.startswith(':') is False})
        
        else:
            # Create new user
            timestamp = DynamoDBHelper.get_timestamp()
            user_data = {
                'phone_number': phone_number,
                'whatsapp_id': whatsapp_id,
                'first_name': first_name,
                'last_name': last_name,
                'plan_type': 'free',
                'monthly_receipt_limit': 5,
                'receipts_used_this_month': 0,
                'created_at': timestamp,
                'updated_at': timestamp,
                'last_active_at': timestamp,
                'is_active': True
            }
            
            # Remove None values
            user_data = {k: v for k, v in user_data.items() if v is not None}
            
            users_table.put_item(Item=user_data)
            return User(**user_data)
            
    except ClientError as e:
        logger.error(f"Error in get_or_create_user: {e}")
        raise


def update_user_receipt_count(phone_number: str, increment: int = 1) -> bool:
    """Update user's monthly receipt count"""
    try:
        users_table.update_item(
            Key={'phone_number': phone_number},
            UpdateExpression="ADD receipts_used_this_month :increment SET updated_at = :updated_at",
            ExpressionAttributeValues={
                ':increment': increment,
                ':updated_at': DynamoDBHelper.get_timestamp()
            }
        )
        return True
    except ClientError as e:
        logger.error(f"Error updating user receipt count: {e}")
        return False


def check_user_limits(phone_number: str) -> Tuple[bool, int, int]:
    """Check if user has reached their monthly limit"""
    try:
        response = users_table.get_item(Key={'phone_number': phone_number})
        if 'Item' not in response:
            return False, 0, 5  # New user, no limit reached
        
        user = response['Item']
        used = user.get('receipts_used_this_month', 0)
        limit = user.get('monthly_receipt_limit', 5)
        
        return used >= limit, used, limit
        
    except ClientError as e:
        logger.error(f"Error checking user limits: {e}")
        return False, 0, 5


# Receipt Management Functions
def save_receipt(receipt_data: Dict[str, Any], user_phone: str) -> str:
    """Save receipt to DynamoDB"""
    try:
        receipt_id = str(uuid.uuid4())
        timestamp = DynamoDBHelper.get_timestamp()
        
        # Convert float values to Decimal for DynamoDB
        receipt_data = DynamoDBHelper.float_to_decimal(receipt_data)
        
        receipt_item = {
            'receipt_id': receipt_id,
            'user_id': user_phone,  # Using phone as user_id for simplicity
            'created_at': timestamp,
            'updated_at': timestamp,
            **receipt_data
        }
        
        receipts_table.put_item(Item=receipt_item)
        
        # Update user's receipt count
        update_user_receipt_count(user_phone)
        
        # Log to processing history
        log_processing_history(
            receipt_id=receipt_id,
            user_id=user_phone,
            action='save',
            details={'receipt_data': receipt_data}
        )
        
        return receipt_id
        
    except ClientError as e:
        logger.error(f"Error saving receipt: {e}")
        raise


def get_user_receipts(user_phone: str, limit: int = 50, last_key: str = None) -> Tuple[List[Dict], str]:
    """Get user's receipts with pagination"""
    try:
        query_params = {
            'IndexName': 'UserReceiptsIndex',
            'KeyConditionExpression': Key('user_id').eq(user_phone),
            'ScanIndexForward': False,  # Sort by created_at descending
            'Limit': limit
        }
        
        if last_key:
            query_params['ExclusiveStartKey'] = {'receipt_id': last_key, 'user_id': user_phone}
        
        response = receipts_table.query(**query_params)
        
        receipts = [DynamoDBHelper.decimal_to_float(item) for item in response.get('Items', [])]
        next_key = response.get('LastEvaluatedKey', {}).get('receipt_id')
        
        return receipts, next_key
        
    except ClientError as e:
        logger.error(f"Error getting user receipts: {e}")
        return [], None


def check_duplicate_receipt(user_phone: str, receipt_number: str) -> Optional[Dict[str, Any]]:
    """Check for duplicate receipt by receipt number"""
    if not receipt_number:
        return None
    
    try:
        # Query receipts by user and look for matching receipt number
        response = receipts_table.query(
            IndexName='UserReceiptsIndex',
            KeyConditionExpression=Key('user_id').eq(user_phone),
            FilterExpression=Attr('receipt_number').eq(receipt_number) & Attr('is_duplicate').eq(False)
        )
        
        items = response.get('Items', [])
        if items:
            return DynamoDBHelper.decimal_to_float(items[0])
        return None
        
    except ClientError as e:
        logger.error(f"Error checking duplicate receipt: {e}")
        return None


def get_receipt_by_id(receipt_id: str) -> Optional[Dict[str, Any]]:
    """Get receipt by ID"""
    try:
        response = receipts_table.get_item(Key={'receipt_id': receipt_id})
        if 'Item' in response:
            return DynamoDBHelper.decimal_to_float(response['Item'])
        return None
        
    except ClientError as e:
        logger.error(f"Error getting receipt by ID: {e}")
        return None


def update_receipt(receipt_id: str, updates: Dict[str, Any]) -> bool:
    """Update receipt with new data"""
    try:
        # Convert float values to Decimal
        updates = DynamoDBHelper.float_to_decimal(updates)
        updates['updated_at'] = DynamoDBHelper.get_timestamp()
        
        # Build update expression
        update_expression = "SET "
        expression_values = {}
        
        for key, value in updates.items():
            update_expression += f"{key} = :{key}, "
            expression_values[f":{key}"] = value
        
        update_expression = update_expression.rstrip(', ')
        
        receipts_table.update_item(
            Key={'receipt_id': receipt_id},
            UpdateExpression=update_expression,
            ExpressionAttributeValues=expression_values
        )
        
        return True
        
    except ClientError as e:
        logger.error(f"Error updating receipt: {e}")
        return False


# Session Management Functions
def save_user_session(user_phone: str, session_state: str, 
                     current_receipt_id: str = None, temp_data: Dict = None,
                     expires_hours: int = 24) -> bool:
    """Save or update user session"""
    try:
        timestamp = DynamoDBHelper.get_timestamp()
        expires_at = DynamoDBHelper.get_ttl_timestamp(days=expires_hours/24)
        
        session_item = {
            'user_id': user_phone,
            'session_state': session_state,
            'expires_at': expires_at,
            'created_at': timestamp,
            'updated_at': timestamp
        }
        
        if current_receipt_id:
            session_item['current_receipt_id'] = current_receipt_id
        
        if temp_data:
            session_item['temp_data'] = temp_data
        
        sessions_table.put_item(Item=session_item)
        return True
        
    except ClientError as e:
        logger.error(f"Error saving user session: {e}")
        return False


def get_user_session(user_phone: str) -> Optional[Dict[str, Any]]:
    """Get user's current session"""
    try:
        response = sessions_table.get_item(Key={'user_id': user_phone})
        if 'Item' in response:
            return response['Item']
        return None
        
    except ClientError as e:
        logger.error(f"Error getting user session: {e}")
        return None


def delete_user_session(user_phone: str) -> bool:
    """Delete user session"""
    try:
        sessions_table.delete_item(Key={'user_id': user_phone})
        return True
        
    except ClientError as e:
        logger.error(f"Error deleting user session: {e}")
        return False


# Processing History Functions
def log_processing_history(receipt_id: str, user_id: str, action: str, 
                          details: Dict = None, error_message: str = None) -> bool:
    """Log processing action to history"""
    try:
        history_id = str(uuid.uuid4())
        timestamp = DynamoDBHelper.get_timestamp()
        
        history_item = {
            'history_id': history_id,
            'receipt_id': receipt_id,
            'user_id': user_id,
            'action': action,
            'created_at': timestamp
        }
        
        if details:
            history_item['details'] = details
        
        if error_message:
            history_item['error_message'] = error_message
        
        processing_history_table.put_item(Item=history_item)
        return True
        
    except ClientError as e:
        logger.error(f"Error logging processing history: {e}")
        return False


# Categories Functions
def get_categories() -> List[Dict[str, Any]]:
    """Get all active categories sorted by sort_order"""
    try:
        response = categories_table.scan(
            FilterExpression=Attr('is_active').eq(True)
        )
        
        categories = response.get('Items', [])
        # Sort by sort_order
        categories.sort(key=lambda x: x.get('sort_order', 999))
        
        return categories
        
    except ClientError as e:
        logger.error(f"Error getting categories: {e}")
        return []


def initialize_categories():
    """Initialize default categories in DynamoDB"""
    default_categories = [
        {'category_id': 'business_meal', 'name': 'business_meal', 'display_name': 'Business Meal', 'emoji': '🍽️', 'sort_order': 1, 'is_active': True},
        {'category_id': 'personal_dining', 'name': 'personal_dining', 'display_name': 'Personal Dining', 'emoji': '🍕', 'sort_order': 2, 'is_active': True},
        {'category_id': 'client_entertainment', 'name': 'client_entertainment', 'display_name': 'Client Entertainment', 'emoji': '🎭', 'sort_order': 3, 'is_active': True},
        {'category_id': 'travel_expense', 'name': 'travel_expense', 'display_name': 'Travel Expense', 'emoji': '✈️', 'sort_order': 4, 'is_active': True},
        {'category_id': 'business_travel', 'name': 'business_travel', 'display_name': 'Business Travel', 'emoji': '🚗', 'sort_order': 5, 'is_active': True},
        {'category_id': 'personal_vehicle', 'name': 'personal_vehicle', 'display_name': 'Personal Vehicle', 'emoji': '🚙', 'sort_order': 6, 'is_active': True},
        {'category_id': 'company_vehicle', 'name': 'company_vehicle', 'display_name': 'Company Vehicle', 'emoji': '🚛', 'sort_order': 7, 'is_active': True},
        {'category_id': 'office_supplies', 'name': 'office_supplies', 'display_name': 'Office Supplies', 'emoji': '📎', 'sort_order': 8, 'is_active': True},
        {'category_id': 'other', 'name': 'other', 'display_name': 'Other', 'emoji': '📋', 'sort_order': 99, 'is_active': True}
    ]
    
    try:
        for category in default_categories:
            category['created_at'] = DynamoDBHelper.get_timestamp()
            categories_table.put_item(
                Item=category,
                ConditionExpression='attribute_not_exists(category_id)'
            )
        logger.info("Default categories initialized successfully")
        return True
        
    except ClientError as e:
        if e.response['Error']['Code'] != 'ConditionalCheckFailedException':
            logger.error(f"Error initializing categories: {e}")
            return False
        # Categories already exist, which is fine
        return True


# Reports Functions
def save_report(user_phone: str, report_name: str, date_from: str, date_to: str,
               file_url: str, receipt_count: int, total_amount: float,
               expires_days: int = 7) -> str:
    """Save report metadata"""
    try:
        report_id = str(uuid.uuid4())
        timestamp = DynamoDBHelper.get_timestamp()
        expires_at = DynamoDBHelper.get_ttl_timestamp(days=expires_days)
        
        report_item = {
            'report_id': report_id,
            'user_id': user_phone,
            'report_name': report_name,
            'date_from': date_from,
            'date_to': date_to,
            'file_url': file_url,
            'receipt_count': receipt_count,
            'total_amount': Decimal(str(total_amount)),
            'expires_at': expires_at,
            'created_at': timestamp
        }
        
        reports_table.put_item(Item=report_item)
        return report_id
        
    except ClientError as e:
        logger.error(f"Error saving report: {e}")
        raise


def get_user_reports(user_phone: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Get user's reports"""
    try:
        response = reports_table.query(
            IndexName='UserReportsIndex',
            KeyConditionExpression=Key('user_id').eq(user_phone),
            ScanIndexForward=False,
            Limit=limit
        )
        
        reports = [DynamoDBHelper.decimal_to_float(item) for item in response.get('Items', [])]
        return reports
        
    except ClientError as e:
        logger.error(f"Error getting user reports: {e}")
        return []


# Monthly reset function
def reset_all_users_monthly_count():
    """Reset monthly receipt count for all users"""
    try:
        # Scan all users and reset their monthly count
        response = users_table.scan()
        
        for user in response.get('Items', []):
            users_table.update_item(
                Key={'phone_number': user['phone_number']},
                UpdateExpression="SET receipts_used_this_month = :zero, updated_at = :updated_at",
                ExpressionAttributeValues={
                    ':zero': 0,
                    ':updated_at': DynamoDBHelper.get_timestamp()
                }
            )
        
        logger.info(f"Reset monthly receipt count for {len(response.get('Items', []))} users")
        return True
        
    except ClientError as e:
        logger.error(f"Error resetting monthly counts: {e}")
        return False
