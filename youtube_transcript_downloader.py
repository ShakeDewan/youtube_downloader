import os
import re
import csv
import json
import time
import sys
import logging
import queue  # Import the queue module
import threading
from pathlib import Path
from datetime import datetime
from typing import List, Optional, Tuple, Dict
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed

import psutil
from rich.progress import Progress, SpinnerColumn, TimeElapsedColumn, BarColumn, TextColumn
from rich.console import Console
from youtube_transcript_api import (
    YouTubeTranscriptApi,
    TranscriptsDisabled,
    NoTranscriptFound,
    VideoUnavailable,
    NoTranscriptAvailable
)
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ==========================
# Setup Logging
# ==========================
def setup_logger(name: str = 'youtube_downloader', output_dir: Optional[Path] = None) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        
        # Console handler
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
        
        # File handler if output directory provided
        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(output_dir / 'download.log')
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
    return logger

logger = setup_logger()

# ==========================
# Data Models
# ==========================
@dataclass
class VideoInfo:
    video_id: str
    title: str
    channel_id: str
    publish_date: datetime
    channel_name: Optional[str] = None
    playlist_id: Optional[str] = None
    description: Optional[str] = None
    duration: Optional[int] = None
    view_count: Optional[int] = None

@dataclass
class TranscriptResult:
    video_info: VideoInfo
    transcript: Optional[List[Dict]]
    language: Optional[str]
    status: str
    error_message: Optional[str]
    timestamp: datetime
    processing_time: float

@dataclass
class ProcessingStats:
    total_videos: int = 0
    successful_extractions: int = 0
    failed_extractions: int = 0
    success_rate: float = 0.0
    total_processing_time: float = 0.0
    errors: List[str] = field(default_factory=list)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

# ==========================
# Configuration
# ==========================
class Config:
    def __init__(self):
        self.INPUT_CSV_DIR = Path("input")
        self.OUTPUT_DIR = Path("youtube_transcripts")
        self.YOUTUBE_API_KEY = self.get_api_key()
        self.DAILY_QUOTA = 10000
        self.MAX_WORKERS = min(32, (os.cpu_count() or 1) * 4)  # Scales with CPU cores
        self.MAX_RETRIES = 3
        self.REQUEST_DELAY = 1.0  # Seconds
        self.MAX_FOLDER_NAME_LENGTH = 100
        
        # Create the output directory
        self.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def get_api_key() -> str:
        api_key = os.environ.get('YOUTUBE_API_KEY')
        if not api_key:
            logger.error("YouTube API key not found. Please set the 'YOUTUBE_API_KEY' environment variable.")
            sys.exit(1)
        return api_key

# ==========================
# Utility Functions
# ==========================
def sanitize_filename(name: str, max_length: int) -> str:
    """Sanitize the filename by removing or replacing invalid characters."""
    name = re.sub(r'[<>:"/\\|?*]', '', name)
    name = re.sub(r'[\s\t\n\r]+', '_', name)
    if len(name) > max_length:
        name = name[:max_length-3] + '...'
    return name

def extract_youtube_id(url: str) -> Tuple[str, str]:
    """Extract YouTube ID and type from URL"""
    patterns = {
        'video': [
            r'(?:youtube\.com\/(?:[^\/]+\/.+\/|(?:v|e(?:mbed)?)\/|.*[?&]v=)|youtu\.be\/)([^"&?\/\s]{11})'
        ],
        'playlist': [
            r'(?:youtube\.com\/.*[?&]list=)([^"&?\/\s]{34})'
        ],
        'channel': [
            r'youtube\.com\/channel\/([^"&?\/\s]+)',  # Channel ID
            r'youtube\.com\/@([^"&?\/\s]+)',          # Handle
            r'youtube\.com\/c\/([^"&?\/\s]+)',        # Custom URL
            r'youtube\.com\/user\/([^"&?\/\s]+)'      # Legacy username
        ]
    }
    
    for source_type, pattern_list in patterns.items():
        for pattern in pattern_list:
            match = re.search(pattern, url)
            if match:
                return source_type, match.group(1)
    
    # Special case for channel handle URLs that don't match the regex
    if '@' in url and 'youtube.com' in url:
        parts = url.split('/')
        for part in parts:
            if part.startswith('@'):
                logger.info(f"Found channel handle: {part}")
                return 'channel', part  # Return the handle with @
                
    return 'unknown', url

