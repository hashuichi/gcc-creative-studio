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
"""Creates small previews for media stored before previews were optimised.

Older uploads have no preview at all (gallery cards downloaded the full-size
PNG), and older generated media have full-size PNG previews. This service
rebuilds them in the current format (WebP for images, small JPEG frames for
videos) and adds the browser cache header to the original files.

Work is done in small batches so each call fits in one HTTP request. Callers
pass back the returned cursor until `done` is true; items that fail are
skipped (logged) rather than retried, so a run always finishes.
"""

import asyncio
import logging
import os
import tempfile

from fastapi import Depends
from pydantic import Field
from sqlalchemy import func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.common.base_dto import BaseDto
from src.common.media_utils import (
    IMAGE_THUMBNAIL_EXTENSION,
    VIDEO_THUMBNAIL_EXTENSION,
    VIDEO_THUMBNAIL_MIME_TYPE,
    create_image_thumbnail,
    generate_thumbnail,
)
from src.common.schema.media_item_model import JobStatusEnum, MediaItem
from src.common.storage_service import GcsService
from src.database import get_db
from src.source_assets.schema.source_asset_model import SourceAsset

logger = logging.getLogger(__name__)

# Items handled per call. Each needs a download of the original, and requests
# from the app pass through Firebase Hosting, which cuts them off at 60 s, so
# keep batches small.
DEFAULT_BATCH_SIZE = 8
MAX_BATCH_SIZE = 25
_MAX_PARALLEL = 6


class BackfillCursor(BaseDto):
    """Where the next batch should resume (highest id handled so far)."""

    source_asset_id: int = 0
    media_item_id: int = 0


class BackfillBatchResult(BaseDto):
    """Outcome of one batch."""

    processed: int = 0
    failed: int = 0
    done: bool = False
    remaining: int = Field(
        0, description="Items still to check after this batch."
    )
    cursor: BackfillCursor = Field(default_factory=BackfillCursor)


def _needs_new_preview(thumbnail_column, wanted_extension: str):
    """SQL condition: no preview, or not in the current preview format."""
    return or_(
        thumbnail_column.is_(None),
        not_(thumbnail_column.like(f"%{wanted_extension}")),
    )


def _media_needs_new_preview(wanted_extension: str):
    joined = func.array_to_string(MediaItem.thumbnail_uris, ",")
    return or_(
        MediaItem.thumbnail_uris.is_(None),
        func.cardinality(MediaItem.thumbnail_uris) == 0,
        not_(joined.like(f"%{wanted_extension}")),
    )


def _mime(value) -> str:
    """Mime type as text, whether stored as a plain string or a str Enum."""
    return str(getattr(value, "value", value) or "")


