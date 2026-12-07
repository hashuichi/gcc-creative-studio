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
"""Tests for Media Utils."""


import io
import shutil
import subprocess
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image as PILImage

from src.common.media_utils import (
    concatenate_videos,
    extract_youtube_video_id,
    format_api_error_message,
    THUMBNAIL_MAX_SIZE,
    create_image_thumbnail,
    generate_image_thumbnail_bytes,
    generate_image_thumbnail_from_gcs,
    thumbnail_blob_name,
    generate_thumbnail,
    get_video_dimensions,
    get_youtube_aspect_ratio,
)


def _image_bytes(size, mode="RGB", fmt="PNG", color=(200, 100, 50)):
    output = io.BytesIO()
    PILImage.new(mode, size, color).save(output, format=fmt)
    return output.getvalue()


def test_generate_image_thumbnail_bytes_is_small_webp():
    big_png = _image_bytes((2048, 1024))

    res = generate_image_thumbnail_bytes(big_png, "image/png")

    with PILImage.open(io.BytesIO(res)) as thumb:
        assert thumb.format == "WEBP"
        # Fits the box and keeps the 2:1 aspect ratio.
        assert thumb.size == (THUMBNAIL_MAX_SIZE, THUMBNAIL_MAX_SIZE // 2)
    assert len(res) < len(big_png)


def test_generate_image_thumbnail_bytes_keeps_transparency():
    logo = _image_bytes((800, 800), mode="RGBA", color=(255, 0, 0, 0))

    res = generate_image_thumbnail_bytes(logo)

    with PILImage.open(io.BytesIO(res)) as thumb:
        assert thumb.mode == "RGBA"
        assert thumb.getpixel((10, 10))[3] == 0


def test_generate_image_thumbnail_bytes_does_not_enlarge():
    res = generate_image_thumbnail_bytes(_image_bytes((100, 80), fmt="JPEG"))

    with PILImage.open(io.BytesIO(res)) as thumb:
        assert thumb.size == (100, 80)


def test_generate_image_thumbnail_bytes_applies_exif_rotation():
    img = PILImage.new("RGB", (600, 300), (10, 20, 30))
    exif = img.getexif()
    exif[0x0112] = 6  # Orientation: rotate 90 degrees clockwise
    output = io.BytesIO()
    img.save(output, format="JPEG", exif=exif)

    res = generate_image_thumbnail_bytes(output.getvalue())

    with PILImage.open(io.BytesIO(res)) as thumb:
        assert thumb.size == (256, THUMBNAIL_MAX_SIZE)  # portrait now


def test_thumbnail_blob_name():
    assert (
        thumbnail_blob_name("gs://bucket/a/b/image.png")
        == "a/b/image_thumbnail.webp"
    )
    assert thumbnail_blob_name("gs://bucket/image.jpg") == (
        "image_thumbnail.webp"
    )
    assert thumbnail_blob_name("https://example.com/x.png") is None
    assert thumbnail_blob_name("gs://bucket") is None


def test_create_image_thumbnail_uploads_webp_beside_source():
    mock_gcs = MagicMock()
    mock_gcs.upload_bytes_to_gcs.return_value = (
        "gs://bucket/a/img_thumbnail.webp"
    )

    res = create_image_thumbnail(
        mock_gcs, _image_bytes((1000, 1000)), "gs://bucket/a/img.png"
    )

    assert res == "gs://bucket/a/img_thumbnail.webp"
    thumb_bytes, blob_name, mime = mock_gcs.upload_bytes_to_gcs.call_args.args
    assert (blob_name, mime) == ("a/img_thumbnail.webp", "image/webp")
    with PILImage.open(io.BytesIO(thumb_bytes)) as thumb:
        assert thumb.format == "WEBP"


def test_create_image_thumbnail_invalid_image():
    mock_gcs = MagicMock()
    assert (
        create_image_thumbnail(mock_gcs, b"not an image", "gs://b/x.png")
        is None
    )
    mock_gcs.upload_bytes_to_gcs.assert_not_called()


def test_generate_image_thumbnail_bytes_error():
    with patch("src.common.media_utils.PILImage.open") as mock_open:
        mock_open.side_effect = Exception("Pillow Error")
        res = generate_image_thumbnail_bytes(b"fakebytes", "image/png")
        assert res is None


def test_generate_image_thumbnail_from_gcs_success():
    mock_gcs = MagicMock()
    mock_gcs.download_bytes_from_gcs.return_value = b"fakeimage"
    mock_gcs.upload_bytes_to_gcs.return_value = (
        "gs://bucket/image_thumbnail.webp"
    )

    with patch(
        "src.common.media_utils.generate_image_thumbnail_bytes",
    ) as mock_gen_bytes:
        mock_gen_bytes.return_value = b"fakethumb"

        res = generate_image_thumbnail_from_gcs(
            mock_gcs,
            "gs://bucket/image.png",
            "image/png",
        )

        assert res == "gs://bucket/image_thumbnail.webp"
        mock_gcs.upload_bytes_to_gcs.assert_called_once_with(
            b"fakethumb",
            "image_thumbnail.webp",
            "image/webp",
        )


def test_generate_image_thumbnail_from_gcs_download_fail():
    mock_gcs = MagicMock()
    mock_gcs.download_bytes_from_gcs.return_value = None
    res = generate_image_thumbnail_from_gcs(
        mock_gcs,
        "gs://bucket/image.png",
        "image/png",
    )
    assert res is None


def test_generate_thumbnail_video_success():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0

        res = generate_thumbnail("/tmp/video.mp4")

        assert res == "/tmp/thumbnail_video.jpg"
        mock_run.assert_called_once()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_generate_thumbnail_video_is_scaled_jpeg(tmp_path):
    video = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-f",
            "lavfi",
            "-i",
            "color=c=orange:s=1920x1080:d=1",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(video),
        ],
        check=True,
        capture_output=True,
    )

    res = generate_thumbnail(str(video))

    with PILImage.open(res) as thumb:
        assert thumb.format == "JPEG"
        assert thumb.size == (THUMBNAIL_MAX_SIZE, 288)


