import re
import csv
import json
import time
import logging
import threading
import sys
import queue
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from functools import partial

import psutil
from tqdm import tqdm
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


# Setup logging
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
            file_handler = logging.FileHandler(output_dir / 'download.log')
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
    return logger

logger = setup_logger()


# Data Models
@dataclass
class VideoInfo:
    video_id: str
    title: str
    channel_id: str
    publish_date: datetime
    channel_name: Optional[str] = None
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
    errors: Dict[str, int] = None
    start_time: str = None
    end_time: str = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = {}
        if self.start_time is None:
            self.start_time = datetime.now().isoformat()


# Configuration
class Config:
    def __init__(self):
        self.INPUT_CSV_DIR = Path("input")
        self.OUTPUT_DIR = Path("youtube_transcripts")
        self.YOUTUBE_API_KEY = "YOUR_API_KEY_HERE"  # Replace with your API key
        self.DAILY_QUOTA = 10000
        self.MAX_WORKERS = 8  # Increased for better parallelism
        self.MAX_RETRIES = 3
        self.REQUEST_DELAY = 1.0
        self.MAX_FOLDER_NAME_LENGTH = 100


# Quota Management
class QuotaManager:
    def __init__(self, daily_quota: Optional[int] = None):
        self.daily_quota = daily_quota
        self.used_quota = 0
        self.reset_time = datetime.now() + timedelta(days=1)
        self._lock = threading.Lock()

    def check_quota(self, cost: int = 1) -> bool:
        if not self.daily_quota:
            return True
            
        with self._lock:
            if datetime.now() > self.reset_time:
                self.used_quota = 0
                self.reset_time = datetime.now() + timedelta(days=1)
            
            if self.used_quota + cost > self.daily_quota:
                logger.warning("Daily quota exceeded")
                return False
            
            self.used_quota += cost
            return True


# YouTube API Interface
class YouTubeAPI:
    def __init__(self, api_key: str, quota_manager: QuotaManager):
        self.api_key = api_key
        self.quota_manager = quota_manager
        self._client = None
        self._channel_cache = {}
        self._lock = threading.Lock()

    @property
    def client(self):
        if not self._client:
            try:
                self._client = build('youtube', 'v3', developerKey=self.api_key)
            except Exception as e:
                logger.error(f"Failed to initialize YouTube API client: {e}")
                raise
        return self._client

    def get_channel_name(self, channel_id: str) -> str:
        if not channel_id:
            return "Unknown Channel"
            
        if channel_id in self._channel_cache:
            return self._channel_cache[channel_id]

        try:
            if not self.quota_manager.check_quota(1):  # Assuming 1 unit per call
                return channel_id

            response = self.client.channels().list(
                part='snippet',
                id=channel_id
            ).execute()

            if response.get('items'):
                name = response['items'][0]['snippet']['title']
                self._channel_cache[channel_id] = name
                return name
            else:
                logger.warning(f"No channel found for ID: {channel_id}")
                return channel_id

        except Exception as e:
            logger.warning(f"Failed to get channel name for {channel_id}: {e}")
            return channel_id

    def get_video_info(self, video_id: str) -> Optional[Dict]:
        if not self.quota_manager.check_quota(1):  # Assuming 1 unit per call
            logger.warning("API quota exceeded")
            return None

        try:
            response = self.client.videos().list(
                part='snippet,contentDetails,statistics',
                id=video_id
            ).execute()

            if response.get('items'):
                return response['items'][0]['snippet']
            else:
                logger.warning(f"No video found for ID: {video_id}")
                return None

        except Exception as e:
            logger.error(f"Failed to get video info for {video_id}: {e}")
            return None


# Performance Monitoring
class PerformanceMonitor:
    """Monitors processing performance and resource usage"""
    def __init__(self):
        self.start_time = time.time()
        self.api_calls = 0
        self.api_call_times = []
        self._lock = threading.Lock()
        
    def record_api_call(self, duration: float):
        with self._lock:
            self.api_calls += 1
            self.api_call_times.append(duration)
    
    def get_memory_usage(self):
        process = psutil.Process()
        return process.memory_info().rss / 1024 / 1024  # MB
    
    def get_stats(self):
        elapsed = time.time() - self.start_time
        avg_call_time = sum(self.api_call_times) / len(self.api_call_times) if self.api_call_times else 0
        return {
            'total_time': elapsed,
            'api_calls': self.api_calls,
            'avg_call_time': avg_call_time,
            'memory_usage_mb': self.get_memory_usage()
        }


