#!/usr/bin/env python3
"""
YouTube Transcript Downloader

A tool for downloading and organizing transcripts from YouTube videos at scale.
"""

import os
import sys
from pathlib import Path

# Add the project directory to the path
project_dir = Path(__file__).parent
sys.path.append(str(project_dir))

# Import from the youtube_downloader package
from youtube_downloader.main import main

if __name__ == "__main__":
    sys.exit(main())