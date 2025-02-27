# file_writer.py
import csv
import json
from pathlib import Path
from typing import Dict, List, Optional, Any, Set, Tuple
from datetime import datetime

from .logger import setup_logger
from .models import VideoInfo, TranscriptResult, ProcessingStats
from .utils import sanitize_filename, save_json_file, FileOperationError

logger = setup_logger(__name__)

class OutputFormat:
    """Enum-like class for output formats"""
    JSON = "json"
    TEXT = "txt"
    SRT = "srt"
    VTT = "vtt"
    
    @staticmethod
    def all_formats() -> List[str]:
        return [OutputFormat.JSON, OutputFormat.TEXT, OutputFormat.SRT, OutputFormat.VTT]
    
    @staticmethod
    def validate(format_str: str) -> bool:
        return format_str.lower() in OutputFormat.all_formats()

class FileWriter:
    """Handles writing transcript results to files in various formats"""
    
    def __init__(self, output_dir: Path, formats: List[str] = None, max_filename_length: int = 150):
        """Initialize file writer
        
        Args:
            output_dir: Directory to save files
            formats: List of output formats to save
            max_filename_length: Maximum length for filenames
        """
        self.output_dir = output_dir
        self.formats = [f.lower() for f in formats] if formats else [OutputFormat.JSON]
        self.max_filename_length = max_filename_length
        self.logger = logger
        
        # Validate formats
        for fmt in self.formats:
            if not OutputFormat.validate(fmt):
                self.logger.warning(f"Ignoring unsupported output format: {fmt}")
                self.formats.remove(fmt)
        
        # Create output directory
        self.output_dir.mkdir(parents=True, exist_ok=True)
    
    def save_transcript(self, result: TranscriptResult, 
                       channel_name: Optional[str] = None,
                       transcript_formatter = None) -> List[Path]:
        """Save transcript to files in specified formats
        
        Args:
            result: TranscriptResult to save
            channel_name: Optional channel name to use (overrides result value)
            transcript_formatter: Optional callback for formatting transcripts
            
        Returns:
            List of paths to saved files
        """
        if not result.is_successful():
            self.logger.debug(f"Not saving unsuccessful transcript for {result.video_info.video_id}")
            return []
        
        # Get channel name
        channel = channel_name or result.video_info.channel_name or "Unknown_Channel"
        safe_channel = sanitize_filename(channel, self.max_filename_length)
        
        # Create channel directory
        channel_dir = self.output_dir / safe_channel
        channel_dir.mkdir(exist_ok=True)
        
        # Create base filename
        title = result.video_info.title or "Unknown_Title"
        safe_title = sanitize_filename(title, self.max_filename_length - 15)  # Leave room for ID and extension
        base_filename = f"{safe_title}_{result.video_info.video_id}"
        
        saved_files = []
        
        # Save in each format
        for fmt in self.formats:
            try:
                file_path = channel_dir / f"{base_filename}.{fmt}"
                
                if fmt == OutputFormat.JSON:
                    self._save_json(file_path, result)
                elif fmt == OutputFormat.TEXT:
                    self._save_text(file_path, result, transcript_formatter)
                elif fmt == OutputFormat.SRT:
                    self._save_srt(file_path, result, transcript_formatter)
                elif fmt == OutputFormat.VTT:
                    self._save_vtt(file_path, result, transcript_formatter)
                
                saved_files.append(file_path)
                
            except FileOperationError as e:
                self.logger.error(f"Error saving {fmt} file for {result.video_info.video_id}: {e}")
            except Exception as e:
                self.logger.error(f"Unexpected error saving {fmt} file for {result.video_info.video_id}: {e}")
        
        if saved_files:
            self.logger.debug(f"Saved transcript for {result.video_info.video_id} in {len(saved_files)} formats")
        
        return saved_files
    
    def _save_json(self, file_path: Path, result: TranscriptResult) -> None:
        """Save transcript in JSON format
        
        Args:
            file_path: Path to save file
            result: TranscriptResult to save
        """
        data = {
            'video_id': result.video_info.video_id,
            'video_title': result.video_info.title,
            'channel_id': result.video_info.channel_id,
            'channel_name': result.video_info.channel_name,
            'publish_date': result.video_info.publish_date.isoformat() if result.video_info.publish_date else None,
            'transcript': result.transcript,
            'language': result.language,
            'timestamp': result.timestamp.isoformat(),
            'processing_time': result.processing_time
        }
        
        save_json_file(file_path, data)
    
    def _save_text(self, file_path: Path, result: TranscriptResult, formatter = None) -> None:
        """Save transcript in plain text format
        
        Args:
            file_path: Path to save file
            result: TranscriptResult to save
            formatter: Optional formatter function
        """
        if formatter:
            text = formatter(result.transcript)
        else:
            # Default formatting: just join the text segments
            text = "\n".join([item.get('text', '') for item in result.transcript])
        
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(text)
    
    def _save_srt(self, file_path: Path, result: TranscriptResult, formatter = None) -> None:
        """Save transcript in SRT format
        
        Args:
            file_path: Path to save file
            result: TranscriptResult to save
            formatter: Optional formatter function
        """
        if formatter:
            srt_content = formatter(result.transcript)
        else:
            # Default SRT formatting
            def format_time(seconds: float) -> str:
                """Format seconds as SRT timestamp (HH:MM:SS,mmm)"""
                hours, remainder = divmod(seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                milliseconds = int((seconds - int(seconds)) * 1000)
                return f"{int(hours):02}:{int(minutes):02}:{int(seconds):02},{milliseconds:03}"
            
            lines = []
            for i, item in enumerate(result.transcript, 1):
                start = item.get('start', 0)
                duration = item.get('duration', 0)
                end = start + duration
                
                lines.append(str(i))  # Subtitle number
                lines.append(f"{format_time(start)} --> {format_time(end)}")  # Time range
                lines.append(item.get('text', ''))  # Text
                lines.append('')  # Empty line between entries
            
            srt_content = "\n".join(lines)
        
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(srt_content)
    
    def _save_vtt(self, file_path: Path, result: TranscriptResult, formatter = None) -> None:
        """Save transcript in WebVTT format
        
        Args:
            file_path: Path to save file
            result: TranscriptResult to save
            formatter: Optional formatter function
        """
        if formatter:
            vtt_content = formatter(result.transcript)
        else:
            # Default WebVTT formatting
            def format_time(seconds: float) -> str:
                """Format seconds as WebVTT timestamp (HH:MM:SS.mmm)"""
                hours, remainder = divmod(seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                milliseconds = int((seconds - int(seconds)) * 1000)
                return f"{int(hours):02}:{int(minutes):02}:{int(seconds):02}.{milliseconds:03}"
            
            lines = ["WEBVTT", ""]  # WebVTT header
            
            for i, item in enumerate(result.transcript, 1):
                start = item.get('start', 0)
                duration = item.get('duration', 0)
                end = start + duration
                
                lines.append(f"{format_time(start)} --> {format_time(end)}")  # Time range
                lines.append(item.get('text', ''))  # Text
                lines.append('')  # Empty line between entries
            
            vtt_content = "\n".join(lines)
        
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(vtt_content)
    
    def save_summary_csv(self, results: List[TranscriptResult]) -> Path:
        """Save a summary CSV with all processing results
        
        Args:
            results: List of TranscriptResults to summarize
            
        Returns:
            Path to saved CSV file
        """
        summary_path = self.output_dir / 'summary.csv'
        
        try:
            with open(summary_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow([
                    'Video ID',
                    'Video Title',
                    'Channel ID',
                    'Channel Name',
                    'Status',
                    'Language',
                    'Error Message',
                    'Processing Time (s)',
                    'Timestamp'
                ])
                
                for result in results:
                    status = result.status.name if hasattr(result.status, 'name') else result.status
                    writer.writerow([
                        result.video_info.video_id,
                        result.video_info.title,
                        result.video_info.channel_id,
                        result.video_info.channel_name,
                        status,
                        result.language or 'N/A',
                        result.error_message or 'N/A',
                        f"{result.processing_time:.2f}",
                        result.timestamp.isoformat()
                    ])
                    
            self.logger.info(f"Saved summary CSV with {len(results)} results")
            return summary_path
            
        except Exception as e:
            self.logger.error(f"Error saving summary CSV: {e}")
            raise FileOperationError(f"Error saving summary CSV: {e}")
    
    def save_statistics(self, stats: ProcessingStats) -> Path:
        """Save processing statistics to JSON file
        
        Args:
            stats: ProcessingStats to save
            
        Returns:
            Path to saved JSON file
        """
        stats_path = self.output_dir / 'statistics.json'
        
        try:
            # Mark stats as complete and get dictionary
            stats.mark_complete()
            stats_dict = stats.to_dict()
            
            # Save to file
            save_json_file(stats_path, stats_dict)
            
            self.logger.info(f"Saved statistics: {stats.successful_extractions}/{stats.total_videos} successful")
            return stats_path
            
        except Exception as e:
            self.logger.error(f"Error saving statistics: {e}")
            raise FileOperationError(f"Error saving statistics: {e}")
    
    def batch_save_transcripts(self, results: List[TranscriptResult], 
                             channel_info: Optional[Dict[str, str]] = None) -> Dict[str, List[Path]]:
        """Save multiple transcripts in batches
        
        Args:
            results: List of TranscriptResults to save
            channel_info: Optional dictionary mapping channel IDs to names
            
        Returns:
            Dictionary mapping video IDs to lists of saved file paths
        """
        saved_files = {}
        
        for result in results:
            if result.is_successful():
                # Get channel name from lookup dict if available
                channel_name = None
                if channel_info and result.video_info.channel_id in channel_info:
                    channel_name = channel_info[result.video_info.channel_id]
                
                # Save transcript
                try:
                    files = self.save_transcript(result, channel_name)
                    saved_files[result.video_info.video_id] = files
                except Exception as e:
                    self.logger.error(f"Error saving transcript for {result.video_info.video_id}: {e}")
        
        self.logger.info(f"Saved {len(saved_files)} transcripts")
        return saved_files