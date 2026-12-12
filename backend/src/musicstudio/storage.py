"""Provider-independent logical keys; immutable writes and SHA-256 verification."""

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Protocol

from musicstudio.config import settings


def validate_key(key: str) -> str:
    if len(key) > 500 or not re.fullmatch(r"[a-zA-Z0-9_/-]+(?:\.[a-zA-Z0-9]+)?", key):
        raise ValueError("Invalid logical media key")
    if key.startswith("/") or any(p in {"", ".", ".."} for p in key.split("/")):
        raise ValueError("Unsafe logical media key")
    return key


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        path = (self.root / validate_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Media path escapes storage root")
        return path

    def put(self, key: str, data: bytes) -> str:
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if checksum(target.read_bytes()) != checksum(data):
                raise FileExistsError("Immutable asset already exists with different bytes")
            return checksum(data)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4()}.tmp")
        try:
            with temporary.open("xb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            try:
                os.link(temporary, target)  # publish atomically, without overwriting another writer
            except FileExistsError:
                if checksum(target.read_bytes()) != checksum(data):
                    raise FileExistsError("Conflicting immutable asset") from None
        finally:
            temporary.unlink(missing_ok=True)
        return checksum(data)

    def get(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)


class AzureBlobStorage:
    """Real Azure SDK adapter. Uses managed identity unless a connection string is supplied.

    Container provisioning is an administrator responsibility; blobs remain private.
    """

    def __init__(self):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        config = settings()
        from musicstudio.providers import provider_config

        blob_config = provider_config().services.azure_blob
        connection_string = blob_config.connection_string.get_secret_value() or config.azure_connection_string
        account_url = blob_config.account_url or config.azure_account_url
        if connection_string:
            service = BlobServiceClient.from_connection_string(connection_string)
        elif account_url:
            service = BlobServiceClient(account_url, credential=DefaultAzureCredential())
        else:
            raise ValueError("Configure Azure account URL or connection string")
        self.container = service.get_container_client(
            blob_config.container
            if blob_config.account_url or blob_config.connection_string.get_secret_value()
            else config.azure_container
        )

    def put(self, key: str, data: bytes) -> str:
        from azure.core.exceptions import ResourceExistsError

        blob = self.container.get_blob_client(validate_key(key))
        try:
            blob.upload_blob(data, overwrite=False, metadata={"sha256": checksum(data)})
        except ResourceExistsError:
            if checksum(blob.download_blob().readall()) != checksum(data):
                raise FileExistsError("Conflicting immutable Azure asset") from None
        return checksum(data)

    def get(self, key: str) -> bytes:
        return self.container.get_blob_client(validate_key(key)).download_blob().readall()

    def delete(self, key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.container.get_blob_client(validate_key(key)).delete_blob()
        except ResourceNotFoundError:
            pass


def storage() -> Storage:
    return (
        AzureBlobStorage() if settings().storage_backend == "azure" else LocalStorage(settings().media_root)
    )


# Streaming file operations keep high-resolution originals out of process memory.
def file_checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def put_file(key: str, path: Path) -> str:
    import shutil

    adapter = storage()
    digest = file_checksum(path)
    if isinstance(adapter, LocalStorage):
        target = adapter.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name("." + uuid.uuid4().hex + ".tmp")
        try:
            shutil.copyfile(path, temporary)
            try:
                os.link(temporary, target)
            except FileExistsError:
                if file_checksum(target) != digest:
                    raise FileExistsError("Conflicting immutable media") from None
        finally:
            temporary.unlink(missing_ok=True)
    elif isinstance(adapter, AzureBlobStorage):
        from azure.core.exceptions import ResourceExistsError

        blob = adapter.container.get_blob_client(validate_key(key))
        try:
            with path.open("rb") as source:
                blob.upload_blob(source, overwrite=False, metadata={"sha256": digest})
        except ResourceExistsError:
            if blob.get_blob_properties().metadata.get("sha256") != digest:
                raise FileExistsError("Conflicting immutable media") from None
    else:
        adapter.put(key, path.read_bytes())
    return digest


def get_file(key: str, destination: Path):
    import shutil

    adapter = storage()
    if isinstance(adapter, LocalStorage):
        shutil.copyfile(adapter.path(key), destination)
    elif isinstance(adapter, AzureBlobStorage):
        with destination.open("wb") as output:
            for chunk in adapter.container.get_blob_client(validate_key(key)).download_blob().chunks():
                output.write(chunk)
    else:
        destination.write_bytes(adapter.get(key))


def discard_finish_checkpoint(key, workspace_id, export_id):
    """Delete only internal scratch objects after canonical final assets commit."""
    prefix = f"workspaces/{workspace_id}/finishing/{export_id}/checkpoints/"
    if not validate_key(key).startswith(prefix):
        raise ValueError("Checkpoint cleanup is outside this export")
    adapter = storage()
    if isinstance(adapter, LocalStorage):
        adapter.path(key).unlink(missing_ok=True)
    elif isinstance(adapter, AzureBlobStorage):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            adapter.container.get_blob_client(key).delete_blob()
        except ResourceNotFoundError:
            pass
