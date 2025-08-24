"""
WhatsApp Business API Client
Handles sending messages and media via WhatsApp
"""

import os
import requests
import logging
from typing import Dict, Any, List, Optional
import json

logger = logging.getLogger()
logger.setLevel(logging.INFO)


class WhatsAppClient:
    """WhatsApp Business API client"""
    
    def __init__(self, token: str, phone_number_id: str = None):
        self.token = token
        self.phone_number_id = phone_number_id or os.environ.get('WHATSAPP_PHONE_NUMBER_ID')
        self.base_url = "https://graph.facebook.com/v17.0"
        self.headers = {
            'Authorization': f'Bearer {self.token}',
            'Content-Type': 'application/json'
        }
    
    def send_text_message(self, to: str, text: str, preview_url: bool = False) -> Dict[str, Any]:
        """Send text message"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {
                "preview_url": preview_url,
                "body": text
            }
        }
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent text message to {to}: {result}")
        return result
    
    def send_template_message(self, to: str, template_name: str, 
                            language_code: str = "en", 
                            components: Optional[List[Dict]] = None) -> Dict[str, Any]:
        """Send template message"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {
                    "code": language_code
                }
            }
        }
        
        if components:
            payload["template"]["components"] = components
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent template message to {to}: {result}")
        return result
    
    def send_interactive_message(self, to: str, body_text: str, 
                               buttons: List[Dict[str, str]]) -> Dict[str, Any]:
        """Send interactive message with buttons"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        # Convert buttons to WhatsApp format
        wa_buttons = []
        for i, button in enumerate(buttons[:3]):  # WhatsApp allows max 3 buttons
            wa_buttons.append({
                "type": "reply",
                "reply": {
                    "id": str(i + 1),
                    "title": button.get('title', '')[:20]  # Max 20 chars
                }
            })
        
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {
                    "text": body_text
                },
                "action": {
                    "buttons": wa_buttons
                }
            }
        }
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent interactive message to {to}: {result}")
        return result
    
    def send_list_message(self, to: str, header_text: str, body_text: str,
                         button_text: str, sections: List[Dict]) -> Dict[str, Any]:
        """Send list message with sections"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "header": {
                    "type": "text",
                    "text": header_text
                },
                "body": {
                    "text": body_text
                },
                "action": {
                    "button": button_text,
                    "sections": sections
                }
            }
        }
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent list message to {to}: {result}")
        return result
    
    def send_document(self, to: str, document_url: str, filename: str,
                     caption: Optional[str] = None) -> Dict[str, Any]:
        """Send document"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "document",
            "document": {
                "link": document_url,
                "filename": filename
            }
        }
        
        if caption:
            payload["document"]["caption"] = caption
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent document to {to}: {result}")
        return result
    
    def mark_as_read(self, message_id: str) -> Dict[str, Any]:
        """Mark message as read"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id
        }
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Marked message as read: {message_id}")
        return result
    
    def send_reaction(self, to: str, message_id: str, emoji: str) -> Dict[str, Any]:
        """Send reaction to a message"""
        url = f"{self.base_url}/{self.phone_number_id}/messages"
        
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "reaction",
            "reaction": {
                "message_id": message_id,
                "emoji": emoji
            }
        }
        
        response = requests.post(url, headers=self.headers, json=payload)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"Sent reaction to message {message_id}: {emoji}")
        return result
    
    def get_media_url(self, media_id: str) -> str:
        """Get media URL from media ID"""
        url = f"{self.base_url}/{media_id}"
        
        response = requests.get(url, headers=self.headers)
        response.raise_for_status()
        
        result = response.json()
        return result.get('url')
    
    def download_media(self, media_url: str) -> bytes:
        """Download media from URL"""
        response = requests.get(media_url, headers=self.headers)
        response.raise_for_status()
        return response.content
