"""
WhatsApp Webhook Handler Lambda Function
Handles incoming WhatsApp messages and manages conversation flow
Updated to use DynamoDB instead of PostgreSQL
"""

import json
import os
import logging
from typing import Dict, Any, Optional
import boto3
import requests
from datetime import datetime, timedelta

from ..utils.dynamodb import (
    get_or_create_user, get_user_session, save_user_session, 
    check_user_limits, get_user_receipts, log_processing_history
)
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
    query_params = event.get('queryStringParameters', {}) or {}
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
        user = get_or_create_user(phone_number)
        session = get_user_session(phone_number)
        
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
            phone_number = message.get('from')
            if phone_number:
                whatsapp_client.send_text_message(
                    phone_number,
                    "Sorry, something went wrong. Please try again later."
                )
        except:
            pass


def handle_text_message(user, session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle text messages based on conversation state
    """
    text = message.get('text', {}).get('body', '').strip().lower()
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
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
    if session and session.get('session_state'):
        state_manager.handle_state_transition(user, session, text, whatsapp_client)
    else:
        # No active session, check if it's a first-time user
        last_active = user.last_active_at if hasattr(user, 'last_active_at') else user.get('last_active_at')
        created_at = user.created_at if hasattr(user, 'created_at') else user.get('created_at')
        
        if not last_active or last_active == created_at:
            send_welcome_message(phone_number)
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "👋 Welcome back! Send me a receipt photo or PDF to get started.\n\nType 'help' for available commands."
            )


def handle_image_message(user, session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle image messages (receipt photos)
    """
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
    # Check usage limits
    limit_reached, used, limit = check_user_limits(phone_number)
    if limit_reached:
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
        'user_phone': phone_number,
        'message_id': message.get('id'),
        'media_id': image_data.get('id'),
        'mime_type': image_data.get('mime_type'),
        'caption': image_data.get('caption', '')
    }
    
    # Construct function name dynamically
    current_function = context.function_name if 'context' in locals() else os.environ.get('AWS_LAMBDA_FUNCTION_NAME', '')
    if current_function:
        function_name = current_function.replace('webhookHandler', 'processDocument')
    else:
        function_name = f"{os.environ.get('SERVICE_NAME', 'whatsapp-document-bot')}-{os.environ.get('STAGE', 'dev')}-processDocument"
    
    try:
        lambda_client.invoke(
            FunctionName=function_name,
            InvocationType='Event',
            Payload=json.dumps(payload)
        )
        logger.info(f"Invoked document processor for user {phone_number}")
    except Exception as e:
        logger.error(f"Error invoking document processor: {e}")
        whatsapp_client.send_text_message(
            phone_number,
            "Sorry, there was an error processing your document. Please try again."
        )


def handle_document_message(user, session: Optional[Dict[str, Any]], message: Dict[str, Any]) -> None:
    """
    Handle document messages (PDFs)
    """
    document = message.get('document', {})
    mime_type = document.get('mime_type', '')
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
    if mime_type != 'application/pdf':
        whatsapp_client.send_text_message(
            phone_number,
            "Sorry, I can only process PDF documents and images. Please send a receipt photo or PDF."
        )
        return
    
    # Process similar to image but with document data
    limit_reached, used, limit = check_user_limits(phone_number)
    if limit_reached:
        send_limit_reached_message(phone_number)
        return
    
    whatsapp_client.send_text_message(
        phone_number,
        "📄 Got your PDF document! Processing... ⏳"
    )
    
    payload = {
        'user_phone': phone_number,
        'message_id': message.get('id'),
        'media_id': document.get('id'),
        'mime_type': mime_type,
        'filename': document.get('filename', 'document.pdf')
    }
    
    # Construct function name dynamically
    current_function = context.function_name if 'context' in locals() else os.environ.get('AWS_LAMBDA_FUNCTION_NAME', '')
    if current_function:
        function_name = current_function.replace('webhookHandler', 'processDocument')
    else:
        function_name = f"{os.environ.get('SERVICE_NAME', 'whatsapp-document-bot')}-{os.environ.get('STAGE', 'dev')}-processDocument"
    
    try:
        lambda_client.invoke(
            FunctionName=function_name,
            InvocationType='Event',
            Payload=json.dumps(payload)
        )
        logger.info(f"Invoked document processor for PDF from user {phone_number}")
    except Exception as e:
        logger.error(f"Error invoking document processor: {e}")
        whatsapp_client.send_text_message(
            phone_number,
            "Sorry, there was an error processing your document. Please try again."
        )


def send_welcome_message(phone_number: str) -> None:
    """
    Send welcome message to first-time users
    """
    welcome_text = """👋 Welcome to Document Bot!

I turn your receipt photos into organized Excel reports instantly.

Here's how it works:
📸 Send me a receipt photo or PDF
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


def send_summary(user) -> None:
    """
    Send monthly summary to user
    """
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
    # Get recent receipts for summary
    receipts, _ = get_user_receipts(phone_number, limit=10)
    
    if not receipts:
        whatsapp_client.send_text_message(
            phone_number,
            "📊 No receipts found yet. Send me a receipt photo to get started!"
        )
        return
    
    total_amount = sum(float(r.get('total_amount', 0)) for r in receipts)
    receipt_count = len(receipts)
    
    summary_text = f"""📊 **YOUR MONTHLY SUMMARY**

📄 **RECEIPTS:** {receipt_count} processed
💰 **TOTAL:** ${total_amount:.2f}
📈 **AVERAGE:** ${total_amount/receipt_count:.2f} per receipt

Want a detailed Excel report? Type "report" """
    
    whatsapp_client.send_text_message(phone_number, summary_text)


def send_usage_info(user) -> None:
    """
    Send usage information to user
    """
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
    # Get current usage
    limit_reached, used, limit = check_user_limits(phone_number)
    plan_type = user.plan_type if hasattr(user, 'plan_type') else user.get('plan_type', 'free')
    
    usage_text = f"""📊 **YOUR ACCOUNT STATUS**

🎯 **CURRENT PLAN:** {plan_type.title()}
📸 **THIS MONTH:** {used} of {limit} receipts used
📅 **RESETS:** In {days_until_month_end()} days

Want to upgrade? Type "upgrade" """
    
    whatsapp_client.send_text_message(phone_number, usage_text)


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


def initiate_report_generation(user) -> None:
    """
    Start report generation process
    """
    phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
    
    report_text = """📊 **GENERATING REPORT...**

📋 Which timeframe?
1️⃣ This month only
2️⃣ Last 2 months
3️⃣ Last 3 months
4️⃣ Custom range"""
    
    whatsapp_client.send_text_message(phone_number, report_text)
    
    # Update session state
    save_user_session(
        phone_number, 
        ConversationState.REPORT_TIMEFRAME_SELECTION.value,
        expires_hours=2
    )


def days_until_month_end() -> int:
    """
    Calculate days until end of month
    """
    today = datetime.now()
    next_month = today.replace(day=1) + timedelta(days=32)
    last_day = (next_month - timedelta(days=next_month.day)).day
    return last_day - today.day + 1