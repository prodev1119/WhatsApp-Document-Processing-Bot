"""
Excel Report Generator Lambda Function
Generates Excel reports with receipt data
"""

import json
import os
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta, date
from decimal import Decimal
import boto3
import pandas as pd
from io import BytesIO
import xlsxwriter

from ..utils.database import get_db_connection
from ..utils.whatsapp_client import WhatsAppClient
from ..utils.s3_utils import generate_presigned_url

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize clients
s3_client = boto3.client('s3')
whatsapp_client = WhatsAppClient(
    token=os.environ.get('WHATSAPP_TOKEN'),
    phone_number_id=os.environ.get('WHATSAPP_PHONE_NUMBER_ID')
)

# Constants
REPORTS_BUCKET = os.environ.get('REPORTS_BUCKET')
REPORT_EXPIRY_DAYS = 7


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main Lambda handler for report generation
    """
    try:
        user_id = event['user_id']
        phone_number = event['phone_number']
        date_from = event.get('date_from')
        date_to = event.get('date_to')
        
        # Generate report
        report_url, report_stats = generate_excel_report(
            user_id, phone_number, date_from, date_to
        )
        
        # Send report to user
        send_report_message(phone_number, report_url, report_stats)
        
        return {
            'statusCode': 200,
            'body': json.dumps({
                'success': True,
                'report_url': report_url
            })
        }
        
    except Exception as e:
        logger.error(f"Error generating report: {str(e)}", exc_info=True)
        
        # Send error message to user
        try:
            whatsapp_client.send_text_message(
                phone_number,
                "❌ Sorry, I couldn't generate your report. Please try again later."
            )
        except:
            pass
            
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }


def generate_excel_report(user_id: str, phone_number: str, 
                         date_from: str, date_to: str) -> tuple[str, Dict[str, Any]]:
    """
    Generate Excel report with receipt data
    """
    # Fetch receipt data from database
    receipts = fetch_receipts(user_id, date_from, date_to)
    
    if not receipts:
        raise ValueError("No receipts found for the specified period")
    
    # Create Excel file
    excel_buffer = create_excel_file(receipts, date_from, date_to)
    
    # Upload to S3
    report_key = upload_report_to_s3(user_id, excel_buffer, date_from, date_to)
    
    # Generate presigned URL
    report_url = generate_presigned_url(
        REPORTS_BUCKET, 
        report_key, 
        expiration=REPORT_EXPIRY_DAYS * 24 * 3600
    )
    
    # Calculate statistics
    stats = calculate_report_stats(receipts)
    
    # Save report record to database
    save_report_record(user_id, report_key, report_url, date_from, date_to, stats)
    
    return report_url, stats


def fetch_receipts(user_id: str, date_from: str, date_to: str) -> List[Dict[str, Any]]:
    """
    Fetch receipts from database for the specified period
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        query = """
            SELECT 
                r.id,
                r.receipt_number,
                r.merchant_name,
                r.receipt_date,
                r.subtotal,
                r.tax_amount,
                r.tip_amount,
                r.miscellaneous_amount,
                r.total_amount,
                r.currency,
                c.display_name as category,
                r.custom_category,
                r.notes,
                r.image_url,
                r.created_at
            FROM receipts r
            LEFT JOIN categories c ON r.category_id = c.id
            WHERE r.user_id = %s 
                AND r.receipt_date >= %s 
                AND r.receipt_date <= %s
                AND r.is_duplicate = false
            ORDER BY r.receipt_date DESC, r.created_at DESC
        """
        
        cursor.execute(query, (user_id, date_from, date_to))
        
        columns = [desc[0] for desc in cursor.description]
        receipts = []
        
        for row in cursor.fetchall():
            receipt = dict(zip(columns, row))
            # Convert Decimal to float for JSON serialization
            for key in ['subtotal', 'tax_amount', 'tip_amount', 'miscellaneous_amount', 'total_amount']:
                if receipt[key] is not None:
                    receipt[key] = float(receipt[key])
            receipts.append(receipt)
        
        return receipts


def create_excel_file(receipts: List[Dict[str, Any]], 
                     date_from: str, date_to: str) -> BytesIO:
    """
    Create Excel file with multiple sheets
    """
    output = BytesIO()
    
    # Create workbook
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        workbook = writer.book
        
        # Define formats
        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#4472C4',
            'font_color': 'white',
            'border': 1
        })
        
        currency_format = workbook.add_format({
            'num_format': '$#,##0.00',
            'border': 1
        })
        
        date_format = workbook.add_format({
            'num_format': 'yyyy-mm-dd',
            'border': 1
        })
        
        cell_format = workbook.add_format({'border': 1})
        
        # Sheet 1: Summary
        create_summary_sheet(writer, receipts, date_from, date_to, 
                           header_format, currency_format)
        
        # Sheet 2-N: Monthly breakdown
        create_monthly_sheets(writer, receipts, header_format, 
                            currency_format, date_format, cell_format)
        
        # Last Sheet: Category Breakdown
        create_category_sheet(writer, receipts, header_format, 
                            currency_format, cell_format)
    
    output.seek(0)
    return output