# ==========================
# YouTube API Handler
# ==========================
class YouTubeAPI:
    def __init__(self, api_key: str, quota_manager):
        self.api_key = api_key
        self.client = build('youtube', 'v3', developerKey=self.api_key)
        self.quota_manager = quota_manager

    def get_channel_name(self, channel_id: str) -> Optional[str]:
        """Fetch channel name using channel ID"""
        try:
            response = self.client.channels().list(
                part='snippet',
                id=channel_id
            ).execute()
            items = response.get('items', [])
            if items:
                return items[0]['snippet']['title']
        except HttpError as e:
            logger.error(f"HTTP Error while fetching channel name for {channel_id}: {e}")
        except Exception as e:
            logger.error(f"Error while fetching channel name for {channel_id}: {e}")
        return None

# ==========================
# Quota Manager
# ==========================
class QuotaManager:
    def __init__(self, daily_quota: int):
        self.daily_quota = daily_quota
        self.lock = threading.Lock()
        self.calls_made = 0

    def increment(self, amount: int = 1):
        with self.lock:
            self.calls_made += amount

    def get_calls_made(self) -> int:
        with self.lock:
            return self.calls_made

# ==========================
# Performance Monitoring
# ==========================
class PerformanceMonitor:
    def __init__(self):
        self.start_time = time.time()
        self.api_calls = 0
        self.api_call_times = []
        self.lock = threading.Lock()

    def record_api_call(self, duration: float):
        with self.lock:
            self.api_calls += 1
            self.api_call_times.append(duration)

    def get_stats(self) -> Dict:
        with self.lock:
            end_time = time.time()
            total_time = end_time - self.start_time
            avg_call_time = sum(self.api_call_times) / len(self.api_call_times) if self.api_call_times else 0
            process = psutil.Process(os.getpid())
            memory_usage_mb = process.memory_info().rss / (1024 * 1024)
            
            return {
                'total_time': total_time,
                'api_calls': self.api_calls,
                'avg_call_time': avg_call_time,
                'memory_usage_mb': memory_usage_mb
            }

# ==========================
# Batch Processor
# ==========================
class BatchProcessor:
    def __init__(self, batch_size: int = 50):
        self.batch_size = batch_size
        self.processing_queue = queue.Queue()

    def _chunks(self, lst: List, n: int):
        """Yield successive n-sized chunks from lst."""
        for i in range(0, len(lst), n):
            yield lst[i:i + n]

    def process_batch(self, batch: List[VideoInfo], processor, progress, task):
        """Process a batch of videos"""
        results = []
        for video in batch:
            result = processor(video)
            results.append(result)
            progress.update(task, advance=1)
        return results

