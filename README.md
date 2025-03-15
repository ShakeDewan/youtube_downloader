# YouTube Transcript Downloader

A powerful Python tool for downloading, processing, and organizing transcripts from YouTube videos at scale.

## Overview

This application automates the process of downloading transcripts from YouTube videos. It's designed for researchers, analysts, content creators, and developers who need to work with large collections of YouTube transcripts. The tool handles all aspects of the process with robust error handling, parallel processing, and smart caching.

## Key Features

- **Comprehensive Source Support**: Process individual videos, entire channels, or playlists
- **Batch Processing**: Process hundreds or thousands of videos efficiently
- **Parallel Processing**: Utilize multiprocessing to speed up downloads
- **Multiple Output Formats**: Save transcripts as JSON, plain text, SRT, or WebVTT
- **Language Preferences**: Specify preferred languages for transcripts
- **Channel Organization**: Automatically organize transcripts by YouTube channel
- **Resume Capability**: Checkpoint system to continue after interruptions
- **API Quota Management**: Smart tracking and circuit breaker for YouTube API
- **Caching System**: Cache API responses to reduce quota usage
- **Command Line Interface**: Full-featured CLI for flexible usage
- **Detailed Reporting**: Generate statistics and summaries of processing results
- **Robust Error Handling**: Graceful handling of errors with retry logic

## Installation

### Prerequisites

- Python 3.7 or higher
- YouTube Data API key (from Google Cloud Console)

### Quick Installation

```bash
# Install from PyPI
pip install youtube-transcript-downloader

# Or install from source
git clone https://github.com/username/youtube-transcript-downloader.git
cd youtube-transcript-downloader
pip install -e .
```

### API Key Setup

