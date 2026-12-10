from pathlib import Path

from botocore.client import BaseClient
from botocore.exceptions import ClientError

STORAGE_BUCKET = "rag_documents"


def upload_object(
    s3_client: BaseClient,
    storage_key: str,
    contents: bytes,
    content_type: str,
) -> None:
    s3_client.put_object(
        Bucket=STORAGE_BUCKET,
        Key=storage_key,
        Body=contents,
        ContentType=content_type,
    )


def download_object_to_path(
    s3_client: BaseClient,
    storage_key: str,
    destination: Path,
) -> None:
    stored_object = s3_client.get_object(Bucket=STORAGE_BUCKET, Key=storage_key)
    body = stored_object["Body"]
    try:
        with destination.open("wb") as target:
            while chunk := body.read(1024 * 1024):
                target.write(chunk)
    finally:
        body.close()


def delete_object(s3_client: BaseClient, storage_key: str) -> None:
    """Delete an object from Supabase Storage, ignoring already-missing keys."""
    try:
        s3_client.delete_object(Bucket=STORAGE_BUCKET, Key=storage_key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"NoSuchKey", "404"}:
            return
        raise
