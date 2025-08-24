"""
Conversation State Manager
Handles conversation flow and state transitions
"""

from enum import Enum
from typing import Dict, Any, Optional
import json
import logging
from datetime import datetime

from .database import (
    get_db_connection, update_user_session, clear_user_session,
    update_receipt_category, get_category_by_name, get_receipt_by_id,
    save_receipt, mark_receipt_as_duplicate, delete_receipt
)
from .whatsapp_client import WhatsAppClient

logger = logging.getLogger()
logger.setLevel(logging.INFO)


class ConversationState(Enum):
    """Conversation states"""
    IDLE = "idle"
    WELCOME = "welcome"
    PROCESSING_RECEIPT = "processing_receipt"
    CATEGORY_SELECTION = "category_selection"
    CUSTOM_CATEGORY_INPUT = "custom_category_input"
    RECEIPT_CONFIRMATION = "receipt_confirmation"
    DUPLICATE_HANDLING = "duplicate_handling"
    CLARIFICATION_MERCHANT = "clarification_merchant"
    CLARIFICATION_AMOUNT = "clarification_amount"
    REPORT_TIMEFRAME_SELECTION = "report_timeframe_selection"
    REPORT_CUSTOM_RANGE = "report_custom_range"
    UPGRADE_SELECTION = "upgrade_selection"


