# setup.py
from setuptools import setup, find_packages
import os
from pathlib import Path

# Read the contents of the README file
this_directory = Path(__file__).parent
long_description = (this_directory / "README.md").read_text()

setup(
    name="youtube_transcript_downloader",
    version="0.2.0",
    description="A Python tool for downloading and organizing transcripts from YouTube videos at scale",
    long_description=long_description,
    long_description_content_type="text/markdown",
    author="Shekhar Dewan",
    packages=find_packages(),
    include_package_data=True,
    python_requires=">=3.7",
    install_requires=[
        'google-api-python-client',
        'google-auth-oauthlib',
        'youtube-transcript-api>=0.6.0',
        'tqdm>=4.50.0',
        'pandas',
        'pytube',  # Alternative method for fetching video info
    ],
    extras_require={
        'dev': [
            'pytest',
            'pytest-cov',
            'black',
            'isort',
            'mypy',
            'flake8',
        ],
        'cli': [
            'rich',  # Better console output
            'click',  # Command line interface
        ],
    },
    entry_points={
        'console_scripts': [
            'youtube-transcripts=youtube_downloader.main:main',
        ],
    },
    classifiers=[
        'Development Status :: 4 - Beta',
        'Intended Audience :: Developers',
        'Intended Audience :: Science/Research',
        'License :: OSI Approved :: MIT License',
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.7',
        'Programming Language :: Python :: 3.8',
        'Programming Language :: Python :: 3.9',
        'Programming Language :: Python :: 3.10',
        'Topic :: Multimedia :: Video',
        'Topic :: Text Processing',
    ],
)