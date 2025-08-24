"""
Document Processor Lambda Function
Handles OCR, GPT-4 processing, and data extraction from receipts
"""

import json
import os
import logging
import time
from typing import Dict, Any, Optional, Tuple
import boto3
import requests
from io import BytesIO
from PIL import Image
from datetime import datetime
from decimal import Decimal

from google.cloud import vision
import openai

from ..utils.database import get_db_connection, save_receipt, check_duplicate_receipt
from ..utils.whatsapp_client import WhatsAppClient
from ..utils.image_processor import compress_image, upload_to_s3
from ..utils.state_manager import ConversationState, StateManager
from ..models.receipt import Receipt, ReceiptData

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize clients
s3_client = boto3.client('s3')
whatsapp_client = WhatsAppClient(
    token=os.environ.get('WHATSAPP_TOKEN'),
    phone_number_id=os.environ.get('WHATSAPP_PHONE_NUMBER_ID')
)
vision_client = vision.ImageAnnotatorClient()
openai.api_key = os.environ.get('OPENAI_API_KEY')

# Constants
RECEIPTS_BUCKET = os.environ.get('RECEIPTS_BUCKET')
MAX_RETRIES = 3
OCR_CONFIDENCE_THRESHOLD = 0.85


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main Lambda handler for document processing
    """
    try:
        user_id = event['user_id']
        phone_number = event['phone_number']
        image_id = event.get('image_id') or event.get('document_id')
        mime_type = event.get('mime_type', 'image/jpeg')
        
        # Process the document
        process_receipt(user_id, phone_number, image_id, mime_type)
        
        return {
            'statusCode': 200,
            'body': json.dumps({'success': True})
        }
        
    except Exception as e:
        logger.error(f"Error processing document: {str(e)}", exc_info=True)
        
        # Send error message to user
        try:
            whatsapp_client.send_text_message(
                event.get('phone_number'),
                "❌ Sorry, I couldn't process your receipt. Please try again with a clearer photo."
            )
        except:
            pass
            
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }


def process_receipt(user_id: str, phone_number: str, media_id: str, mime_type: str) -> None:
    """
    Main receipt processing workflow
    """
    start_time = time.time()
    
    try:
        # Download image from WhatsApp
        image_data = download_whatsapp_media(media_id)
        
        # Compress and upload to S3
        original_url, compressed_url, compressed_data = process_and_store_image(
            image_data, user_id, media_id
        )
        
        # Perform OCR
        ocr_text, ocr_confidence = perform_ocr(compressed_data)
        
        if ocr_confidence < OCR_CONFIDENCE_THRESHOLD:
            handle_poor_quality_image(phone_number, ocr_text, ocr_confidence)
            return
        
        # Extract structured data using GPT-4
        receipt_data = extract_receipt_data(ocr_text)
        
        # Check for duplicates
        with get_db_connection() as conn:
            duplicate = check_duplicate_receipt(
                conn, user_id, receipt_data.get('serial_number')
            )
            
            if duplicate:
                handle_duplicate_receipt(phone_number, duplicate, receipt_data)
                return
        
        # Save receipt to database
        processing_time = int((time.time() - start_time) * 1000)
        receipt_id = save_receipt_to_db(
            user_id, receipt_data, original_url, compressed_url,
            ocr_confidence, processing_time
        )
        
        # Send success message with category selection
        send_receipt_processed_message(phone_number, receipt_data, receipt_id)
        
    except Exception as e:
        logger.error(f"Error in process_receipt: {str(e)}", exc_info=True)
        raise


def download_whatsapp_media(media_id: str) -> bytes:
    """
    Download media from WhatsApp
    """
    # Get media URL
    url = f"https://graph.facebook.com/v17.0/{media_id}"
    headers = {'Authorization': f'Bearer {os.environ.get("WHATSAPP_TOKEN")}'}
    
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    
    media_url = response.json()['url']
    
    # Download media
    media_response = requests.get(media_url, headers=headers)
    media_response.raise_for_status()
    
    return media_response.content


def process_and_store_image(image_data: bytes, user_id: str, media_id: str) -> Tuple[str, str, bytes]:
    """
    Compress image and upload to S3
    """
    # Generate S3 keys
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    original_key = f"receipts/{user_id}/{timestamp}_{media_id}_original.jpg"
    compressed_key = f"receipts/{user_id}/{timestamp}_{media_id}_compressed.jpg"
    
    # Upload original
    s3_client.put_object(
        Bucket=RECEIPTS_BUCKET,
        Key=original_key,
        Body=image_data,
        ContentType='image/jpeg'
    )
    
    # Compress image
    compressed_data = compress_image(image_data, max_size_kb=500)
    
    # Upload compressed
    s3_client.put_object(
        Bucket=RECEIPTS_BUCKET,
        Key=compressed_key,
        Body=compressed_data,
        ContentType='image/jpeg'
    )
    
    # Generate URLs
    original_url = f"s3://{RECEIPTS_BUCKET}/{original_key}"
    compressed_url = f"s3://{RECEIPTS_BUCKET}/{compressed_key}"
    
    return original_url, compressed_url, compressed_data


def perform_ocr(image_data: bytes) -> Tuple[str, float]:
    """
    Perform OCR using Google Vision API
    """
    image = vision.Image(content=image_data)
    
    # Perform text detection
    response = vision_client.text_detection(image=image)
    texts = response.text_annotations
    
    if not texts:
        return "", 0.0
    
    # Get full text and calculate confidence
    full_text = texts[0].description
    
    # Calculate average confidence
    total_confidence = 0
    word_count = 0
    
    for text in texts[1:]:  # Skip first element (full text)
        if hasattr(text, 'confidence'):
            total_confidence += text.confidence
            word_count += 1
    
    avg_confidence = total_confidence / word_count if word_count > 0 else 0.95
    
    return full_text, avg_confidence


def extract_receipt_data(ocr_text: str) -> Dict[str, Any]:
    """
    Extract structured data from OCR text using GPT-4
    """
    prompt = """Extract receipt information from the following text and return as JSON.
    
    Required fields:
    - serial_number: Invoice/Bill/Receipt number (if found)
    - merchant_name: Store/Restaurant name
    - date: Date in YYYY-MM-DD format
    - subtotal: Amount before tax/tip
    - tax_amount: Tax amount
    - tip_amount: Tip amount (if any)
    - miscellaneous_amount: Service charges or other fees
    - total_amount: Total amount paid
    
    If a field is not found, use null. All amounts should be numbers without currency symbols.
    
    Receipt text:
    {text}
    
    Return only valid JSON, no additional text.""".format(text=ocr_text)
    
    response = openai.ChatCompletion.create(
        model="gpt-4",
        messages=[
            {"role": "system", "content": "You are a receipt data extraction assistant. Extract data accurately and return only JSON."},
            {"role": "user", "content": prompt}
        ],
        temperature=0,
        max_tokens=500
    )
    
    try:
        receipt_data = json.loads(response.choices[0].message.content)
        return receipt_data
    except json.JSONDecodeError:
        logger.error(f"Failed to parse GPT-4 response: {response.choices[0].message.content}")
        raise ValueError("Failed to extract receipt data")


def save_receipt_to_db(user_id: str, receipt_data: Dict[str, Any], 
                      original_url: str, compressed_url: str,
                      ocr_confidence: float, processing_time: int) -> str:
    """
    Save receipt to database
    """
    with get_db_connection() as conn:
        receipt = {
            'user_id': user_id,
            'receipt_number': receipt_data.get('serial_number'),
            'merchant_name': receipt_data.get('merchant_name'),
            'receipt_date': receipt_data.get('date'),
            'subtotal': Decimal(str(receipt_data.get('subtotal', 0))),
            'tax_amount': Decimal(str(receipt_data.get('tax_amount', 0))),
            'tip_amount': Decimal(str(receipt_data.get('tip_amount', 0))),
            'miscellaneous_amount': Decimal(str(receipt_data.get('miscellaneous_amount', 0))),
            'total_amount': Decimal(str(receipt_data.get('total_amount', 0))),
            'image_url': compressed_url,
            'original_image_url': original_url,
            'ocr_confidence': ocr_confidence,
            'processing_time_ms': processing_time
        }
        
        receipt_id = save_receipt(conn, receipt)
        
        # Update user's receipt count
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE users 
            SET receipts_used_this_month = receipts_used_this_month + 1,
                last_active_at = CURRENT_TIMESTAMP
            WHERE id = %s
        """, (user_id,))
        conn.commit()
        
        return receipt_id


