"""
Excel Report Generator Lambda Function
Generates Excel reports with receipt data from DynamoDB
"""

import json
import os
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timedelta, date
from decimal import Decimal
import boto3
import pandas as pd
from io import BytesIO
import xlsxwriter
from collections import defaultdict

from ..utils.dynamodb import get_user_receipts, save_report, get_categories
from ..utils.whatsapp_client import WhatsAppClient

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
        user_phone = event['user_phone']
        date_from = event.get('date_from')
        date_to = event.get('date_to')
        
        logger.info(f"Generating report for {user_phone} from {date_from} to {date_to}")
        
        # Generate report
        report_url, report_stats = generate_excel_report(
            user_phone, date_from, date_to
        )
        
        # Send report to user
        send_report_message(user_phone, report_url, report_stats, date_from, date_to)
        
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
            user_phone = event.get('user_phone')
            if user_phone:
                whatsapp_client.send_text_message(
                    user_phone,
                    "❌ Sorry, I couldn't generate your report. Please try again later."
                )
        except Exception as msg_error:
            logger.error(f"Failed to send error message: {msg_error}")
            
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }


def generate_excel_report(user_phone: str, date_from: str, date_to: str) -> Tuple[str, Dict[str, Any]]:
    """
    Generate Excel report with receipt data
    """
    # Fetch receipt data from DynamoDB
    receipts = fetch_receipts(user_phone, date_from, date_to)
    
    if not receipts:
        raise ValueError("No receipts found for the specified period")
    
    logger.info(f"Found {len(receipts)} receipts for report")
    
    # Create Excel file
    excel_buffer = create_excel_file(receipts, date_from, date_to)
    
    # Upload to S3
    report_key = upload_report_to_s3(user_phone, excel_buffer, date_from, date_to)
    
    # Generate presigned URL
    report_url = generate_presigned_url(report_key)
    
    # Calculate statistics
    stats = calculate_report_stats(receipts)
    
    # Save report record to DynamoDB
    save_report_record(user_phone, report_key, report_url, date_from, date_to, stats)
    
    return report_url, stats


def fetch_receipts(user_phone: str, date_from: str, date_to: str) -> List[Dict[str, Any]]:
    """
    Fetch receipts from DynamoDB for the specified period
    """
    try:
        # Get all receipts for the user
        receipts, _ = get_user_receipts(user_phone, limit=1000)  # Get all receipts
        
        # Filter by date range
        date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
        date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
        
        filtered_receipts = []
        for receipt in receipts:
            receipt_date_str = receipt.get('receipt_date')
            if not receipt_date_str:
                # Use created_at if receipt_date is not available
                created_at = receipt.get('created_at', '')
                if created_at:
                    try:
                        receipt_date_obj = datetime.fromisoformat(created_at.replace('Z', '+00:00')).date()
                        receipt['receipt_date'] = receipt_date_obj.isoformat()
                    except:
                        continue
                else:
                    continue
            else:
                try:
                    receipt_date_obj = datetime.strptime(receipt_date_str, '%Y-%m-%d').date()
                except:
                    try:
                        # Try parsing ISO format
                        receipt_date_obj = datetime.fromisoformat(receipt_date_str.replace('Z', '+00:00')).date()
                        receipt['receipt_date'] = receipt_date_obj.isoformat()
                    except:
                        continue
            
            # Check if receipt is in date range
            if date_from_obj <= receipt_date_obj <= date_to_obj:
                # Skip duplicates
                if not receipt.get('is_duplicate', False):
                    filtered_receipts.append(receipt)
        
        # Sort by date (newest first)
        filtered_receipts.sort(key=lambda x: x.get('receipt_date', ''), reverse=True)
        
        logger.info(f"Filtered to {len(filtered_receipts)} receipts in date range")
        return filtered_receipts
        
    except Exception as e:
        logger.error(f"Error fetching receipts: {e}")
        raise


