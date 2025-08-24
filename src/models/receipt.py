"""
Receipt Data Models
"""

from dataclasses import dataclass
from typing import Optional
from datetime import date
from decimal import Decimal


@dataclass
class ReceiptData:
    """Receipt data structure"""
    serial_number: Optional[str] = None
    merchant_name: Optional[str] = None
    receipt_date: Optional[date] = None
    subtotal: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    tip_amount: Optional[Decimal] = None
    miscellaneous_amount: Optional[Decimal] = None
    total_amount: Decimal = Decimal('0.00')
    currency: str = 'USD'
    
    def to_dict(self):
        """Convert to dictionary"""
        return {
            'serial_number': self.serial_number,
            'merchant_name': self.merchant_name,
            'receipt_date': str(self.receipt_date) if self.receipt_date else None,
            'subtotal': float(self.subtotal) if self.subtotal else None,
            'tax_amount': float(self.tax_amount) if self.tax_amount else None,
            'tip_amount': float(self.tip_amount) if self.tip_amount else None,
            'miscellaneous_amount': float(self.miscellaneous_amount) if self.miscellaneous_amount else None,
            'total_amount': float(self.total_amount),
            'currency': self.currency
        }


@dataclass 
class Receipt:
    """Complete receipt model"""
    id: str
    user_id: str
    receipt_data: ReceiptData
    category_id: Optional[str] = None
    custom_category: Optional[str] = None
    notes: Optional[str] = None
    image_url: Optional[str] = None
    original_image_url: Optional[str] = None
    ocr_confidence: Optional[float] = None
    processing_time_ms: Optional[int] = None
    is_duplicate: bool = False
    duplicate_of_id: Optional[str] = None
