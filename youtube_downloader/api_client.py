
# api_client.py
import time
from typing import Iterator, List, Optional
import googleapiclient.discovery
from googleapiclient.errors import HttpError
from datetime import datetime
import logging
from .models import VideoInfo

logger = logging.getLogger(__name__)

class YouTubeAPIClient:
    """Client for interacting with YouTube Data API"""
    
    def __init__(self, api_key: str, quota_limit: int = 10000):
        self.youtube = googleapiclient.discovery.build(
            'youtube', 'v3', developerKey=api_key
        )
        self.quota_limit = quota_limit
        self.quota_used = 0
        self.quota_costs = {
            'videos.list': 1,
            'channels.list': 1,
            'search.list': 100,
            'playlistItems.list': 1
        }
        
    def _handle_quota(self, operation: str):
        """Track API quota usage"""
        cost = self.quota_costs.get(operation, 1)
        self.quota_used += cost
        if self.quota_used >= self.quota_limit:
            raise Exception(f"Daily API quota limit reached (used: {self.quota_used})")

    def get_channel_id_from_username(self, username: str) -> Optional[str]:
        """Get channel ID from username"""
        try:
            response = self.youtube.search().list(
                part='snippet',
                q=username,
                type='channel',
                maxResults=1
            ).execute()
            self._handle_quota('search.list')
            
            if response['items']:
                return response['items'][0]['snippet']['channelId']
            
        except HttpError as e:
            logger.error(f"Error getting channel ID for username {username}: {str(e)}")
        
        return None
    
    def get_channel_videos(self, channel_identifier: str, is_username: bool = False) -> Iterator[VideoInfo]:
        """Get all videos from a channel"""
        try:
            # If username is provided, get channel ID first
            channel_id = channel_identifier
            if is_username:
                channel_id = self.get_channel_id_from_username(channel_identifier)
                if not channel_id:
                    raise ValueError(f"Could not find channel ID for username: {channel_identifier}")
            
            # Get uploads playlist ID
            channel_response = self.youtube.channels().list(
                part='contentDetails',
                id=channel_id
            ).execute()
            self._handle_quota('channels.list')
            
            if not channel_response['items']:
                # Try searching for the channel
                search_response = self.youtube.search().list(
                    part='snippet',
                    q=channel_identifier,
                    type='channel',
                    maxResults=1
                ).execute()
                self._handle_quota('search.list')
                
                if not search_response['items']:
                    raise ValueError(f"Channel not found: {channel_identifier}")
                
                channel_id = search_response['items'][0]['id']['channelId']
                channel_response = self.youtube.channels().list(
                    part='contentDetails',
                    id=channel_id
                ).execute()
                self._handle_quota('channels.list')
            
            uploads_playlist_id = channel_response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
            
            # Get videos from uploads playlist
            yield from self.get_playlist_videos(uploads_playlist_id)
            
        except HttpError as e:
            error_reason = e.error_details[0]['reason'] if e.error_details else str(e)
            logger.error(f"YouTube API error: {error_reason}")
            raise

    def get_playlist_videos(self, playlist_id: str) -> Iterator[VideoInfo]:
        """Get all videos from a playlist"""
        next_page_token = None
        
        while True:
            try:
                playlist_response = self.youtube.playlistItems().list(
                    part='snippet',
                    playlistId=playlist_id,
                    maxResults=50,
                    pageToken=next_page_token
                ).execute()
                self._handle_quota('playlistItems.list')
                
                for item in playlist_response['items']:
                    snippet = item['snippet']
                    if snippet['title'] != 'Private video' and snippet['title'] != 'Deleted video':
                        yield VideoInfo(
                            video_id=snippet['resourceId']['videoId'],
                            title=snippet['title'],
                            publish_date=datetime.fromisoformat(snippet['publishedAt'].rstrip('Z')),
                            channel_id=snippet['channelId'],
                            playlist_id=playlist_id
                        )
                
                next_page_token = playlist_response.get('nextPageToken')
                if not next_page_token:
                    break
                    
            except HttpError as e:
                error_reason = e.error_details[0]['reason'] if e.error_details else str(e)
                logger.error(f"YouTube API error: {error_reason}")
                raise

'''
# api_client.py
import time
from typing import Iterator, List
import googleapiclient.discovery
from googleapiclient.errors import HttpError
from datetime import datetime
import logging
from .models import VideoInfo

logger = logging.getLogger(__name__)

class YouTubeAPIClient:
    """Client for interacting with YouTube Data API"""
    
    def __init__(self, api_key: str, quota_limit: int = 10000):
        self.youtube = googleapiclient.discovery.build(
            'youtube', 'v3', developerKey=api_key
        )
        self.quota_limit = quota_limit
        self.quota_used = 0
        self.quota_costs = {
            'videos.list': 1,
            'channels.list': 1,
            'playlistItems.list': 1,
            'search.list': 100
        }
        
    def _handle_quota(self, operation: str):
        """Track API quota usage"""
        cost = self.quota_costs.get(operation, 1)
        self.quota_used += cost
        if self.quota_used >= self.quota_limit:
            raise Exception(f"Daily API quota limit reached (used: {self.quota_used})")
    
    def get_channel_videos(self, channel_id: str) -> Iterator[VideoInfo]:
        """Get all videos from a channel"""
        try:
            # Get uploads playlist ID
            channel_response = self.youtube.channels().list(
                part='contentDetails',
                id=channel_id
            ).execute()
            self._handle_quota('channels.list')
            
            if not channel_response['items']:
                raise ValueError(f"Channel not found: {channel_id}")
            
            uploads_playlist_id = channel_response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
            
            # Get videos from uploads playlist
            yield from self.get_playlist_videos(uploads_playlist_id)
            
        except HttpError as e:
            error_reason = e.error_details[0]['reason'] if e.error_details else str(e)
            logger.error(f"YouTube API error: {error_reason}")
            raise

    def get_playlist_videos(self, playlist_id: str) -> Iterator[VideoInfo]:
        """Get all videos from a playlist"""
        next_page_token = None
        
        while True:
            try:
                playlist_response = self.youtube.playlistItems().list(
                    part='snippet',
                    playlistId=playlist_id,
                    maxResults=50,
                    pageToken=next_page_token
                ).execute()
                self._handle_quota('playlistItems.list')
                
                for item in playlist_response['items']:
                    snippet = item['snippet']
                    if snippet['title'] != 'Private video' and snippet['title'] != 'Deleted video':
                        yield VideoInfo(
                            video_id=snippet['resourceId']['videoId'],
                            title=snippet['title'],
                            publish_date=datetime.fromisoformat(snippet['publishedAt'].rstrip('Z')),
                            channel_id=snippet['channelId'],
                            playlist_id=playlist_id
                        )
                
                next_page_token = playlist_response.get('nextPageToken')
                if not next_page_token:
                    break
                    
            except HttpError as e:
                error_reason = e.error_details[0]['reason'] if e.error_details else str(e)
                logger.error(f"YouTube API error: {error_reason}")
                raise
                
'''