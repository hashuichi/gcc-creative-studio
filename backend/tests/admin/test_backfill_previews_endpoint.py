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
"""Tests for POST /api/admin/backfill-previews."""

import pytest
from fastapi.testclient import TestClient

from main import app
from src.auth.auth_guard import get_current_user
from src.admin.thumbnail_backfill_service import (
    BackfillBatchResult,
    BackfillCursor,
    ThumbnailBackfillService,
)


class _FakeBackfill:
    def __init__(self):
        self.calls = []

    async def run_batch(self, cursor, batch_size):
        self.calls.append((cursor, batch_size))
        return BackfillBatchResult(
            processed=3,
            failed=1,
            done=False,
            remaining=7,
            cursor=BackfillCursor(source_asset_id=5, media_item_id=9),
        )


@pytest.fixture(name="fake_backfill")
def fixture_fake_backfill():
    fake = _FakeBackfill()
    app.dependency_overrides[ThumbnailBackfillService] = lambda: fake
    yield fake
    app.dependency_overrides.pop(ThumbnailBackfillService, None)


def _client_as(user):
    """A client that skips the app lifespan (no DB migrations or pools)."""
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


@pytest.fixture(name="admin_api")
def fixture_admin_api(mock_admin):
    yield _client_as(mock_admin)
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(name="user_api")
def fixture_user_api(mock_user):
    yield _client_as(mock_user)
    app.dependency_overrides.pop(get_current_user, None)


def test_admin_runs_a_batch_with_camel_case_cursor(admin_api, fake_backfill):
    response = admin_api.post(
        "/api/admin/backfill-previews",
        json={
            "cursor": {"sourceAssetId": 2, "mediaItemId": 4},
            "batchSize": 10,
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "processed": 3,
        "failed": 1,
        "done": False,
        "remaining": 7,
        "cursor": {"sourceAssetId": 5, "mediaItemId": 9},
    }
    cursor, batch_size = fake_backfill.calls[0]
    assert (cursor.source_asset_id, cursor.media_item_id, batch_size) == (
        2,
        4,
        10,
    )


def test_first_batch_needs_no_cursor(admin_api, fake_backfill):
    response = admin_api.post("/api/admin/backfill-previews", json={})

    assert response.status_code == 200
    assert fake_backfill.calls[0][0] is None


def test_regular_user_is_forbidden(user_api, fake_backfill):
    response = user_api.post("/api/admin/backfill-previews", json={})

    assert response.status_code == 403
    assert not fake_backfill.calls