# Batch Processing
class BatchProcessor:
    """Handles batched API requests with retries and rate limiting"""
    def __init__(self, batch_size: int = 50, max_retries: int = 3, delay: float = 1.0):
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.delay = delay
        self.queue = queue.Queue()
        
    def process_batch(self, items: list, process_func):
        """Process items in batches with retries"""
        results = []
        for batch in self._chunks(items, self.batch_size):
            batch_results = []
            with ThreadPoolExecutor(max_workers=min(32, len(batch))) as executor:
                futures = [
                    executor.submit(self._retry_wrapper, process_func, item)
                    for item in batch
                ]
                for future in futures:
                    try:
                        result = future.result()
                        batch_results.append(result)
                    except Exception as e:
                        logger.error(f"Batch processing error: {e}")
            results.extend(batch_results)
            time.sleep(self.delay)  # Rate limiting between batches
        return results
    
    def _retry_wrapper(self, func, item):
        """Retry function with exponential backoff"""
        for attempt in range(1, self.max_retries + 1):
            try:
                return func(item)
            except Exception as e:
                if attempt == self.max_retries:
                    logger.error(f"Failed after {self.max_retries} attempts: {e}")
                    raise
                backoff_time = self.delay * (2 ** (attempt - 1))
                logger.warning(f"Retrying ({attempt}/{self.max_retries}) after {backoff_time}s due to error: {e}")
                time.sleep(backoff_time)
    
    @staticmethod
    def _chunks(lst, n):
        """Split list into chunks of size n"""
        for i in range(0, len(lst), n):
            yield lst[i:i + n]


# Utility Functions
def sanitize_filename(name: str, max_length: int) -> str:
    name = re.sub(r'[<>:"/\\|?*]', '', name)
    name = re.sub(r'[\s\t\n\r]+', '_', name)
    if len(name) > max_length:
        name = name[:max_length-3] + '...'
    return name

def extract_youtube_id(url: str) -> Tuple[str, str]:
    """Extract YouTube ID and type from URL"""
    patterns = {
        'video': [
            r'(?:youtube\.com\/(?:[^\/]+\/.+\/|(?:v|e(?:mbed)?)\/|.*[?&]v=)|youtu\.be\/)([A-Za-z0-9_-]{11})'
        ],
        'playlist': [
            r'(?:youtube\.com\/.*[?&]list=)([A-Za-z0-9_-]{34})'
        ],
        'channel': [
            r'youtube\.com\/channel\/([A-Za-z0-9_-]{24})',  # Channel ID
            r'youtube\.com\/@([A-Za-z0-9_-]+)',          # Handle
            r'youtube\.com\/c\/([A-Za-z0-9_-]+)',        # Custom URL
            r'youtube\.com\/user\/([A-Za-z0-9_-]+)'      # Legacy username
        ]
    }
    
    for source_type, pattern_list in patterns.items():
        for pattern in pattern_list:
            match = re.search(pattern, url)
            if match:
                return source_type, match.group(1)
    
    return 'unknown', url

def get_playlist_videos(youtube_api: YouTubeAPI, playlist_id: str) -> List[VideoInfo]:
    """Get all video IDs from a playlist"""
    videos = []
    try:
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
                    video_id = snippet['resourceId']['videoId']
                    video_info = VideoInfo(
                        video_id=video_id,
                        title=snippet.get('title', ''),
                        channel_id=snippet.get('channelId', ''),
                        publish_date=datetime.now()  # Will fetch actual date later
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
    """Get recent videos from a channel"""
    videos = []
    try:
        # First, get the channel's uploads playlist ID
        request = youtube_api.client.channels().list(
            part='contentDetails',
            id=channel_id
        )
        response = request.execute()
        
        if not response.get('items'):
            # Try with handle (remove @ if present)
            handle = channel_id.replace('@', '')
            request = youtube_api.client.channels().list(
                part='contentDetails',
                forUsername=handle
            )
            response = request.execute()
        
        if response.get('items'):
            uploads_playlist_id = response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
            # Get videos from uploads playlist
            return get_playlist_videos(youtube_api, uploads_playlist_id)
        else:
            logger.error(f"Could not find channel: {channel_id}")
            
    except Exception as e:
        logger.error(f"Error fetching channel videos: {e}")
    
    return videos

# Main Processing Classes
class ResultsWriter:
    def __init__(self, output_dir: Path, youtube_api: YouTubeAPI):
        self.output_dir = output_dir
        self.youtube_api = youtube_api
        self.logger = logger

    def save_results(self, results: List[TranscriptResult], stats: ProcessingStats):
        self._save_transcripts(results)
        self._save_summary(results)
        self._save_stats(stats)

    def _save_transcripts(self, results: List[TranscriptResult]):
        for result in results:
            if result.transcript:
                try:
                    channel_name = self.youtube_api.get_channel_name(result.video_info.channel_id)
                    if not channel_name or channel_name == result.video_info.channel_id:
                        channel_name = result.video_info.channel_name or "Unknown Channel"
                        
                    safe_channel_name = sanitize_filename(channel_name, 100)
                    output_path = self.output_dir / safe_channel_name
                    output_path.mkdir(parents=True, exist_ok=True)
                    
                    title = result.video_info.title or "Unknown Title"
                    safe_title = sanitize_filename(title, 50)
                    filename = f"{safe_title}_{result.video_info.video_id}.json"
                    
                    with open(output_path / filename, 'w', encoding='utf-8') as f:
                        json.dump({
                            'channel_id': result.video_info.channel_id,
                            'channel_name': channel_name,
                            'video_id': result.video_info.video_id,
                            'video_title': result.video_info.title,
                            'transcript': result.transcript,
                            'language': result.language,
                            'timestamp': result.timestamp.isoformat(),
                            'processing_time': result.processing_time
                        }, f, indent=2)
                except Exception as e:
                    self.logger.error(f"Error saving transcript for video {result.video_info.video_id}: {e}")

    def _save_summary(self, results: List[TranscriptResult]):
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
                    channel_name = self.youtube_api.get_channel_name(result.video_info.channel_id)
                    writer.writerow([
                        result.video_info.video_id,
                        result.video_info.title,
                        result.video_info.channel_id,
                        channel_name,
                        result.status,
                        result.language or 'N/A',
                        result.error_message or 'N/A',
                        f"{result.processing_time:.2f}",
                        result.timestamp.isoformat()
                    ])
        except Exception as e:
            self.logger.error(f"Error writing summary CSV: {e}")

    def _save_stats(self, stats: ProcessingStats):
        stats_path = self.output_dir / 'statistics.json'
        try:
            with open(stats_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'total_videos': stats.total_videos,
                    'successful_extractions': stats.successful_extractions,
                    'failed_extractions': stats.failed_extractions,
                    'success_rate': stats.success_rate,
                    'total_processing_time': stats.total_processing_time,
                    'errors': stats.errors,
                    'start_time': stats.start_time,
                    'end_time': datetime.now().isoformat()
                }, f, indent=2)
        except Exception as e:
            self.logger.error(f"Error writing statistics JSON: {e}")