# ==========================
# Transcript Processor
# ==========================
class TranscriptProcessor:
    def __init__(self, config: Config):
        self.config = config
        self.output_dir = Path(config.OUTPUT_DIR)
        
        self.logger = logger
        self.stats = ProcessingStats()
        self.processed_videos = []
        self.quota_manager = QuotaManager(config.DAILY_QUOTA)
        self.performance_monitor = PerformanceMonitor()
        self.batch_processor = BatchProcessor(batch_size=50)
        self.youtube_api = YouTubeAPI(config.YOUTUBE_API_KEY, self.quota_manager)
        
    def _find_existing_videos(self):
        """Find already processed videos by scanning the output directory"""
        self.processed_videos = []
        
        if not self.output_dir.exists():
            return
            
        # Search for JSON files in all subdirectories
        for json_file in self.output_dir.glob('**/*.json'):
            # Skip statistics.json and summary.csv
            if json_file.name in ['statistics.json', 'summary.csv']:
                continue
                
            try:
                # Extract video ID from filename (assumed format: title_videoId.json)
                filename = json_file.name
                if '_' in filename:
                    video_id = filename.split('_')[-1].replace('.json', '')
                    if len(video_id) == 11:  # Standard YouTube video ID length
                        self.processed_videos.append(video_id)
                
                # If can't extract from filename, try reading the file
                else:
                    with open(json_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        if 'video_id' in data:
                            self.processed_videos.append(data['video_id'])
            except Exception as e:
                self.logger.warning(f"Error parsing {json_file}: {e}")
                
        self.logger.debug(f"Found {len(self.processed_videos)} already processed videos")

    def process_videos(self, videos: List[VideoInfo]):
        """Process videos with parallel execution and progress tracking"""
        self.logger.info(f"Starting processing of {len(videos)} videos")
        
        # Check which videos have already been processed by scanning output directory
        self._find_existing_videos()
        
        # Filter already processed videos
        videos_to_process = [v for v in videos if v.video_id not in self.processed_videos]
        self.logger.info(f"Skipping {len(videos) - len(videos_to_process)} already processed videos")
        
        if not videos_to_process:
            self.logger.info("No new videos to process")
            return
            
        console = Console()
        with Progress(
            SpinnerColumn(),
            *Progress.get_default_columns(),
            TimeElapsedColumn(),
            console=console
        ) as progress:
            # Create progress tasks
            info_task = progress.add_task("Fetching video info...", total=len(videos_to_process))
            transcript_task = progress.add_task("Downloading transcripts...", total=len(videos_to_process))
            write_task = progress.add_task("Saving results...", total=len(videos_to_process))
            
            # Process in batches
            results = []
            for batch in self.batch_processor._chunks(videos_to_process, self.config.MAX_WORKERS * 2):
                # Fetch video info in parallel using ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    video_info_futures = [
                        executor.submit(self._fetch_video_info, video)
                        for video in batch
                    ]
                    
                    for future in video_info_futures:
                        future.result()
                        progress.update(info_task, advance=1)
                
                # Download transcripts using a separate process pool
                batch_results = []
                with ProcessPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    # Use a standalone function that doesn't require class instance
                    futures = [
                        executor.submit(download_transcript, video.video_id, video)
                        for video in batch
                    ]
                    
                    for future in futures:
                        result = future.result()
                        batch_results.append(result)
                        progress.update(transcript_task, advance=1)
                
                # Write results in parallel using ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    write_futures = [
                        executor.submit(self._write_result, result)
                        for result in batch_results
                    ]
                    
                    for future in write_futures:
                        future.result()
                        progress.update(write_task, advance=1)
                
                results.extend(batch_results)
            
        # Update stats and save results
        self._update_stats(results)
        self._save_final_results(results)
        
        # Log performance stats
        perf_stats = self.performance_monitor.get_stats()
        self.logger.info(
            f"Processing completed in {perf_stats['total_time']:.2f}s. "
            f"API calls: {perf_stats['api_calls']}, "
            f"Avg call time: {perf_stats['avg_call_time']:.2f}s, "
            f"Memory usage: {perf_stats['memory_usage_mb']:.1f}MB"
        )

    def _fetch_video_info(self, video: VideoInfo) -> VideoInfo:
        """Fetch video information from YouTube API"""
        try:
            start_time = time.time()
            youtube = YouTubeAPI(self.config.YOUTUBE_API_KEY, self.quota_manager)
            
            response = youtube.client.videos().list(
                part='snippet',
                id=video.video_id
            ).execute()
            
            duration = time.time() - start_time
            self.performance_monitor.record_api_call(duration)
            
            if response['items']:
                snippet = response['items'][0]['snippet']
                video.title = snippet['title']
                video.channel_id = snippet['channelId']
                video.channel_name = snippet['channelTitle']
                video.publish_date = datetime.strptime(
                    snippet['publishedAt'],
                    '%Y-%m-%dT%H:%M:%SZ'
                )
            return video
            
        except Exception as e:
            self.logger.error(f"Error fetching info for video {video.video_id}: {e}")
            return video

    def _write_result(self, result: TranscriptResult):
        """Write transcript result to file"""
        if result.transcript:
            try:
                youtube = YouTubeAPI(self.config.YOUTUBE_API_KEY, self.quota_manager)
                channel_name = youtube.get_channel_name(result.video_info.channel_id)
                if not channel_name or channel_name == result.video_info.channel_id:
                    channel_name = result.video_info.channel_name or "Unknown Channel"
                    
                safe_channel_name = sanitize_filename(channel_name, self.config.MAX_FOLDER_NAME_LENGTH)
                
                # Create channel directory
                channel_dir = self.output_dir / safe_channel_name
                channel_dir.mkdir(exist_ok=True)
                
                # Set output path based on whether the video is from a playlist
                output_path = channel_dir
                if hasattr(result.video_info, 'playlist_id') and result.video_info.playlist_id:
                    # This video is from a playlist, create a subfolder
                    playlist_name = f"playlist_{result.video_info.playlist_id}"
                    playlist_dir = channel_dir / playlist_name
                    playlist_dir.mkdir(exist_ok=True)
                    output_path = playlist_dir
                
                title = result.video_info.title or "Unknown Title"
                safe_title = sanitize_filename(title, 50)
                filename = f"{safe_title}_{result.video_info.video_id}.json"
                
                # Convert transcript array to continuous text
                continuous_transcript = ""
                if result.transcript:
                    for segment in result.transcript:
                        continuous_transcript += segment['text'] + " "
                    continuous_transcript = continuous_transcript.strip()
                
                with open(output_path / filename, 'w', encoding='utf-8') as f:
                    json.dump({
                        'channel_id': result.video_info.channel_id,
                        'channel_name': channel_name,
                        'video_id': result.video_info.video_id,
                        'video_title': result.video_info.title,
                        'playlist_id': getattr(result.video_info, 'playlist_id', None),
                        'transcript': continuous_transcript,
                        'language': result.language,
                        'timestamp': result.timestamp.isoformat(),
                        'processing_time': result.processing_time
                    }, f, indent=2)
            except Exception as e:
                self.logger.error(f"Error saving transcript for video {result.video_info.video_id}: {e}")

    def _update_stats(self, results: List[TranscriptResult]):
        """Update processing statistics"""
        self.stats.start_time = datetime.now()
        for result in results:
            self.stats.total_videos += 1
            if result.status == 'Success':
                self.stats.successful_extractions += 1
            else:
                self.stats.failed_extractions += 1
                self.stats.errors.append(result.error_message)
            self.stats.total_processing_time += result.processing_time
        
        if self.stats.total_videos > 0:
            self.stats.success_rate = (self.stats.successful_extractions / self.stats.total_videos) * 100
        self.stats.end_time = datetime.now()

    def _save_final_results(self, results: List[TranscriptResult]):
        """Save final results to CSV and JSON"""
        self._save_summary(results)
        self._save_stats()

    def _save_summary(self, results: List[TranscriptResult]):
        """Save a summary CSV of all transcripts"""
        summary_path = self.output_dir / 'summary.csv'
        try:
            with open(summary_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow([
                    'Video ID', 'Video Title', 'Channel ID', 'Channel Name',
                    'Status', 'Language', 'Error Message', 'Processing Time (s)',
                    'Timestamp'
                ])
                
                for result in results:
                    writer.writerow([
                        result.video_info.video_id,
                        result.video_info.title,
                        result.video_info.channel_id,
                        result.video_info.channel_name,
                        result.status,
                        result.language or 'N/A',
                        result.error_message or 'N/A',
                        f"{result.processing_time:.2f}",
                        result.timestamp.isoformat()
                    ])
        except Exception as e:
            self.logger.error(f"Error writing summary CSV: {e}")

    def _save_stats(self):
        """Save processing statistics to JSON"""
        stats_path = self.output_dir / 'statistics.json'
        try:
            with open(stats_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'total_videos': self.stats.total_videos,
                    'successful_extractions': self.stats.successful_extractions,
                    'failed_extractions': self.stats.failed_extractions,
                    'success_rate': self.stats.success_rate,
                    'total_processing_time_seconds': self.stats.total_processing_time,
                    'errors': self.stats.errors,
                    'start_time': self.stats.start_time.isoformat() if self.stats.start_time else None,
                    'end_time': self.stats.end_time.isoformat() if self.stats.end_time else None
                }, f, indent=2)
        except Exception as e:
            self.logger.error(f"Error writing statistics JSON: {e}")

