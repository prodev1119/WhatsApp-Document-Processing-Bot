"""
S3 Utility Functions
Helper functions for S3 operations
"""

import os
import logging
from typing import List, Dict, Any, Optional
import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize S3 client
s3_client = boto3.client('s3')


def upload_file_to_s3(bucket: str, key: str, data: bytes, 
                     content_type: str = 'application/octet-stream',
                     metadata: Optional[Dict[str, str]] = None) -> str:
    """
    Upload file to S3
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        data: File data as bytes
        content_type: MIME type
        metadata: Optional metadata
    
    Returns:
        S3 URL
    """
    try:
        put_args = {
            'Bucket': bucket,
            'Key': key,
            'Body': data,
            'ContentType': content_type,
            'ServerSideEncryption': 'AES256'
        }
        
        if metadata:
            put_args['Metadata'] = metadata
        
        s3_client.put_object(**put_args)
        
        return f"s3://{bucket}/{key}"
        
    except ClientError as e:
        logger.error(f"Error uploading to S3: {e}")
        raise


def generate_presigned_url(bucket: str, key: str, expiration: int = 3600,
                          method: str = 'get_object') -> str:
    """
    Generate presigned URL for S3 object
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        expiration: URL expiration time in seconds
        method: S3 method ('get_object', 'put_object')
    
    Returns:
        Presigned URL
    """
    try:
        url = s3_client.generate_presigned_url(
            method,
            Params={'Bucket': bucket, 'Key': key},
            ExpiresIn=expiration
        )
        
        return url
        
    except ClientError as e:
        logger.error(f"Error generating presigned URL: {e}")
        return f"s3://{bucket}/{key}"  # Fallback to S3 URL


def delete_s3_object(bucket: str, key: str) -> bool:
    """
    Delete object from S3
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        True if successful, False otherwise
    """
    try:
        s3_client.delete_object(Bucket=bucket, Key=key)
        logger.info(f"Deleted S3 object: s3://{bucket}/{key}")
        return True
        
    except ClientError as e:
        logger.error(f"Error deleting S3 object: {e}")
        return False


def list_s3_objects(bucket: str, prefix: str = '', max_keys: int = 1000) -> List[str]:
    """
    List objects in S3 bucket
    
    Args:
        bucket: S3 bucket name
        prefix: Object key prefix filter
        max_keys: Maximum number of keys to return
    
    Returns:
        List of object keys
    """
    try:
        paginator = s3_client.get_paginator('list_objects_v2')
        page_iterator = paginator.paginate(
            Bucket=bucket,
            Prefix=prefix,
            PaginationConfig={'MaxItems': max_keys}
        )
        
        object_keys = []
        for page in page_iterator:
            if 'Contents' in page:
                object_keys.extend([obj['Key'] for obj in page['Contents']])
        
        return object_keys
        
    except ClientError as e:
        logger.error(f"Error listing S3 objects: {e}")
        return []


def get_object_metadata(bucket: str, key: str) -> Dict[str, Any]:
    """
    Get S3 object metadata
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        Object metadata dictionary
    """
    try:
        response = s3_client.head_object(Bucket=bucket, Key=key)
        return response
        
    except ClientError as e:
        logger.error(f"Error getting S3 object metadata: {e}")
        return {}


def copy_s3_object(source_bucket: str, source_key: str,
                  dest_bucket: str, dest_key: str) -> bool:
    """
    Copy object within S3
    
    Args:
        source_bucket: Source bucket name
        source_key: Source object key
        dest_bucket: Destination bucket name
        dest_key: Destination object key
    
    Returns:
        True if successful, False otherwise
    """
    try:
        copy_source = {'Bucket': source_bucket, 'Key': source_key}
        s3_client.copy_object(
            CopySource=copy_source,
            Bucket=dest_bucket,
            Key=dest_key,
            ServerSideEncryption='AES256'
        )
        
        logger.info(f"Copied S3 object: s3://{source_bucket}/{source_key} -> s3://{dest_bucket}/{dest_key}")
        return True
        
    except ClientError as e:
        logger.error(f"Error copying S3 object: {e}")
        return False


def check_s3_object_exists(bucket: str, key: str) -> bool:
    """
    Check if S3 object exists
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        True if object exists, False otherwise
    """
    try:
        s3_client.head_object(Bucket=bucket, Key=key)
        return True
        
    except ClientError as e:
        if e.response['Error']['Code'] == '404':
            return False
        else:
            logger.error(f"Error checking S3 object existence: {e}")
            return False


def get_s3_object_size(bucket: str, key: str) -> Optional[int]:
    """
    Get S3 object size in bytes
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        Object size in bytes, or None if error
    """
    try:
        response = s3_client.head_object(Bucket=bucket, Key=key)
        return response.get('ContentLength')
        
    except ClientError as e:
        logger.error(f"Error getting S3 object size: {e}")
        return None


def download_s3_object(bucket: str, key: str) -> Optional[bytes]:
    """
    Download S3 object as bytes
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        Object data as bytes, or None if error
    """
    try:
        response = s3_client.get_object(Bucket=bucket, Key=key)
        return response['Body'].read()
        
    except ClientError as e:
        logger.error(f"Error downloading S3 object: {e}")
        return None


def set_s3_object_lifecycle(bucket: str, prefix: str, expiration_days: int) -> bool:
    """
    Set lifecycle policy for S3 objects
    
    Args:
        bucket: S3 bucket name
        prefix: Object prefix to apply policy to
        expiration_days: Number of days before expiration
    
    Returns:
        True if successful, False otherwise
    """
    try:
        lifecycle_config = {
            'Rules': [
                {
                    'ID': f'expire-{prefix.replace("/", "-")}-after-{expiration_days}-days',
                    'Status': 'Enabled',
                    'Filter': {'Prefix': prefix},
                    'Expiration': {'Days': expiration_days}
                }
            ]
        }
        
        s3_client.put_bucket_lifecycle_configuration(
            Bucket=bucket,
            LifecycleConfiguration=lifecycle_config
        )
        
        logger.info(f"Set lifecycle policy for s3://{bucket}/{prefix}")
        return True
        
    except ClientError as e:
        logger.error(f"Error setting S3 lifecycle policy: {e}")
        return False