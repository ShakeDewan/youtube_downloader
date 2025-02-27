# transcript_processor.py
import time
import json
import concurrent.futures
import multiprocessing
from typing import Dict, List, Optional, Tuple, Any, Set, Generator
from pathlib import Path
from tqdm import tqdm

from .config import Config
from .models import VideoInfo, TranscriptResult, ProcessingStats, VideoSourceType, ProcessingStatus
from .transcript_service import TranscriptService
from .youtube_api import YouTubeAPI, VideoNotFoundError, ChannelNotFoundError
from .file_writer import FileWriter, OutputFormat
from .quota import QuotaManager, QuotaExceededException
from .utils import (
    load_checkpoint, save_checkpoint, 
    batch_generator, run_in_parallel,
    RetryExhausted, FileOperationError
)
from .logger import setup_logger

logger = setup_logger(__name__)

class TranscriptProcessor:
    """Manages the entire transcript processing workflow"""
    
    def __init__(self, config: Config):
        """Initialize transcript processor with configuration
        
        Args:
            config: Configuration object
        """
        self.config = config
        self.output_dir = config.OUTPUT_DIR
        self.output_dir.mkdir(exist_ok=True, parents=True)
        
        # Configure logger
        self.logger = setup_logger('transcript_processor', self.output_dir)
        
        # Load checkpoint if exists
        self.processed_videos, saved_stats_dict = load_checkpoint(self.output_dir)
        self.stats = ProcessingStats(**saved_stats_dict) if saved_stats_dict else ProcessingStats()
        
        # Initialize services
        self.quota_manager = QuotaManager(config.DAILY_QUOTA, self.logger)
        self.youtube_api = YouTubeAPI(
            config.YOUTUBE_API_KEY, 
            self.quota_manager,
            cache_dir=self.output_dir / '.cache' if config.CACHE_ENABLED else None
        )
        self.transcript_service = TranscriptService(config.PREFERRED_LANGUAGES)
        self.file_writer = FileWriter(
            self.output_dir, 
            formats=config.EXPORT_FORMATS,
            max_filename_length=config.MAX_FILENAME_LENGTH
        )
        
        self.logger.info(f"TranscriptProcessor initialized with {len(self.processed_videos)} previously processed videos")
        self.logger.info(f"Output directory: {self.output_dir}")
        self.logger.info(f"Preferred languages: {', '.join(config.PREFERRED_LANGUAGES)}")
        self.logger.info(f"Export formats: {', '.join(config.EXPORT_FORMATS)}")
    
    def process_videos(self, video_sources: List[Tuple[str, VideoSourceType, str]]) -> List[TranscriptResult]:
        """Process a list of video sources
        
        Args:
            video_sources: List of (original URL, source type, ID) tuples
            
        Returns:
            List of TranscriptResult objects
        """
        self.logger.info(f"Starting processing of {len(video_sources)} video sources")
        
        # Filter out already processed videos
        unprocessed_sources = []
        for url, source_type, source_id in video_sources:
            if source_type == VideoSourceType.VIDEO:
                if source_id in self.processed_videos:
                    self.logger.debug(f"Skipping already processed video {source_id}")
                    continue
                unprocessed_sources.append((url, source_type, source_id))
            else:
                # Channels and playlists always need to be processed to extract video IDs
                unprocessed_sources.append((url, source_type, source_id))
        
        if len(unprocessed_sources) < len(video_sources):
            self.logger.info(f"Skipping {len(video_sources) - len(unprocessed_sources)} already processed videos")
        
        # Exit early if nothing to process
        if not unprocessed_sources:
            self.logger.info("No new videos to process")
            return []
        
        # Expand channels and playlists into videos
        expanded_videos = self.expand_video_sources(unprocessed_sources)
        
        # Filter out already processed videos again (from expanded channels/playlists)
        videos_to_process = [v for v in expanded_videos if v.video_id not in self.processed_videos]
        
        if not videos_to_process:
            self.logger.info("No new videos to process after expanding sources")
            return []
            
        self.logger.info(f"Processing {len(videos_to_process)} videos")
        
        # Process videos in batches
        results = []
        batch_size = min(self.config.BATCH_SIZE, len(videos_to_process))
        
        with tqdm(total=len(videos_to_process), desc="Processing videos") as progress_bar:
            # Process in batches to avoid memory issues with large datasets
            for batch in batch_generator(videos_to_process, batch_size):
                # Process current batch
                batch_results = self._process_batch(batch)
                results.extend(batch_results)
                
                # Update progress bar
                progress_bar.update(len(batch))
                
                # Update stats and save checkpoint
                self._update_stats(batch_results)
                if self.config.CHECKPOINT_ENABLED:
                    self._save_checkpoint()
        
        # Save final results
        self._save_results(results)
        
        # Return all results
        return results
    
    def expand_video_sources(self, sources: List[Tuple[str, VideoSourceType, str]]) -> List[VideoInfo]:
        """Expand video sources into individual VideoInfo objects
        
        Args:
            sources: List of (original URL, source type, ID) tuples
            
        Returns:
            List of VideoInfo objects
        """
        expanded_videos = []
        
        # Track channel and playlist IDs to avoid duplicates
        processed_channels = set()
        processed_playlists = set()
        
        for original_url, source_type, source_id in sources:
            try:
                if source_type == VideoSourceType.VIDEO:
                    # Create VideoInfo for direct video URL
                    try:
                        video_info = self.youtube_api.create_video_info(source_id, original_url)
                        expanded_videos.append(video_info)
                    except VideoNotFoundError:
                        self.logger.warning(f"Video not found: {source_id} from {original_url}")
                        continue
                        
                elif source_type == VideoSourceType.CHANNEL:
                    # Skip if already processed this channel
                    if source_id in processed_channels:
                        continue
                        
                    processed_channels.add(source_id)
                    
                    # Get videos from channel
                    try:
                        channel_videos = self.youtube_api.get_channel_videos(source_id)
                        self.logger.info(f"Retrieved {len(channel_videos)} videos from channel {source_id}")
                        
                        # Add channel videos to expanded list
                        for video in channel_videos:
                            # Set original URL if not already set
                            if not video.source_url:
                                video.source_url = original_url
                            expanded_videos.append(video)
                            
                    except ChannelNotFoundError:
                        self.logger.warning(f"Channel not found: {source_id} from {original_url}")
                        continue
                        
                elif source_type == VideoSourceType.PLAYLIST:
                    # Skip if already processed this playlist
                    if source_id in processed_playlists:
                        continue
                        
                    processed_playlists.add(source_id)
                    
                    # Get videos from playlist
                    try:
                        playlist_videos = list(self.youtube_api.get_playlist_videos(source_id))
                        self.logger.info(f"Retrieved {len(playlist_videos)} videos from playlist {source_id}")
                        
                        # Add playlist videos to expanded list
                        for video in playlist_videos:
                            # Set original URL if not already set
                            if not video.source_url:
                                video.source_url = original_url
                            expanded_videos.append(video)
                            
                    except Exception as e:
                        self.logger.warning(f"Error retrieving playlist {source_id} from {original_url}: {str(e)}")
                        continue
                        
                else:
                    self.logger.warning(f"Unsupported source type {source_type} for {source_id} from {original_url}")
                    continue
                    
            except QuotaExceededException:
                self.logger.error("YouTube API quota exceeded. Try again tomorrow.")
                break
                
            except Exception as e:
                self.logger.error(f"Error expanding source {source_id}: {str(e)}")
                continue
        
        self.logger.info(f"Expanded {len(sources)} sources into {len(expanded_videos)} videos")
        return expanded_videos
    
    def _process_batch(self, videos: List[VideoInfo]) -> List[TranscriptResult]:
        """Process a batch of videos
        
        Args:
            videos: List of VideoInfo objects
            
        Returns:
            List of TranscriptResult objects
        """
        self.logger.debug(f"Processing batch of {len(videos)} videos")
        
        # Complete video metadata if needed
        complete_videos = self._complete_video_metadata(videos)
        
        # Process transcripts in parallel using multiprocessing
        transcript_results = TranscriptService.process_videos_parallel(
            complete_videos,
            self.config.PREFERRED_LANGUAGES,
            min(self.config.MAX_WORKERS, len(complete_videos))
        )
        
        return transcript_results
    
    def _complete_video_metadata(self, videos: List[VideoInfo]) -> List[VideoInfo]:
        """Complete video metadata using YouTube API
        
        Args:
            videos: List of VideoInfo objects
            
        Returns:
            List of VideoInfo objects with complete metadata
        """
        # Only complete videos with missing metadata
        videos_to_complete = [v for v in videos if not v.title or not v.channel_id]
        
        if not videos_to_complete:
            return videos
            
        self.logger.debug(f"Completing metadata for {len(videos_to_complete)} videos")
        
        # Use parallel processing to complete metadata
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(videos_to_complete))) as executor:
            future_to_video = {
                executor.submit(self._complete_single_video, v): v 
                for v in videos_to_complete
            }
            
            for future in concurrent.futures.as_completed(future_to_video):
                video = future_to_video[future]
                try:
                    updated_video = future.result()
                    # Update video in the original list
                    index = videos.index(video)
                    videos[index] = updated_video
                except Exception as e:
                    self.logger.error(f"Error completing video metadata for {video.video_id}: {str(e)}")
        
        return videos
    
    def _complete_single_video(self, video: VideoInfo) -> VideoInfo:
        """Complete metadata for a single video
        
        Args:
            video: VideoInfo object
            
        Returns:
            Updated VideoInfo object
            
        Raises:
            VideoNotFoundError: If video not found
        """
        try:
            return self.youtube_api.create_video_info(video.video_id, video.source_url)
        except VideoNotFoundError:
            # If video not found, return original with error flag
            self.logger.warning(f"Video not found when completing metadata: {video.video_id}")
            raise
    
    def _update_stats(self, results: List[TranscriptResult]) -> None:
        """Update processing statistics
        
        Args:
            results: List of TranscriptResult objects
        """
        # Update each result in stats
        for result in results:
            self.stats.update(result)
            
            # Add to processed videos if successful
            if result.is_successful():
                self.processed_videos.add(result.video_info.video_id)
        
        # Update API call count
        self.stats.api_calls = self.quota_manager.used_quota
    
    def _save_checkpoint(self) -> None:
        """Save processing checkpoint"""
        try:
            save_checkpoint(self.output_dir, self.processed_videos, self.stats.to_dict())
            self.logger.debug(f"Saved checkpoint with {len(self.processed_videos)} processed videos")
        except Exception as e:
            self.logger.error(f"Error saving checkpoint: {str(e)}")
    
    def _save_results(self, results: List[TranscriptResult]) -> None:
        """Save final processing results
        
        Args:
            results: List of TranscriptResult objects
        """
        try:
            # Get channel names for all results
            channel_info = {}
            for result in results:
                if result.video_info.channel_id and result.video_info.channel_id not in channel_info:
                    channel_name = self.youtube_api.get_channel_name(result.video_info.channel_id)
                    channel_info[result.video_info.channel_id] = channel_name
            
            # Save transcripts
            saved_files = self.file_writer.batch_save_transcripts(results, channel_info)
            
            # Save summary CSV
            self.file_writer.save_summary_csv(results)
            
            # Save statistics
            self.file_writer.save_statistics(self.stats)
            
            # Save final checkpoint
            self._save_checkpoint()
            
            self.logger.info(
                f"Processing completed: {self.stats.successful_extractions} successful, "
                f"{self.stats.failed_extractions} failed"
            )
            
        except Exception as e:
            self.logger.error(f"Error saving results: {str(e)}")
    
    def get_processing_stats(self) -> Dict:
        """Get current processing statistics
        
        Returns:
            Dictionary of statistics
        """
        stats_dict = self.stats.to_dict()
        stats_dict['processed_videos_count'] = len(self.processed_videos)
        stats_dict['quota_stats'] = self.quota_manager.get_quota_stats()
        return stats_dict