# ==========================
# Transcript Download Function
# ==========================
def download_transcript(video_id: str, video: VideoInfo) -> TranscriptResult:
    """Standalone function for downloading transcripts"""
    start_time = time.time()
    try:
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        
        # Try English first
        try:
            transcript = transcript_list.find_transcript(['en'])
        except NoTranscriptFound:
            # If no English, get the first available transcript
            try:
                transcript = next(iter(transcript_list))
            except StopIteration:
                raise Exception("No transcripts available")
        
        transcript_data = transcript.fetch()
        
        return TranscriptResult(
            video_info=video,
            transcript=transcript_data,
            language=transcript.language_code,
            status='Success',
            error_message=None,
            timestamp=datetime.now(),
            processing_time=time.time() - start_time
        )
        
    except (TranscriptsDisabled, VideoUnavailable, NoTranscriptAvailable, NoTranscriptFound) as e:
        return TranscriptResult(
            video_info=video,
            transcript=None,
            language=None,
            status='Failed',
            error_message=str(e),
            timestamp=datetime.now(),
            processing_time=time.time() - start_time
        )
    except Exception as e:
        return TranscriptResult(
            video_info=video,
            transcript=None,
            language=None,
            status='Failed',
            error_message=str(e),
            timestamp=datetime.now(),
            processing_time=time.time() - start_time
        )

