"""Object storage abstraction with local-filesystem and Azure Blob drivers.

Processed and raw artefacts are addressed by storage keys (relative POSIX
paths) such as ``processed/gfs/gfs-20261227T06Z/forecast.nc``. The API never
returns absolute filesystem paths; database rows store these keys as URIs.

Two drivers implement the same small interface (ADR-002):

* ``LocalStorage`` for zero-setup local development and tests.
* ``AzureBlobStorage`` for Azure Blob Storage (connection string / Azurite or
  account URL with managed identity).

Workers that must hand a file to a native library (ecCodes, cfgrib, xarray)
use ``materialize(key)`` which yields a local path: the direct file for local
storage, or a temporary download for remote storage. Datasets are written to
a temporary local file and uploaded with ``write_file(key, path)``.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Protocol

from .config import Settings


class ObjectStorage(Protocol):
    def uri(self, key: str) -> str: ...
    def exists(self, key: str) -> bool: ...
    def size_bytes(self, key: str) -> int: ...
    def read_bytes(self, key: str) -> bytes: ...
    def write_bytes(self, key: str, data: bytes) -> str: ...
    def write_file(self, key: str, local_path: Path) -> str: ...
    def materialize(self, key: str) -> Iterator[Path]: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> int: ...
    def list_keys(self, prefix: str = "") -> list[str]: ...
    def check(self) -> dict[str, Any]: ...


def normalize_key(key: str) -> str:
    """Normalise a storage key and reject traversal/absolute paths."""
    raw = key.replace("\\", "/").lstrip("/")
    if not raw:
        raise ValueError("Storage key must not be empty")
    if any(segment in (".", "..") for segment in raw.split("/")):
        raise ValueError(f"Invalid storage key: {key}")
    normalized = PurePosixPath(raw)
    parts = normalized.parts
    if not parts:
        raise ValueError("Storage key must not be empty")
    if ":" in parts[0]:
        raise ValueError(f"Invalid storage key: {key}")
    return normalized.as_posix()


class _StorageHelpers:
    """Shared text/JSON/prefix helpers built on the primitive operations."""

    def read_text(self, key: str) -> str:
        return self.read_bytes(key).decode("utf-8")

    def write_text(self, key: str, text: str) -> str:
        return self.write_bytes(key, text.encode("utf-8"))

    def write_json(self, key: str, obj: Any) -> str:
        return self.write_text(key, json.dumps(obj, ensure_ascii=False, indent=2))

    def read_json(self, key: str) -> Any:
        return json.loads(self.read_text(key))

    def delete_prefix(self, prefix: str) -> int:
        deleted = 0
        for key in self.list_keys(prefix):
            self.delete(key)
            deleted += 1
        return deleted


class LocalStorage(_StorageHelpers):
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        normalized = normalize_key(key)
        resolved = (self.root / normalized).resolve()
        if self.root not in resolved.parents and resolved != self.root:
            raise ValueError(f"Storage key escapes root: {key}")
        return resolved

    def uri(self, key: str) -> str:
        return normalize_key(key)

    def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    def size_bytes(self, key: str) -> int:
        return self.path(key).stat().st_size

    def ensure_parent(self, key: str) -> Path:
        """Return the local path for ``key`` with parent directories created.

        Local-only helper retained for tests and tooling; portable callers
        should use ``materialize``/``write_file``.
        """
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write_bytes(self, key: str, data: bytes) -> str:
        p = self.ensure_parent(key)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return self.uri(key)

    def write_file(self, key: str, local_path: Path) -> str:
        p = self.ensure_parent(key)
        tmp = p.with_suffix(p.suffix + ".tmp")
        shutil.copyfile(local_path, tmp)
        tmp.replace(p)
        return self.uri(key)

    def read_bytes(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def open_binary(self, key: str):
        return self.path(key).open("rb")

    @contextmanager
    def materialize(self, key: str) -> Iterator[Path]:
        yield self.path(key)

    def delete(self, key: str) -> None:
        p = self.path(key)
        if p.exists():
            p.unlink()

    def check(self) -> dict[str, Any]:
        if not self.root.exists() or not self.root.is_dir():
            raise RuntimeError(f"Local storage root is missing: {self.root}")
        return {"ok": True, "driver": "local"}

    def list_keys(self, prefix: str = "") -> list[str]:
        if prefix:
            normalized = normalize_key(prefix).rstrip("/")
            base = self.path(normalized)
        else:
            normalized = ""
            base = self.root
        if not base.exists():
            return []
        if base.is_file():
            return [base.relative_to(self.root).as_posix()]
        return sorted(
            p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file()
        )

    def delete_prefix(self, prefix: str) -> int:
        deleted = super().delete_prefix(prefix)
        # Remove now-empty directories below the deleted prefix.
        if prefix:
            base = self.path(normalize_key(prefix).rstrip("/"))
            if base.is_dir():
                for directory in sorted(
                    (p for p in base.rglob("*") if p.is_dir()),
                    key=lambda p: len(p.parts),
                    reverse=True,
                ):
                    try:
                        directory.rmdir()
                    except OSError:
                        pass
                try:
                    base.rmdir()
                except OSError:
                    pass
        return deleted


class AzureBlobStorage(_StorageHelpers):
    """Azure Blob Storage driver implementing the ObjectStorage protocol.

    Authentication options:

    * ``connection_string`` (includes Azurite's development connection string)
    * ``account_url`` with ``credential`` or, if omitted, Azure
      ``DefaultAzureCredential`` (managed identity in Azure).
    """

    def __init__(
        self,
        *,
        container: str,
        connection_string: str | None = None,
        account_url: str | None = None,
        credential: Any = None,
        prefix: str = "",
        service_client: Any = None,
    ):
        if not container:
            raise ValueError("Azure storage container name is required")
        if service_client is None:
            try:
                from azure.storage.blob import BlobServiceClient
            except ImportError as exc:  # pragma: no cover - depends on optional extra
                raise RuntimeError(
                    "azure-storage-blob is required for the azure_blob storage driver. "
                    "Install nwi-core[azure] or azure-storage-blob."
                ) from exc
            if connection_string:
                service_client = BlobServiceClient.from_connection_string(connection_string)
            elif account_url:
                if credential is None:
                    try:
                        from azure.identity import DefaultAzureCredential
                    except ImportError as exc:  # pragma: no cover - optional extra
                        raise RuntimeError(
                            "azure-identity is required for managed identity authentication. "
                            "Install nwi-core[azure] or provide a connection string."
                        ) from exc
                    credential = DefaultAzureCredential()
                service_client = BlobServiceClient(account_url=account_url, credential=credential)
            else:
                raise ValueError(
                    "Azure storage requires NWI_AZURE_STORAGE_CONNECTION_STRING or "
                    "NWI_AZURE_STORAGE_ACCOUNT_URL"
                )
        self.service_client = service_client
        self.container = container
        self.prefix = normalize_key(prefix).strip("/") if prefix else ""
        self._container_client = service_client.get_container_client(container)
        try:
            if not self._container_client.exists():
                self._container_client.create_container()
        except Exception:
            # In production the container is provisioned ahead of time and the
            # identity may not have create rights; individual operations will
            # surface a clear error if the container is genuinely missing.
            pass

    def uri(self, key: str) -> str:
        return normalize_key(key)

    def _blob_name(self, key: str) -> str:
        normalized = normalize_key(key)
        return f"{self.prefix}/{normalized}" if self.prefix else normalized

    def _blob(self, key: str):
        return self._container_client.get_blob_client(self._blob_name(key))

    def exists(self, key: str) -> bool:
        return bool(self._blob(key).exists())

    def size_bytes(self, key: str) -> int:
        return int(self._blob(key).get_blob_properties().size)

    def read_bytes(self, key: str) -> bytes:
        return self._blob(key).download_blob().readall()

    def write_bytes(self, key: str, data: bytes) -> str:
        self._blob(key).upload_blob(data, overwrite=True)
        return self.uri(key)

    def write_file(self, key: str, local_path: Path) -> str:
        with Path(local_path).open("rb") as fh:
            self._blob(key).upload_blob(fh, overwrite=True, max_concurrency=4)
        return self.uri(key)

    @contextmanager
    def materialize(self, key: str) -> Iterator[Path]:
        suffix = Path(normalize_key(key)).suffix
        fd, tmp_name = tempfile.mkstemp(prefix="nwi-blob-", suffix=suffix)
        tmp_path = Path(tmp_name)
        try:
            import os

            os.close(fd)
            downloader = self._blob(key).download_blob()
            with tmp_path.open("wb") as fh:
                if hasattr(downloader, "readinto"):
                    downloader.readinto(fh)
                else:  # pragma: no cover - older SDK compatibility
                    fh.write(downloader.readall())
            yield tmp_path
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - best effort cleanup
                pass

    def delete(self, key: str) -> None:
        try:
            self._blob(key).delete_blob()
        except Exception as exc:
            # Ignore not-found on delete; propagate auth/network failures.
            if (
                type(exc).__name__ not in {"ResourceNotFoundError", "BlobNotFound"}
                and getattr(exc, "status_code", None) != 404
            ):
                raise

    def check(self) -> dict[str, Any]:
        if not self._container_client.exists():
            raise RuntimeError(
                f"Azure Blob container '{self.container}' does not exist or is not accessible"
            )
        return {
            "ok": True,
            "driver": "azure_blob",
            "container": self.container,
        }

    def list_keys(self, prefix: str = "") -> list[str]:
        normalized_prefix = normalize_key(prefix).rstrip("/") if prefix else ""
        blob_prefix = f"{self.prefix}/{normalized_prefix}" if self.prefix else normalized_prefix
        if blob_prefix and not blob_prefix.endswith("/"):
            blob_prefix += "/"
        strip = f"{self.prefix}/" if self.prefix else ""
        keys: list[str] = []
        for blob in self._container_client.list_blobs(name_starts_with=blob_prefix or None):
            name = blob.name
            if strip and name.startswith(strip):
                name = name[len(strip):]
            keys.append(name)
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> int:
        return super().delete_prefix(prefix)


def get_storage(settings: Settings) -> ObjectStorage:
    driver = (settings.storage_driver or "local").strip().lower()
    if driver in ("local", "filesystem", "fs"):
        return LocalStorage(settings.data_path)
    if driver in ("azure_blob", "azure", "blob"):
        connection_string = settings.azure_storage_connection_string
        if connection_string is not None and hasattr(connection_string, "get_secret_value"):
            connection_string = connection_string.get_secret_value()
        return AzureBlobStorage(
            container=settings.azure_storage_container,
            connection_string=connection_string,
            account_url=settings.azure_storage_account_url,
            prefix=settings.azure_storage_prefix,
        )
    raise ValueError(f"Unsupported NWI_STORAGE_DRIVER: {settings.storage_driver!r}")
