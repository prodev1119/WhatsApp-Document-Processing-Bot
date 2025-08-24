"""
Document Processor Lambda Function
Handles OCR, GPT-4 processing, and data extraction from receipts
Updated to use DynamoDB and improved error handling
"""

import json
import os
import logging
import time
import uuid
from typing import Dict, Any, Optional, Tuple
import boto3
import requests
from io import BytesIO
from PIL import Image
from datetime import datetime
from decimal import Decimal

from google.cloud import vision
import openai

from ..utils.dynamodb import (
    save_receipt, check_duplicate_receipt, get_categories,
    save_user_session, log_processing_history, update_user_receipt_count
)
from ..utils.whatsapp_client import WhatsAppClient
from ..utils.image_processor import compress_image
from ..utils.state_manager import ConversationState

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize clients
s3_client = boto3.client('s3')
whatsapp_client = WhatsAppClient(
    token=os.environ.get('WHATSAPP_TOKEN'),
    phone_number_id=os.environ.get('WHATSAPP_PHONE_NUMBER_ID')
)

# Initialize Google Vision client
try:
    vision_client = vision.ImageAnnotatorClient()
except Exception as e:
    logger.error(f"Failed to initialize Google Vision client: {e}")
    vision_client = None

# Initialize OpenAI client
openai.api_key = os.environ.get('OPENAI_API_KEY')