class StateManager:
    """Manages conversation state transitions"""
    
    def __init__(self):
        self.state_handlers = {
            ConversationState.CATEGORY_SELECTION: self._handle_category_selection,
            ConversationState.CUSTOM_CATEGORY_INPUT: self._handle_custom_category_input,
            ConversationState.RECEIPT_CONFIRMATION: self._handle_receipt_confirmation,
            ConversationState.DUPLICATE_HANDLING: self._handle_duplicate_handling,
            ConversationState.CLARIFICATION_MERCHANT: self._handle_clarification_merchant,
            ConversationState.CLARIFICATION_AMOUNT: self._handle_clarification_amount,
            ConversationState.REPORT_TIMEFRAME_SELECTION: self._handle_report_timeframe_selection,
            ConversationState.REPORT_CUSTOM_RANGE: self._handle_report_custom_range,
            ConversationState.UPGRADE_SELECTION: self._handle_upgrade_selection,
        }
    
    def handle_state_transition(self, user: Dict[str, Any], session: Dict[str, Any],
                              user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle state transition based on user input"""
        try:
            current_state = ConversationState(session['session_state'])
            handler = self.state_handlers.get(current_state)
            
            if handler:
                handler(user, session, user_input, whatsapp_client)
            else:
                # Unknown state, reset to idle
                with get_db_connection() as conn:
                    clear_user_session(conn, user['id'])
                
                whatsapp_client.send_text_message(
                    user['phone_number'],
                    "I'm not sure what you meant. Send me a receipt photo to get started!"
                )
                
        except Exception as e:
            logger.error(f"Error handling state transition: {str(e)}", exc_info=True)
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Sorry, something went wrong. Please try again."
            )
    
    def _handle_category_selection(self, user: Dict[str, Any], session: Dict[str, Any],
                                 user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle category selection state"""
        receipt_id = session.get('current_receipt_id')
        if not receipt_id:
            self._reset_session(user, whatsapp_client, "Something went wrong. Please send the receipt again.")
            return
        
        # Map user input to category
        category_map = {
            '1': 'business_meal',
            '2': 'personal_dining',
            '3': 'client_entertainment',
            '4': 'travel_expense',
            '5': 'other'
        }
        
        selected_category = category_map.get(user_input.strip())
        
        if not selected_category:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please reply with a number (1-5) to select a category."
            )
            return
        
        if selected_category == 'other':
            # Transition to custom category input
            with get_db_connection() as conn:
                update_user_session(conn, user['id'], 
                                  ConversationState.CUSTOM_CATEGORY_INPUT.value,
                                  receipt_id)
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please type the category name for this expense:"
            )
            return
        
        # Save category and show confirmation
        with get_db_connection() as conn:
            category = get_category_by_name(conn, selected_category)
            if category:
                update_receipt_category(conn, receipt_id, category['id'])
            
            # Get receipt details for confirmation
            receipt = get_receipt_by_id(conn, receipt_id)
            
            # Update session state
            update_user_session(conn, user['id'], 
                              ConversationState.RECEIPT_CONFIRMATION.value,
                              receipt_id)
        
        # Send confirmation message
        self._send_receipt_confirmation(user['phone_number'], receipt, 
                                      category['display_name'], whatsapp_client)
    
    def _handle_custom_category_input(self, user: Dict[str, Any], session: Dict[str, Any],
                                    user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle custom category input"""
        receipt_id = session.get('current_receipt_id')
        if not receipt_id:
            self._reset_session(user, whatsapp_client, "Something went wrong. Please send the receipt again.")
            return
        
        custom_category = user_input.strip()[:100]  # Limit length
        
        with get_db_connection() as conn:
            update_receipt_category(conn, receipt_id, None, custom_category)
            receipt = get_receipt_by_id(conn, receipt_id)
            update_user_session(conn, user['id'], 
                              ConversationState.RECEIPT_CONFIRMATION.value,
                              receipt_id)
        
        self._send_receipt_confirmation(user['phone_number'], receipt, 
                                      custom_category, whatsapp_client)
    
    def _handle_receipt_confirmation(self, user: Dict[str, Any], session: Dict[str, Any],
                                   user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle receipt confirmation"""
        receipt_id = session.get('current_receipt_id')
        
        if user_input.lower() in ['yes', 'y', '✅']:
            # Save confirmed
            with get_db_connection() as conn:
                # Get user's current stats
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT receipts_used_this_month, monthly_receipt_limit
                    FROM users WHERE id = %s
                """, (user['id'],))
                stats = cursor.fetchone()
                
                # Clear session
                clear_user_session(conn, user['id'])
            
            # Calculate remaining receipts
            remaining = stats[1] - stats[0]
            monthly_total = self._get_monthly_total(user['id'])
            
            message = f"""💾 **EXPENSE SAVED!**

This is your {stats[0]} expense this month.
Monthly total: ${monthly_total:.2f}

Commands you can use:
📊 "report" - Get Excel file
📈 "summary" - Quick overview  
📸 Send another receipt
❓ "help" - All commands"""
            
            if user['plan_type'] == 'free':
                message += f"\n\nYou have {remaining} free receipts remaining this month."
            
            whatsapp_client.send_text_message(user['phone_number'], message)
            
        elif user_input.lower() in ['retake', '📸']:
            # Clear session and prompt for new photo
            with get_db_connection() as conn:
                clear_user_session(conn, user['id'])
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "No problem! Send me a new photo of the receipt."
            )
        else:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please reply with:\n✅ YES - Save this expense\n📸 RETAKE - New photo"
            )
    
    def _handle_duplicate_handling(self, user: Dict[str, Any], session: Dict[str, Any],
                                 user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle duplicate receipt options"""
        temp_data = json.loads(session.get('temp_data', '{}'))
        duplicate_id = temp_data.get('duplicate_id')
        new_data = temp_data.get('new_data')
        
        if user_input == '1':  # Skip duplicate
            with get_db_connection() as conn:
                clear_user_session(conn, user['id'])
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "✅ Skipped duplicate.\nYour receipt count remains the same.\n\nSend me a new receipt! 📸"
            )
            
        elif user_input == '2':  # Update existing
            # Update the existing receipt with new data
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE receipts 
                    SET merchant_name = %s, total_amount = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                """, (new_data['merchant_name'], new_data['total_amount'], duplicate_id))
                conn.commit()
                
                clear_user_session(conn, user['id'])
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "✅ Updated existing expense.\n\nSend me another receipt! 📸"
            )
            
        elif user_input == '3':  # Delete previous, save new
            with get_db_connection() as conn:
                # Delete old receipt
                delete_receipt(conn, duplicate_id)
                
                # Save new receipt
                new_receipt_id = save_receipt(conn, {
                    'user_id': user['id'],
                    **new_data
                })
                
                # Prompt for category selection
                update_user_session(conn, user['id'],
                                  ConversationState.CATEGORY_SELECTION.value,
                                  new_receipt_id)
            
            # Send category selection message
            self._send_category_selection_message(user['phone_number'], 
                                                new_data, whatsapp_client)
        else:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please reply with:\n1️⃣ Skip\n2️⃣ Update existing\n3️⃣ Delete & save new"
            )
    
    def _handle_clarification_merchant(self, user: Dict[str, Any], session: Dict[str, Any],
                                     user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle merchant name clarification"""
        if user_input.lower() == 'retake':
            with get_db_connection() as conn:
                clear_user_session(conn, user['id'])
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Send me a clearer photo of the receipt."
            )
            return
        
        # Update merchant name and continue processing
        temp_data = json.loads(session.get('temp_data', '{}'))
        temp_data['merchant_name'] = user_input.strip()
        
        # Continue with category selection
        with get_db_connection() as conn:
            receipt_id = save_receipt(conn, {
                'user_id': user['id'],
                **temp_data
            })
            
            update_user_session(conn, user['id'],
                              ConversationState.CATEGORY_SELECTION.value,
                              receipt_id, temp_data)
        
        self._send_category_selection_message(user['phone_number'], 
                                            temp_data, whatsapp_client)
    
    def _handle_report_timeframe_selection(self, user: Dict[str, Any], session: Dict[str, Any],
                                         user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle report timeframe selection"""
        import boto3
        from datetime import date, timedelta
        import os
        
        # Calculate date ranges
        today = date.today()
        first_day_of_month = today.replace(day=1)
        
        timeframe_map = {
            '1': (first_day_of_month, today),  # This month
            '2': ((first_day_of_month - timedelta(days=32)).replace(day=1), today),  # Last 2 months
            '3': ((first_day_of_month - timedelta(days=62)).replace(day=1), today),  # Last 3 months
            '4': None  # Custom range
        }
        
        selected = timeframe_map.get(user_input.strip())
        
        if selected is None and user_input == '4':
            # Transition to custom range input
            with get_db_connection() as conn:
                update_user_session(conn, user['id'],
                                  ConversationState.REPORT_CUSTOM_RANGE.value)
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please enter date range in format:\nYYYY-MM-DD to YYYY-MM-DD\n\nExample: 2024-01-01 to 2024-12-31"
            )
            return
        
        if not selected:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please reply with a number (1-4) to select timeframe."
            )
            return
        
        # Generate report
        date_from, date_to = selected
        
        whatsapp_client.send_text_message(
            user['phone_number'],
            f"📊 Creating {date_from} to {date_to} expense report..."
        )
        
        # Invoke report generator Lambda
        lambda_client = boto3.client('lambda')
        lambda_client.invoke(
            FunctionName=os.environ.get('REPORT_GENERATOR_FUNCTION_NAME'),
            InvocationType='Event',
            Payload=json.dumps({
                'user_id': user['id'],
                'phone_number': user['phone_number'],
                'date_from': str(date_from),
                'date_to': str(date_to)
            })
        )
        
        # Clear session
        with get_db_connection() as conn:
            clear_user_session(conn, user['id'])
    
    def _handle_upgrade_selection(self, user: Dict[str, Any], session: Dict[str, Any],
                                user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle upgrade plan selection"""
        if user_input == '1':  # Upgrade to Pro
            # Generate payment link (placeholder - implement actual payment integration)
            payment_link = "https://your-payment-provider.com/checkout/pro-plan"
            
            whatsapp_client.send_text_message(
                user['phone_number'],
                f"""🚀 **UPGRADING TO PRO...**

Payment link: {payment_link}

After payment, send me that receipt again!
Your Pro benefits start immediately."""
            )
            
        elif user_input == '2':  # Wait until next month
            whatsapp_client.send_text_message(
                user['phone_number'],
                "No problem! Your free receipts will reset on the 1st of next month.\n\nI'll be here when you need me! 👋"
            )
        else:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please reply with:\n1️⃣ Upgrade to Pro\n2️⃣ Wait until next month"
            )
            return
        
        # Clear session
        with get_db_connection() as conn:
            clear_user_session(conn, user['id'])
    
    def _send_receipt_confirmation(self, phone_number: str, receipt: Dict[str, Any],
                                  category_name: str, whatsapp_client: WhatsAppClient) -> None:
        """Send receipt confirmation message"""
        message = f"""✅ Selected: {category_name}

📋 **FINAL SUMMARY:**
• Serial No: {receipt.get('receipt_number', 'N/A')}
• Date: {receipt.get('receipt_date', 'N/A')}
• Merchant: {receipt.get('merchant_name', 'N/A')}
• Category: {category_name}
• Subtotal: ${float(receipt.get('subtotal', 0)):.2f}
• Tax: ${float(receipt.get('tax_amount', 0)):.2f}"""
        
        if receipt.get('tip_amount'):
            message += f"\n• Tip: ${float(receipt['tip_amount']):.2f}"
        if receipt.get('miscellaneous_amount'):
            message += f"\n• Miscellaneous: ${float(receipt['miscellaneous_amount']):.2f}"
        
        message += f"\n• **Total: ${float(receipt.get('total_amount', 0)):.2f}**"
        
        message += """

Is this correct?
✅ YES - Save this expense
📸 RETAKE - New photo of receipt"""
        
        whatsapp_client.send_text_message(phone_number, message)
    
    def _send_category_selection_message(self, phone_number: str, 
                                       receipt_data: Dict[str, Any],
                                       whatsapp_client: WhatsAppClient) -> None:
        """Send category selection message"""
        message = """🏷️ **CATEGORY NEEDED:**
What type of expense is this?

1️⃣ Business Meal
2️⃣ Personal Dining  
3️⃣ Client Entertainment
4️⃣ Travel Expense
5️⃣ Other

Reply with number to select category:"""
        
        whatsapp_client.send_text_message(phone_number, message)
    
    def _reset_session(self, user: Dict[str, Any], whatsapp_client: WhatsAppClient,
                      error_message: str) -> None:
        """Reset user session and send error message"""
        with get_db_connection() as conn:
            clear_user_session(conn, user['id'])
        
        whatsapp_client.send_text_message(user['phone_number'], error_message)
    
    def _get_monthly_total(self, user_id: str) -> float:
        """Get user's monthly total expenses"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COALESCE(SUM(total_amount), 0)
                FROM receipts
                WHERE user_id = %s
                AND EXTRACT(YEAR FROM receipt_date) = EXTRACT(YEAR FROM CURRENT_DATE)
                AND EXTRACT(MONTH FROM receipt_date) = EXTRACT(MONTH FROM CURRENT_DATE)
                AND is_duplicate = false
            """, (user_id,))
            
            result = cursor.fetchone()
            return float(result[0]) if result else 0.0
    
    def _handle_report_custom_range(self, user: Dict[str, Any], session: Dict[str, Any],
                                  user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle custom date range input for reports"""
        import re
        from datetime import datetime
        import boto3
        import os
        
        # Parse date range
        pattern = r'(\d{4}-\d{2}-\d{2})\s+to\s+(\d{4}-\d{2}-\d{2})'
        match = re.match(pattern, user_input.strip())
        
        if not match:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Please use the format: YYYY-MM-DD to YYYY-MM-DD\n\nExample: 2024-01-01 to 2024-12-31"
            )
            return
        
        try:
            date_from = datetime.strptime(match.group(1), '%Y-%m-%d').date()
            date_to = datetime.strptime(match.group(2), '%Y-%m-%d').date()
            
            if date_from > date_to:
                whatsapp_client.send_text_message(
                    user['phone_number'],
                    "The start date must be before the end date. Please try again."
                )
                return
            
            # Generate report
            whatsapp_client.send_text_message(
                user['phone_number'],
                f"📊 Creating {date_from} to {date_to} expense report..."
            )
            
            # Invoke report generator Lambda
            lambda_client = boto3.client('lambda')
            lambda_client.invoke(
                FunctionName=os.environ.get('REPORT_GENERATOR_FUNCTION_NAME'),
                InvocationType='Event',
                Payload=json.dumps({
                    'user_id': user['id'],
                    'phone_number': user['phone_number'],
                    'date_from': str(date_from),
                    'date_to': str(date_to)
                })
            )
            
            # Clear session
            with get_db_connection() as conn:
                clear_user_session(conn, user['id'])
                
        except ValueError:
            whatsapp_client.send_text_message(
                user['phone_number'],
                "Invalid date format. Please use YYYY-MM-DD format."
            )
