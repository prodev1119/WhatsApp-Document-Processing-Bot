"""
WhatsApp Message Type Models
"""

from enum import Enum
from dataclasses import dataclass
from typing import Optional, Dict, Any


class MessageType(Enum):
    """WhatsApp message types"""
    TEXT = "text"
    IMAGE = "image"
    DOCUMENT = "document"
    AUDIO = "audio"
    VIDEO = "video"
    LOCATION = "location"
    CONTACTS = "contacts"
    INTERACTIVE = "interactive"
    BUTTON_REPLY = "button"
    LIST_REPLY = "list_reply"
    REACTION = "reaction"


@dataclass
class TextMessage:
    """Text message model"""
    body: str
    preview_url: bool = False


@dataclass
class ImageMessage:
    """Image message model"""
    id: str
    mime_type: str
    sha256: str
    caption: Optional[str] = None


@dataclass
class DocumentMessage:
    """Document message model"""
    id: str
    mime_type: str
    sha256: str
    filename: Optional[str] = None
    caption: Optional[str] = None


@dataclass
class InteractiveReply:
    """Interactive message reply model"""
    id: str
    title: str
    description: Optional[str] = None


@dataclass
class WhatsAppMessage:
    """Complete WhatsApp message model"""
    id: str
    from_number: str
    timestamp: str
    type: MessageType
    text: Optional[TextMessage] = None
    image: Optional[ImageMessage] = None
    document: Optional[DocumentMessage] = None
    interactive: Optional[Dict[str, Any]] = None
    context: Optional[Dict[str, Any]] = None