# Constants
RECEIPTS_BUCKET = os.environ.get('RECEIPTS_BUCKET')
MAX_RETRIES = 3
OCR_CONFIDENCE_THRESHOLD = 0.75
MAX_IMAGE_SIZE_MB = 10


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main Lambda handler for document processing
    """
    try:
        user_phone = event['user_phone']
        media_id = event.get('media_id')
        mime_type = event.get('mime_type', 'image/jpeg')
        message_id = event.get('message_id')
        
        if not media_id:
            raise ValueError("Missing media_id in event")
        
        # Process the document
        process_document(user_phone, media_id, mime_type, message_id)
        
        return {
            'statusCode': 200,
            'body': json.dumps({'success': True})
        }
        
    except Exception as e:
        logger.error(f"Error processing document: {str(e)}", exc_info=True)
        
        # Send error message to user
        try:
            user_phone = event.get('user_phone')
            if user_phone:
                send_error_message(user_phone, str(e))
        except Exception as msg_error:
            logger.error(f"Failed to send error message: {msg_error}")
            
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }


def process_document(user_phone: str, media_id: str, mime_type: str, message_id: str = None) -> None:
    """
    Main document processing workflow
    """
    start_time = time.time()
    
    try:
        # Log processing start
        log_processing_history(
            receipt_id='processing',
            user_id=user_phone,
            action='upload',
            details={'media_id': media_id, 'mime_type': mime_type}
        )
        
        # Download media from WhatsApp
        media_data = download_whatsapp_media(media_id)
        
        # Validate file size
        if len(media_data) > MAX_IMAGE_SIZE_MB * 1024 * 1024:
            raise ValueError(f"File too large. Maximum size is {MAX_IMAGE_SIZE_MB}MB")
        
        # Process and store media
        original_url, compressed_url, processed_data = process_and_store_media(
            media_data, user_phone, media_id, mime_type
        )
        
        # Perform OCR
        ocr_text, ocr_confidence = perform_ocr(processed_data, mime_type)
        
        if not ocr_text.strip():
            raise ValueError("No text found in document")
        
        logger.info(f"OCR completed with confidence: {ocr_confidence:.2f}")
        
        # Handle poor quality images
        if ocr_confidence < OCR_CONFIDENCE_THRESHOLD:
            handle_poor_quality_document(user_phone, ocr_text, ocr_confidence)
            return
        
        # Extract structured data using GPT-4
        receipt_data = extract_receipt_data(ocr_text)
        
        # Check for duplicates
        duplicate = None
        if receipt_data.get('receipt_number'):
            duplicate = check_duplicate_receipt(user_phone, receipt_data['receipt_number'])
        
        if duplicate:
            handle_duplicate_receipt(user_phone, duplicate, receipt_data)
            return
        
        # Save receipt to database
        processing_time = int((time.time() - start_time) * 1000)
        receipt_data_with_meta = {
            **receipt_data,
            'image_url': compressed_url,
            'original_image_url': original_url,
            'ocr_confidence': Decimal(str(ocr_confidence)),
            'processing_time_ms': processing_time,
            'created_at': datetime.utcnow().isoformat()
        }
        
        receipt_id = save_receipt(receipt_data_with_meta, user_phone)
        
        # Log successful processing
        log_processing_history(
            receipt_id=receipt_id,
            user_id=user_phone,
            action='save',
            details={'processing_time_ms': processing_time, 'ocr_confidence': float(ocr_confidence)}
        )
        
        # Send success message with category selection
        send_receipt_processed_message(user_phone, receipt_data, receipt_id)
        
    except Exception as e:
        logger.error(f"Error in process_document: {str(e)}", exc_info=True)
        
        # Log error
        log_processing_history(
            receipt_id='error',
            user_id=user_phone,
            action='error',
            error_message=str(e)
        )
        
        # Send user-friendly error message
        send_error_message(user_phone, str(e))
        raise


def download_whatsapp_media(media_id: str) -> bytes:
    """
    Download media from WhatsApp Business API
    """
    try:
        # Get media URL
        url = f"https://graph.facebook.com/v18.0/{media_id}"
        headers = {'Authorization': f'Bearer {os.environ.get("WHATSAPP_TOKEN")}'}
        
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        
        media_info = response.json()
        media_url = media_info['url']
        
        # Download media content
        media_response = requests.get(media_url, headers=headers, timeout=60)
        media_response.raise_for_status()
        
        logger.info(f"Downloaded media {media_id}, size: {len(media_response.content)} bytes")
        return media_response.content
        
    except requests.exceptions.RequestException as e:
        logger.error(f"Error downloading WhatsApp media {media_id}: {e}")
        raise ValueError(f"Failed to download document: {str(e)}")


def process_and_store_media(media_data: bytes, user_phone: str, media_id: str, mime_type: str) -> Tuple[str, str, bytes]:
    """
    Process media and upload to S3
    """
    try:
        # Generate S3 keys with timestamp
        timestamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
        file_extension = get_file_extension(mime_type)
        
        original_key = f"receipts/{user_phone}/{timestamp}_{media_id}_original{file_extension}"
        processed_key = f"receipts/{user_phone}/{timestamp}_{media_id}_processed{file_extension}"
        
        # Upload original to S3
        s3_client.put_object(
            Bucket=RECEIPTS_BUCKET,
            Key=original_key,
            Body=media_data,
            ContentType=mime_type,
            ServerSideEncryption='AES256'
        )
        
        # Process media based on type
        if mime_type.startswith('image/'):
            # Compress image for faster OCR processing
            processed_data = compress_image(media_data, max_size_kb=800, quality=90)
        else:
            # For PDFs, use as-is
            processed_data = media_data
        
        # Upload processed version
        s3_client.put_object(
            Bucket=RECEIPTS_BUCKET,
            Key=processed_key,
            Body=processed_data,
            ContentType=mime_type,
            ServerSideEncryption='AES256'
        )
        
        # Generate S3 URLs
        original_url = f"s3://{RECEIPTS_BUCKET}/{original_key}"
        processed_url = f"s3://{RECEIPTS_BUCKET}/{processed_key}"
        
        logger.info(f"Stored media to S3: {processed_key}")
        return original_url, processed_url, processed_data
        
    except Exception as e:
        logger.error(f"Error processing and storing media: {e}")
        raise ValueError(f"Failed to process document: {str(e)}")


def get_file_extension(mime_type: str) -> str:
    """
    Get file extension from MIME type
    """
    mime_to_ext = {
        'image/jpeg': '.jpg',
        'image/jpg': '.jpg',
        'image/png': '.png',
        'image/webp': '.webp',
        'application/pdf': '.pdf'
    }
    return mime_to_ext.get(mime_type, '.bin')


def perform_ocr(media_data: bytes, mime_type: str) -> Tuple[str, float]:
    """
    Perform OCR using Google Vision API
    """
    if not vision_client:
        raise ValueError("Google Vision API client not available")
    
    try:
        # Create Vision API image object
        image = vision.Image(content=media_data)
        
        # Choose OCR method based on media type
        if mime_type == 'application/pdf':
            # For PDFs, use document text detection
            response = vision_client.document_text_detection(image=image)
        else:
            # For images, use text detection
            response = vision_client.text_detection(image=image)
        
        # Check for errors
        if response.error.message:
            raise Exception(f"Vision API error: {response.error.message}")
        
        # Extract text
        if mime_type == 'application/pdf' and response.full_text_annotation:
            full_text = response.full_text_annotation.text
            # Calculate confidence from pages
            total_confidence = 0
            word_count = 0
            for page in response.full_text_annotation.pages:
                for block in page.blocks:
                    for paragraph in block.paragraphs:
                        for word in paragraph.words:
                            if hasattr(word, 'confidence'):
                                total_confidence += word.confidence
                                word_count += 1
            avg_confidence = total_confidence / word_count if word_count > 0 else 0.9
        else:
            # Handle image OCR
            texts = response.text_annotations
            if not texts:
                return "", 0.0
            
            full_text = texts[0].description
            
            # Calculate average confidence from individual text annotations
            total_confidence = 0
            word_count = 0
            for text in texts[1:]:  # Skip first element (full text)
                if hasattr(text, 'confidence'):
                    total_confidence += text.confidence
                    word_count += 1
            
            # Use a reasonable default if no confidence scores available
            avg_confidence = total_confidence / word_count if word_count > 0 else 0.85
        
        logger.info(f"OCR extracted {len(full_text)} characters with confidence {avg_confidence:.2f}")
        return full_text, avg_confidence
        
    except Exception as e:
        logger.error(f"OCR error: {e}")
        raise ValueError(f"Failed to extract text from document: {str(e)}")


def extract_receipt_data(ocr_text: str) -> Dict[str, Any]:
    """
    Extract structured data from OCR text using GPT-4
    """
    try:
        # Create optimized prompt for receipt data extraction
        prompt = f"""Extract receipt information from this text and return as JSON.

