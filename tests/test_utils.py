# tests/test_utils.py
import pytest
from pathlib import Path
import sys

# Add the parent directory to the path so we can import from the package
sys.path.append(str(Path(__file__).parent.parent))

from youtube_downloader.utils import (
    sanitize_filename, extract_youtube_id, batch_generator
)
from youtube_downloader.models import VideoSourceType


class TestSanitizeFilename:
    def test_normal_string(self):
        assert sanitize_filename("normal_string") == "normal_string"
    
    def test_with_spaces(self):
        assert sanitize_filename("string with spaces") == "string_with_spaces"
    
    def test_with_invalid_chars(self):
        assert sanitize_filename("file/with:invalid*chars?") == "filewithinvalidchars"
    
    def test_truncation(self):
        long_string = "a" * 200
        result = sanitize_filename(long_string, max_length=50)
        assert len(result) <= 50
        assert result.endswith("...")
    
    def test_empty_string(self):
        assert sanitize_filename("") == "unknown"
        
    def test_none_value(self):
        assert sanitize_filename(None) == "unknown"


class TestExtractYoutubeId:
    def test_standard_video_url(self):
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        source_type, video_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.VIDEO
        assert video_id == "dQw4w9WgXcQ"
    
    def test_short_video_url(self):
        url = "https://youtu.be/dQw4w9WgXcQ"
        source_type, video_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.VIDEO
        assert video_id == "dQw4w9WgXcQ"
    
    def test_embed_video_url(self):
        url = "https://www.youtube.com/embed/dQw4w9WgXcQ"
        source_type, video_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.VIDEO
        assert video_id == "dQw4w9WgXcQ"
    
    def test_shorts_url(self):
        url = "https://www.youtube.com/shorts/dQw4w9WgXcQ"
        source_type, video_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.VIDEO
        assert video_id == "dQw4w9WgXcQ"
    
    def test_playlist_url(self):
        url = "https://www.youtube.com/playlist?list=PLlaN88a7y2_qSLH3pLiQIQ6isY_DZTtdg"
        source_type, playlist_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.PLAYLIST
        assert playlist_id == "PLlaN88a7y2_qSLH3pLiQIQ6isY_DZTtdg"
    
    def test_channel_id_url(self):
        url = "https://www.youtube.com/channel/UCsvqVGtbbyHaMoevxEAq6Mg"
        source_type, channel_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.CHANNEL
        assert channel_id == "UCsvqVGtbbyHaMoevxEAq6Mg"
    
    def test_channel_handle_url(self):
        url = "https://www.youtube.com/@example"
        source_type, channel_handle = extract_youtube_id(url)
        assert source_type == VideoSourceType.CHANNEL
        assert channel_handle == "example"
    
    def test_direct_video_id(self):
        url = "dQw4w9WgXcQ"
        source_type, video_id = extract_youtube_id(url)
        assert source_type == VideoSourceType.VIDEO
        assert video_id == "dQw4w9WgXcQ"
    
    def test_invalid_url(self):
        url = "https://example.com"
        source_type, value = extract_youtube_id(url)
        assert source_type == VideoSourceType.UNKNOWN
        assert value == url


class TestBatchGenerator:
    def test_exact_size(self):
        items = list(range(10))
        batches = list(batch_generator(items, 5))
        assert len(batches) == 2
        assert batches[0] == [0, 1, 2, 3, 4]
        assert batches[1] == [5, 6, 7, 8, 9]
    
    def test_partial_last_batch(self):
        items = list(range(7))
        batches = list(batch_generator(items, 3))
        assert len(batches) == 3
        assert batches[0] == [0, 1, 2]
        assert batches[1] == [3, 4, 5]
        assert batches[2] == [6]
    
    def test_batch_size_larger_than_items(self):
        items = list(range(3))
        batches = list(batch_generator(items, 5))
        assert len(batches) == 1
        assert batches[0] == [0, 1, 2]
    
    def test_empty_list(self):
        items = []
        batches = list(batch_generator(items, 5))
        assert len(batches) == 0