def create_summary_sheet(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]], 
                        date_from: str, date_to: str,
                        header_format: Any, currency_format: Any) -> None:
    """
    Create summary sheet with overview statistics
    """
    worksheet = writer.book.add_worksheet('Summary')
    
    # Title
    worksheet.merge_range('A1:D1', 'Expense Report Summary', header_format)
    worksheet.merge_range('A2:D2', f'{date_from} to {date_to}', header_format)
    
    # Calculate monthly totals
    monthly_data = {}
    for receipt in receipts:
        month_key = receipt['receipt_date'].strftime('%Y-%m')
        if month_key not in monthly_data:
            monthly_data[month_key] = {
                'count': 0,
                'total': 0,
                'tax': 0
            }
        monthly_data[month_key]['count'] += 1
        monthly_data[month_key]['total'] += receipt['total_amount']
        monthly_data[month_key]['tax'] += receipt['tax_amount'] or 0
    
    # Write headers
    row = 4
    worksheet.write(row, 0, 'Month', header_format)
    worksheet.write(row, 1, 'Receipts', header_format)
    worksheet.write(row, 2, 'Total', header_format)
    worksheet.write(row, 3, 'Tax', header_format)
    
    # Write monthly data
    row += 1
    total_receipts = 0
    total_amount = 0
    total_tax = 0
    
    for month in sorted(monthly_data.keys()):
        data = monthly_data[month]
        month_display = datetime.strptime(month, '%Y-%m').strftime('%B %Y')
        
        worksheet.write(row, 0, month_display)
        worksheet.write(row, 1, data['count'])
        worksheet.write(row, 2, data['total'], currency_format)
        worksheet.write(row, 3, data['tax'], currency_format)
        
        total_receipts += data['count']
        total_amount += data['total']
        total_tax += data['tax']
        row += 1
    
    # Write totals
    worksheet.write(row, 0, 'TOTAL', header_format)
    worksheet.write(row, 1, total_receipts, header_format)
    worksheet.write(row, 2, total_amount, currency_format)
    worksheet.write(row, 3, total_tax, currency_format)
    
    # Set column widths
    worksheet.set_column('A:A', 15)
    worksheet.set_column('B:B', 10)
    worksheet.set_column('C:D', 12)


def create_monthly_sheets(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]],
                         header_format: Any, currency_format: Any, 
                         date_format: Any, cell_format: Any) -> None:
    """
    Create individual sheets for each month
    """
    # Group receipts by month
    monthly_receipts = {}
    for receipt in receipts:
        month_key = receipt['receipt_date'].strftime('%Y-%m')
        month_name = receipt['receipt_date'].strftime('%B %Y')
        
        if month_name not in monthly_receipts:
            monthly_receipts[month_name] = []
        monthly_receipts[month_name].append(receipt)
    
    # Create sheet for each month
    for month_name, month_receipts in monthly_receipts.items():
        # Convert to DataFrame
        df = pd.DataFrame(month_receipts)
        
        # Select and rename columns
        df = df[[
            'receipt_date', 'merchant_name', 'total_amount', 'category',
            'receipt_number', 'tax_amount', 'tip_amount', 'miscellaneous_amount',
            'image_url'
        ]]
        
        df.columns = [
            'Date', 'Merchant', 'Amount', 'Category', 
            'Bill No.', 'Tax', 'Tip', 'Miscellaneous', 'Receipt URL'
        ]
        
        # Write to Excel
        df.to_excel(writer, sheet_name=month_name, index=False, startrow=1)
        
        # Get worksheet
        worksheet = writer.sheets[month_name]
        
        # Apply formats
        for col_num, column in enumerate(df.columns):
            worksheet.write(0, col_num, column, header_format)
            
            # Apply column-specific formats
            if column in ['Amount', 'Tax', 'Tip', 'Miscellaneous']:
                for row_num in range(1, len(df) + 1):
                    worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], currency_format)
            elif column == 'Date':
                for row_num in range(1, len(df) + 1):
                    worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], date_format)
            else:
                for row_num in range(1, len(df) + 1):
                    worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], cell_format)
        
        # Set column widths
        worksheet.set_column('A:A', 12)  # Date
        worksheet.set_column('B:B', 25)  # Merchant
        worksheet.set_column('C:C', 10)  # Amount
        worksheet.set_column('D:D', 20)  # Category
        worksheet.set_column('E:E', 15)  # Bill No
        worksheet.set_column('F:H', 10)  # Tax, Tip, Misc
        worksheet.set_column('I:I', 30)  # Receipt URL