Extract these fields (use null if not found):
- receipt_number: Invoice/Bill/Receipt number
- merchant_name: Store/Restaurant name  
- receipt_date: Date in YYYY-MM-DD format
- subtotal: Amount before tax/tip (number only)
- tax_amount: Tax amount (number only)
- tip_amount: Tip amount (number only)
- miscellaneous_amount: Service charges/fees (number only)
- total_amount: Total amount paid (number only)

Rules:
- Return only valid JSON
- All amounts as numbers (no $ symbols)
- Use null for missing fields
- Dates in YYYY-MM-DD format only

Text:
{ocr_text[:2000]}"""  # Limit text to avoid token limits

        # Use GPT-4 with structured output
        response = openai.ChatCompletion.create(
            model="gpt-4-1106-preview",  # Use latest GPT-4 model
            messages=[
                {
                    "role": "system", 
                    "content": "You are a receipt data extraction expert. Extract data accurately and return only valid JSON."
                },
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,  # Low temperature for consistency
            max_tokens=500,
            response_format={"type": "json_object"}  # Ensure JSON response
        )
        
        # Parse the response
        response_text = response.choices[0].message.content.strip()
        receipt_data = json.loads(response_text)
        
        # Validate and clean the data
        receipt_data = validate_receipt_data(receipt_data)
        
        logger.info(f"Extracted receipt data: {receipt_data}")
        return receipt_data
        
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse GPT-4 JSON response: {response_text}")
        raise ValueError("Failed to extract structured data from receipt")
    except Exception as e:
        logger.error(f"Error in GPT-4 extraction: {e}")
        raise ValueError(f"Failed to process receipt text: {str(e)}")


def validate_receipt_data(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and clean extracted receipt data
    """
    # Ensure numeric fields are properly formatted
    numeric_fields = ['subtotal', 'tax_amount', 'tip_amount', 'miscellaneous_amount', 'total_amount']
    
    for field in numeric_fields:
        if data.get(field) is not None:
            try:
                # Convert to float and ensure it's positive
                value = float(data[field])
                data[field] = max(0, value)
            except (ValueError, TypeError):
                data[field] = None
    
    # Validate date format
    if data.get('receipt_date'):
        try:
            datetime.strptime(data['receipt_date'], '%Y-%m-%d')
        except ValueError:
            data['receipt_date'] = None
    
    # Clean string fields
    string_fields = ['receipt_number', 'merchant_name']
    for field in string_fields:
        if data.get(field):
            data[field] = str(data[field]).strip()[:255]  # Limit length
    
    return data


def send_receipt_processed_message(user_phone: str, receipt_data: Dict[str, Any], receipt_id: str) -> None:
    """
    Send success message with receipt details and category selection
    """
    try:
        # Format the receipt details
        merchant = receipt_data.get('merchant_name', '[Not found]')
        date = receipt_data.get('receipt_date', '[Not found]')
        receipt_num = receipt_data.get('receipt_number', '[Not found]')
        
        subtotal = receipt_data.get('subtotal') or 0
        tax = receipt_data.get('tax_amount') or 0
        tip = receipt_data.get('tip_amount') or 0
        misc = receipt_data.get('miscellaneous_amount') or 0
        total = receipt_data.get('total_amount') or 0
        
        # Build message
        message = f"""✅ **RECEIPT PROCESSED!**

📋 **DETAILS:**
• Merchant: {merchant}
• Date: {date}
• Receipt #: {receipt_num}
• Subtotal: ${subtotal:.2f}
• Tax: ${tax:.2f}"""
        
        if tip > 0:
            message += f"\n• Tip: ${tip:.2f}"
        if misc > 0:
            message += f"\n• Other fees: ${misc:.2f}"
        
        message += f"\n• **Total: ${total:.2f}**"
        
        # Add category selection
        categories = get_categories()
        message += "\n\n🏷️ **SELECT CATEGORY:**\n"
        
        for i, category in enumerate(categories[:8], 1):  # Limit to 8 categories
            emoji = category.get('emoji', '📋')
            display_name = category.get('display_name', category.get('name', ''))
            message += f"{i}️⃣ {emoji} {display_name}\n"
        
        message += "\nReply with number (1-8):"
        
        whatsapp_client.send_text_message(user_phone, message)
        
        # Update session state for category selection
        save_user_session(
            user_phone,
            ConversationState.CATEGORY_SELECTION.value,
            current_receipt_id=receipt_id,
            temp_data={
                'receipt_data': receipt_data,
                'categories': [cat['category_id'] for cat in categories[:8]]
            },
            expires_hours=2
        )
        
        logger.info(f"Sent processing success message to {user_phone}")
        
    except Exception as e:
        logger.error(f"Error sending success message: {e}")
        # Send simple fallback message
        whatsapp_client.send_text_message(
            user_phone,
            f"✅ Receipt processed! Total: ${total:.2f}\n\nType 'summary' to see your receipts."
        )