def create_excel_file(receipts: List[Dict[str, Any]], date_from: str, date_to: str) -> BytesIO:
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
            'border': 1,
            'align': 'center'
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
        create_summary_sheet(writer, receipts, date_from, date_to, header_format, currency_format)
        
        # Sheet 2: All Receipts
        create_all_receipts_sheet(writer, receipts, header_format, currency_format, date_format, cell_format)
        
        # Sheet 3-N: Monthly breakdown (if span multiple months)
        create_monthly_sheets(writer, receipts, header_format, currency_format, date_format, cell_format)
        
        # Last Sheet: Category Breakdown
        create_category_sheet(writer, receipts, header_format, currency_format, cell_format)
    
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
    
    # Calculate totals
    total_amount = sum(float(r.get('total_amount', 0)) for r in receipts)
    total_tax = sum(float(r.get('tax_amount', 0)) for r in receipts)
    total_tip = sum(float(r.get('tip_amount', 0)) for r in receipts)
    
    # Overall stats
    row = 4
    worksheet.write(row, 0, 'Total Receipts:', header_format)
    worksheet.write(row, 1, len(receipts), cell_format)
    
    row += 1
    worksheet.write(row, 0, 'Total Amount:', header_format)
    worksheet.write(row, 1, total_amount, currency_format)
    
    row += 1
    worksheet.write(row, 0, 'Total Tax:', header_format)
    worksheet.write(row, 1, total_tax, currency_format)
    
    row += 1
    worksheet.write(row, 0, 'Total Tips:', header_format)
    worksheet.write(row, 1, total_tip, currency_format)
    
    row += 1
    worksheet.write(row, 0, 'Average per Receipt:', header_format)
    worksheet.write(row, 1, total_amount / len(receipts) if receipts else 0, currency_format)
    
    # Monthly breakdown
    monthly_data = defaultdict(lambda: {'count': 0, 'total': 0, 'tax': 0})
    for receipt in receipts:
        try:
            receipt_date = datetime.strptime(receipt.get('receipt_date', ''), '%Y-%m-%d')
            month_key = receipt_date.strftime('%Y-%m')
            monthly_data[month_key]['count'] += 1
            monthly_data[month_key]['total'] += float(receipt.get('total_amount', 0))
            monthly_data[month_key]['tax'] += float(receipt.get('tax_amount', 0))
        except:
            continue
    
    if monthly_data:
        # Monthly breakdown header
        row += 3
        worksheet.write(row, 0, 'Monthly Breakdown', header_format)
        
        row += 1
        worksheet.write(row, 0, 'Month', header_format)
        worksheet.write(row, 1, 'Receipts', header_format)
        worksheet.write(row, 2, 'Total', header_format)
        worksheet.write(row, 3, 'Tax', header_format)
        
        # Write monthly data
        for month in sorted(monthly_data.keys()):
            row += 1
            data = monthly_data[month]
            month_display = datetime.strptime(month, '%Y-%m').strftime('%B %Y')
            
            worksheet.write(row, 0, month_display, cell_format)
            worksheet.write(row, 1, data['count'], cell_format)
            worksheet.write(row, 2, data['total'], currency_format)
            worksheet.write(row, 3, data['tax'], currency_format)
    
    # Set column widths
    worksheet.set_column('A:A', 20)
    worksheet.set_column('B:D', 15)


