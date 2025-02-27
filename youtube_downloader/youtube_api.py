# youtube_api.py
from typing import Dict, List, Optional, Any, Generator, Union
from datetime import datetime
import time
from pathlib import Path
import json

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .logger import setup_logger
from .quota import QuotaManager, with_quota, QuotaExceededException
from .models import VideoInfo, VideoSourceType, ProcessingStatus
from .utils import retry, RetryExhausted

logger = setup_logger(__name__)

class YouTubeAPIError(Exception):
    """Base class for YouTube API related errors"""
    pass

class VideoNotFoundError(YouTubeAPIError):
    """Error raised when a video is not found"""
    pass

class ChannelNotFoundError(YouTubeAPIError):
    """Error raised when a channel is not found"""
    pass

class PlaylistNotFoundError(YouTubeAPIError):
    """Error raised when a playlist is not found"""
    pass

class YouTubeAPI:
    """Handles all YouTube API interactions with caching and quota management"""
    
    def __init__(self, api_key: str, quota_manager: QuotaManager, cache_dir: Optional[Path] = None):
        """Initialize YouTube API client
        
        Args:
            api_key: YouTube Data API key
            quota_manager: Quota manager to track API usage
            cache_dir: Optional directory for response caching
        """
        self.api_key = api_key
        self.quota_manager = quota_manager
        self._client = None
        self._channel_cache: Dict[str, Dict[str, Any]] = {}
        self._video_cache: Dict[str, Dict[str, Any]] = {}
        
        # Set up caching
        self.cache_dir = cache_dir
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._load_cache()
    
    def _load_cache(self) -> None:
        """Load cached responses from disk"""
        if not self.cache_dir:
            return
            
        # Load channel cache
        channel_cache_file = self.cache_dir / 'channel_cache.json'
        if channel_cache_file.exists():
            try:
                with open(channel_cache_file, 'r', encoding='utf-8') as f:
                    self._channel_cache = json.load(f)
                logger.info(f"Loaded {len(self._channel_cache)} channels from cache")
            except Exception as e:
                logger.warning(f"Failed to load channel cache: {e}")
        
        # Load video cache
        video_cache_file = self.cache_dir / 'video_cache.json'
        if video_cache_file.exists():
            try:
                with open(video_cache_file, 'r', encoding='utf-8') as f:
                    self._video_cache = json.load(f)
                logger.info(f"Loaded {len(self._video_cache)} videos from cache")
            except Exception as e:
                logger.warning(f"Failed to load video cache: {e}")
    
    def _save_cache(self) -> None:
        """Save cached responses to disk"""
        if not self.cache_dir:
            return
            
        # Save channel cache
        try:
            with open(self.cache_dir / 'channel_cache.json', 'w', encoding='utf-8') as f:
                json.dump(self._channel_cache, f)
        except Exception as e:
            logger.warning(f"Failed to save channel cache: {e}")
        
        # Save video cache
        try:
            with open(self.cache_dir / 'video_cache.json', 'w', encoding='utf-8') as f:
                json.dump(self._video_cache, f)
        except Exception as e:
            logger.warning(f"Failed to save video cache: {e}")
    
    @property
    def client(self):
        """Lazy initialization of YouTube API client"""
        if not self._client:
            try:
                self._client = build('youtube', 'v3', developerKey=self.api_key, cache_discovery=False)
            except Exception as e:
                logger.error(f"Failed to initialize YouTube API client: {e}")
                raise YouTubeAPIError(f"API client initialization failed: {e}")
        return self._client
    
    @retry(max_retries=3, exceptions=(HttpError,))
    @with_quota(operation='channels.list')
    def get_channel_info(self, channel_id: str) -> Dict[str, Any]:
        """Get channel information with caching
        
        Args:
            channel_id: YouTube channel ID or handle
            
        Returns:
            Channel data dictionary
            
        Raises:
            ChannelNotFoundError: If channel is not found
            YouTubeAPIError: For other API errors
        """
        # Check cache first
        if channel_id in self._channel_cache:
            logger.debug(f"Channel cache hit for {channel_id}")
            return self._channel_cache[channel_id]
        
        # Remove @ from handles for API compatibility
        api_channel_id = channel_id.replace('@', '') if channel_id.startswith('@') else channel_id
        
        try:
            # First try with direct channel ID
            response = self.client.channels().list(
                part='snippet,contentDetails,statistics',
                id=api_channel_id
            ).execute()
            
            # If no results and might be a handle, try with forUsername
            if not response.get('items') and not channel_id.startswith('UC'):
                response = self.client.channels().list(
                    part='snippet,contentDetails,statistics',
                    forUsername=api_channel_id
                ).execute()
            
            if not response.get('items'):
                raise ChannelNotFoundError(f"Channel not found: {channel_id}")
            
            # Cache and return the result
            channel_data = response['items'][0]
            self._channel_cache[channel_id] = channel_data
            
            # Save cache periodically
            if len(self._channel_cache) % 10 == 0:
                self._save_cache()
                
            return channel_data
            
        except HttpError as e:
            status_code = e.resp.status if hasattr(e, 'resp') else None
            if status_code == 404:
                raise ChannelNotFoundError(f"Channel not found: {channel_id}")
            raise YouTubeAPIError(f"API error while fetching channel {channel_id}: {e}")
    
    def get_channel_name(self, channel_id: str) -> str:
        """Get channel name with error handling
        
        Args:
            channel_id: YouTube channel ID
            
        Returns:
            Channel name or channel ID if not found
        """
        if not channel_id:
            return "Unknown Channel"
            
        try:
            channel_data = self.get_channel_info(channel_id)
            return channel_data['snippet']['title']
        except ChannelNotFoundError:
            return channel_id
        except (YouTubeAPIError, QuotaExceededException) as e:
            logger.warning(f"Could not get channel name for {channel_id}: {e}")
            return channel_id
    
    @retry(max_retries=3, exceptions=(HttpError,))
    @with_quota(operation='videos.list')
    def get_video_info(self, video_id: str) -> Dict[str, Any]:
        """Get video information with caching
        
        Args:
            video_id: YouTube video ID
            
        Returns:
            Video data dictionary
            
        Raises:
            VideoNotFoundError: If video is not found
            YouTubeAPIError: For other API errors
        """
        # Check cache first
        if video_id in self._video_cache:
            logger.debug(f"Video cache hit for {video_id}")
            return self._video_cache[video_id]
        
        try:
            response = self.client.videos().list(
                part='snippet,contentDetails,statistics',
                id=video_id
            ).execute()
            
            if not response.get('items'):
                raise VideoNotFoundError(f"Video not found: {video_id}")
            
            # Cache and return the result
            video_data = response['items'][0]
            self._video_cache[video_id] = video_data
            
            # Save cache periodically
            if len(self._video_cache) % 20 == 0:
                self._save_cache()
                
            return video_data
            
        except HttpError as e:
            status_code = e.resp.status if hasattr(e, 'resp') else None
            if status_code == 404:
                raise VideoNotFoundError(f"Video not found: {video_id}")
            raise YouTubeAPIError(f"API error while fetching video {video_id}: {e}")
    
    def create_video_info(self, video_id: str, source_url: Optional[str] = None) -> VideoInfo:
        """Create VideoInfo object with metadata from API
        
        Args:
            video_id: YouTube video ID
            source_url: Original source URL (optional)
            
        Returns:
            VideoInfo object with metadata
            
        Raises:
            VideoNotFoundError: If video is not found
        """
        try:
            video_data = self.get_video_info(video_id)
            snippet = video_data['snippet']
            
            # Parse ISO 8601 date
            publish_date = datetime.strptime(
                snippet['publishedAt'], 
                '%Y-%m-%dT%H:%M:%SZ'
            )
            
            return VideoInfo(
                video_id=video_id,
                title=snippet['title'],
                channel_id=snippet['channelId'],
                channel_name=snippet['channelTitle'],
                publish_date=publish_date,
                description=snippet.get('description', ''),
                source_type=VideoSourceType.VIDEO,
                source_url=source_url
            )
            
        except VideoNotFoundError:
            raise
        except Exception as e:
            logger.error(f"Error creating VideoInfo for {video_id}: {e}")
            # Return basic VideoInfo with default values
            return VideoInfo(
                video_id=video_id,
                source_url=source_url,
                source_type=VideoSourceType.VIDEO
            )
    
    @retry(max_retries=3, exceptions=(HttpError,))
    @with_quota(operation='playlistItems.list')
    def get_playlist_videos(self, playlist_id: str, max_results: int = 0) -> Generator[VideoInfo, None, None]:
        """Get all videos from a playlist
        
        Args:
            playlist_id: YouTube playlist ID
            max_results: Maximum number of results (0 for all)
            
        Yields:
            VideoInfo objects for each video in the playlist
            
        Raises:
            PlaylistNotFoundError: If playlist is not found
            YouTubeAPIError: For other API errors
        """
        try:
            next_page_token = None
            result_count = 0
            
            while True:
                response = self.client.playlistItems().list(
                    part='snippet',
                    playlistId=playlist_id,
                    maxResults=50,  # API maximum
                    pageToken=next_page_token
                ).execute()
                
                if not response.get('items') and not next_page_token:
                    raise PlaylistNotFoundError(f"Playlist not found or empty: {playlist_id}")
                
                for item in response.get('items', []):
                    snippet = item['snippet']
                    
                    # Skip deleted or private videos
                    if snippet['title'] in ('Private video', 'Deleted video'):
                        continue
                    
                    # Create VideoInfo object
                    try:
                        # Parse ISO 8601 date
                        publish_date = datetime.strptime(
                            snippet['publishedAt'], 
                            '%Y-%m-%dT%H:%M:%SZ'
                        )
                        
                        video_info = VideoInfo(
                            video_id=snippet['resourceId']['videoId'],
                            title=snippet['title'],
                            channel_id=snippet['channelId'],
                            channel_name=snippet.get('channelTitle'),
                            publish_date=publish_date,
                            playlist_id=playlist_id,
                            source_type=VideoSourceType.VIDEO
                        )
                        
                        yield video_info
                        result_count += 1
                        
                        # Stop if we've reached the maximum
                        if max_results > 0 and result_count >= max_results:
                            return
                            
                    except Exception as e:
                        logger.warning(f"Error processing playlist item: {e}")
                        continue
                
                # Get next page token
                next_page_token = response.get('nextPageToken')
                if not next_page_token:
                    break
                    
        except HttpError as e:
            status_code = e.resp.status if hasattr(e, 'resp') else None
            if status_code == 404:
                raise PlaylistNotFoundError(f"Playlist not found: {playlist_id}")
            raise YouTubeAPIError(f"API error while fetching playlist {playlist_id}: {e}")
    
    @retry(max_retries=3, exceptions=(HttpError,))
    @with_quota(operation='search.list', cost=100)
    def search_channel_videos(self, channel_id: str, max_results: int = 50) -> Generator[VideoInfo, None, None]:
        """Search for videos in a channel using the search endpoint
        
        Args:
            channel_id: YouTube channel ID
            max_results: Maximum number of results to return
            
        Yields:
            VideoInfo objects for each video in the channel
            
        Raises:
            ChannelNotFoundError: If channel is not found
            YouTubeAPIError: For other API errors
        """
        try:
            next_page_token = None
            result_count = 0
            
            while True and (max_results == 0 or result_count < max_results):
                # Calculate how many results to request in this page
                page_size = 50  # API maximum
                if max_results > 0:
                    page_size = min(50, max_results - result_count)
                
                response = self.client.search().list(
                    part='snippet',
                    channelId=channel_id,
                    maxResults=page_size,
                    order='date',  # Most recent first
                    type='video',
                    pageToken=next_page_token
                ).execute()
                
                if not response.get('items') and not next_page_token:
                    if result_count == 0:
                        # No videos found and this is the first request
                        raise ChannelNotFoundError(f"Channel not found or has no videos: {channel_id}")
                    else:
                        # End of results
                        break
                
                for item in response.get('items', []):
                    snippet = item['snippet']
                    
                    # Create VideoInfo object
                    try:
                        # Parse ISO 8601 date
                        publish_date = datetime.strptime(
                            snippet['publishedAt'], 
                            '%Y-%m-%dT%H:%M:%SZ'
                        )
                        
                        video_info = VideoInfo(
                            video_id=item['id']['videoId'],
                            title=snippet['title'],
                            channel_id=snippet['channelId'],
                            channel_name=snippet.get('channelTitle'),
                            publish_date=publish_date,
                            source_type=VideoSourceType.VIDEO
                        )
                        
                        yield video_info
                        result_count += 1
                        
                        # Stop if we've reached the maximum
                        if max_results > 0 and result_count >= max_results:
                            break
                            
                    except Exception as e:
                        logger.warning(f"Error processing search result: {e}")
                        continue
                
                # Get next page token
                next_page_token = response.get('nextPageToken')
                if not next_page_token:
                    break
                    
        except HttpError as e:
            status_code = e.resp.status if hasattr(e, 'resp') else None
            if status_code == 404:
                raise ChannelNotFoundError(f"Channel not found: {channel_id}")
            raise YouTubeAPIError(f"API error while searching channel {channel_id}: {e}")
    
    def get_channel_videos(self, channel_id: str, max_results: int = 0) -> List[VideoInfo]:
        """Get videos from a channel using the optimal method
        
        Args:
            channel_id: YouTube channel ID or handle
            max_results: Maximum number of results (0 for all)
            
        Returns:
            List of VideoInfo objects for videos in the channel
            
        Raises:
            ChannelNotFoundError: If channel is not found
        """
        try:
            # First, get channel info to find the uploads playlist
            channel_data = self.get_channel_info(channel_id)
            uploads_playlist_id = channel_data['contentDetails']['relatedPlaylists']['uploads']
            
            # Get videos from the uploads playlist
            videos = list(self.get_playlist_videos(uploads_playlist_id, max_results))
            
            logger.info(f"Retrieved {len(videos)} videos from channel {channel_id}")
            return videos
            
        except ChannelNotFoundError:
            raise
        except (PlaylistNotFoundError, YouTubeAPIError) as e:
            logger.warning(f"Error getting uploads playlist, falling back to search: {e}")
            
            # Fall back to search API
            try:
                videos = list(self.search_channel_videos(channel_id, max_results))
                logger.info(f"Retrieved {len(videos)} videos from channel {channel_id} using search API")
                return videos
            except Exception as e:
                logger.error(f"Failed to get videos for channel {channel_id}: {e}")
                raise ChannelNotFoundError(f"Could not get videos for channel {channel_id}: {e}")
    
    def __del__(self):
        """Save cache before object is destroyed"""
        self._save_cache()