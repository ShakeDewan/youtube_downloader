# utils.py
import re
import csv
import time
import json
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any, Union, Set, Iterator
import threading
import concurrent.futures
from functools import wraps
import random
import urllib.parse

from .models import VideoInfo, TranscriptResult, ProcessingStats, VideoSourceType
from .logger import setup_logger

logger = setup_logger(__name__)

class RetryExhausted(Exception):
    """Exception raised when all retries are exhausted"""
    pass

class FileOperationError(Exception):
    """Exception raised when file operations fail"""
    pass

class ProgressTracker:
    """Tracks progress of batch operations with ETA calculation"""
    def __init__(self, total: int = 0, desc: str = "Processing"):
        self.start_time = time.time()
        self.total = total
        self.completed = 0
        self.failures = 0
        self.description = desc
        self._lock = threading.Lock()
        
    def update(self, success: bool = True) -> None:
        """Update progress counter"""
        with self._lock:
            self.completed += 1
            if not success:
                self.failures += 1
    
    def get_stats(self) -> Dict[str, Any]:
        """Get current progress statistics including ETA"""
        elapsed = time.time() - self.start_time
        rate = self.completed / elapsed if elapsed > 0 else 0
        remaining = (self.total - self.completed) / rate if rate > 0 else float('inf')
        
        return {
            'description': self.description,
            'completed': self.completed,
            'total': self.total,
            'failures': self.failures,
            'success_rate': (self.completed - self.failures) / self.completed if self.completed else 0,
            'elapsed_seconds': elapsed,
            'elapsed': str(timedelta(seconds=int(elapsed))),
            'eta_seconds': remaining,
            'eta': str(timedelta(seconds=int(remaining))) if remaining != float('inf') else 'Unknown',
            'percent_complete': (self.completed / self.total * 100) if self.total > 0 else 0
        }

def sanitize_filename(name: str, max_length: int = 150) -> str:
    """Sanitize and truncate filename/foldername
    
    Args:
        name: The string to sanitize
        max_length: Maximum length for the resulting string
        
    Returns:
        Sanitized string safe for use as a filename
    """
    if not name:
        return "unknown"
        
    # Replace invalid characters with underscore
    name = re.sub(r'[<>:"/\\|?*]', '', name)
    name = re.sub(r'[\s\t\n\r]+', '_', name)
    
    # Truncate if needed
    if len(name) > max_length:
        name = name[:max_length-3] + '...'
    
    # Ensure it's not empty after sanitization
    if not name:
        return "unnamed"
    
    return name

def get_input_csv_files(input_dir: Path) -> List[Path]:
    """Get all CSV files from the input directory
    
    Args:
        input_dir: Directory to search for CSV files
        
    Returns:
        List of Path objects for CSV files
    """
    if not input_dir.exists():
        logger.info(f"Creating input directory: {input_dir}")
        input_dir.mkdir(parents=True, exist_ok=True)
        return []
        
    csv_files = list(input_dir.glob('*.csv'))
    logger.info(f"Found {len(csv_files)} CSV files in {input_dir}")
    return csv_files

def extract_youtube_id(url: str) -> Tuple[VideoSourceType, str]:
    """Extract YouTube ID and type from URL
    
    Args:
        url: YouTube URL
        
    Returns:
        Tuple of (source type, ID)
    """
    # Clean and normalize the URL
    url = url.strip()
    
    # Extract video IDs
    video_patterns = [
        r'(?:youtube\.com\/(?:[^\/]+\/.+\/|(?:v|e(?:mbed)?)\/|.*[?&]v=)|youtu\.be\/)([^"&?\/\s]{11})',
        r'youtube\.com\/shorts\/([^"&?\/\s]{11})'
    ]
    
    for pattern in video_patterns:
        match = re.search(pattern, url)
        if match:
            return VideoSourceType.VIDEO, match.group(1)
    
    # Extract playlist IDs
    playlist_pattern = r'(?:youtube\.com\/.*[?&]list=)([^"&?\/\s]{34})'
    match = re.search(playlist_pattern, url)
    if match:
        return VideoSourceType.PLAYLIST, match.group(1)
    
    # Extract channel IDs/handles
    channel_patterns = [
        r'youtube\.com\/channel\/([^"&?\/\s]+)',  # Channel ID
        r'youtube\.com\/@([^"&?\/\s]+)',          # Handle
        r'youtube\.com\/c\/([^"&?\/\s]+)',        # Custom URL
        r'youtube\.com\/user\/([^"&?\/\s]+)'      # Legacy username
    ]
    
    for pattern in channel_patterns:
        match = re.search(pattern, url)
        if match:
            return VideoSourceType.CHANNEL, match.group(1)
    
    # Try to parse as a direct video ID if it matches the format
    if re.match(r'^[A-Za-z0-9_-]{11}$', url):
        return VideoSourceType.VIDEO, url
    
    # If we can't determine the type, return UNKNOWN
    return VideoSourceType.UNKNOWN, url