class TranscriptProcessor:
    def __init__(self, config: Config):
        self.config = config
        self.output_dir = Path(config.OUTPUT_DIR)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        self.logger = logger
        self.stats = ProcessingStats()
        self.processed_videos = []
        self.quota_manager = QuotaManager(config.DAILY_QUOTA)
        self.performance_monitor = PerformanceMonitor()
        self.batch_processor = BatchProcessor(
            batch_size=50,
            max_retries=config.MAX_RETRIES,
            delay=config.REQUEST_DELAY
        )
        self.youtube_api = YouTubeAPI(config.YOUTUBE_API_KEY, self.quota_manager)
        self.results_writer = ResultsWriter(self.output_dir, self.youtube_api)

    def process_videos(self, videos: List[VideoInfo]):
        """Process videos with parallel execution and progress tracking"""
        self.logger.info(f"Starting processing of {len(videos)} videos")
        
        # Filter already processed videos
        videos_to_process = [v for v in videos if v.video_id not in self.processed_videos]
        if not videos_to_process:
            self.logger.info("No new videos to process")
            return
            
        console = Console()
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TimeElapsedColumn(),
            console=console,
            transient=True
        ) as progress:
            # Create progress tasks
            info_task = progress.add_task("[green]Fetching video info...", total=len(videos_to_process))
            transcript_task = progress.add_task("[cyan]Downloading transcripts...", total=len(videos_to_process))
            write_task = progress.add_task("[magenta]Saving results...", total=len(videos_to_process))
            
            # Process in batches
            results = []
            for batch in self.batch_processor._chunks(videos_to_process, self.config.MAX_WORKERS * 2):
                # Fetch video info in parallel
                with ThreadPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    video_info_futures = [
                        executor.submit(self._fetch_video_info, video)
                        for video in batch
                    ]
                    
                    for future in video_info_futures:
                        try:
                            future.result()
                        except Exception as e:
                            self.logger.error(f"Error fetching video info: {e}")
                        progress.update(info_task, advance=1)
                
                # Download transcripts in parallel
                with ProcessPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    transcript_futures = [
                        executor.submit(fetch_transcript_standalone, video.video_id, video)
                        for video in batch
                    ]
                    
                    for future in transcript_futures:
                        try:
                            result = future.result()
                            results.append(result)
                        except Exception as e:
                            self.logger.error(f"Error downloading transcript: {e}")
                        progress.update(transcript_task, advance=1)
                
                # Write results in parallel
                with ThreadPoolExecutor(max_workers=self.config.MAX_WORKERS) as executor:
                    write_futures = [
                        executor.submit(self._write_result, result)
                        for result in batch
                    ]
                    
                    for future in write_futures:
                        try:
                            future.result()
                        except Exception as e:
                            self.logger.error(f"Error writing result: {e}")
                        progress.update(write_task, advance=1)
            
        # Update stats and save results
        self._update_stats(results)
        self.results_writer.save_results(results, self.stats)
        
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
            video_data = self.youtube_api.get_video_info(video.video_id)
            duration = time.time() - start_time
            self.performance_monitor.record_api_call(duration)
            
            if video_data:
                video.title = video_data.get('title', 'Unknown Title')
                video.channel_id = video_data.get('channelId', '')
                video.channel_name = video_data.get('channelTitle', 'Unknown Channel')
                try:
                    video.publish_date = datetime.strptime(
                        video_data.get('publishedAt', ''), 
                        '%Y-%m-%dT%H:%M:%SZ'
                    )
                except (ValueError, TypeError):
                    video.publish_date = datetime.now()
            else:
                self.logger.warning(f"No data found for video ID: {video.video_id}")
                
            return video
            
        except Exception as e:
            self.logger.error(f"Error fetching info for video {video.video_id}: {e}")
            return video

    def _write_result(self, result: TranscriptResult):
        """Write transcript result to file"""
        if result.transcript:
            try:
                channel_name = self.youtube_api.get_channel_name(result.video_info.channel_id)
                if not channel_name or channel_name == result.video_info.channel_id:
                    channel_name = result.video_info.channel_name or "Unknown Channel"
                    
                safe_channel_name = sanitize_filename(channel_name, self.config.MAX_FOLDER_NAME_LENGTH)
                output_path = self.output_dir / safe_channel_name
                output_path.mkdir(parents=True, exist_ok=True)
                
                title = result.video_info.title or "Unknown Title"
                safe_title = sanitize_filename(title, 50)
                filename = f"{safe_title}_{result.video_info.video_id}.json"
                
                with open(output_path / filename, 'w', encoding='utf-8') as f:
                    json.dump({
                        'channel_id': result.video_info.channel_id,
                        'channel_name': channel_name,
                        'video_id': result.video_info.video_id,
                        'video_title': result.video_info.title,
                        'transcript': result.transcript,
                        'language': result.language,
                        'timestamp': result.timestamp.isoformat(),
                        'processing_time': result.processing_time
                    }, f, indent=2)
            except Exception as e:
                self.logger.error(f"Error saving transcript for video {result.video_info.video_id}: {e}")

    def _update_stats(self, results: List[TranscriptResult]):
        for result in results:
            self.stats.total_videos += 1
            self.stats.total_processing_time += result.processing_time
            
            if result.status == 'Success':
                self.stats.successful_extractions += 1
            else:
                self.stats.failed_extractions += 1
                error_type = type(result.error_message).__name__ if result.error_message else 'Unknown'
                self.stats.errors[error_type] = self.stats.errors.get(error_type, 0) + 1

        if self.stats.total_videos > 0:
            self.stats.success_rate = self.stats.successful_extractions / self.stats.total_videos
    
    def _save_final_results(self, results: List[TranscriptResult]):
        self.results_writer.save_results(results, self.stats)