def create_all_receipts_sheet(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]],
                             header_format: Any, currency_format: Any, 
                             date_format: Any, cell_format: Any) -> None:
    """
    Create sheet with all receipts
    """
    # Prepare data for DataFrame
    receipt_data = []
    categories = {cat['category_id']: cat['display_name'] for cat in get_categories()}
    
    for receipt in receipts:
        # Get category name
        category_id = receipt.get('category_id')
        category_name = categories.get(category_id, receipt.get('custom_category', 'Uncategorized'))
        
        # Generate presigned URL for receipt image
        image_url = receipt.get('image_url', '')
        if image_url and image_url.startswith('s3://'):
            # Extract bucket and key from S3 URL
            s3_parts = image_url.replace('s3://', '').split('/', 1)
            if len(s3_parts) == 2:
                bucket, key = s3_parts
                image_url = generate_presigned_url(key, bucket=bucket)
        
        receipt_data.append({
            'Date': receipt.get('receipt_date', ''),
            'Merchant': receipt.get('merchant_name', ''),
            'Category': category_name,
            'Receipt #': receipt.get('receipt_number', ''),
            'Subtotal': float(receipt.get('subtotal', 0)),
            'Tax': float(receipt.get('tax_amount', 0)),
            'Tip': float(receipt.get('tip_amount', 0)),
            'Other': float(receipt.get('miscellaneous_amount', 0)),
            'Total': float(receipt.get('total_amount', 0)),
            'Notes': receipt.get('notes', ''),
            'Receipt Image': image_url
        })
    
    # Create DataFrame
    df = pd.DataFrame(receipt_data)
    
    if df.empty:
        return
    
    # Write to Excel
    df.to_excel(writer, sheet_name='All Receipts', index=False, startrow=1)
    
    # Get worksheet
    worksheet = writer.sheets['All Receipts']
    
    # Apply formats
    for col_num, column in enumerate(df.columns):
        worksheet.write(0, col_num, column, header_format)
        
        # Apply column-specific formats
        if column in ['Subtotal', 'Tax', 'Tip', 'Other', 'Total']:
            for row_num in range(1, len(df) + 1):
                worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], currency_format)
        elif column == 'Date':
            for row_num in range(1, len(df) + 1):
                worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], cell_format)
        else:
            for row_num in range(1, len(df) + 1):
                worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], cell_format)
    
    # Set column widths
    worksheet.set_column('A:A', 12)  # Date
    worksheet.set_column('B:B', 25)  # Merchant
    worksheet.set_column('C:C', 20)  # Category
    worksheet.set_column('D:D', 15)  # Receipt #
    worksheet.set_column('E:I', 12)  # Amounts
    worksheet.set_column('J:J', 30)  # Notes
    worksheet.set_column('K:K', 40)  # Receipt Image URL


def create_monthly_sheets(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]],
                         header_format: Any, currency_format: Any, 
                         date_format: Any, cell_format: Any) -> None:
    """
    Create individual sheets for each month (if multiple months)
    """
    # Group receipts by month
    monthly_receipts = defaultdict(list)
    for receipt in receipts:
        try:
            receipt_date = datetime.strptime(receipt.get('receipt_date', ''), '%Y-%m-%d')
            month_name = receipt_date.strftime('%B %Y')
            monthly_receipts[month_name].append(receipt)
        except:
            continue
    
    # Only create monthly sheets if there are multiple months
    if len(monthly_receipts) <= 1:
        return
    
    categories = {cat['category_id']: cat['display_name'] for cat in get_categories()}
    
    # Create sheet for each month
    for month_name, month_receipts in monthly_receipts.items():
        # Prepare data
        receipt_data = []
        for receipt in month_receipts:
            category_id = receipt.get('category_id')
            category_name = categories.get(category_id, receipt.get('custom_category', 'Uncategorized'))
            
            receipt_data.append({
                'Date': receipt.get('receipt_date', ''),
                'Merchant': receipt.get('merchant_name', ''),
                'Category': category_name,
                'Total': float(receipt.get('total_amount', 0)),
                'Tax': float(receipt.get('tax_amount', 0)),
                'Receipt #': receipt.get('receipt_number', '')
            })
        
        # Convert to DataFrame
        df = pd.DataFrame(receipt_data)
        
        if df.empty:
            continue
        
        # Write to Excel
        df.to_excel(writer, sheet_name=month_name[:31], index=False, startrow=1)  # Excel sheet name limit
        
        # Get worksheet
        worksheet = writer.sheets[month_name[:31]]
        
        # Apply formats
        for col_num, column in enumerate(df.columns):
            worksheet.write(0, col_num, column, header_format)
            
            if column in ['Total', 'Tax']:
                for row_num in range(1, len(df) + 1):
                    worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], currency_format)
            else:
                for row_num in range(1, len(df) + 1):
                    worksheet.write(row_num, col_num, df.iloc[row_num-1, col_num], cell_format)
        
        # Set column widths
        worksheet.set_column('A:A', 12)  # Date
        worksheet.set_column('B:B', 25)  # Merchant
        worksheet.set_column('C:C', 20)  # Category
        worksheet.set_column('D:E', 12)  # Total, Tax
        worksheet.set_column('F:F', 15)  # Receipt #


