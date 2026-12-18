# Taggy - Music Genre Tagging for Navidrome

Taggy is a web-based tool that automatically tags your music library with genres by querying external APIs (Last.fm, MusicBrainz) and integrates with Navidrome for a seamless music management experience.

## Features

- **Automatic genre tagging**: Scans your music library and adds genre tags using Last.fm and MusicBrainz APIs
- **Web UI**: Browse, search, and manually edit tags through a clean web interface
- **Navidrome integration**: View now playing, fetch cover art, and browse your library
- **Scheduled tagging**: Run background tagging jobs on a schedule
- **Genre management**: Edit genre lists, normalize variations, and view statistics
- **Manual tagging**: Apply custom genres to specific albums or artists
- **Docker support**: Easy deployment with Docker and Docker Compose

## Quick Start

### Prerequisites
- Docker and Docker Compose
- Navidrome instance (optional but recommended)
- Last.fm API key
- **MusicBrainz User Agent**: Register a project at [MusicBrainz](https://musicbrainz.org/doc/XML_Web_Service/Rate_Limiting#User-Agent) with format `ProjectName/Version (contact_email)`

### Basic Setup

1. Clone the repository:
   ```bash
   git clone <repository-url>
   cd taggy
   ```

2. Copy the example environment file:
   ```bash
   cp .env.example .env
   ```

3. Edit `.env` with your configuration:
   ```bash
   # Required: Last.fm API key
   LASTFM_API_KEY=your_lastfm_api_key_here
   
   # Required: MusicBrainz User Agent (register at musicbrainz.org)
   USER_AGENT=YourProjectName/1.0 (your.email@example.com)
   
   # Optional: Navidrome integration
   NAVIDROME_URL=http://navidrome:4533
   NAVIDROME_USERNAME=admin
   NAVIDROME_PASSWORD=your_navidrome_password
   
   # Music library path (mounted volume)
   MUSIC_ROOT=/app/music
   ```

4. Start with Docker Compose:
   ```bash
   docker-compose up -d
   ```

5. Access the web interface at `http://localhost:5000`

## Configuration

Taggy is configured through environment variables. Key settings include:

- `SCAN_MODE`: "strict" or "lenient" (default: lenient)
- `MAX_GENRES`: Maximum genres per track (default: 3)
- `SCHEDULE_HOURS`: Hours between automatic tagging runs (default: 8)
- `ENABLE_NORMALIZATION_AFTER_TAGGING`: Enable genre normalization (default: true)
- `USER_AGENT`: **Required for MusicBrainz API** - Format: `ProjectName/Version (contact_email)`

See `.env.example` for all available options.

## Usage

### Web Interface
- **Dashboard**: Overview of tagging status and statistics
- **Browser**: Navigate your music library by artist/album/track
- **Manual Tagging**: Apply custom genres to specific albums
- **Genre Management**: Edit the master genre list and normalization rules
- **Now Playing**: View what's currently playing in Navidrome

### API Endpoints
Taggy provides a REST API for programmatic access:
- `GET /api/status` - System status and job information
- `GET /api/untagged` - List albums without genre tags
- `POST /api/run_now` - Trigger immediate tagging job
- `GET /api/browse` - Browse music library
- `POST /api/retag` - Retag specific albums or artists

## Development

### Local Setup
```bash
# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run development server
python app.py
```

### Project Structure
- `app.py` - Flask web application and API endpoints
- `tagger.py` - Core tagging logic and API integrations
- `config.py` - Configuration management
- `templates/` - HTML templates for web UI
- `static/` - CSS, JavaScript, and static assets
- `data/` - Persistent data (genre lists, cache, logs)

## API Requirements

### Last.fm
- Free API key from [Last.fm](https://www.last.fm/api/account/create)
- Used for genre/tag lookups

### MusicBrainz
- **User Agent registration required** at [MusicBrainz](https://musicbrainz.org/doc/XML_Web_Service/Rate_Limiting#User-Agent)
- Format: `ProjectName/Version (contact_email)`
- Used for release and artist tag lookups
- Respects rate limiting (1 request per second)

### Navidrome (Optional)
- Subsonic API compatible server
- Used for now playing info and cover art

## Integration with Navidrome

Taggy integrates with Navidrome through the Subsonic API:
- Fetches now playing information
- Retrieves cover art
- Uses the same music library path

Ensure your Navidrome instance is accessible and credentials are correctly configured in the environment variables.

## Notes

- The tool is designed to work with music files in standard formats (MP3, FLAC, OGG, Opus, M4A)
- Genre tagging relies on external APIs; ensure you have a stable internet connection
- Large libraries may take significant time for initial tagging
- Always back up your music library before making bulk changes
- **MusicBrainz requires proper User Agent identification** - register your project to avoid rate limiting issues

## License

[License information to be added]

---

*This project is under active development. Features and configuration options may change.*