def batch_results_from_results(results: List[TranscriptResult], batch: List[VideoInfo]) -> List[TranscriptResult]:
    """Helper function to filter results for the current batch"""
    batch_ids = set(video.video_id for video in batch)
    return [result for result in results if result.video_info.video_id in batch_ids]

# ==========================
# Reading CSV and Extracting Videos
# ==========================
def read_sources_from_csv(csv_path: Path, config: Config) -> List[VideoInfo]:
    """Read YouTube URLs from a CSV file and convert to VideoInfo objects"""
    videos = []
    youtube_api = YouTubeAPI(config.YOUTUBE_API_KEY, QuotaManager(config.DAILY_QUOTA))
    
    if not csv_path.exists():
        logger.error(f"CSV file not found: {csv_path}")
        return videos
    
    try:
        with open(csv_path, 'r', encoding='utf-8') as f:
            # Try multiple ways to read the file - first as CSV
            try:
                reader = csv.reader(f)
                rows = list(reader)
                if not rows:
                    # If no rows found, try reading as plain text
                    f.seek(0)
                    rows = [[line.strip()] for line in f if line.strip()]
            except:
                # If CSV parsing fails, read as plain text
                f.seek(0)
                rows = [[line.strip()] for line in f if line.strip()]
            
            # Skip header if it looks like one
            if rows and rows[0] and rows[0][0].lower() in ['url', 'link', 'video', 'youtube']:
                start_row = 1
            else:
                start_row = 0
            
            # Process each URL
            for row_num, row in enumerate(rows[start_row:], start=start_row+1):
                if row and len(row) > 0 and row[0].strip():
                    url = row[0].strip()
                    logger.info(f"Processing URL: {url}")
                    source_type, id_value = extract_youtube_id(url)
                    logger.info(f"Identified as {source_type}: {id_value}")
                    
                    try:
                        if source_type == 'video':
                            video_info = VideoInfo(
                                video_id=id_value,
                                title="",
                                channel_id="",
                                publish_date=datetime.now()
                            )
                            videos.append(video_info)
                            logger.info(f"Added video: {id_value}")
                        elif source_type == 'playlist':
                            logger.info(f"Fetching videos from playlist: {id_value}")
                            playlist_videos = get_playlist_videos(youtube_api, id_value)
                            videos.extend(playlist_videos)
                            logger.info(f"Found {len(playlist_videos)} videos in playlist")
                        elif source_type == 'channel':
                            logger.info(f"Fetching videos from channel: {id_value}")
                            channel_videos = get_channel_videos(youtube_api, id_value)
                            videos.extend(channel_videos)
                            logger.info(f"Found {len(channel_videos)} videos in channel")
                        else:
                            logger.warning(f"Skipping unknown URL type in row {row_num}: {url}")
                    except Exception as e:
                        logger.error(f"Error processing row {row_num}: {e}")
                        continue
    except Exception as e:
        logger.error(f"Error reading CSV file {csv_path}: {e}")
    
    if not videos:
        logger.warning(f"No valid video URLs found in {csv_path}")
    else:
        logger.info(f"Found total of {len(videos)} videos in {csv_path}")
        
    return videos

# ==========================
# Playlist and Channel Video Retrieval
# ==========================
def get_playlist_videos(youtube_api: YouTubeAPI, playlist_id: str) -> List[VideoInfo]:
    videos = []
    try:
        # First, get the playlist details to get channel information
        playlist_request = youtube_api.client.playlists().list(
            part='snippet',
            id=playlist_id
        )
        playlist_response = playlist_request.execute()
        
        channel_id = None
        channel_name = None
        if playlist_response.get('items'):
            playlist_snippet = playlist_response['items'][0]['snippet']
            channel_id = playlist_snippet.get('channelId')
            channel_name = playlist_snippet.get('channelTitle')
            logger.info(f"Playlist belongs to channel: {channel_name} (ID: {channel_id})")
        
        # Now get videos from the playlist
        next_page_token = None
        while True:
            request = youtube_api.client.playlistItems().list(
                part='snippet',
                playlistId=playlist_id,
                maxResults=50,
                pageToken=next_page_token
            )
            response = request.execute()
            
            for item in response.get('items', []):
                try:
                    snippet = item['snippet']
                    video_info = VideoInfo(
                        video_id=snippet['resourceId']['videoId'],
                        title=snippet.get('title', ''),
                        channel_id=channel_id or snippet.get('channelId', ''),
                        channel_name=channel_name or snippet.get('channelTitle', ''),
                        publish_date=datetime.now(),  # Placeholder, will be updated later
                        playlist_id=playlist_id  # Set the playlist ID
                    )
                    videos.append(video_info)
                except KeyError as e:
                    logger.warning(f"Skipping playlist item due to missing data: {e}")
            
            next_page_token = response.get('nextPageToken')
            if not next_page_token:
                break
                
    except Exception as e:
        logger.error(f"Error fetching playlist videos: {e}")
    
    return videos