def create_category_sheet(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]],
                         header_format: Any, currency_format: Any, 
                         cell_format: Any) -> None:
    """
    Create category breakdown sheet
    """
    worksheet = writer.book.add_worksheet('Category Breakdown')
    
    # Calculate category totals
    category_data = {}
    for receipt in receipts:
        category = receipt['category'] or receipt['custom_category'] or 'Uncategorized'
        if category not in category_data:
            category_data[category] = {
                'count': 0,
                'total': 0,
                'receipts': []
            }
        category_data[category]['count'] += 1
        category_data[category]['total'] += receipt['total_amount']
    
    # Calculate averages
    for category in category_data:
        data = category_data[category]
        data['average'] = data['total'] / data['count'] if data['count'] > 0 else 0
    
    # Write headers
    row = 0
    worksheet.write(row, 0, 'Category', header_format)
    worksheet.write(row, 1, 'Count', header_format)
    worksheet.write(row, 2, 'Total', header_format)
    worksheet.write(row, 3, 'Avg Amount', header_format)
    
    # Write category data
    row = 1
    for category in sorted(category_data.keys()):
        data = category_data[category]
        worksheet.write(row, 0, category, cell_format)
        worksheet.write(row, 1, data['count'], cell_format)
        worksheet.write(row, 2, data['total'], currency_format)
        worksheet.write(row, 3, data['average'], currency_format)
        row += 1
    
    # Set column widths
    worksheet.set_column('A:A', 25)
    worksheet.set_column('B:B', 10)
    worksheet.set_column('C:D', 12)


def upload_report_to_s3(user_id: str, excel_buffer: BytesIO, 
                       date_from: str, date_to: str) -> str:
    """
    Upload Excel report to S3
    """
    # Generate filename
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f"Expenses_{date_from}_to_{date_to}_{timestamp}.xlsx"
    key = f"reports/{user_id}/{filename}"
    
    # Upload to S3
    s3_client.put_object(
        Bucket=REPORTS_BUCKET,
        Key=key,
        Body=excel_buffer.getvalue(),
        ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        ContentDisposition=f'attachment; filename="{filename}"'
    )
    
    return key


def calculate_report_stats(receipts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Calculate statistics for the report
    """
    total_amount = sum(r['total_amount'] for r in receipts)
    total_tax = sum(r['tax_amount'] or 0 for r in receipts)
    
    # Category breakdown
    category_totals = {}
    for receipt in receipts:
        category = receipt['category'] or receipt['custom_category'] or 'Uncategorized'
        if category not in category_totals:
            category_totals[category] = {'count': 0, 'total': 0}
        category_totals[category]['count'] += 1
        category_totals[category]['total'] += receipt['total_amount']
    
    # Find top category
    top_category = max(category_totals.items(), 
                      key=lambda x: x[1]['total'])[0] if category_totals else None
    
    return {
        'receipt_count': len(receipts),
        'total_amount': total_amount,
        'total_tax': total_tax,
        'average_amount': total_amount / len(receipts) if receipts else 0,
        'category_breakdown': category_totals,
        'top_category': top_category
    }


def save_report_record(user_id: str, report_key: str, report_url: str,
                      date_from: str, date_to: str, stats: Dict[str, Any]) -> None:
    """
    Save report record to database
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        expires_at = datetime.now() + timedelta(days=REPORT_EXPIRY_DAYS)
        
        cursor.execute("""
            INSERT INTO excel_reports 
            (user_id, report_name, date_from, date_to, file_url, 
             expires_at, receipt_count, total_amount)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            user_id,
            f"Expenses_{date_from}_to_{date_to}",
            date_from,
            date_to,
            report_url,
            expires_at,
            stats['receipt_count'],
            Decimal(str(stats['total_amount']))
        ))
        
        conn.commit()


def send_report_message(phone_number: str, report_url: str, 
                       stats: Dict[str, Any]) -> None:
    """
    Send report ready message to user
    """
    # Format date range
    date_range = f"{stats.get('date_from', 'Start')} to {stats.get('date_to', 'End')}"
    
    # Format category breakdown
    category_text = ""
    if stats.get('category_breakdown'):
        for category, data in sorted(stats['category_breakdown'].items(), 
                                   key=lambda x: x[1]['total'], reverse=True)[:3]:
            category_text += f"\n{category}: {data['count']} receipts (${data['total']:.2f})"
    
    message = f"""✅ **REPORT READY!**
📎 [Download: {report_url}]

**Report includes:**
• {stats['receipt_count']} total expenses
• ${stats['total_amount']:.2f} total amount
• Organized by month and category
• Receipt download links included
• Tax breakdown by category

📱 **RECEIPT ACCESS:**
Each row has a link to download the original receipt photo

🔒 **Download expires in {REPORT_EXPIRY_DAYS} days**
Need new link? Just ask!

---

📋 **QUICK STATS:**
Average per receipt: ${stats['average_amount']:.2f}
Top category: {stats.get('top_category', 'N/A')}{category_text}"""
    
    whatsapp_client.send_text_message(phone_number, message)