def retry(max_retries: int = 3, base_delay: float = 1.0, max_delay: float = 60.0, 
          backoff_factor: float = 2.0, exceptions: Tuple = (Exception,)):
    """Retry decorator with exponential backoff
    
    Args:
        max_retries: Maximum number of retries
        base_delay: Initial delay in seconds
        max_delay: Maximum delay in seconds
        backoff_factor: Factor to increase delay on each retry
        exceptions: Tuple of exceptions to catch and retry
        
    Returns:
        Decorated function
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            retries = 0
            while True:
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    retries += 1
                    if retries > max_retries:
                        raise RetryExhausted(f"Failed after {max_retries} retries: {str(e)}") from e
                    
                    # Calculate delay with jitter
                    delay = min(base_delay * (backoff_factor ** (retries - 1)), max_delay)
                    jitter = random.uniform(0.75, 1.25)  # Add 25% jitter
                    delay = delay * jitter
                    
                    logger.warning(f"Retry {retries}/{max_retries} after error: {str(e)}. Waiting {delay:.2f}s")
                    time.sleep(delay)
        return wrapper
    return decorator

def load_json_file(file_path: Path) -> Dict:
    """Load JSON file with error handling
    
    Args:
        file_path: Path to JSON file
        
    Returns:
        Parsed JSON content
    
    Raises:
        FileOperationError: If file cannot be read or parsed
    """
    try:
        if not file_path.exists():
            return {}
            
        with open(file_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise FileOperationError(f"Invalid JSON in {file_path}: {str(e)}")
    except Exception as e:
        raise FileOperationError(f"Error reading {file_path}: {str(e)}")

def save_json_file(file_path: Path, data: Dict, indent: int = 2) -> None:
    """Save data to JSON file with error handling
    
    Args:
        file_path: Path to save JSON file
        data: Data to save
        indent: JSON indentation
        
    Raises:
        FileOperationError: If file cannot be written
    """
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=indent)
    except Exception as e:
        raise FileOperationError(f"Error writing to {file_path}: {str(e)}")

def load_checkpoint(output_dir: Path) -> Tuple[Set[str], Dict]:
    """Load checkpoint of processed videos
    
    Args:
        output_dir: Directory containing checkpoint file
        
    Returns:
        Tuple of (set of processed video IDs, stats dictionary)
    """
    checkpoint_file = output_dir / 'checkpoint.json'
    try:
        data = load_json_file(checkpoint_file)
        return set(data.get('processed_videos', [])), data.get('stats', {})
    except FileOperationError as e:
        logger.warning(f"Could not load checkpoint: {e}")
        return set(), {}

def save_checkpoint(output_dir: Path, processed_videos: Set[str], stats: Dict) -> None:
    """Save checkpoint of processed videos
    
    Args:
        output_dir: Directory to save checkpoint file
        processed_videos: Set of processed video IDs
        stats: Processing statistics
    """
    checkpoint_file = output_dir / 'checkpoint.json'
    try:
        save_json_file(checkpoint_file, {
            'processed_videos': list(processed_videos),
            'stats': stats,
            'updated_at': datetime.now().isoformat()
        })
    except FileOperationError as e:
        logger.error(f"Could not save checkpoint: {e}")

def read_sources_from_csv(csv_path: Path) -> List[Tuple[str, VideoSourceType, str]]:
    """Read YouTube URLs from a CSV file
    
    Args:
        csv_path: Path to CSV file
        
    Returns:
        List of tuples containing (original URL, source type, ID)
    """
    sources = []
    
    if not csv_path.exists():
        logger.error(f"CSV file not found: {csv_path}")
        return sources
    
    try:
        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            header = next(reader, None)  # Skip header
            
            for row_num, row in enumerate(reader, start=2):
                if row and row[0].strip():
                    url = row[0].strip()
                    source_type, id_value = extract_youtube_id(url)
                    sources.append((url, source_type, id_value))
                    
        logger.info(f"Found {len(sources)} YouTube sources in {csv_path}")
        
        # Log breakdown by type
        type_counts = {}
        for _, source_type, _ in sources:
            type_counts[source_type] = type_counts.get(source_type, 0) + 1
            
        for source_type, count in type_counts.items():
            logger.info(f"  {source_type.name}: {count}")
            
        return sources
        
    except Exception as e:
        logger.error(f"Error reading CSV file {csv_path}: {e}")
        return sources

def batch_generator(items: List[Any], batch_size: int) -> Iterator[List[Any]]:
    """Generator to yield items in batches
    
    Args:
        items: List of items
        batch_size: Size of each batch
        
    Yields:
        Batches of items
    """
    for i in range(0, len(items), batch_size):
        yield items[i:i + batch_size]

def run_in_parallel(func, items: List[Any], max_workers: int, timeout: Optional[float] = None) -> List[Any]:
    """Run a function on multiple items in parallel
    
    Args:
        func: Function to apply to each item
        items: List of items to process
        max_workers: Maximum number of parallel workers
        timeout: Optional timeout in seconds
        
    Returns:
        List of results in the same order as items
    """
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        # Submit all tasks
        future_to_item = {executor.submit(func, item): item for item in items}
        
        # Collect results as they complete
        for future in concurrent.futures.as_completed(future_to_item, timeout=timeout):
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                logger.error(f"Error in parallel execution: {e}")
                results.append(None)
    
    return results