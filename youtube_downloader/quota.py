# quota.py
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, Optional, Callable
import logging

class QuotaExceededException(Exception):
    """Exception raised when quota is exceeded"""
    pass

class QuotaManager:
    """Advanced quota manager for YouTube API with rate limiting and tracking"""
    
    # YouTube API quotas for different operations
    QUOTA_COSTS = {
        'videos.list': 1,
        'channels.list': 1,
        'playlistItems.list': 1,
        'search.list': 100,
        'captions.list': 50,
        'default': 1  # Default cost for unknown operations
    }
    
    def __init__(self, daily_quota: Optional[int] = None, logger: Optional[logging.Logger] = None):
        self.daily_quota = daily_quota
        self.used_quota = 0
        self.reset_time = datetime.now() + timedelta(days=1)
        self.last_request_time = datetime.now() - timedelta(days=1)  # Initialize to allow immediate requests
        self.min_request_interval = 0.1  # Minimum time between requests in seconds
        self._lock = threading.Lock()
        self.quota_history = []  # Track quota usage over time
        self.operation_counts: Dict[str, int] = {}  # Count operations by type
        self.logger = logger or logging.getLogger(__name__)
        
        # Track API failures for circuit breaking
        self.consecutive_failures = 0
        self.circuit_open = False
        self.circuit_reset_time = None
        self.max_failures = 5  # Number of consecutive failures before circuit breaks
        self.circuit_reset_delay = 60  # Seconds to wait before trying again after circuit break
    
    def check_quota(self, operation: str = 'default', cost: Optional[int] = None) -> bool:
        """Check if operation is allowed within quota constraints
        
        Args:
            operation: API operation name (e.g., 'videos.list')
            cost: Override the default cost for this operation
            
        Returns:
            True if operation can proceed, False otherwise
        """
        # Get the cost for this operation
        operation_cost = cost if cost is not None else self.QUOTA_COSTS.get(operation, self.QUOTA_COSTS['default'])
        
        with self._lock:
            # Check if we need to reset daily quota
            if datetime.now() > self.reset_time:
                self._reset_daily_quota()
            
            # Check if we're in circuit breaker mode
            if self.circuit_open:
                if not self.circuit_reset_time or datetime.now() < self.circuit_reset_time:
                    self.logger.warning(f"Circuit breaker is open, blocking request for {operation}")
                    return False
                # Reset circuit breaker if reset time has passed
                self.logger.info("Resetting circuit breaker")
                self.circuit_open = False
                self.consecutive_failures = 0
            
            # Check daily quota if set
            if self.daily_quota:
                if self.used_quota + operation_cost > self.daily_quota:
                    self.logger.warning(f"Daily quota exceeded: {self.used_quota}/{self.daily_quota}")
                    return False
            
            # Apply rate limiting (minimum time between requests)
            elapsed = (datetime.now() - self.last_request_time).total_seconds()
            if elapsed < self.min_request_interval:
                sleep_time = self.min_request_interval - elapsed
                time.sleep(sleep_time)
            
            # Update quota usage
            self.used_quota += operation_cost
            self.quota_history.append((datetime.now(), operation, operation_cost))
            self.operation_counts[operation] = self.operation_counts.get(operation, 0) + 1
            self.last_request_time = datetime.now()
            
            self.logger.debug(f"Quota usage: {self.used_quota}/{self.daily_quota or 'unlimited'} - Operation: {operation}")
            return True
    
    def _reset_daily_quota(self):
        """Reset daily quota usage"""
        self.used_quota = 0
        self.reset_time = datetime.now() + timedelta(days=1)
        self.quota_history = []
        self.logger.info("Daily quota has been reset")
    
    def report_success(self):
        """Report successful API call to reset failure count"""
        with self._lock:
            self.consecutive_failures = 0
    
    def report_failure(self, exception: Optional[Exception] = None):
        """Report API failure for circuit breaker logic
        
        Args:
            exception: The exception that occurred
        """
        with self._lock:
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.max_failures:
                self.circuit_open = True
                self.circuit_reset_time = datetime.now() + timedelta(seconds=self.circuit_reset_delay)
                self.logger.warning(
                    f"Circuit breaker opened after {self.consecutive_failures} failures. "
                    f"Will retry in {self.circuit_reset_delay} seconds."
                )
    
    def get_quota_stats(self) -> Dict:
        """Get statistics about quota usage"""
        with self._lock:
            return {
                'daily_quota': self.daily_quota,
                'used_quota': self.used_quota,
                'reset_time': self.reset_time.isoformat(),
                'operations': dict(self.operation_counts),
                'circuit_breaker_status': 'open' if self.circuit_open else 'closed',
                'consecutive_failures': self.consecutive_failures
            }

def with_quota(operation: str, cost: Optional[int] = None):
    """Decorator to apply quota management to a function
    
    Args:
        operation: The API operation being performed
        cost: Optional cost override for this operation
    
    Usage:
        @with_quota('videos.list')
        def fetch_video_details(self, video_id):
            # 'self' should contain quota_manager attribute
            # function body
    """
    def decorator(func: Callable):
        def wrapper(self, *args, **kwargs):
            # Access quota_manager from the instance
            if not hasattr(self, 'quota_manager'):
                raise AttributeError("The class using this decorator must have a 'quota_manager' attribute")
                
            quota_manager = self.quota_manager
            if not quota_manager.check_quota(operation, cost):
                raise QuotaExceededException(f"Quota exceeded for operation {operation}")
            
            try:
                result = func(self, *args, **kwargs)
                quota_manager.report_success()
                return result
            except Exception as e:
                quota_manager.report_failure(e)
                raise
        
        return wrapper
    
    return decorator