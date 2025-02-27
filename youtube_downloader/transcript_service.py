# transcript_service.py
import time
from typing import Dict, List, Optional, Tuple, Any, Union
from datetime import datetime
import traceback
import multiprocessing
from pathlib import Path

from youtube_transcript_api import (
    YouTubeTranscriptApi,
    TranscriptsDisabled,
    NoTranscriptFound,
    VideoUnavailable,
    NoTranscriptAvailable
)

from .logger import setup_logger
from .models import VideoInfo, TranscriptResult, ProcessingStatus, TranscriptSegment
from .utils import retry, RetryExhausted

logger = setup_logger(__name__)

class TranscriptError(Exception):
    """Base class for transcript-related errors"""
    pass

class TranscriptService:
    """Service for downloading and processing YouTube video transcripts"""
    
    def __init__(self, preferred_languages: List[str] = None):
        """Initialize transcript service
        
        Args:
            preferred_languages: List of preferred language codes in order of preference
        """
        self.preferred_languages = preferred_languages or ['en']
        self.logger = logger
    
    @retry(max_retries=2, exceptions=(Exception,), 
           backoff_factor=1.5, base_delay=1.0, max_delay=5.0)
    def get_transcript(self, video_id: str, preferred_languages: Optional[List[str]] = None) -> Tuple[List[Dict], str]:
        """Get transcript for a YouTube video
        
        Args:
            video_id: YouTube video ID
            preferred_languages: List of preferred language codes in order of preference
                                (defaults to class preferred_languages)
            
        Returns:
            Tuple of (transcript data, language code)
            
        Raises:
            TranscriptsDisabled: If transcripts are disabled for the video
            NoTranscriptFound: If no transcript is found in the specified languages
            VideoUnavailable: If the video is unavailable
            NoTranscriptAvailable: If no transcript is available
            Exception: For other errors
        """
        languages = preferred_languages or self.preferred_languages
        
        try:
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
            
            # Try each preferred language in order
            for lang in languages:
                try:
                    transcript = transcript_list.find_transcript([lang])
                    return transcript.fetch(), transcript.language_code
                except NoTranscriptFound:
                    continue
            
            # If no preferred language found, get the first available manually generated transcript
            manual_transcripts = [t for t in transcript_list if not t.is_generated]
            if manual_transcripts:
                transcript = manual_transcripts[0]
                return transcript.fetch(), transcript.language_code
                
            # Fall back to any available transcript (including auto-generated)
            transcript = next(iter(transcript_list))
            return transcript.fetch(), transcript.language_code
            
        except (TranscriptsDisabled, NoTranscriptFound, VideoUnavailable, NoTranscriptAvailable) as e:
            # Re-raise these specific exceptions for handling at a higher level
            raise
        except Exception as e:
            # Log and re-raise other exceptions
            self.logger.error(f"Unexpected error downloading transcript for {video_id}: {str(e)}")
            raise
    
    def process_video(self, video_info: VideoInfo) -> TranscriptResult:
        """Process a video to extract transcript
        
        Args:
            video_info: VideoInfo object
            
        Returns:
            TranscriptResult object with the result
        """
        start_time = time.time()
        
        try:
            # Try to get transcript
            transcript_data, language = self.get_transcript(video_info.video_id, self.preferred_languages)
            
            processing_time = time.time() - start_time
            self.logger.debug(f"Downloaded transcript for {video_info.video_id} ({language}) in {processing_time:.2f}s")
            
            # Return successful result
            return TranscriptResult(
                video_info=video_info,
                transcript=transcript_data,
                language=language,
                status=ProcessingStatus.SUCCESS,
                error_message=None,
                timestamp=datetime.now(),
                processing_time=processing_time
            )
            
        except TranscriptsDisabled:
            reason = "Transcripts disabled for this video"
            self.logger.warning(f"{reason}: {video_info.video_id}")
            return self._create_error_result(video_info, reason, start_time)
            
        except NoTranscriptFound:
            reason = "No transcript found in specified languages"
            self.logger.warning(f"{reason}: {video_info.video_id}")
            return self._create_error_result(video_info, reason, start_time)
            
        except VideoUnavailable:
            reason = "Video is unavailable"
            self.logger.warning(f"{reason}: {video_info.video_id}")
            return self._create_error_result(video_info, reason, start_time)
            
        except NoTranscriptAvailable:
            reason = "No transcript available for this video"
            self.logger.warning(f"{reason}: {video_info.video_id}")
            return self._create_error_result(video_info, reason, start_time)
            
        except RetryExhausted as e:
            reason = f"Retry limit exceeded: {str(e)}"
            self.logger.error(f"{reason}: {video_info.video_id}")
            return self._create_error_result(video_info, reason, start_time)
            
        except Exception as e:
            reason = f"Unexpected error: {str(e)}"
            self.logger.error(f"{reason}: {video_info.video_id}")
            self.logger.debug(traceback.format_exc())
            return self._create_error_result(video_info, reason, start_time)
    
    def _create_error_result(self, video_info: VideoInfo, error_message: str, start_time: float) -> TranscriptResult:
        """Create an error result
        
        Args:
            video_info: VideoInfo object
            error_message: Error message
            start_time: Start time for processing
            
        Returns:
            TranscriptResult with error information
        """
        return TranscriptResult(
            video_info=video_info,
            transcript=None,
            language=None,
            status=ProcessingStatus.FAILED,
            error_message=error_message,
            timestamp=datetime.now(),
            processing_time=time.time() - start_time
        )
    
    @staticmethod
    def _process_video_worker(video_info: VideoInfo, preferred_languages: List[str]) -> TranscriptResult:
        """Static worker method for multiprocessing
        
        Args:
            video_info: VideoInfo object
            preferred_languages: List of preferred language codes
            
        Returns:
            TranscriptResult object
        """
        service = TranscriptService(preferred_languages)
        return service.process_video(video_info)
    
    @classmethod
    def process_videos_parallel(cls, videos: List[VideoInfo], 
                               preferred_languages: List[str] = None,
                               max_workers: int = None) -> List[TranscriptResult]:
        """Process multiple videos in parallel
        
        Args:
            videos: List of VideoInfo objects
            preferred_languages: List of preferred language codes
            max_workers: Maximum number of parallel workers (defaults to CPU count)
            
        Returns:
            List of TranscriptResult objects
        """
        if not videos:
            return []
            
        languages = preferred_languages or ['en']
        workers = max_workers or multiprocessing.cpu_count()
        
        # Create arguments for each video
        args = [(video, languages) for video in videos]
        
        results = []
        with multiprocessing.Pool(processes=workers) as pool:
            # Use starmap for multiple arguments
            results = pool.starmap(cls._process_video_worker, args)
            
        return results
    
    @staticmethod
    def format_transcript_text(transcript: List[Dict]) -> str:
        """Format transcript as plain text
        
        Args:
            transcript: Transcript data from YouTube API
            
        Returns:
            Formatted text
        """
        if not transcript:
            return ""
            
        return "\n".join([item.get('text', '') for item in transcript])
    
    @staticmethod
    def format_transcript_srt(transcript: List[Dict]) -> str:
        """Format transcript as SRT format
        
        Args:
            transcript: Transcript data from YouTube API
            
        Returns:
            SRT formatted text
        """
        if not transcript:
            return ""
            
        def format_time(seconds: float) -> str:
            """Format seconds as SRT timestamp (HH:MM:SS,mmm)"""
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            milliseconds = int((seconds - int(seconds)) * 1000)
            return f"{int(hours):02}:{int(minutes):02}:{int(seconds):02},{milliseconds:03}"
        
        lines = []
        for i, item in enumerate(transcript, 1):
            start = item.get('start', 0)
            duration = item.get('duration', 0)
            end = start + duration
            
            lines.append(str(i))  # Subtitle number
            lines.append(f"{format_time(start)} --> {format_time(end)}")  # Time range
            lines.append(item.get('text', ''))  # Text
            lines.append('')  # Empty line between entries
        
        return "\n".join(lines).strip()

    @staticmethod
    def format_transcript_vtt(transcript: List[Dict]) -> str:
        """Format transcript as WebVTT format
        
        Args:
            transcript: Transcript data from YouTube API
            
        Returns:
            WebVTT formatted text
        """
        if not transcript:
            return ""
            
        def format_time(seconds: float) -> str:
            """Format seconds as WebVTT timestamp (HH:MM:SS.mmm)"""
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            milliseconds = int((seconds - int(seconds)) * 1000)
            return f"{int(hours):02}:{int(minutes):02}:{int(seconds):02}.{milliseconds:03}"
        
        lines = ["WEBVTT", ""]  # WebVTT header
        
        for i, item in enumerate(transcript, 1):
            start = item.get('start', 0)
            duration = item.get('duration', 0)
            end = start + duration
            
            lines.append(f"{format_time(start)} --> {format_time(end)}")  # Time range
            lines.append(item.get('text', ''))  # Text
            lines.append('')  # Empty line between entries
        
        return "\n".join(lines).strip()