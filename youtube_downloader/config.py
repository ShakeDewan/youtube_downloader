# config.py
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from pathlib import Path

@dataclass
class Config:
    """Configuration settings for the YouTube transcript extractor"""
    # API settings
    YOUTUBE_API_KEY: str = field(default="")
    DAILY_QUOTA: int = 10000
    CACHE_ENABLED: bool = True
    
    # Directory settings
    OUTPUT_DIR: Path = Path("youtube_transcripts")
    INPUT_CSV_DIR: Path = Path("input")
    
    # Processing settings
    MAX_WORKERS: int = 4
    BATCH_SIZE: int = 50
    REQUEST_DELAY: float = 1.0
    MAX_RETRIES: int = 3
    RETRY_DELAY: float = 2.0  # Base delay for exponential backoff
    
    # Output settings
    MAX_FOLDER_NAME_LENGTH: int = 100
    MAX_FILENAME_LENGTH: int = 150
    TIMESTAMP_FORMAT: str = "%Y%m%d_%H%M%S"
    EXPORT_FORMATS: List[str] = field(default_factory=lambda: ["json"])
    
    # Checkpoint settings
    CHECKPOINT_INTERVAL: int = 10
    CHECKPOINT_ENABLED: bool = True
    
    # Language settings
    PREFERRED_LANGUAGES: List[str] = field(default_factory=lambda: ["en"])
    
    def __post_init__(self):
        """Load configuration from environment variables if available"""
        # API Key from environment variable takes precedence
        env_api_key = os.environ.get("YOUTUBE_API_KEY")
        if env_api_key:
            self.YOUTUBE_API_KEY = env_api_key

        # Directory settings from environment variables
        if os.environ.get("TRANSCRIPT_OUTPUT_DIR"):
            self.OUTPUT_DIR = Path(os.environ.get("TRANSCRIPT_OUTPUT_DIR"))
        
        if os.environ.get("TRANSCRIPT_INPUT_DIR"):
            self.INPUT_CSV_DIR = Path(os.environ.get("TRANSCRIPT_INPUT_DIR"))
        
        # Ensure directories exist
        self.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        self.INPUT_CSV_DIR.mkdir(parents=True, exist_ok=True)

        # Performance settings from environment variables
        if os.environ.get("TRANSCRIPT_MAX_WORKERS"):
            try:
                self.MAX_WORKERS = int(os.environ.get("TRANSCRIPT_MAX_WORKERS"))
            except ValueError:
                pass

        if os.environ.get("TRANSCRIPT_DAILY_QUOTA"):
            try:
                self.DAILY_QUOTA = int(os.environ.get("TRANSCRIPT_DAILY_QUOTA"))
            except ValueError:
                pass

        # Language preferences from environment
        if os.environ.get("TRANSCRIPT_PREFERRED_LANGUAGES"):
            langs = os.environ.get("TRANSCRIPT_PREFERRED_LANGUAGES").split(",")
            self.PREFERRED_LANGUAGES = [lang.strip() for lang in langs if lang.strip()]
            
        # Validate configuration
        self._validate()
    
    def _validate(self):
        """Validate configuration values"""
        if not self.YOUTUBE_API_KEY:
            raise ValueError("YouTube API key is required. Set it in the YOUTUBE_API_KEY environment variable.")
        
        if self.MAX_WORKERS < 1:
            raise ValueError("MAX_WORKERS must be at least 1")
        
        if self.BATCH_SIZE < 1:
            raise ValueError("BATCH_SIZE must be at least 1")
        
        if self.MAX_RETRIES < 0:
            raise ValueError("MAX_RETRIES cannot be negative")