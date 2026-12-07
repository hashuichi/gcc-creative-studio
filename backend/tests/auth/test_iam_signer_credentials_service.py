# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Tests for IamSignerCredentials."""

import asyncio
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from src.auth.iam_signer_credentials_service import IamSignerCredentials

MODULE = "src.auth.iam_signer_credentials_service"


@pytest.fixture(name="signer")
def fixture_signer(monkeypatch):
    """A signer with fake API clients and an empty URL cache."""
    monkeypatch.setenv(
        "SIGNING_SA_EMAIL", "signer@example.iam.gserviceaccount.com"
    )
    monkeypatch.setattr(IamSignerCredentials, "_url_cache", {})
    monkeypatch.setattr(IamSignerCredentials, "_shared_iam_client", None)
    monkeypatch.setattr(IamSignerCredentials, "_shared_storage_client", None)
    with (
        patch(f"{MODULE}.iam_credentials_v1.IAMCredentialsClient") as iam_cls,
        patch(f"{MODULE}.storage.Client") as storage_cls,
    ):
        blob = storage_cls.return_value.bucket.return_value.blob.return_value
        blob.generate_signed_url.side_effect = (
            lambda **kwargs: f"https://signed.example/{time.monotonic_ns()}"
        )
        yield IamSignerCredentials(), iam_cls, storage_cls, blob


def test_clients_are_created_once_per_process(signer):
    _, iam_cls, storage_cls, _ = signer

    second = IamSignerCredentials()
    second.generate_presigned_url("gs://bucket/a.png")
    IamSignerCredentials().generate_presigned_url("gs://bucket/b.png")

    assert iam_cls.call_count == 1
    assert storage_cls.call_count == 1


def test_generate_presigned_url_is_cached(signer):
    credentials, _, _, blob = signer

    first = credentials.generate_presigned_url("gs://bucket/a.png")
    second = IamSignerCredentials().generate_presigned_url("gs://bucket/a.png")

    assert first == second
    blob.generate_signed_url.assert_called_once()


def test_generate_presigned_url_passes_through_non_gcs_values(signer):
    credentials, _, _, blob = signer

    assert credentials.generate_presigned_url(None) == ""
    assert credentials.generate_presigned_url("https://x/y.png") == (
        "https://x/y.png"
    )
    blob.generate_signed_url.assert_not_called()


@pytest.mark.anyio
async def test_generate_presigned_url_async_signs_in_parallel(signer):
    credentials, _, _, blob = signer
    in_flight = 0
    peak = 0
    lock = threading.Lock()

    def slow_sign(**kwargs):
        nonlocal in_flight, peak
        with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        time.sleep(0.05)
        with lock:
            in_flight -= 1
        return "https://signed.example/x"

    blob.generate_signed_url.side_effect = slow_sign

    urls = await asyncio.gather(
        *(
            credentials.generate_presigned_url_async(f"gs://bucket/{i}.png")
            for i in range(40)
        )
    )

    assert len(urls) == 40
    # Far more than asyncio's default pool (6 threads on a 2-CPU instance).
    assert peak > 16


@pytest.mark.anyio
async def test_generate_presigned_url_async_uses_cache_without_threads(signer):
    credentials, _, _, blob = signer
    url = credentials.generate_presigned_url("gs://bucket/a.png")

    with patch.object(
        IamSignerCredentials, "_signing_executor", MagicMock()
    ) as executor:
        assert (
            await credentials.generate_presigned_url_async("gs://bucket/a.png")
            == url
        )
        executor.submit.assert_not_called()
    blob.generate_signed_url.assert_called_once()