def get_channel_videos(youtube_api: YouTubeAPI, channel_id: str) -> List[VideoInfo]:
    videos = []
    try:
        # Handle special case for @username format
        channel_id_param = channel_id
        is_handle = False
        
        if channel_id.startswith('@'):
            is_handle = True
            # First try searching for the channel by handle
            search_request = youtube_api.client.search().list(
                part='snippet',
                q=channel_id,
                type='channel',
                maxResults=1
            )
            search_response = search_request.execute()
            
            if search_response.get('items'):
                channel_id_param = search_response['items'][0]['id']['channelId']
                channel_name = search_response['items'][0]['snippet']['title']
                logger.info(f"Found channel ID {channel_id_param} for handle {channel_id}")
            else:
                logger.warning(f"Could not find channel ID for handle {channel_id} through search")
        
        # Try with channel ID
        request = youtube_api.client.channels().list(
            part='contentDetails,snippet',
            id=channel_id_param
        )
        response = request.execute()
        
        # If handle search didn't work, try with forUsername
        if not response.get('items') and is_handle:
            handle = channel_id.replace('@', '')
            request = youtube_api.client.channels().list(
                part='contentDetails,snippet',
                forUsername=handle
            )
            response = request.execute()
        
        # If still no results, try direct handle lookup as a last resort
        if not response.get('items') and is_handle:
            try:
                request = youtube_api.client.channels().list(
                    part='contentDetails,snippet',
                    handle=channel_id
                )
                response = request.execute()
            except HttpError:
                # The API might not support direct handle lookup
                logger.warning(f"Direct handle lookup not supported for {channel_id}")
        
        if response.get('items'):
            channel_name = response['items'][0]['snippet']['title']
            uploads_playlist_id = response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
            logger.info(f"Found channel: {channel_name} with uploads playlist ID: {uploads_playlist_id}")
            
            # Get videos from upload playlist
            playlist_videos = get_playlist_videos(youtube_api, uploads_playlist_id)
            
            # Set the channel name for all videos
            for video in playlist_videos:
                video.channel_name = channel_name
            
            return playlist_videos
        else:
            logger.error(f"Could not find channel using ID, handle, or username: {channel_id}")
            
    except Exception as e:
        logger.error(f"Error fetching channel videos: {e}")
    
    return videos

# ==========================
# Main Function
# ==========================
def main():
    try:
        config = Config()
        processor = TranscriptProcessor(config)
        
        # Create input directory if it doesn't exist
        config.INPUT_CSV_DIR.mkdir(parents=True, exist_ok=True)
        
        # Get all CSV files
        csv_files = list(config.INPUT_CSV_DIR.glob('*.csv'))
        if not csv_files:
            logger.error("No CSV files found in input directory")
            return
            
        # Process each CSV file
        for csv_file in csv_files:
            try:
                videos = read_sources_from_csv(csv_file, config)
                if videos:
                    processor.process_videos(videos)
                else:
                    logger.warning(f"No valid video URLs found in {csv_file}")
            except Exception as e:
                logger.error(f"Error processing {csv_file}: {e}")
                continue
                
    except Exception as e:
        logger.error(f"Application error: {e}")

# ==========================
# Requirements Check
# ==========================
def check_requirements():
    required_packages = {
        'rich': 'rich',
        'tqdm': 'tqdm',
        'youtube_transcript_api': 'youtube-transcript-api',
        'googleapiclient': 'google-api-python-client',
        'psutil': 'psutil'
    }
    
    missing_packages = []
    
    for import_name, package_name in required_packages.items():
        try:
            __import__(import_name)
        except ImportError:
            missing_packages.append(package_name)
    
    if missing_packages:
        print("Missing required packages. Please install them using:")
        print(f"pip install {' '.join(missing_packages)}")
        sys.exit(1)

# ==========================
# Execute Script
# ==========================
if __name__ == '__main__':
    check_requirements()
    main() 