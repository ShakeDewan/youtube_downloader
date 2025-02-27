# tests/conftest.py
import pytest
import tempfile
import os
from pathlib import Path

from youtube_downloader.config import Config
from youtube_downloader.models import VideoInfo, TranscriptResult, ProcessingStatus
from youtube_downloader.quota import QuotaManager
from datetime import datetime


@pytest.fixture
def temp_dir():
    """Create a temporary directory for testing"""
    with tempfile.TemporaryDirectory() as tmpdirname:
        yield Path(tmpdirname)


@pytest.fixture
def test_config(temp_dir):
    """Create a test configuration"""
    config = Config()
    config.OUTPUT_DIR = temp_dir / "output"
    config.INPUT_CSV_DIR = temp_dir / "input"
    config.YOUTUBE_API_KEY = "test_api_key"
    config.MAX_WORKERS = 2
    config.BATCH_SIZE = 10
    config.EXPORT_FORMATS = ["json", "txt"]
    config.PREFERRED_LANGUAGES = ["en"]
    config.CACHE_ENABLED = False
    
    # Create directories
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.INPUT_CSV_DIR.mkdir(parents=True, exist_ok=True)
    
    return config


@pytest.fixture
def mock_video_info():
    """Create a mock VideoInfo object"""
    return VideoInfo(
        video_id="dQw4w9WgXcQ",
        title="Test Video",
        channel_id="UC_test_channel",
        channel_name="Test Channel",
        publish_date=datetime.now()
    )


@pytest.fixture
def mock_transcript_result(mock_video_info):
    """Create a mock TranscriptResult object"""
    return TranscriptResult(
        video_info=mock_video_info,
        transcript=[
            {"text": "This is a test transcript", "start": 0.0, "duration": 2.0},
            {"text": "With multiple segments", "start": 2.0, "duration": 2.0},
        ],
        language="en",
        status=ProcessingStatus.SUCCESS,
        timestamp=datetime.now(),
        processing_time=0.5
    )


@pytest.fixture
def test_quota_manager():
    """Create a QuotaManager for testing"""
    return QuotaManager(daily_quota=100)


@pytest.fixture
def sample_csv_content():
    """Generate sample CSV content for testing"""
    return """
https://www.youtube.com/watch?v=dQw4w9WgXcQ
https://www.youtube.com/watch?v=SSbBvKaM6sk
https://www.youtube.com/channel/UCsvqVGtbbyHaMoevxEAq6Mg
https://www.youtube.com/playlist?list=PLlaN88a7y2_qSLH3pLiQIQ6isY_DZTtdg
"""


@pytest.fixture
def sample_csv_file(temp_dir, sample_csv_content):
    """Create a sample CSV file for testing"""
    csv_file = temp_dir / "test_videos.csv"
    with open(csv_file, "w") as f:
        f.write(sample_csv_content)
    return csv_file