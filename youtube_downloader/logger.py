# logger.py
import logging
import sys
from pathlib import Path
from typing import Optional
import os
from datetime import datetime

class LoggerFactory:
    """Factory class for creating loggers with consistent configuration"""
    _instance = None
    _loggers = {}

    def __new__(cls):
        """Singleton pattern to ensure consistent logger configuration"""
        if cls._instance is None:
            cls._instance = super(LoggerFactory, cls).__new__(cls)
            cls._instance._loggers = {}
        return cls._instance

    def get_logger(self, name: str = 'youtube_downloader', output_dir: Optional[Path] = None, 
                   level: int = logging.INFO) -> logging.Logger:
        """Get or create a logger with the specified name and configuration"""
        if name in self._loggers:
            return self._loggers[name]
        
        # Create new logger
        logger = logging.getLogger(name)
        
        # Only configure if not already configured
        if not logger.handlers:
            logger.setLevel(level)
            
            # Create formatters
            detailed_formatter = logging.Formatter(
                '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
            )
            console_formatter = logging.Formatter(
                '%(asctime)s - %(levelname)s - %(message)s'
            )
            
            # Console handler (with color if supported)
            console_handler = self._create_console_handler(formatter=console_formatter)
            logger.addHandler(console_handler)
            
            # File handler (if output directory is provided)
            if output_dir:
                output_dir.mkdir(parents=True, exist_ok=True)
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                log_file = output_dir / f'transcript_downloader_{timestamp}.log'
                file_handler = logging.FileHandler(log_file)
                file_handler.setFormatter(detailed_formatter)
                logger.addHandler(file_handler)
        
        # Store and return the configured logger
        self._loggers[name] = logger
        return logger
    
    def _create_console_handler(self, formatter: logging.Formatter) -> logging.Handler:
        """Create a console handler with optional color support"""
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        return handler

def setup_logger(name: str = 'youtube_downloader', output_dir: Optional[Path] = None, 
                level: int = logging.INFO) -> logging.Logger:
    """Convenience function to get a configured logger"""
    factory = LoggerFactory()
    return factory.get_logger(name, output_dir, level)