def handle_poor_quality_document(user_phone: str, ocr_text: str, confidence: float) -> None:
    """
    Handle cases where OCR quality is poor
    """
    try:
        message = f"""⚠️ **DOCUMENT UNCLEAR** (Quality: {confidence*100:.0f}%)

I can see some text but it's not clear enough for accurate processing.

💡 **FOR BETTER RESULTS:**
• Use good lighting
• Keep document flat
• Ensure all text is visible
• Avoid shadows and glare
• Take photo straight on

🔄 **OPTIONS:**
1️⃣ Retake photo
2️⃣ Try manual entry
3️⃣ Skip this receipt

Reply with 1, 2, or 3:"""
        
        whatsapp_client.send_text_message(user_phone, message)
        
        # Update session for manual handling
        save_user_session(
            user_phone,
            ConversationState.MANUAL_ENTRY.value,
            temp_data={'partial_ocr': ocr_text, 'confidence': confidence},
            expires_hours=1
        )
        
    except Exception as e:
        logger.error(f"Error handling poor quality document: {e}")


def handle_duplicate_receipt(user_phone: str, duplicate: Dict[str, Any], new_data: Dict[str, Any]) -> None:
    """
    Handle duplicate receipt detection
    """
    try:
        duplicate_date = duplicate.get('receipt_date', '[Unknown date]')
        duplicate_merchant = duplicate.get('merchant_name', '[Unknown merchant]')
        duplicate_total = float(duplicate.get('total_amount', 0))
        
        message = f"""🔍 **DUPLICATE DETECTED!**

This receipt was already processed:
• {duplicate_merchant}
• {duplicate_date}
• Total: ${duplicate_total:.2f}

📋 **OPTIONS:**
1️⃣ Skip (it's a duplicate)
2️⃣ Update existing record
3️⃣ Save as new (different expense)

Reply with 1, 2, or 3:"""
        
        whatsapp_client.send_text_message(user_phone, message)
        
        # Update session state for duplicate handling
        save_user_session(
            user_phone,
            ConversationState.DUPLICATE_HANDLING.value,
            temp_data={
                'duplicate_id': duplicate['receipt_id'],
                'new_data': new_data
            },
            expires_hours=1
        )
        
    except Exception as e:
        logger.error(f"Error handling duplicate receipt: {e}")


def send_error_message(user_phone: str, error: str) -> None:
    """
    Send user-friendly error message
    """
    try:
        # Map technical errors to user-friendly messages
        if "No text found" in error:
            message = """❌ **NO TEXT FOUND**

I couldn't find any text in your document.

💡 **TIPS:**
• Make sure the receipt has clear, readable text
• Check that the image isn't too dark or blurry
• Try taking a new photo with better lighting

Please send a clearer photo of your receipt."""
            
        elif "File too large" in error:
            message = f"""❌ **FILE TOO LARGE**

Your file is too big to process. Maximum size is {MAX_IMAGE_SIZE_MB}MB.

💡 **SOLUTIONS:**
• Compress the image before sending
• Take a new photo instead of using an existing one
• Make sure you're not sending the highest quality setting"""
            
        elif "Failed to download" in error:
            message = """❌ **DOWNLOAD FAILED**

I couldn't download your document from WhatsApp.

🔄 **PLEASE TRY:**
• Sending the image again
• Checking your internet connection
• Making sure the image uploaded completely"""
            
        else:
            # Generic error message
            message = """❌ **PROCESSING ERROR**

Sorry, I couldn't process your receipt right now.

🔄 **PLEASE TRY:**
• Sending the image again
• Making sure it's a clear photo of a receipt
• Checking that the receipt text is readable

If the problem continues, type 'help' for support."""
        
        whatsapp_client.send_text_message(user_phone, message)
        
    except Exception as e:
        logger.error(f"Failed to send error message: {e}")