"""
S3 Utility Functions
Handles S3 operations and presigned URL generation
"""

import boto3
import logging
from typing import Optional, Dict, Any
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3_client = boto3.client('s3')


def generate_presigned_url(bucket: str, key: str, expiration: int = 3600) -> str:
    """
    Generate a presigned URL for S3 object
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        expiration: URL expiration time in seconds
    
    Returns:
        Presigned URL
    """
    try:
        url = s3_client.generate_presigned_url(
            'get_object',
            Params={'Bucket': bucket, 'Key': key},
            ExpiresIn=expiration
        )
        return url
    except ClientError as e:
        logger.error(f"Error generating presigned URL: {str(e)}")
        raise


def generate_presigned_post(bucket: str, key: str, expiration: int = 3600,
                          conditions: Optional[list] = None) -> Dict[str, Any]:
    """
    Generate a presigned POST URL for S3 upload
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        expiration: URL expiration time in seconds
        conditions: Upload conditions
    
    Returns:
        Dictionary with URL and fields for POST
    """
    try:
        if conditions is None:
            conditions = []
        
        # Add content length condition to prevent large uploads
        conditions.append(["content-length-range", 0, 10485760])  # 10MB max
        
        response = s3_client.generate_presigned_post(
            Bucket=bucket,
            Key=key,
            ExpiresIn=expiration,
            Conditions=conditions
        )
        
        return response
    except ClientError as e:
        logger.error(f"Error generating presigned POST: {str(e)}")
        raise


def copy_s3_object(source_bucket: str, source_key: str,
                  dest_bucket: str, dest_key: str) -> None:
    """
    Copy S3 object to another location
    
    Args:
        source_bucket: Source bucket name
        source_key: Source object key
        dest_bucket: Destination bucket name
        dest_key: Destination object key
    """
    try:
        copy_source = {'Bucket': source_bucket, 'Key': source_key}
        s3_client.copy_object(
            CopySource=copy_source,
            Bucket=dest_bucket,
            Key=dest_key
        )
        logger.info(f"Copied {source_bucket}/{source_key} to {dest_bucket}/{dest_key}")
    except ClientError as e:
        logger.error(f"Error copying S3 object: {str(e)}")
        raise


def delete_s3_object(bucket: str, key: str) -> None:
    """
    Delete S3 object
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    """
    try:
        s3_client.delete_object(Bucket=bucket, Key=key)
        logger.info(f"Deleted {bucket}/{key}")
    except ClientError as e:
        logger.error(f"Error deleting S3 object: {str(e)}")
        raise


def list_s3_objects(bucket: str, prefix: str = '', max_keys: int = 1000) -> list:
    """
    List S3 objects with prefix
    
    Args:
        bucket: S3 bucket name
        prefix: Object key prefix
        max_keys: Maximum number of keys to return
    
    Returns:
        List of object keys
    """
    try:
        response = s3_client.list_objects_v2(
            Bucket=bucket,
            Prefix=prefix,
            MaxKeys=max_keys
        )
        
        if 'Contents' not in response:
            return []
        
        return [obj['Key'] for obj in response['Contents']]
    except ClientError as e:
        logger.error(f"Error listing S3 objects: {str(e)}")
        raise


def get_object_metadata(bucket: str, key: str) -> Dict[str, Any]:
    """
    Get S3 object metadata
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
    
    Returns:
        Object metadata
    """
    try:
        response = s3_client.head_object(Bucket=bucket, Key=key)
        return {
            'ContentLength': response.get('ContentLength'),
            'ContentType': response.get('ContentType'),
            'LastModified': response.get('LastModified'),
            'Metadata': response.get('Metadata', {})
        }
    except ClientError as e:
        logger.error(f"Error getting object metadata: {str(e)}")
        raise


def object_exists(bucket: str, key: str) -> bool:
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
        logger.error(f"Error checking object existence: {str(e)}")
        raise


def set_object_acl(bucket: str, key: str, acl: str = 'private') -> None:
    """
    Set S3 object ACL
    
    Args:
        bucket: S3 bucket name
        key: S3 object key
        acl: ACL setting ('private', 'public-read', etc.)
    """
    try:
        s3_client.put_object_acl(
            Bucket=bucket,
            Key=key,
            ACL=acl
        )
        logger.info(f"Set ACL for {bucket}/{key} to {acl}")
    except ClientError as e:
        logger.error(f"Error setting object ACL: {str(e)}")
        raise