Get a YouTube Data API key from the [Google Cloud Console](https://console.cloud.google.com/):

1. Create a new project
2. Enable the YouTube Data API v3
3. Create an API key
4. Set your API key as an environment variable:

```bash
export YOUTUBE_API_KEY="your-api-key-here"
```

Or provide it directly with the `--api-key` option when running the tool.

## Usage

### Command Line Interface

```bash
# Process all CSV files in the input directory
youtube-transcripts

# Process a single URL
youtube-transcripts --url "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

# Process a specific CSV file
youtube-transcripts --input my_videos.csv

# Process with custom settings
youtube-transcripts --output transcripts_output --formats json,srt,txt --languages en,fr --max-workers 8 --stats
```

### Input Formats

The tool accepts YouTube URLs in CSV files or directly via the command line. The CSV files should have one URL per line in the first column:

```
https://www.youtube.com/watch?v=dQw4w9WgXcQ
https://www.youtube.com/channel/UCsvqVGtbbyHaMoevxEAq6Mg
https://www.youtube.com/playlist?list=PLlaN88a7y2_qSLH3pLiQIQ6isY_DZTtdg
```

Supported URL formats:
- Direct video URLs
- Channel URLs (will process all videos in the channel)
- Playlist URLs (will process all videos in the playlist)

### Output Formats

The tool can generate transcripts in the following formats:

- **JSON**: Full transcript with timing information and metadata
- **TXT**: Plain text transcript
- **SRT**: SubRip subtitle format
- **VTT**: WebVTT subtitle format

### Command Line Options

```
usage: youtube-transcripts [-h] [--input INPUT] [--url URL] [--output OUTPUT] [--formats FORMATS]
                         [--api-key API_KEY] [--max-workers MAX_WORKERS] [--languages LANGUAGES]
                         [--batch-size BATCH_SIZE] [--no-cache] [--verbose] [--stats]

Download and process YouTube transcripts from videos, channels, and playlists

optional arguments:
  -h, --help            show this help message and exit
  --input INPUT, -i INPUT
                        Input CSV file path (overrides input directory)
  --url URL, -u URL     Process a single YouTube URL
  --output OUTPUT, -o OUTPUT
                        Output directory
  --formats FORMATS, -f FORMATS
                        Comma-separated list of output formats (json, txt, srt, vtt)
  --api-key API_KEY, -k API_KEY
                        YouTube API key (overrides environment variable)
  --max-workers MAX_WORKERS, -w MAX_WORKERS
                        Maximum number of parallel workers
  --languages LANGUAGES, -l LANGUAGES
                        Comma-separated list of preferred languages (ISO codes)
  --batch-size BATCH_SIZE, -b BATCH_SIZE
                        Batch size for processing
  --no-cache            Disable response caching
  --verbose, -v         Enable verbose logging
  --stats, -s           Print processing statistics after completion
```

## Python API

You can also use the package programmatically:

```python
from youtube_downloader.config import Config
from youtube_downloader.transcript_processor import TranscriptProcessor
from youtube_downloader.models import VideoSourceType

# Configure the processor
config = Config()
config.YOUTUBE_API_KEY = "your-api-key-here"  # or set in environment
config.PREFERRED_LANGUAGES = ["en", "fr"]
config.EXPORT_FORMATS = ["json", "txt"]

# Create processor
processor = TranscriptProcessor(config)

# Process a single video
results = processor.process_videos([
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", VideoSourceType.VIDEO, "dQw4w9WgXcQ")
])

# Or process multiple sources
sources = [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", VideoSourceType.VIDEO, "dQw4w9WgXcQ"),
    ("https://www.youtube.com/channel/UCsvqVGtbbyHaMoevxEAq6Mg", VideoSourceType.CHANNEL, "UCsvqVGtbbyHaMoevxEAq6Mg"),
]
results = processor.process_videos(sources)

# Get processing statistics
stats = processor.get_processing_stats()
print(f"Processed {stats['total_videos']} videos with {stats['success_rate']:.1f}% success rate")
```

## Directory Structure

The application creates the following directory structure:

```
youtube_transcripts/             # Main output directory
├── ChannelName1/                # Channel-specific directories
│   ├── Video_Title_1_videoId.json
│   ├── Video_Title_1_videoId.txt    (if txt format enabled)
│   ├── Video_Title_1_videoId.srt    (if srt format enabled)
│   └── Video_Title_1_videoId.vtt    (if vtt format enabled)
├── ChannelName2/
│   └── ...
├── .cache/                      # API response cache (if enabled)
│   ├── channel_cache.json
│   └── video_cache.json
├── checkpoint.json              # Processing checkpoint
├── statistics.json              # Processing statistics
├── summary.csv                  # Summary of all processed videos
└── transcript_downloader_*.log  # Log files
```

## Advanced Features

### API Quota Management

The tool includes advanced YouTube API quota management:
- Tracks quota usage for different API operations
- Implements circuit breaker pattern to prevent overuse
- Provides detailed quota statistics
- Smart caching to reduce API calls

### Error Handling and Retries

Robust error handling with:
- Automatic retries with exponential backoff
- Circuit breaker for API failures
- Detailed error logging and statistics
- Graceful handling of common YouTube API errors

### Output Format Customization

The transcript service includes formatting utilities for different output formats:
- JSON with full metadata
- Plain text extraction
- SRT subtitles with proper timestamp formatting
- WebVTT subtitles for web players

### Performance Optimizations

- Parallel processing of videos using multiprocessing
- Batch processing to manage memory usage
- Efficient caching of API responses
- Checkpointing for resumable operations

## Limitations

- Relies on YouTube Data API which has daily quota limits
- Cannot download transcripts from private videos
- Cannot download transcripts from videos that have disabled transcripts
- Automatic captions quality may vary

## Testing

The application includes a test suite to ensure functionality works as expected. To run the tests:

```bash
# Install test dependencies
pip install -e .[dev]

# Run tests
pytest

# Run tests with coverage
pytest --cov=youtube_downloader
```

### Test Structure

- `tests/test_utils.py`: Tests for utility functions
- `tests/conftest.py`: Pytest fixtures for testing
- More test files will be added for each module

## Development Roadmap

Future development plans include:

1. **UI Improvements**:
   - Rich TUI interface with progress bars and live stats
   - Web interface for easier management

2. **Advanced Features**:
   - Automatic transcript translation
   - Content analysis of transcripts
   - Video metadata extraction
   - Subtitle generation and embedding

3. **Performance Enhancements**:
   - Async I/O for network operations
   - Improved parallelization
   - Smarter batching and workload management

4. **Integration**:
   - Integration with other data processing tools
   - Export to various formats (CSV, Excel, databases)
   - API endpoint for remote access

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/amazing-feature`)
3. Install development dependencies (`pip install -e .[dev]`)
4. Make your changes and add tests
5. Run tests (`pytest`)
6. Commit your changes (`git commit -m 'Add some amazing feature'`)
7. Push to the branch (`git push origin feature/amazing-feature`)
8. Open a Pull Request

## Recent Refactoring

This project has recently undergone a major refactoring to improve:

1. **Code Structure**:
   - Modular design with clear separation of concerns
   - Improved type hinting and documentation
   - Better error handling and messaging

2. **Functionality**:
   - Support for multiple output formats (JSON, TXT, SRT, VTT)
   - Enhanced batch processing and parallelization
   - Improved handling of channels and playlists
   - Advanced quota management and caching

3. **User Experience**:
   - Comprehensive command-line interface
   - Better progress reporting and statistics
   - Clearer logging and error messages

4. **Testing**:
   - Added unit tests for core functionality
   - Test fixtures for easier test writing
   - Improved testability through dependency injection

## License

This project is licensed under the MIT License - see the LICENSE file for details.