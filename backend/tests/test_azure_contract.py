from unittest.mock import MagicMock

import pytest
from azure.core.exceptions import ResourceExistsError

from musicstudio.storage import AzureBlobStorage, checksum


def adapter_with_blob(blob):
    adapter = AzureBlobStorage.__new__(AzureBlobStorage)
    adapter.container = MagicMock()
    adapter.container.get_blob_client.return_value = blob
    return adapter


def test_azure_contract_immutable_upload_and_key_validation():
    blob = MagicMock()
    adapter = adapter_with_blob(blob)
    digest = adapter.put("references/artist.png", b"fixture")
    assert digest == checksum(b"fixture")
    blob.upload_blob.assert_called_once_with(b"fixture", overwrite=False, metadata={"sha256": digest})
    with pytest.raises(ValueError):
        adapter.get("../escape")


def test_azure_contract_replayed_upload_checks_bytes():
    blob = MagicMock()
    blob.upload_blob.side_effect = ResourceExistsError("already exists")
    blob.download_blob.return_value.readall.return_value = b"original"
    adapter = adapter_with_blob(blob)
    assert adapter.put("media/original.txt", b"original") == checksum(b"original")
    with pytest.raises(FileExistsError):
        adapter.put("media/original.txt", b"conflict")