def create_category_sheet(writer: pd.ExcelWriter, receipts: List[Dict[str, Any]],
                         header_format: Any, currency_format: Any, 
                         cell_format: Any) -> None:
    """
    Create category breakdown sheet
    """
    worksheet = writer.book.add_worksheet('Category Breakdown')
    
    # Calculate category totals
    categories = {cat['category_id']: cat['display_name'] for cat in get_categories()}
    category_data = defaultdict(lambda: {'count': 0, 'total': 0})
    
    for receipt in receipts:
        category_id = receipt.get('category_id')
        category_name = categories.get(category_id, receipt.get('custom_category', 'Uncategorized'))
        
        category_data[category_name]['count'] += 1
        category_data[category_name]['total'] += float(receipt.get('total_amount', 0))
    
    # Calculate averages and percentages
    total_amount = sum(data['total'] for data in category_data.values())
    for category in category_data:
        data = category_data[category]
        data['average'] = data['total'] / data['count'] if data['count'] > 0 else 0
        data['percentage'] = (data['total'] / total_amount * 100) if total_amount > 0 else 0
    
    # Write headers
    row = 0
    headers = ['Category', 'Count', 'Total', 'Avg Amount', 'Percentage']
    for col, header in enumerate(headers):
        worksheet.write(row, col, header, header_format)
    
    # Write category data (sorted by total amount)
    row = 1
    for category in sorted(category_data.keys(), key=lambda x: category_data[x]['total'], reverse=True):
        data = category_data[category]
        worksheet.write(row, 0, category, cell_format)
        worksheet.write(row, 1, data['count'], cell_format)
        worksheet.write(row, 2, data['total'], currency_format)
        worksheet.write(row, 3, data['average'], currency_format)
        worksheet.write(row, 4, f"{data['percentage']:.1f}%", cell_format)
        row += 1
    
    # Add totals row
    worksheet.write(row, 0, 'TOTAL', header_format)
    worksheet.write(row, 1, sum(data['count'] for data in category_data.values()), header_format)
    worksheet.write(row, 2, total_amount, currency_format)
    worksheet.write(row, 3, total_amount / len(receipts) if receipts else 0, currency_format)
    worksheet.write(row, 4, '100.0%', header_format)
    
    # Set column widths
    worksheet.set_column('A:A', 25)
    worksheet.set_column('B:B', 10)
    worksheet.set_column('C:D', 15)
    worksheet.set_column('E:E', 12)


def upload_report_to_s3(user_phone: str, excel_buffer: BytesIO, 
                       date_from: str, date_to: str) -> str:
    """
    Upload Excel report to S3
    """
    try:
        # Generate filename
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"Expenses_{date_from}_to_{date_to}_{timestamp}.xlsx"
        key = f"reports/{user_phone}/{filename}"
        
        # Upload to S3
        s3_client.put_object(
            Bucket=REPORTS_BUCKET,
            Key=key,
            Body=excel_buffer.getvalue(),
            ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            ContentDisposition=f'attachment; filename="{filename}"',
            ServerSideEncryption='AES256'
        )
        
        logger.info(f"Uploaded report to S3: {key}")
        return key
        
    except Exception as e:
        logger.error(f"Error uploading report to S3: {e}")
        raise


