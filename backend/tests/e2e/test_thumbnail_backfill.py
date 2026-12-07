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
"""Preview backfill against a real database (storage is mocked)."""

import datetime
import os
from unittest.mock import patch

import pytest
from sqlalchemy import select

from src.admin.thumbnail_backfill_service import (
    BackfillCursor,
    ThumbnailBackfillService,
)
from src.common.schema.media_item_model import MediaItem
from src.common.storage_service import GcsService
from src.database import async_session_local
from src.source_assets.schema.source_asset_model import SourceAsset
from src.workspaces.schema.workspace_model import Workspace

pytestmark = pytest.mark.anyio

BUCKET = "gs://test-bucket"


def _fake_video_frame(video_path):
    frame = os.path.join(os.path.dirname(video_path), "frame.jpg")
    with open(frame, "wb") as f:
        f.write(b"jpeg")
    return frame


async def _run_to_completion(service, session):
    cursor, batches, totals = BackfillCursor(), 0, {"processed": 0, "failed": 0}
    while True:
        result = await service.run_batch(cursor, batch_size=2)
        batches += 1
        totals["processed"] += result.processed
        totals["failed"] += result.failed
        cursor = result.cursor
        if result.done:
            return totals, batches
        assert batches < 20, "backfill did not finish"


async def test_backfill_rebuilds_old_previews(e2e_test_workspace):
    async with async_session_local() as session:
        workspace = await session.get(Workspace, e2e_test_workspace)
        user_id = workspace.owner_id

        def media(**kwargs):
            defaults = dict(
                workspace_id=e2e_test_workspace,
                user_email="e2e@example.com",
                model="test-model",
                aspect_ratio="1:1",
                status="completed",
                mime_type="image/png",
            )
            return MediaItem(**{**defaults, **kwargs})

        rows = {
            # Uploaded image with no preview: gets a WebP preview.
            "upload": SourceAsset(
                workspace_id=e2e_test_workspace,
                user_id=user_id,
                mime_type="image/png",
                gcs_uri=f"{BUCKET}/source_assets/1/upscaled.png",
                original_gcs_uri=f"{BUCKET}/source_assets/1/originals/abc.png",
            ),
            # Uploaded video with a full-size PNG frame: gets a small JPEG.
            "upload_video": SourceAsset(
                workspace_id=e2e_test_workspace,
                user_id=user_id,
                mime_type="video/mp4",
                gcs_uri=f"{BUCKET}/source_assets/1/clip.mp4",
                thumbnail_gcs_uri=f"{BUCKET}/source_assets/1/thumbnail.png",
            ),
            # Generated images with old PNG previews.
            "generated": media(
                gcs_uris=[f"{BUCKET}/images/a.png", f"{BUCKET}/images/b.png"],
                thumbnail_uris=[
                    f"{BUCKET}/images/a_thumbnail.png",
                    f"{BUCKET}/images/b_thumbnail.png",
                ],
            ),
            # Already current, failed, or deleted: left alone.
            "current": media(
                gcs_uris=[f"{BUCKET}/images/c.png"],
                thumbnail_uris=[f"{BUCKET}/images/c_thumbnail.webp"],
            ),
            "failed_job": media(status="failed", gcs_uris=[f"{BUCKET}/x.png"]),
            "deleted": media(
                gcs_uris=[f"{BUCKET}/images/d.png"],
                deleted_at=datetime.datetime.now(datetime.timezone.utc),
            ),
            # Original is missing from storage: counted as failed, skipped.
            "missing": media(gcs_uris=[f"{BUCKET}/images/missing.png"]),
        }
        session.add_all(rows.values())
        await session.commit()
        ids = {name: row.id for name, row in rows.items()}

    real_download = GcsService.download_bytes_from_gcs

    def download(self, gcs_uri):
        if gcs_uri.endswith("missing.png"):
            return None
        return real_download(self, gcs_uri)

    cache_headers = []
    with (
        patch.object(GcsService, "download_bytes_from_gcs", download),
        patch.object(
            GcsService,
            "set_cache_control",
            lambda self, uri, *a: cache_headers.append(uri) or True,
        ),
        patch(
            "src.admin.thumbnail_backfill_service.generate_thumbnail",
            _fake_video_frame,
        ),
    ):
        async with async_session_local() as session:
            service = ThumbnailBackfillService(
                db=session, gcs_service=GcsService()
            )
            totals, batches = await _run_to_completion(service, session)

    out = f"gs://{GcsService().bucket_name}"  # where previews are uploaded

    # Earlier e2e tests may leave rows behind, so check ours specifically.
    assert totals["processed"] >= 3
    assert totals["failed"] >= 1
    assert batches >= 2  # batch_size=2 forces several rounds

    async with async_session_local() as session:
        upload = await session.get(SourceAsset, ids["upload"])
        assert upload.thumbnail_gcs_uri == (
            f"{out}/source_assets/1/originals/abc_thumbnail.webp"
        )
        video = await session.get(SourceAsset, ids["upload_video"])
        assert video.thumbnail_gcs_uri == (
            f"{out}/thumbnails/source_assets/{ids['upload_video']}.jpg"
        )
        generated = await session.get(MediaItem, ids["generated"])
        assert generated.thumbnail_uris == [
            f"{out}/images/a_thumbnail.webp",
            f"{out}/images/b_thumbnail.webp",
        ]
        current = await session.get(MediaItem, ids["current"])
        assert current.thumbnail_uris == [f"{BUCKET}/images/c_thumbnail.webp"]
        missing = await session.get(MediaItem, ids["missing"])
        assert missing.thumbnail_uris in ([], None)

        # Originals and new previews got the browser cache header.
        assert f"{BUCKET}/images/a.png" in cache_headers
        assert f"{BUCKET}/source_assets/1/upscaled.png" in cache_headers

        # A second run finds nothing left among our rows except the one that
        # cannot be fixed, which is reported but does not block completion.
        service = ThumbnailBackfillService(db=session, gcs_service=GcsService())
        remaining_ids = {
            row.id
            for row in (
                await session.scalars(
                    select(MediaItem).where(*service._media_item_filter())
                )
            ).all()
        }
        assert ids["generated"] not in remaining_ids
        assert ids["current"] not in remaining_ids
        assert ids["missing"] in remaining_ids
