"""Storage portability tests: local driver, Azure Blob driver (fake client) and
optional Azurite integration when credentials are available."""

from __future__ import annotations

import io
import os
import uuid
from pathlib import Path
from typing import Any

import pytest

from nwi_core.config import Settings
from nwi_core.storage import (
    AzureBlobStorage,
    LocalStorage,
    get_storage,
    normalize_key,
)


def _exercise_contract(storage, tmp_path: Path) -> None:  # noqa: ANN001
    assert storage.check()["ok"] is True
    assert storage.exists("a/b.txt") is False
    uri = storage.write_bytes("a/b.txt", b"hello")
    assert uri == "a/b.txt"
    assert storage.exists("a/b.txt") is True
    assert storage.size_bytes("a/b.txt") == 5
    assert storage.read_bytes("a/b.txt") == b"hello"

    local_file = tmp_path / "upload.bin"
    local_file.write_bytes(b"uploaded-file")
    storage.write_file("a/c.bin", local_file)
    assert storage.read_bytes("a/c.bin") == b"uploaded-file"

    with storage.materialize("a/c.bin") as materialized:
        assert Path(materialized).read_bytes() == b"uploaded-file"
        materialized_path = Path(materialized)
    if storage.__class__.__name__ == "AzureBlobStorage":
        assert not materialized_path.exists(), "remote materialize must clean temp files"

    assert storage.list_keys("a") == ["a/b.txt", "a/c.bin"]
    assert storage.list_keys() == ["a/b.txt", "a/c.bin"]

    storage.write_json("json/x.json", {"ok": True})
    assert storage.read_json("json/x.json") == {"ok": True}
    assert storage.read_text("json/x.json").startswith("{")

    assert storage.delete_prefix("a") == 2
    assert storage.list_keys("a") == []
    assert storage.delete_prefix("a") == 0

    storage.write_bytes("keep/one.txt", b"1")
    storage.write_bytes("keep/two.txt", b"2")
    storage.delete("keep/one.txt")
    storage.delete("keep/missing.txt")  # idempotent
    assert storage.list_keys("keep") == ["keep/two.txt"]


def test_normalize_key_rejects_traversal_and_absolute() -> None:
    assert normalize_key("/a//b\\c.txt") == "a/b/c.txt"
    for bad in ("", "..", "a/../b", "C:/windows", "./a"):
        with pytest.raises(ValueError):
            normalize_key(bad)


def test_local_storage_contract_and_check(tmp_path: Path) -> None:
    root = tmp_path / "store"
    storage = LocalStorage(root)
    _exercise_contract(storage, tmp_path)
    assert storage.check()["driver"] == "local"
    # A direct local path is yielded (no copy) for local development.
    storage.write_bytes("direct/x.txt", b"abc")
    with storage.materialize("direct/x.txt") as path:
        assert Path(path) == storage.path("direct/x.txt")
    import shutil

    shutil.rmtree(root)
    with pytest.raises(RuntimeError):
        storage.check()


class _FakeDownload:
    def __init__(self, data: bytes):
        self._data = data

    def readall(self) -> bytes:
        return self._data


class _FakeBlobClient:
    def __init__(self, container: "_FakeContainerClient", name: str):
        self.container = container
        self.name = name

    def upload_blob(self, data: Any, overwrite: bool = False, max_concurrency: int | None = None) -> None:
        if not overwrite and self.name in self.container.blobs:
            raise RuntimeError("BlobAlreadyExists")
        if hasattr(data, "read"):
            payload = data.read()
        else:
            payload = bytes(data)
        self.container.blobs[self.name] = payload

    def download_blob(self) -> _FakeDownload:
        if self.name not in self.container.blobs:
            raise FileNotFoundError(self.name)
        return _FakeDownload(self.container.blobs[self.name])

    def download_to_filename(self, filename: str) -> None:
        if self.name not in self.container.blobs:
            raise FileNotFoundError(self.name)
        Path(filename).write_bytes(self.container.blobs[self.name])

    def exists(self) -> bool:
        return self.name in self.container.blobs

    def get_blob_properties(self):  # noqa: ANN201
        if self.name not in self.container.blobs:
            raise FileNotFoundError(self.name)
        return type("Props", (), {"size": len(self.container.blobs[self.name])})()

    def delete_blob(self) -> None:
        if self.name not in self.container.blobs:
            err = type("ResourceNotFoundError", (Exception,), {"status_code": 404})()
            raise err
        del self.container.blobs[self.name]


