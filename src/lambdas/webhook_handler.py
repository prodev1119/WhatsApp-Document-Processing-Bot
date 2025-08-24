"""
WhatsApp Webhook Handler Lambda Function
Handles incoming WhatsApp messages and manages conversation flow
"""

import json
import os
import logging
from typing import Dict, Any, Optional
import boto3
import requests
from datetime import datetime, timedelta

from ..utils.database import get_db_connection, get_or_create_user, get_user_session, update_user_session
from ..utils.whatsapp_client import WhatsAppClient
from ..utils.state_manager import ConversationState, StateManager
from ..models.message_types import MessageType

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize clients
whatsapp_client = WhatsAppClient(
    token=os.environ.get('WHATSAPP_TOKEN'),
    phone_number_id=os.environ.get('WHATSAPP_PHONE_NUMBER_ID')
)
state_manager = StateManager()

# Lambda client for async invocations
lambda_client = boto3.client('lambda')


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main Lambda handler for WhatsApp webhook
    """
    try:
        # Handle webhook verification (GET request)
        if event.get('httpMethod') == 'GET':
            return handle_verification(event)
        
        # Handle incoming messages (POST request)
        if event.get('httpMethod') == 'POST':
            return handle_message(event)
        
        return {
            'statusCode': 400,
            'body': json.dumps({'error': 'Invalid request method'})
        }
        
    except Exception as e:
        logger.error(f"Error in webhook handler: {str(e)}", exc_info=True)
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Internal server error'})
        }


def handle_verification(event: Dict[str, Any]) -> Dict[str, Any]:
    """
    Handle WhatsApp webhook verification
    """
    query_params = event.get('queryStringParameters', {})
    verify_token = os.environ.get('WHATSAPP_VERIFY_TOKEN')
    
    mode = query_params.get('hub.mode')
    token = query_params.get('hub.verify_token')
    challenge = query_params.get('hub.challenge')
    
    if mode == 'subscribe' and token == verify_token:
        logger.info("Webhook verified successfully")
        return {
            'statusCode': 200,
            'body': challenge
        }
    
    logger.warning("Webhook verification failed")
    return {
        'statusCode': 403,
        'body': json.dumps({'error': 'Verification failed'})
    }


def handle_message(event: Dict[str, Any]) -> Dict[str, Any]:
    """
    Handle incoming WhatsApp messages
    """
    try:
        body = json.loads(event.get('body', '{}'))
        
        # Extract message data from WhatsApp webhook payload
        entry = body.get('entry', [{}])[0]
        changes = entry.get('changes', [{}])[0]
        value = changes.get('value', {})
        messages = value.get('messages', [])
        
        if not messages:
            return {'statusCode': 200, 'body': 'OK'}
        
        # Process each message
        for message in messages:
            process_message(message, value.get('metadata', {}))
        
        return {'statusCode': 200, 'body': 'OK'}
        
    except Exception as e:
        logger.error(f"Error handling message: {str(e)}", exc_info=True)
        return {'statusCode': 200, 'body': 'OK'}  # Return 200 to prevent WhatsApp retries


def process_message(message: Dict[str, Any], metadata: Dict[str, Any]) -> None:
    """
    Process individual WhatsApp message
    """
    try:
        phone_number = message.get('from')
        message_type = message.get('type')
        message_id = message.get('id')
        
        # Get or create user
        with get_db_connection() as conn:
            user = get_or_create_user(conn, phone_number)
            session = get_user_session(conn, user['id'])
        
        # Handle different message types
        if message_type == 'text':
            handle_text_message(user, session, message)
        elif message_type == 'image':
            handle_image_message(user, session, message)
        elif message_type == 'document':
            handle_document_message(user, session, message)
        else:
            # Send unsupported message type response
            whatsapp_client.send_text_message(
                phone_number,
                "Sorry, I can only process images and PDF documents. Please send a receipt photo or PDF."
            )
            
    except Exception as e:
        logger.error(f"Error processing message: {str(e)}", exc_info=True)
        # Send error message to user
        try:
            whatsapp_client.send_text_message(
                phone_number,
                "Sorry, something went wrong. Please try again later."
            )
        except:
            pass


def handle_text_message(user: Dict[str, Any], session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle text messages based on conversation state
    """
    text = message.get('text', {}).get('body', '').strip().lower()
    phone_number = user['phone_number']
    
    # Check for commands
    if text in ['help', 'info', 'commands']:
        send_help_message(phone_number)
        return
    
    if text == 'summary':
        send_summary(user)
        return
    
    if text == 'report':
        initiate_report_generation(user)
        return
    
    if text == 'usage':
        send_usage_info(user)
        return
    
    # Handle conversation state
    if session and session['session_state']:
        state_manager.handle_state_transition(user, session, text, whatsapp_client)
    else:
        # No active session, check if it's a first-time user
        if not user.get('last_active_at'):
            send_welcome_message(phone_number)
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "👋 Welcome back! Send me a receipt photo or PDF to get started.\n\nType 'help' for available commands."
            )


