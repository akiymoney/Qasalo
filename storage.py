# QASALO: provider-neutral object storage interface.
# Currently backed by Neon Object Storage (S3-compatible).
# Reads standard AWS_* environment variables; never hard-codes credentials.
#
# Required env (set in Render / Neon):
#   AWS_ENDPOINT_URL_S3
#   AWS_ACCESS_KEY_ID
#   AWS_SECRET_ACCESS_KEY
#   AWS_REGION
#   QASALO_STORAGE_BUCKET   (default: qasalo-files)
#
# Keys are immutable. put() refuses to overwrite an existing object.
# There is no delete: QASALO archives and restores files instead.
import os
import boto3
from botocore.exceptions import ClientError

BUCKET = os.environ.get("QASALO_STORAGE_BUCKET", "qasalo-files")
_endpoint = os.environ.get("AWS_ENDPOINT_URL_S3", "")
_region = os.environ.get("AWS_REGION", "")
_key = os.environ.get("AWS_ACCESS_KEY_ID", "")
_secret = os.environ.get("AWS_SECRET_ACCESS_KEY", "")

_client = None
_MISSING = ("404", "NoSuchKey", "NotFound")


def enabled():
    return bool(_endpoint and _key and _secret and _region)


def _get_client():
    global _client
    if _client is None:
        if not enabled():
            raise RuntimeError("Object storage is not configured (missing AWS_* env vars).")
        _client = boto3.client(
            "s3",
            region_name=_region,
            endpoint_url=_endpoint,
            aws_access_key_id=_key,
            aws_secret_access_key=_secret,
            # Neon requires path-style addressing
            config=boto3.session.Config(s3={"addressing_style": "path"}),
        )
    return _client


def _missing(exc):
    code = exc.response.get("Error", {}).get("Code", "")
    return code in _MISSING


def _object_exists(client, key):
    try:
        client.head_object(Bucket=BUCKET, Key=key)
        return True
    except ClientError as exc:
        if _missing(exc):
            return False
        raise


def put(key, data, content_type="application/octet-stream"):
    """Store bytes under key. Raises FileExistsError if that key already exists."""
    client = _get_client()
    if _object_exists(client, key):
        raise FileExistsError("Storage key already exists and cannot be overwritten.")
    client.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=data,
        ContentType=content_type or "application/octet-stream",
    )


def get(key):
    """Return the full object body."""
    client = _get_client()
    resp = client.get_object(Bucket=BUCKET, Key=key)
    return resp["Body"].read()


def exists(key):
    return _object_exists(_get_client(), key)


def presigned_get(key, expires=300):
    """Return a short-lived download URL (default 5 minutes)."""
    client = _get_client()
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": BUCKET, "Key": key},
        ExpiresIn=expires,
    )