def test_generate_thumbnail_video_empty():
    res = generate_thumbnail("")
    assert res is None


def test_concatenate_videos_success():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        with patch(
            "src.common.media_utils.open", create=True
        ) as mock_file_open:
            mock_run.return_value.returncode = 0
            res = concatenate_videos(
                ["/tmp/v1.mp4", "/tmp/v2.mp4"], "/tmp/output.mp4"
            )
            assert res == "/tmp/output.mp4"
            mock_run.assert_called_once()


def test_concatenate_videos_too_few():
    res = concatenate_videos(["/tmp/v1.mp4"], "/tmp/output.mp4")
    assert res is None


def test_get_video_dimensions_success():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        mock_run.return_value.stdout = (
            '{"streams": [{"width": 1920, "height": 1080}]}'
        )

        width, height = get_video_dimensions("/tmp/video.mp4")

        assert width == 1920
        assert height == 1080


def test_generate_image_thumbnail_from_gcs_exception():
    mock_gcs = MagicMock()
    mock_gcs.download_bytes_from_gcs.side_effect = Exception("Generic Error")
    res = generate_image_thumbnail_from_gcs(
        mock_gcs,
        "gs://bucket/image.png",
        "image/png",
    )
    assert res is None


def test_generate_thumbnail_ffmpeg_not_found():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        mock_run.side_effect = FileNotFoundError()
        res = generate_thumbnail("/tmp/video.mp4")
        assert res is None


def test_generate_thumbnail_called_process_error():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        import subprocess

        mock_run.side_effect = subprocess.CalledProcessError(
            1, "cmd", stderr="error"
        )
        res = generate_thumbnail("/tmp/video.mp4")
        assert res is None


def test_concatenate_videos_ffmpeg_not_found():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        with patch(
            "src.common.media_utils.open", create=True
        ) as mock_file_open:
            mock_run.side_effect = FileNotFoundError()
            res = concatenate_videos(
                ["/tmp/v1.mp4", "/tmp/v2.mp4"], "/tmp/output.mp4"
            )
            assert res is None


def test_concatenate_videos_called_process_error():
    with patch("src.common.media_utils.subprocess.run") as mock_run:
        with patch(
            "src.common.media_utils.open", create=True
        ) as mock_file_open:
            import subprocess

            mock_run.side_effect = subprocess.CalledProcessError(
                1,
                "cmd",
                stderr="error",
            )
            res = concatenate_videos(
                ["/tmp/v1.mp4", "/tmp/v2.mp4"], "/tmp/output.mp4"
            )
            assert res is None


def test_extract_youtube_video_id_valid_and_invalid():
    assert (
        extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        == "dQw4w9WgXcQ"
    )
    assert (
        extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ")
        == "dQw4w9WgXcQ"
    )
    assert (
        extract_youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        == "dQw4w9WgXcQ"
    )
    assert (
        extract_youtube_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ")
        == "dQw4w9WgXcQ"
    )
    assert extract_youtube_video_id("not a youtube url") is None
    assert extract_youtube_video_id(None) is None


def test_get_youtube_aspect_ratio():
    assert (
        get_youtube_aspect_ratio("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        == "16:9"
    )
    assert get_youtube_aspect_ratio("https://youtu.be/dQw4w9WgXcQ") == "16:9"
    assert (
        get_youtube_aspect_ratio("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        == "9:16"
    )
    assert get_youtube_aspect_ratio("not a youtube url") == "16:9"
    assert get_youtube_aspect_ratio(None) == "16:9"


def test_format_api_error_message_content_blocked():
    raw_error = "Error code: 400 - {'error': {'message': \"Unable to show the generated video. The output contains certain restricted individuals that violate Google's Responsible AI practices. Try rephrasing the prompt. If you think this was an error, send feedback.\", 'code': 'content_blocked'}}"
    msg = format_api_error_message(Exception(raw_error))
    assert (
        msg
        == "Unable to show the generated video. The output contains certain restricted individuals that violate Google's Responsible AI practices. Try rephrasing the prompt. If you think this was an error, send feedback."
    )


def test_format_api_error_message_restricted_individuals_fallback():
    raw_error = "error: restricted individuals present"
    msg = format_api_error_message(raw_error)
    assert "restricted individuals" in msg


def test_format_api_error_message_none():
    msg = format_api_error_message(None)
    assert "Unknown error" in msg


def test_format_api_error_message_plain():
    msg = format_api_error_message(Exception("Standard failure message"))
    assert msg == "Standard failure message"