class ThumbnailBackfillService:
    """Rebuilds previews for existing source assets and media items."""

    def __init__(
        self,
        db: AsyncSession = Depends(get_db),
        gcs_service: GcsService = Depends(),
    ):
        self.db = db
        self.gcs = gcs_service
        self._semaphore = asyncio.Semaphore(_MAX_PARALLEL)

    # --- Queries ---------------------------------------------------------------

    def _source_asset_filter(self):
        is_image = SourceAsset.mime_type.like("image/%")
        is_video = SourceAsset.mime_type.like("video/%")
        return (
            SourceAsset.deleted_at.is_(None),
            SourceAsset.gcs_uri.like("gs://%"),
            or_(
                is_image
                & _needs_new_preview(
                    SourceAsset.thumbnail_gcs_uri, IMAGE_THUMBNAIL_EXTENSION
                ),
                is_video
                & _needs_new_preview(
                    SourceAsset.thumbnail_gcs_uri, VIDEO_THUMBNAIL_EXTENSION
                ),
            ),
        )

    def _media_item_filter(self):
        is_image = MediaItem.mime_type.like("image/%")
        is_video = MediaItem.mime_type.like("video/%")
        return (
            MediaItem.deleted_at.is_(None),
            MediaItem.status == JobStatusEnum.COMPLETED.value,
            func.cardinality(MediaItem.gcs_uris) > 0,
            or_(
                is_image & _media_needs_new_preview(IMAGE_THUMBNAIL_EXTENSION),
                is_video & _media_needs_new_preview(VIDEO_THUMBNAIL_EXTENSION),
            ),
        )

    async def _count_remaining(self, cursor: BackfillCursor) -> int:
        assets = await self.db.scalar(
            select(func.count())
            .select_from(SourceAsset)
            .where(SourceAsset.id > cursor.source_asset_id)
            .where(*self._source_asset_filter())
        )
        media = await self.db.scalar(
            select(func.count())
            .select_from(MediaItem)
            .where(MediaItem.id > cursor.media_item_id)
            .where(*self._media_item_filter())
        )
        return int(assets or 0) + int(media or 0)

    # --- Preview builders (blocking; run in threads) ----------------------------

    def _image_preview(self, gcs_uri: str) -> str | None:
        image_bytes = self.gcs.download_bytes_from_gcs(gcs_uri)
        if not image_bytes:
            return None
        return create_image_thumbnail(self.gcs, image_bytes, gcs_uri)

    def _video_preview(self, gcs_uri: str, blob_name: str) -> str | None:
        video_bytes = self.gcs.download_bytes_from_gcs(gcs_uri)
        if not video_bytes:
            return None
        with tempfile.TemporaryDirectory() as tmp:
            local_video = os.path.join(tmp, "video.mp4")
            with open(local_video, "wb") as f:
                f.write(video_bytes)
            frame = generate_thumbnail(local_video)
            if not frame:
                return None
            return self.gcs.upload_file_to_gcs(
                local_path=frame,
                destination_blob_name=blob_name,
                mime_type=VIDEO_THUMBNAIL_MIME_TYPE,
            )

    def _add_cache_headers(self, gcs_uris: list[str]) -> None:
        for uri in gcs_uris:
            if uri:
                self.gcs.set_cache_control(uri)

    # --- Per-item work -----------------------------------------------------------

    async def _process_source_asset(self, asset: SourceAsset) -> bool:
        async with self._semaphore:
            mime = _mime(asset.mime_type)
            if mime.startswith("image/"):
                # The pre-upscale original is smaller and looks the same at 512px.
                source = asset.original_gcs_uri or asset.gcs_uri
                preview = await asyncio.to_thread(self._image_preview, source)
            else:
                preview = await asyncio.to_thread(
                    self._video_preview,
                    asset.gcs_uri,
                    f"thumbnails/source_assets/{asset.id}{VIDEO_THUMBNAIL_EXTENSION}",
                )
            if not preview:
                logger.warning(
                    "No preview created for source asset %s", asset.id
                )
                return False
            await asyncio.to_thread(
                self._add_cache_headers,
                [asset.gcs_uri, asset.original_gcs_uri, preview],
            )
            asset.thumbnail_gcs_uri = preview
            return True

    async def _process_media_item(self, item: MediaItem) -> bool:
        async with self._semaphore:
            is_image = _mime(item.mime_type).startswith("image/")
            previews: list[str] = []
            for index, uri in enumerate(item.gcs_uris or []):
                if not uri or not uri.startswith("gs://"):
                    return False
                if is_image:
                    preview = await asyncio.to_thread(self._image_preview, uri)
                else:
                    preview = await asyncio.to_thread(
                        self._video_preview,
                        uri,
                        f"thumbnails/media_items/{item.id}_{index}{VIDEO_THUMBNAIL_EXTENSION}",
                    )
                if not preview:
                    logger.warning(
                        "No preview created for media item %s", item.id
                    )
                    return False
                previews.append(preview)
            await asyncio.to_thread(
                self._add_cache_headers,
                [
                    *(item.gcs_uris or []),
                    *(item.original_gcs_uris or []),
                    *previews,
                ],
            )
            item.thumbnail_uris = previews
            return True

    # --- Public API -------------------------------------------------------------

    async def run_batch(
        self,
        cursor: BackfillCursor | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> BackfillBatchResult:
        """Rebuilds previews for up to `batch_size` items after `cursor`."""
        cursor = (cursor or BackfillCursor()).model_copy()
        batch_size = max(1, min(batch_size, MAX_BATCH_SIZE))

        assets = list(
            (
                await self.db.scalars(
                    select(SourceAsset)
                    .where(SourceAsset.id > cursor.source_asset_id)
                    .where(*self._source_asset_filter())
                    .order_by(SourceAsset.id)
                    .limit(batch_size)
                )
            ).all()
        )
        media_items: list[MediaItem] = []
        if len(assets) < batch_size:
            media_items = list(
                (
                    await self.db.scalars(
                        select(MediaItem)
                        .where(MediaItem.id > cursor.media_item_id)
                        .where(*self._media_item_filter())
                        .order_by(MediaItem.id)
                        .limit(batch_size - len(assets))
                    )
                ).all()
            )

        results = await asyncio.gather(
            *(self._process_source_asset(a) for a in assets),
            *(self._process_media_item(m) for m in media_items),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                logger.error("Preview backfill error: %s", result)
        await self.db.commit()

        if assets:
            cursor.source_asset_id = assets[-1].id
        if media_items:
            cursor.media_item_id = media_items[-1].id
        processed = sum(1 for r in results if r is True)
        remaining = await self._count_remaining(cursor)
        return BackfillBatchResult(
            processed=processed,
            failed=len(results) - processed,
            done=remaining == 0,
            remaining=remaining,
            cursor=cursor,
        )