def handle_image_message(user: Dict[str, Any], session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle image messages (receipt photos)
    """
    phone_number = user['phone_number']
    
    # Check usage limits
    if user['plan_type'] == 'free' and user['receipts_used_this_month'] >= user['monthly_receipt_limit']:
        send_limit_reached_message(phone_number)
        return
    
    # Send processing message
    whatsapp_client.send_text_message(
        phone_number,
        "📄 Got your document! Processing... ⏳"
    )
    
    # Invoke document processor Lambda asynchronously
    image_data = message.get('image', {})
    payload = {
        'user_id': user['id'],
        'phone_number': phone_number,
        'message_id': message.get('id'),
        'image_id': image_data.get('id'),
        'mime_type': image_data.get('mime_type'),
        'caption': image_data.get('caption', '')
    }
    
    lambda_client.invoke(
        FunctionName=os.environ.get('DOCUMENT_PROCESSOR_FUNCTION_NAME'),
        InvocationType='Event',
        Payload=json.dumps(payload)
    )


def handle_document_message(user: Dict[str, Any], session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle document messages (PDFs)
    """
    document = message.get('document', {})
    mime_type = document.get('mime_type', '')
    
    if mime_type != 'application/pdf':
        whatsapp_client.send_text_message(
            user['phone_number'],
            "Sorry, I can only process PDF documents and images. Please send a receipt photo or PDF."
        )
        return
    
    # Process similar to image
    handle_image_message(user, session, message)


def send_welcome_message(phone_number: str) -> None:
    """
    Send welcome message to first-time users
    """
    welcome_text = """👋 Welcome to Document tool!

I turn your document or photos into organized Excel reports instantly.

Here's how it works:
📸 Send me a receipt photo or pdf
⚡ I'll extract all the details  
📊 Get Excel reports anytime

Try it now - send me any receipt! 

Need help? Type "help"
Have questions? Type "info" """
    
    whatsapp_client.send_text_message(phone_number, welcome_text)


def send_help_message(phone_number: str) -> None:
    """
    Send help message with available commands
    """
    help_text = """🤖 **DOCUMENT BOT COMMANDS**

📸 **RECEIPT PROCESSING:**
• Send photo → Process receipt
• "retake" → Process new photo
• "skip" → Skip current receipt

📊 **REPORTS & SUMMARIES:**
• "summary" → Quick monthly overview
• "report" → Generate Excel file

⚙️ **ACCOUNT:**
• "usage" → Check remaining free receipts
• "upgrade" → Upgrade to unlimited
• "account" → Account information

❓ **SUPPORT:**
• "help" → This menu
• "contact" → Get support
• "feedback" → Send feedback"""
    
    whatsapp_client.send_text_message(phone_number, help_text)


def send_summary(user: Dict[str, Any]) -> None:
    """
    Send monthly summary to user
    """
    # This would query the database for summary data
    # For now, sending a placeholder
    whatsapp_client.send_text_message(
        user['phone_number'],
        "📈 Generating your monthly summary..."
    )
    
    # TODO: Implement actual summary generation


def send_usage_info(user: Dict[str, Any]) -> None:
    """
    Send usage information to user
    """
    remaining = user['monthly_receipt_limit'] - user['receipts_used_this_month']
    
    usage_text = f"""📊 **YOUR ACCOUNT STATUS**

🎯 **CURRENT PLAN:** {user['plan_type'].title()}
📸 **THIS MONTH:** {user['receipts_used_this_month']} of {user['monthly_receipt_limit']} receipts used
📅 **RESETS:** In {days_until_month_end()} days

Want to upgrade? Type "upgrade" """
    
    whatsapp_client.send_text_message(user['phone_number'], usage_text)


def send_limit_reached_message(phone_number: str) -> None:
    """
    Send message when free tier limit is reached
    """
    limit_text = """⚠️ **FREE LIMIT REACHED**

You've used all 5 free receipts this month!

🎯 **UPGRADE OPTIONS:**
💳 **Pro Plan ($4.99/month)**
• 25 receipts
• 3-month history  

Which would you prefer?
1️⃣ Upgrade to Pro
2️⃣ Wait until next month"""
    
    whatsapp_client.send_text_message(phone_number, limit_text)


def initiate_report_generation(user: Dict[str, Any]) -> None:
    """
    Start report generation process
    """
    report_text = """📊 **GENERATING REPORT...**

📋 Which timeframe?
1️⃣ This month only
2️⃣ Last 2 months
3️⃣ Last 3 months
4️⃣ Custom range"""
    
    whatsapp_client.send_text_message(user['phone_number'], report_text)
    
    # Update session state
    with get_db_connection() as conn:
        update_user_session(conn, user['id'], ConversationState.REPORT_TIMEFRAME_SELECTION.value)


def days_until_month_end() -> int:
    """
    Calculate days until end of month
    """
    today = datetime.now()
    next_month = today.replace(day=1) + timedelta(days=32)
    last_day = (next_month - timedelta(days=next_month.day)).day
    return last_day - today.day + 1
