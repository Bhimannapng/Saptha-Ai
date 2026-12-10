"""File storage abstraction for uploaded administrative documents."""

from __future__ import annotations

from abc import ABC, abstractmethod


class StorageService(ABC):
    """Abstract interface allowing V1 DB storage to swap to S3/R2/GCS in V2."""

    @abstractmethod
    def save_bytes(self, document_id: str, data: bytes) -> None:
        """Persist raw document bytes securely."""

    @abstractmethod
    def get_bytes(self, document_id: str) -> bytes:
        """Retrieve raw document bytes for admin download or reprocessing."""

    @abstractmethod
    def delete_bytes(self, document_id: str) -> None:
        """Delete stored bytes when a document is removed."""
