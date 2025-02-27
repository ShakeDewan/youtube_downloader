# models.py
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import Dict, List, Optional, Any, Union

class VideoSourceType(Enum):
    """Types of video sources"""
    VIDEO = auto()
    PLAYLIST = auto()
    CHANNEL = auto()
    UNKNOWN = auto()

class ProcessingStatus(Enum):
    """Processing status enum"""
    PENDING = auto()
    IN_PROGRESS = auto()
    SUCCESS = auto()
    FAILED = auto()
    SKIPPED = auto()

@dataclass
class VideoInfo:
    """Video information container"""
    video_id: str
    title: str = ""
    channel_id: str = ""
    publish_date: Optional[datetime] = None
    channel_name: Optional[str] = None
    playlist_id: Optional[str] = None
    description: Optional[str] = None
    duration: Optional[int] = None
    view_count: Optional[int] = None
    source_type: VideoSourceType = VideoSourceType.VIDEO
    source_url: Optional[str] = None

    def __post_init__(self):
        """Initialize fields with defaults if needed"""
        if self.publish_date is None:
            self.publish_date = datetime.now()

@dataclass
class TranscriptSegment:
    """Single segment/line of a transcript"""
    text: str
    start: float
    duration: float
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "text": self.text,
            "start": self.start,
            "duration": self.duration
        }

@dataclass
class TranscriptResult:
    """Container for transcript processing results"""
    video_info: VideoInfo
    transcript: Optional[List[Dict[str, Any]]] = None
    language: Optional[str] = None
    status: Union[ProcessingStatus, str] = ProcessingStatus.PENDING
    error_message: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)
    processing_time: float = 0.0
    
    def is_successful(self) -> bool:
        """Check if transcript was successfully retrieved"""
        return (self.status == ProcessingStatus.SUCCESS or self.status == "Success") and self.transcript is not None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization"""
        return {
            "video_id": self.video_info.video_id,
            "video_title": self.video_info.title,
            "channel_id": self.video_info.channel_id,
            "channel_name": self.video_info.channel_name,
            "transcript": self.transcript,
            "language": self.language,
            "status": self.status.name if isinstance(self.status, ProcessingStatus) else self.status,
            "error_message": self.error_message,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "processing_time": self.processing_time
        }

@dataclass
class ErrorCount:
    """Counter for specific error types"""
    error_type: str
    count: int = 0

@dataclass
class ProcessingStats:
    """Statistics for transcript processing"""
    total_videos: int = 0
    successful_extractions: int = 0
    failed_extractions: int = 0
    skipped_extractions: int = 0
    success_rate: float = 0.0
    total_processing_time: float = 0.0
    errors: Dict[str, int] = field(default_factory=dict)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    api_calls: int = 0
    average_processing_time: float = 0.0
    
    def __post_init__(self):
        """Initialize start time"""
        if self.start_time is None:
            self.start_time = datetime.now()
        elif isinstance(self.start_time, str):
            try:
                self.start_time = datetime.fromisoformat(self.start_time)
            except ValueError:
                self.start_time = datetime.now()
    
    def update(self, result: TranscriptResult):
        """Update stats based on a transcript result"""
        self.total_videos += 1
        self.total_processing_time += result.processing_time
        
        if result.is_successful():
            self.successful_extractions += 1
        elif result.status == ProcessingStatus.SKIPPED or result.status == "Skipped":
            self.skipped_extractions += 1
        else:
            self.failed_extractions += 1
            error_type = result.error_message or "Unknown error"
            self.errors[error_type] = self.errors.get(error_type, 0) + 1
        
        # Recalculate success rate
        if self.total_videos > 0:
            self.success_rate = (self.successful_extractions / self.total_videos) * 100
        
        # Calculate average processing time
        if self.total_videos > 0:
            self.average_processing_time = self.total_processing_time / self.total_videos
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization"""
        return {
            "total_videos": self.total_videos,
            "successful_extractions": self.successful_extractions,
            "failed_extractions": self.failed_extractions,
            "skipped_extractions": self.skipped_extractions,
            "success_rate": self.success_rate,
            "total_processing_time": self.total_processing_time,
            "average_processing_time": self.average_processing_time,
            "errors": self.errors,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "api_calls": self.api_calls
        }
        
    def mark_complete(self):
        """Mark processing as complete and set end time"""
        self.end_time = datetime.now()