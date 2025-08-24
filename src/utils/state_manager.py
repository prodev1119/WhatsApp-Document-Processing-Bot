"""
Conversation State Manager
Handles conversation flow and state transitions
Updated to use DynamoDB instead of PostgreSQL
"""

from enum import Enum
from typing import Dict, Any, Optional
import json
import logging
from datetime import datetime, date, timedelta

from .dynamodb import (
    get_user_session, save_user_session, delete_user_session,
    update_receipt, get_receipt_by_id, get_categories,
    get_user_receipts, save_receipt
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
    MANUAL_ENTRY = "manual_entry"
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
            ConversationState.MANUAL_ENTRY: self._handle_manual_entry,
            ConversationState.REPORT_TIMEFRAME_SELECTION: self._handle_report_timeframe_selection,
            ConversationState.REPORT_CUSTOM_RANGE: self._handle_report_custom_range,
            ConversationState.UPGRADE_SELECTION: self._handle_upgrade_selection,
        }
    
    def handle_state_transition(self, user: Any, session: Dict[str, Any],
                              user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle state transition based on user input"""
        try:
            current_state = ConversationState(session['session_state'])
            handler = self.state_handlers.get(current_state)
            
            phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
            
            if handler:
                handler(user, session, user_input, whatsapp_client)
            else:
                # Unknown state, reset to idle
                delete_user_session(phone_number)
                
                whatsapp_client.send_text_message(
                    phone_number,
                    "I'm not sure what you meant. Send me a receipt photo to get started!"
                )
                
        except Exception as e:
            logger.error(f"Error handling state transition: {str(e)}", exc_info=True)
            phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
            whatsapp_client.send_text_message(
                phone_number,
                "Sorry, something went wrong. Please try again."
            )
    
    def _handle_category_selection(self, user: Any, session: Dict[str, Any],
                                 user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle category selection state"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        receipt_id = session.get('current_receipt_id')
        temp_data = session.get('temp_data', {})
        categories = temp_data.get('categories', [])
        
        if not receipt_id or not categories:
            self._reset_session(phone_number, whatsapp_client, 
                              "Something went wrong. Please send the receipt again.")
            return
        
        try:
            # Parse user input (1-8)
            selection = int(user_input.strip())
            if selection < 1 or selection > len(categories):
                raise ValueError("Invalid selection")
            
            # Get selected category
            selected_category_id = categories[selection - 1]
            
            # Get category details
            all_categories = get_categories()
            selected_category = next((cat for cat in all_categories if cat['category_id'] == selected_category_id), None)
            
            if not selected_category:
                raise ValueError("Category not found")
            
            if selected_category_id == 'other':
                # Transition to custom category input
                save_user_session(
                    phone_number,
                    ConversationState.CUSTOM_CATEGORY_INPUT.value,
                    current_receipt_id=receipt_id,
                    temp_data=temp_data,
                    expires_hours=1
                )
                
                whatsapp_client.send_text_message(
                    phone_number,
                    "Please type the category name for this expense:"
                )
                return
            
            # Update receipt with category
            update_receipt(receipt_id, {'category_id': selected_category_id})
            
            # Get updated receipt for confirmation
            receipt = get_receipt_by_id(receipt_id)
            if not receipt:
                raise ValueError("Receipt not found")
            
            # Update session for confirmation
            save_user_session(
                phone_number,
                ConversationState.RECEIPT_CONFIRMATION.value,
                current_receipt_id=receipt_id,
                temp_data={'category_name': selected_category['display_name']},
                expires_hours=1
            )
            
            # Send confirmation message
            self._send_receipt_confirmation(phone_number, receipt, 
                                          selected_category['display_name'], whatsapp_client)
            
        except (ValueError, IndexError):
            whatsapp_client.send_text_message(
                phone_number,
                f"Please reply with a number (1-{len(categories)}) to select a category."
            )
    
    def _handle_custom_category_input(self, user: Any, session: Dict[str, Any],
                                    user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle custom category input"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        receipt_id = session.get('current_receipt_id')
        
        if not receipt_id:
            self._reset_session(phone_number, whatsapp_client, 
                              "Something went wrong. Please send the receipt again.")
            return
        
        custom_category = user_input.strip()[:100]  # Limit length
        
        # Update receipt with custom category
        update_receipt(receipt_id, {'custom_category': custom_category})
        
        # Get updated receipt
        receipt = get_receipt_by_id(receipt_id)
        if not receipt:
            self._reset_session(phone_number, whatsapp_client, 
                              "Something went wrong. Please send the receipt again.")
            return
        
        # Update session for confirmation
        save_user_session(
            phone_number,
            ConversationState.RECEIPT_CONFIRMATION.value,
            current_receipt_id=receipt_id,
            temp_data={'category_name': custom_category},
            expires_hours=1
        )
        
        self._send_receipt_confirmation(phone_number, receipt, custom_category, whatsapp_client)
    
    def _handle_receipt_confirmation(self, user: Any, session: Dict[str, Any],
                                   user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle receipt confirmation"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        receipt_id = session.get('current_receipt_id')
        
        if user_input.lower() in ['yes', 'y', '✅', '1']:
            # Receipt confirmed - clear session
            delete_user_session(phone_number)
            
            # Get user's monthly stats
            receipts, _ = get_user_receipts(phone_number, limit=50)
            monthly_receipts = [r for r in receipts if self._is_current_month(r.get('created_at'))]
            monthly_total = sum(float(r.get('total_amount', 0)) for r in monthly_receipts)
            
            message = f"""💾 **EXPENSE SAVED!**

This is expense #{len(monthly_receipts)} this month.
Monthly total: ${monthly_total:.2f}

📋 **WHAT'S NEXT:**
📊 "report" - Get Excel file
📈 "summary" - Quick overview  
📸 Send another receipt
❓ "help" - All commands"""
            
            whatsapp_client.send_text_message(phone_number, message)
            
        elif user_input.lower() in ['retake', '📸', '2']:
            # Clear session and prompt for new photo
            delete_user_session(phone_number)
            
            whatsapp_client.send_text_message(
                phone_number,
                "No problem! Send me a new photo of the receipt."
            )
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "Please reply with:\n✅ **YES** - Save this expense\n📸 **RETAKE** - New photo"
            )
    
    def _handle_duplicate_handling(self, user: Any, session: Dict[str, Any],
                                 user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle duplicate receipt options"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        temp_data = session.get('temp_data', {})
        duplicate_id = temp_data.get('duplicate_id')
        new_data = temp_data.get('new_data')
        
        if user_input == '1':  # Skip duplicate
            delete_user_session(phone_number)
            
            whatsapp_client.send_text_message(
                phone_number,
                "✅ Skipped duplicate.\nYour receipt count remains the same.\n\nSend me a new receipt! 📸"
            )
            
        elif user_input == '2':  # Update existing
            # Update the existing receipt with new data
            update_receipt(duplicate_id, {
                'merchant_name': new_data.get('merchant_name'),
                'total_amount': new_data.get('total_amount'),
                'updated_at': datetime.utcnow().isoformat()
            })
            
            delete_user_session(phone_number)
            
            whatsapp_client.send_text_message(
                phone_number,
                "✅ Updated existing expense.\n\nSend me another receipt! 📸"
            )
            
        elif user_input == '3':  # Save as new (different expense)
            # Save as new receipt
            receipt_id = save_receipt(new_data, phone_number)
            
            # Get categories for selection
            categories = get_categories()
            
            # Update session for category selection
            save_user_session(
                phone_number,
                ConversationState.CATEGORY_SELECTION.value,
                current_receipt_id=receipt_id,
                temp_data={
                    'receipt_data': new_data,
                    'categories': [cat['category_id'] for cat in categories[:8]]
                },
                expires_hours=2
            )
            
            # Send category selection message
            self._send_category_selection_message(phone_number, new_data, whatsapp_client)
            
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "Please reply with:\n1️⃣ Skip\n2️⃣ Update existing\n3️⃣ Save as new"
            )
    
    def _handle_manual_entry(self, user: Any, session: Dict[str, Any],
                           user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle manual entry after poor OCR"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        
        if user_input == '1':  # Retake photo
            delete_user_session(phone_number)
            whatsapp_client.send_text_message(
                phone_number,
                "Send me a clearer photo of the receipt with good lighting."
            )
            
        elif user_input == '2':  # Manual entry
            # Start manual entry process
            save_user_session(
                phone_number,
                ConversationState.CLARIFICATION_MERCHANT.value,
                temp_data={'step': 'merchant'},
                expires_hours=1
            )
            
            whatsapp_client.send_text_message(
                phone_number,
                "Let's enter the details manually.\n\n📋 **Step 1:** What's the merchant/store name?"
            )
            
        elif user_input == '3':  # Skip receipt
            delete_user_session(phone_number)
            whatsapp_client.send_text_message(
                phone_number,
                "No problem! Send me another receipt when you're ready. 📸"
            )
            
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "Please reply with:\n1️⃣ Retake photo\n2️⃣ Manual entry\n3️⃣ Skip receipt"
            )
    
    def _handle_clarification_merchant(self, user: Any, session: Dict[str, Any],
                                     user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle merchant name clarification during manual entry"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        
        merchant_name = user_input.strip()
        
        # Update session with merchant name and move to amount
        save_user_session(
            phone_number,
            ConversationState.CLARIFICATION_AMOUNT.value,
            temp_data={'merchant_name': merchant_name, 'step': 'amount'},
            expires_hours=1
        )
        
        whatsapp_client.send_text_message(
            phone_number,
            f"Great! Merchant: {merchant_name}\n\n💰 **Step 2:** What's the total amount? (numbers only, e.g., 25.50)"
        )
    
    def _handle_clarification_amount(self, user: Any, session: Dict[str, Any],
                                   user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle amount clarification during manual entry"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        temp_data = session.get('temp_data', {})
        
        try:
            amount = float(user_input.strip().replace('$', ''))
            
            # Create receipt data
            receipt_data = {
                'merchant_name': temp_data.get('merchant_name'),
                'total_amount': amount,
                'receipt_date': date.today().isoformat(),
                'subtotal': amount,  # Assume total = subtotal for manual entry
                'tax_amount': 0,
                'tip_amount': 0,
                'miscellaneous_amount': 0,
                'created_at': datetime.utcnow().isoformat()
            }
            
            # Save receipt
            receipt_id = save_receipt(receipt_data, phone_number)
            
            # Get categories for selection
            categories = get_categories()
            
            # Update session for category selection
            save_user_session(
                phone_number,
                ConversationState.CATEGORY_SELECTION.value,
                current_receipt_id=receipt_id,
                temp_data={
                    'receipt_data': receipt_data,
                    'categories': [cat['category_id'] for cat in categories[:8]]
                },
                expires_hours=2
            )
            
            # Send category selection message
            self._send_category_selection_message(phone_number, receipt_data, whatsapp_client)
            
        except ValueError:
            whatsapp_client.send_text_message(
                phone_number,
                "Please enter a valid amount (numbers only).\nExample: 25.50"
            )
    
    def _handle_report_timeframe_selection(self, user: Any, session: Dict[str, Any],
                                         user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle report timeframe selection"""
        import boto3
        import os
        
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        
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
            save_user_session(
                phone_number,
                ConversationState.REPORT_CUSTOM_RANGE.value,
                expires_hours=1
            )
            
            whatsapp_client.send_text_message(
                phone_number,
                "Please enter date range in format:\n**YYYY-MM-DD to YYYY-MM-DD**\n\nExample: 2024-01-01 to 2024-12-31"
            )
            return
        
        if not selected:
            whatsapp_client.send_text_message(
                phone_number,
                "Please reply with a number (1-4) to select timeframe."
            )
            return
        
        # Generate report
        date_from, date_to = selected
        
        whatsapp_client.send_text_message(
            phone_number,
            f"📊 Creating expense report from {date_from} to {date_to}...\n\nThis may take a moment."
        )
        
        # Invoke report generator Lambda
        try:
            lambda_client = boto3.client('lambda')
            current_function = os.environ.get('AWS_LAMBDA_FUNCTION_NAME', '')
            if current_function:
                function_name = current_function.replace('webhookHandler', 'generateReport')
            else:
                function_name = f"{os.environ.get('SERVICE_NAME', 'whatsapp-document-bot')}-{os.environ.get('STAGE', 'dev')}-generateReport"
            
            lambda_client.invoke(
                FunctionName=function_name,
                InvocationType='Event',
                Payload=json.dumps({
                    'user_phone': phone_number,
                    'date_from': str(date_from),
                    'date_to': str(date_to)
                })
            )
            
            # Clear session
            delete_user_session(phone_number)
            
        except Exception as e:
            logger.error(f"Error invoking report generator: {e}")
            whatsapp_client.send_text_message(
                phone_number,
                "Sorry, there was an error generating your report. Please try again later."
            )
    
    def _handle_report_custom_range(self, user: Any, session: Dict[str, Any],
                                  user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle custom date range input for reports"""
        import re
        import boto3
        import os
        
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        
        # Parse date range
        pattern = r'(\d{4}-\d{2}-\d{2})\s+to\s+(\d{4}-\d{2}-\d{2})'
        match = re.match(pattern, user_input.strip())
        
        if not match:
            whatsapp_client.send_text_message(
                phone_number,
                "Please use the format: **YYYY-MM-DD to YYYY-MM-DD**\n\nExample: 2024-01-01 to 2024-12-31"
            )
            return
        
        try:
            date_from = datetime.strptime(match.group(1), '%Y-%m-%d').date()
            date_to = datetime.strptime(match.group(2), '%Y-%m-%d').date()
            
            if date_from > date_to:
                whatsapp_client.send_text_message(
                    phone_number,
                    "The start date must be before the end date. Please try again."
                )
                return
            
            # Generate report
            whatsapp_client.send_text_message(
                phone_number,
                f"📊 Creating expense report from {date_from} to {date_to}...\n\nThis may take a moment."
            )
            
            # Invoke report generator Lambda
            lambda_client = boto3.client('lambda')
            current_function = os.environ.get('AWS_LAMBDA_FUNCTION_NAME', '')
            if current_function:
                function_name = current_function.replace('webhookHandler', 'generateReport')
            else:
                function_name = f"{os.environ.get('SERVICE_NAME', 'whatsapp-document-bot')}-{os.environ.get('STAGE', 'dev')}-generateReport"
            
            lambda_client.invoke(
                FunctionName=function_name,
                InvocationType='Event',
                Payload=json.dumps({
                    'user_phone': phone_number,
                    'date_from': str(date_from),
                    'date_to': str(date_to)
                })
            )
            
            # Clear session
            delete_user_session(phone_number)
                
        except ValueError:
            whatsapp_client.send_text_message(
                phone_number,
                "Invalid date format. Please use **YYYY-MM-DD** format."
            )
        except Exception as e:
            logger.error(f"Error generating custom range report: {e}")
            whatsapp_client.send_text_message(
                phone_number,
                "Sorry, there was an error generating your report. Please try again later."
            )
    
    def _handle_upgrade_selection(self, user: Any, session: Dict[str, Any],
                                user_input: str, whatsapp_client: WhatsAppClient) -> None:
        """Handle upgrade plan selection"""
        phone_number = user.phone_number if hasattr(user, 'phone_number') else user['phone_number']
        
        if user_input == '1':  # Upgrade to Pro
            # Generate payment link (placeholder - implement actual payment integration)
            payment_link = "https://your-payment-provider.com/checkout/pro-plan"
            
            whatsapp_client.send_text_message(
                phone_number,
                f"""🚀 **UPGRADING TO PRO...**

💳 **Payment:** {payment_link}

🎯 **Pro Benefits:**
• 25 receipts per month
• 3-month history
• Priority support

After payment, your Pro benefits start immediately!"""
            )
            
        elif user_input == '2':  # Wait until next month
            whatsapp_client.send_text_message(
                phone_number,
                "No problem! Your free receipts will reset on the 1st of next month.\n\nI'll be here when you need me! 👋"
            )
        else:
            whatsapp_client.send_text_message(
                phone_number,
                "Please reply with:\n1️⃣ Upgrade to Pro\n2️⃣ Wait until next month"
            )
            return
        
        # Clear session
        delete_user_session(phone_number)
    
    def _send_receipt_confirmation(self, phone_number: str, receipt: Dict[str, Any],
                                  category_name: str, whatsapp_client: WhatsAppClient) -> None:
        """Send receipt confirmation message"""
        message = f"""✅ **Selected:** {category_name}

📋 **FINAL SUMMARY:**
• Merchant: {receipt.get('merchant_name', 'N/A')}
• Date: {receipt.get('receipt_date', 'N/A')}
• Category: {category_name}
• Subtotal: ${float(receipt.get('subtotal', 0)):.2f}
• Tax: ${float(receipt.get('tax_amount', 0)):.2f}"""
        
        if receipt.get('tip_amount'):
            message += f"\n• Tip: ${float(receipt['tip_amount']):.2f}"
        if receipt.get('miscellaneous_amount'):
            message += f"\n• Other: ${float(receipt['miscellaneous_amount']):.2f}"
        
        message += f"\n• **Total: ${float(receipt.get('total_amount', 0)):.2f}**"
        
        message += """

Is this correct?
✅ **YES** - Save this expense
📸 **RETAKE** - New photo of receipt"""
        
        whatsapp_client.send_text_message(phone_number, message)
    
    def _send_category_selection_message(self, phone_number: str, 
                                       receipt_data: Dict[str, Any],
                                       whatsapp_client: WhatsAppClient) -> None:
        """Send category selection message"""
        total = receipt_data.get('total_amount', 0)
        merchant = receipt_data.get('merchant_name', 'Unknown')
        
        message = f"""✅ **Receipt processed:** {merchant} - ${total:.2f}

🏷️ **SELECT CATEGORY:**"""
        
        # Get categories and add to message
        categories = get_categories()
        for i, category in enumerate(categories[:8], 1):
            emoji = category.get('emoji', '📋')
            display_name = category.get('display_name', category.get('name', ''))
            message += f"\n{i}️⃣ {emoji} {display_name}"
        
        message += "\n\nReply with number (1-8):"
        
        whatsapp_client.send_text_message(phone_number, message)
    
    def _reset_session(self, phone_number: str, whatsapp_client: WhatsAppClient,
                      error_message: str) -> None:
        """Reset user session and send error message"""
        delete_user_session(phone_number)
        whatsapp_client.send_text_message(phone_number, error_message)
    
    def _is_current_month(self, date_str: str) -> bool:
        """Check if date string is from current month"""
        if not date_str:
            return False
        
        try:
            date_obj = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
            now = datetime.now()
            return date_obj.year == now.year and date_obj.month == now.month
        except:
            return False