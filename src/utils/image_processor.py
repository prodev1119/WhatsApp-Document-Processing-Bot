"""
Image Processing Utilities
Handles image compression and manipulation
"""

import io
import logging
from typing import Tuple, Optional
from PIL import Image, ImageOps
import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def compress_image(image_data: bytes, max_size_kb: int = 500, 
                  quality_start: int = 85) -> bytes:
    """
    Compress image to target size while maintaining readability
    
    Args:
        image_data: Original image bytes
        max_size_kb: Maximum size in KB (default 500KB)
        quality_start: Starting quality for compression (default 85)
    
    Returns:
        Compressed image bytes
    """
    try:
        # Open image
        img = Image.open(io.BytesIO(image_data))
        
        # Convert RGBA to RGB if necessary
        if img.mode in ('RGBA', 'LA', 'P'):
            rgb_img = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            rgb_img.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
            img = rgb_img
        
        # Auto-orient image based on EXIF data
        img = ImageOps.exif_transpose(img)
        
        # Calculate initial resize to reduce processing time
        max_dimension = 2000  # Max width or height
        if img.width > max_dimension or img.height > max_dimension:
            ratio = min(max_dimension / img.width, max_dimension / img.height)
            new_size = (int(img.width * ratio), int(img.height * ratio))
            img = img.resize(new_size, Image.Resampling.LANCZOS)
        
        # Try different quality levels
        quality = quality_start
        output = io.BytesIO()
        
        while quality > 20:
            output.seek(0)
            output.truncate()
            
            # Save with current quality
            img.save(output, format='JPEG', quality=quality, optimize=True)
            
            # Check size
            size_kb = len(output.getvalue()) / 1024
            
            if size_kb <= max_size_kb:
                logger.info(f"Compressed image to {size_kb:.1f}KB at quality {quality}")
                return output.getvalue()
            
            # Reduce quality for next iteration
            quality -= 5
        
        # If still too large, resize more aggressively
        while img.width > 800 or img.height > 800:
            img = img.resize((img.width // 2, img.height // 2), Image.Resampling.LANCZOS)
            
            output.seek(0)
            output.truncate()
            img.save(output, format='JPEG', quality=quality_start, optimize=True)
            
            size_kb = len(output.getvalue()) / 1024
            if size_kb <= max_size_kb:
                logger.info(f"Compressed image to {size_kb:.1f}KB after resizing")
                return output.getvalue()
        
        # Return whatever we have
        return output.getvalue()
        
    except Exception as e:
        logger.error(f"Error compressing image: {str(e)}", exc_info=True)
        # Return original if compression fails
        return image_data


def enhance_image_for_ocr(image_data: bytes) -> bytes:
    """
    Enhance image for better OCR results
    
    Args:
        image_data: Original image bytes
    
    Returns:
        Enhanced image bytes
    """
    try:
        img = Image.open(io.BytesIO(image_data))
        
        # Convert to grayscale
        img = img.convert('L')
        
        # Increase contrast
        from PIL import ImageEnhance
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.5)
        
        # Apply sharpening
        enhancer = ImageEnhance.Sharpness(img)
        img = enhancer.enhance(2.0)
        
        # Save enhanced image
        output = io.BytesIO()
        img.save(output, format='PNG')
        
        return output.getvalue()
        
    except Exception as e:
        logger.error(f"Error enhancing image: {str(e)}", exc_info=True)
        return image_data


def extract_receipt_region(image_data: bytes) -> Optional[bytes]:
    """
    Attempt to extract just the receipt region from image
    
    Args:
        image_data: Original image bytes
    
    Returns:
        Cropped image bytes or None if detection fails
    """
    try:
        import cv2
        import numpy as np
        
        # Convert bytes to numpy array
        nparr = np.frombuffer(image_data, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        # Convert to grayscale
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        
        # Apply edge detection
        edges = cv2.Canny(gray, 50, 150)
        
        # Find contours
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        # Find largest rectangular contour
        largest_area = 0
        largest_contour = None
        
        for contour in contours:
            area = cv2.contourArea(contour)
            if area > largest_area:
                peri = cv2.arcLength(contour, True)
                approx = cv2.approxPolyDP(contour, 0.02 * peri, True)
                
                # Check if it's roughly rectangular
                if len(approx) == 4:
                    largest_area = area
                    largest_contour = approx
        
        if largest_contour is not None and largest_area > (img.shape[0] * img.shape[1] * 0.1):
            # Get bounding rectangle
            x, y, w, h = cv2.boundingRect(largest_contour)
            
            # Add padding
            padding = 20
            x = max(0, x - padding)
            y = max(0, y - padding)
            w = min(img.shape[1] - x, w + 2 * padding)
            h = min(img.shape[0] - y, h + 2 * padding)
            
            # Crop image
            cropped = img[y:y+h, x:x+w]
            
            # Convert back to bytes
            _, buffer = cv2.imencode('.jpg', cropped)
            return buffer.tobytes()
        
        return None
        
    except Exception as e:
        logger.error(f"Error extracting receipt region: {str(e)}", exc_info=True)
        return None


def upload_to_s3(bucket: str, key: str, data: bytes, 
                content_type: str = 'image/jpeg') -> str:
    """
    Upload data to S3
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        data: Data to upload
        content_type: MIME type
    
    Returns:
        S3 URL
    """
    s3_client = boto3.client('s3')
    
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=data,
        ContentType=content_type
    )
    
    return f"s3://{bucket}/{key}"


def generate_thumbnail(image_data: bytes, size: Tuple[int, int] = (200, 200)) -> bytes:
    """
    Generate thumbnail for image
    
    Args:
        image_data: Original image bytes
        size: Thumbnail size (width, height)
    
    Returns:
        Thumbnail bytes
    """
    try:
        img = Image.open(io.BytesIO(image_data))
        
        # Convert RGBA to RGB if necessary
        if img.mode in ('RGBA', 'LA', 'P'):
            rgb_img = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            rgb_img.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
            img = rgb_img
        
        # Create thumbnail
        img.thumbnail(size, Image.Resampling.LANCZOS)
        
        # Save thumbnail
        output = io.BytesIO()
        img.save(output, format='JPEG', quality=85)
        
        return output.getvalue()
        
    except Exception as e:
        logger.error(f"Error generating thumbnail: {str(e)}", exc_info=True)
        return image_data