class _FakeContainerClient:
    def __init__(self, name: str):
        self.name = name
        self.blobs: dict[str, bytes] = {}
        self.created = False

    def exists(self) -> bool:
        return self.created

    def create_container(self) -> None:
        self.created = True

    def get_blob_client(self, name: str) -> _FakeBlobClient:
        return _FakeBlobClient(self, name)

    def list_blobs(self, name_starts_with: str | None = None):  # noqa: ANN201
        for name in sorted(self.blobs):
            if name_starts_with is None or name.startswith(name_starts_with):
                yield type("Blob", (), {"name": name})()


class _FakeServiceClient:
    def __init__(self):
        self.containers: dict[str, _FakeContainerClient] = {}

    def get_container_client(self, name: str) -> _FakeContainerClient:
        return self.containers.setdefault(name, _FakeContainerClient(name))


def test_azure_blob_storage_contract_with_fake_client(tmp_path: Path) -> None:
    service = _FakeServiceClient()
    storage = AzureBlobStorage(
        container="nwi-test", prefix="dev", service_client=service
    )
    assert storage.check()["container"] == "nwi-test"
    _exercise_contract(storage, tmp_path)
    # Prefix is applied to physical blob names but hidden from logical keys.
    physical = sorted(service.containers["nwi-test"].blobs)
    assert physical == ["dev/json/x.json", "dev/keep/two.txt"]
    assert storage.list_keys() == ["json/x.json", "keep/two.txt"]
    # Remaining blobs were written with the prefix; delete them via logical keys.
    assert storage.delete_prefix("json") == 1
    assert storage.delete_prefix("keep") == 1


def test_get_storage_selects_local_and_azure_driver(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(data_dir=tmp_path / "data", storage_driver="local")
    assert isinstance(get_storage(settings), LocalStorage)

    bad = Settings(data_dir=tmp_path / "data", storage_driver="ftp")
    with pytest.raises(ValueError, match="Unsupported NWI_STORAGE_DRIVER"):
        get_storage(bad)

    captured: dict[str, Any] = {}

    class _FakeAzure:
        def __init__(self, **kwargs: Any):
            captured.update(kwargs)

    import nwi_core.storage as storage_module

    monkeypatch.setattr(storage_module, "AzureBlobStorage", _FakeAzure)
    azure_settings = Settings(
        data_dir=tmp_path / "data",
        storage_driver="azure_blob",
        azure_storage_connection_string="UseDevelopmentStorage=true",
        azure_storage_container="nwi-data",
        azure_storage_prefix="ci",
    )
    get_storage(azure_settings)
    assert captured == {
        "container": "nwi-data",
        "connection_string": "UseDevelopmentStorage=true",
        "account_url": None,
        "prefix": "ci",
    }


def test_azure_blob_storage_requires_credentials() -> None:
    with pytest.raises(ValueError, match="requires NWI_AZURE_STORAGE_CONNECTION_STRING"):
        AzureBlobStorage(container="nwi", service_client=None)


@pytest.mark.skipif(
    not os.environ.get("NWI_TEST_AZURE_STORAGE_CONNECTION_STRING"),
    reason="NWI_TEST_AZURE_STORAGE_CONNECTION_STRING not set (Azurite integration)",
)
def test_azure_blob_storage_against_azurite(tmp_path: Path) -> None:
    connection_string = os.environ["NWI_TEST_AZURE_STORAGE_CONNECTION_STRING"]
    container = f"nwi-test-{uuid.uuid4().hex[:12]}"
    storage = AzureBlobStorage(
        container=container,
        connection_string=connection_string,
        prefix="pytest",
    )
    try:
        _exercise_contract(storage, tmp_path)
    finally:
        try:
            storage._container_client.delete_container()
        except Exception:
            pass
