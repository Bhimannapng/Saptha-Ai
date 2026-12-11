"""Provider-independent private object storage abstraction (Neon S3 / S3-compatible / Postgres fallback)."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger("saptha.storage")


def _safe_filename(filename: str | None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (filename or "document").strip())
    return cleaned[:100] or "document"


class StorageService(ABC):
    """Abstract interface decoupling uploaded binary storage from DB/routers."""

    @abstractmethod
    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str | None:
        """Persist raw document bytes securely and return optional storage object key."""

    @abstractmethod
    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        """Retrieve raw document bytes for admin review/download or reprocessing."""

    @abstractmethod
    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        """Delete stored bytes cleanly when a document is removed."""


class S3ObjectStorageService(StorageService):
    """Stores private original documents in S3-compatible object storage (e.g. Neon Object Storage)."""

    def __init__(
        self,
        endpoint_url: str,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
    ) -> None:
        self._bucket = bucket_name
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=BotoConfig(
                s3={"addressing_style": "path"},
                connect_timeout=10,
                read_timeout=25,
                retries={"max_attempts": 2},
            ),
        )

    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str:
        key = f"documents/{document_id}/{_safe_filename(filename)}"
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type or "application/octet-stream",
        )
        return key

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        if not storage_key:
            raise FileNotFoundError(f"S3 object key missing for document {document_id}")
        resp = self._client.get_object(Bucket=self._bucket, Key=storage_key)
        return bytes(resp["Body"].read())

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        if not storage_key:
            return
        try:
            self._client.delete_object(Bucket=self._bucket, Key=storage_key)
        except (BotoCoreError, ClientError) as exc:
            logger.warning("Failed deleting S3 object %s: %s", storage_key, type(exc).__name__)


class HybridStorageService(StorageService):
    """Writes new binaries to private S3 object storage while reading/cleaning legacy Postgres BYTEA rows safely."""

    def __init__(self, primary_s3: S3ObjectStorageService | None, fallback_pg: StorageService) -> None:
        self._s3 = primary_s3
        self._pg = fallback_pg

    @property
    def active_provider_name(self) -> str:
        return "neon_s3" if self._s3 is not None else "postgres_bytea"

    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str | None:
        if self._s3 is not None:
            return self._s3.save_bytes(document_id, data, content_type=content_type, filename=filename)
        return self._pg.save_bytes(document_id, data, content_type=content_type, filename=filename)

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        if storage_key and self._s3 is not None:
            try:
                return self._s3.get_bytes(document_id, storage_key=storage_key)
            except (BotoCoreError, ClientError, FileNotFoundError) as exc:
                logger.warning("S3 read fallback to PostgreSQL for %s: %s", document_id, type(exc).__name__)
        return self._pg.get_bytes(document_id, storage_key=storage_key)

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        if storage_key and self._s3 is not None:
            self._s3.delete_bytes(document_id, storage_key=storage_key)
        self._pg.delete_bytes(document_id, storage_key=storage_key)
