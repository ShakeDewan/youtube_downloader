# main.py
import sys
import argparse
from pathlib import Path
import time
from datetime import datetime
from typing import List, Tuple

from .config import Config
from .models import VideoSourceType, VideoInfo
from .transcript_processor import TranscriptProcessor
from .utils import get_input_csv_files, read_sources_from_csv
from .logger import setup_logger

def parse_arguments():
    """Parse command line arguments"""
    parser = argparse.ArgumentParser(
        description='Download and process YouTube transcripts from videos, channels, and playlists'
    )
    
    # Input options
    parser.add_argument('--input', '-i', type=str, help='Input CSV file path (overrides input directory)')
    parser.add_argument('--url', '-u', type=str, help='Process a single YouTube URL')
    
    # Output options
    parser.add_argument('--output', '-o', type=str, help='Output directory')
    parser.add_argument('--formats', '-f', type=str, default='json',
                      help='Comma-separated list of output formats (json, txt, srt, vtt)')
    
    # API and processing options
    parser.add_argument('--api-key', '-k', type=str, help='YouTube API key (overrides environment variable)')
    parser.add_argument('--max-workers', '-w', type=int, help='Maximum number of parallel workers')
    parser.add_argument('--languages', '-l', type=str, default='en',
                      help='Comma-separated list of preferred languages (ISO codes)')
    parser.add_argument('--batch-size', '-b', type=int, help='Batch size for processing')
    
    # Flags
    parser.add_argument('--no-cache', action='store_true', help='Disable response caching')
    parser.add_argument('--verbose', '-v', action='store_true', help='Enable verbose logging')
    parser.add_argument('--stats', '-s', action='store_true', help='Print processing statistics after completion')
    
    return parser.parse_args()

def configure_from_args(args, config: Config) -> Config:
    """Update configuration based on command line arguments"""
    # Override API key if provided
    if args.api_key:
        config.YOUTUBE_API_KEY = args.api_key
    
    # Override input directory or file
    if args.input:
        input_path = Path(args.input)
        if input_path.is_file():
            config.INPUT_CSV_DIR = input_path.parent
        else:
            config.INPUT_CSV_DIR = input_path
    
    # Override output directory
    if args.output:
        config.OUTPUT_DIR = Path(args.output)
    
    # Override export formats
    if args.formats:
        config.EXPORT_FORMATS = [fmt.strip().lower() for fmt in args.formats.split(',')]
    
    # Override languages
    if args.languages:
        config.PREFERRED_LANGUAGES = [lang.strip() for lang in args.languages.split(',') if lang.strip()]
    
    # Override max workers
    if args.max_workers:
        config.MAX_WORKERS = args.max_workers
    
    # Override batch size
    if args.batch_size:
        config.BATCH_SIZE = args.batch_size
    
    # Override caching
    if args.no_cache:
        config.CACHE_ENABLED = False
    
    # Ensure directories exist
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.INPUT_CSV_DIR.mkdir(parents=True, exist_ok=True)
    
    return config

def process_url(url: str, processor: TranscriptProcessor):
    """Process a single URL"""
    from .utils import extract_youtube_id
    
    source_type, source_id = extract_youtube_id(url)
    results = processor.process_videos([(url, source_type, source_id)])
    
    return results

def process_csv_files(csv_files: List[Path], processor: TranscriptProcessor, logger):
    """Process all URLs from CSV files"""
    all_results = []
    
    for csv_file in csv_files:
        try:
            logger.info(f"Processing CSV file: {csv_file}")
            sources = read_sources_from_csv(csv_file)
            
            if sources:
                results = processor.process_videos(sources)
                all_results.extend(results)
            else:
                logger.warning(f"No valid YouTube sources found in {csv_file}")
                
        except Exception as e:
            logger.error(f"Error processing {csv_file}: {e}")
    
    return all_results

def print_stats(processor: TranscriptProcessor):
    """Print processing statistics to console"""
    stats = processor.get_processing_stats()
    
    print("\n=== Processing Statistics ===")
    print(f"Total videos processed: {stats['total_videos']}")
    print(f"Successful extractions: {stats['successful_extractions']} ({stats['success_rate']:.1f}%)")
    print(f"Failed extractions: {stats['failed_extractions']}")
    print(f"Skipped extractions: {stats['skipped_extractions']}")
    print(f"Total processing time: {stats['total_processing_time']:.2f}s")
    print(f"Average processing time: {stats['average_processing_time']:.2f}s per video")
    print(f"API calls made: {stats['api_calls']}")
    
    if stats['errors']:
        print("\nCommon errors:")
        for error, count in sorted(stats['errors'].items(), key=lambda x: x[1], reverse=True)[:5]:
            print(f"  - {error}: {count} occurrences")
    
    print("\nResults saved to:", processor.output_dir)

def main():
    """Main entry point"""
    start_time = time.time()
    
    try:
        # Parse command line arguments
        args = parse_arguments()
        
        # Create logger with appropriate verbosity
        log_level = 'DEBUG' if args.verbose else 'INFO'
        logger = setup_logger(level=log_level)
        
        # Create configuration
        config = Config()
        config = configure_from_args(args, config)
        
        # Create transcript processor
        processor = TranscriptProcessor(config)
        
        # Process based on input type
        if args.url:
            # Process single URL
            logger.info(f"Processing single URL: {args.url}")
            results = process_url(args.url, processor)
        else:
            # Process CSV files
            if args.input and Path(args.input).is_file():
                csv_files = [Path(args.input)]
            else:
                csv_files = get_input_csv_files(config.INPUT_CSV_DIR)
                
            if not csv_files:
                logger.error("No CSV files found. Use --url to process a single URL or --input to specify a CSV file.")
                return 1
                
            results = process_csv_files(csv_files, processor, logger)
        
        # Print statistics if requested
        if args.stats:
            print_stats(processor)
        
        elapsed_time = time.time() - start_time
        logger.info(f"Processing completed in {elapsed_time:.2f} seconds")
        
        return 0
        
    except KeyboardInterrupt:
        logger.info("Processing interrupted by user")
        return 130
    except Exception as e:
        logger.error(f"Application error: {e}")
        if args and args.verbose:
            import traceback
            logger.error(traceback.format_exc())
        return 1

if __name__ == '__main__':
    sys.exit(main())