def send_receipt_processed_message(phone_number: str, receipt_data: Dict[str, Any], receipt_id: str) -> None:
    """
    Send success message with receipt details and category selection
    """
    # Format amounts
    subtotal = receipt_data.get('subtotal', 0)
    tax = receipt_data.get('tax_amount', 0)
    tip = receipt_data.get('tip_amount', 0)
    misc = receipt_data.get('miscellaneous_amount', 0)
    total = receipt_data.get('total_amount', 0)
    
    message = f"""✅ Receipt processed successfully!

📋 **DETAILS FOUND:**
• Serial No: {receipt_data.get('serial_number', '[not found]')}
• Date: {receipt_data.get('date', '[not found]')}
• Merchant: {receipt_data.get('merchant_name', '[not found]')}
• Subtotal: ${subtotal:.2f}
• Tax: ${tax:.2f}"""
    
    if tip > 0:
        message += f"\n• Tip: ${tip:.2f}"
    if misc > 0:
        message += f"\n• Miscellaneous: ${misc:.2f}"
    
    message += f"\n• **Total: ${total:.2f}**"
    
    message += """

🏷️ **CATEGORY NEEDED:**
What type of expense is this?

1️⃣ Business Meal
2️⃣ Personal Dining  
3️⃣ Client Entertainment
4️⃣ Travel Expense
5️⃣ Other

Reply with number to select category:"""
    
    whatsapp_client.send_text_message(phone_number, message)
    
    # Update session state
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO user_sessions (user_id, session_state, current_receipt_id, temp_data)
            SELECT id, %s, %s, %s FROM users WHERE phone_number = %s
            ON CONFLICT (user_id) DO UPDATE
            SET session_state = EXCLUDED.session_state,
                current_receipt_id = EXCLUDED.current_receipt_id,
                temp_data = EXCLUDED.temp_data,
                updated_at = CURRENT_TIMESTAMP
        """, (
            ConversationState.CATEGORY_SELECTION.value,
            receipt_id,
            json.dumps(receipt_data),
            phone_number
        ))
        conn.commit()


def handle_poor_quality_image(phone_number: str, ocr_text: str, confidence: float) -> None:
    """
    Handle cases where OCR quality is poor
    """
    message = """⚠️ Receipt image is a bit unclear. I found some details but need your help:

📋 **WHAT I FOUND:**"""
    
    # Try to extract whatever we can
    try:
        partial_data = extract_receipt_data(ocr_text)
        
        # Add found fields
        if partial_data.get('date'):
            message += f"\n• Date: {partial_data['date']} ✅"
        else:
            message += "\n• Date: [unclear]"
            
        if partial_data.get('merchant_name'):
            message += f"\n• Merchant: {partial_data['merchant_name']} ✅"
        else:
            message += "\n• Merchant: [unclear]"
            
        if partial_data.get('total_amount'):
            message += f"\n• Total: ${partial_data['total_amount']:.2f} ✅"
        else:
            message += "\n• Total: [unclear]"
            
    except:
        message += "\n• Unable to extract clear details"
    
    message += """

❓ **PLEASE HELP:**
What's the merchant name?

💡 **TIP:** For better results, retake photo with:
- Good lighting
- Flat surface
- All text visible
- No shadows

Type the merchant name or "retake" for new photo:"""
    
    whatsapp_client.send_text_message(phone_number, message)


def handle_duplicate_receipt(phone_number: str, duplicate: Dict[str, Any], new_data: Dict[str, Any]) -> None:
    """
    Handle duplicate receipt detection
    """
    message = f"""🔍 **DUPLICATE DETECTED!**

This looks like the same receipt:
• {duplicate['merchant_name']}
• {duplicate['receipt_date']}
• Total: ${duplicate['total_amount']:.2f}
• Already saved in your expenses

Options:
1️⃣ Skip (it's a duplicate)
2️⃣ Update existing expense
3️⃣ Delete previous, save this

Reply with number:"""
    
    whatsapp_client.send_text_message(phone_number, message)
    
    # Update session state for duplicate handling
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE user_sessions 
            SET session_state = %s,
                temp_data = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = (SELECT id FROM users WHERE phone_number = %s)
        """, (
            ConversationState.DUPLICATE_HANDLING.value,
            json.dumps({
                'duplicate_id': str(duplicate['id']),
                'new_data': new_data
            }),
            phone_number
        ))
        conn.commit()