# Standalone Transcript Fetching Function (Pickle-Friendly)
def fetch_transcript_standalone(video_id: str, video: VideoInfo) -> TranscriptResult:
    """Standalone function for fetching transcripts (pickle-friendly)"""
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
        
        result = transcript.fetch()
        
        return TranscriptResult(
            video_info=video,
            transcript=result,
            language=transcript.language_code,
            status='Success',
            error_message=None,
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


# Reading Sources from CSV
def read_sources_from_csv(csv_path: Path, config: Config) -> List[VideoInfo]:
    """Read YouTube URLs from a CSV file and convert to VideoInfo objects"""
    videos = []
    youtube_api = YouTubeAPI(config.YOUTUBE_API_KEY, QuotaManager(config.DAILY_QUOTA))
    
    try:
        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            header = next(reader, None)  # Skip header if exists
            for row_num, row in enumerate(reader, start=2):
                if row and row[0].strip():
                    url = row[0].strip()
                    source_type, id_value = extract_youtube_id(url)
                    
                    try:
                        if source_type == 'video':
                            video_info = VideoInfo(
                                video_id=id_value,
                                title="",
                                channel_id="",
                                publish_date=datetime.now()
                            )
                            videos.append(video_info)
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
    except FileNotFoundError:
        logger.error(f"CSV file not found: {csv_path}")
    except Exception as e:
        logger.error(f"Error reading CSV file {csv_path}: {e}")
    
    logger.info(f"Found total of {len(videos)} videos in {csv_path}")
    return videos


# Main Function
def main():
    try:
        config = Config()
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        logger = setup_logger('youtube_downloader', config.OUTPUT_DIR)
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

# Requirements Check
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


if __name__ == '__main__':
    check_requirements()
    main() 