def generate_presigned_url(key: str, bucket: str = None, expiration: int = None) -> str:
    """
    Generate presigned URL for S3 object
    """
    try:
        bucket = bucket or REPORTS_BUCKET
        expiration = expiration or (REPORT_EXPIRY_DAYS * 24 * 3600)
        
        url = s3_client.generate_presigned_url(
            'get_object',
            Params={'Bucket': bucket, 'Key': key},
            ExpiresIn=expiration
        )
        
        return url
        
    except Exception as e:
        logger.error(f"Error generating presigned URL: {e}")
        return f"s3://{bucket}/{key}"  # Fallback to S3 URL


def calculate_report_stats(receipts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Calculate statistics for the report
    """
    total_amount = sum(float(r.get('total_amount', 0)) for r in receipts)
    total_tax = sum(float(r.get('tax_amount', 0)) for r in receipts)
    total_tip = sum(float(r.get('tip_amount', 0)) for r in receipts)
    
    # Category breakdown
    categories = {cat['category_id']: cat['display_name'] for cat in get_categories()}
    category_totals = defaultdict(lambda: {'count': 0, 'total': 0})
    
    for receipt in receipts:
        category_id = receipt.get('category_id')
        category_name = categories.get(category_id, receipt.get('custom_category', 'Uncategorized'))
        
        category_totals[category_name]['count'] += 1
        category_totals[category_name]['total'] += float(receipt.get('total_amount', 0))
    
    # Find top category
    top_category = max(category_totals.items(), 
                      key=lambda x: x[1]['total'])[0] if category_totals else None
    
    return {
        'receipt_count': len(receipts),
        'total_amount': total_amount,
        'total_tax': total_tax,
        'total_tip': total_tip,
        'average_amount': total_amount / len(receipts) if receipts else 0,
        'category_breakdown': dict(category_totals),
        'top_category': top_category
    }


def save_report_record(user_phone: str, report_key: str, report_url: str,
                      date_from: str, date_to: str, stats: Dict[str, Any]) -> None:
    """
    Save report record to DynamoDB
    """
    try:
        report_name = f"Expenses_{date_from}_to_{date_to}"
        
        save_report(
            user_phone=user_phone,
            report_name=report_name,
            date_from=date_from,
            date_to=date_to,
            file_url=report_url,
            receipt_count=stats['receipt_count'],
            total_amount=stats['total_amount'],
            expires_days=REPORT_EXPIRY_DAYS
        )
        
        logger.info(f"Saved report record for {user_phone}")
        
    except Exception as e:
        logger.error(f"Error saving report record: {e}")


def send_report_message(user_phone: str, report_url: str, 
                       stats: Dict[str, Any], date_from: str, date_to: str) -> None:
    """
    Send report ready message to user
    """
    try:
        # Format category breakdown (top 3)
        category_text = ""
        if stats.get('category_breakdown'):
            sorted_categories = sorted(
                stats['category_breakdown'].items(), 
                key=lambda x: x[1]['total'], 
                reverse=True
            )[:3]
            
            for category, data in sorted_categories:
                category_text += f"\n• {category}: {data['count']} receipts (${data['total']:.2f})"
        
        message = f"""✅ **REPORT READY!**

📊 **EXPENSE REPORT: {date_from} to {date_to}**

📋 **SUMMARY:**
• {stats['receipt_count']} total receipts
• ${stats['total_amount']:.2f} total spent
• ${stats['average_amount']:.2f} average per receipt
• ${stats['total_tax']:.2f} total tax paid

🏷️ **TOP CATEGORIES:**{category_text}

📎 **DOWNLOAD:** {report_url}

📱 **WHAT'S INCLUDED:**
• Summary sheet with monthly breakdown
• All receipts with download links
• Category analysis and totals
• Tax breakdown by month

🔒 **Link expires in {REPORT_EXPIRY_DAYS} days**

Need help? Type "help" for commands."""
        
        whatsapp_client.send_text_message(user_phone, message)
        logger.info(f"Sent report message to {user_phone}")
        
    except Exception as e:
        logger.error(f"Error sending report message: {e}")