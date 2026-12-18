# Taggy

[![Build and push Docker image](https://github.com/lucasnasc2/taggy/actions/workflows/docker.yml/badge.svg)](https://github.com/lucasnasc2/taggy/actions/workflows/docker.yml)

**Taggy** is a self-hosted web app that tags a [Navidrome](https://www.navidrome.org/) music library with **genres** and **moods** — and writes those tags straight into the files.

- **Genre tags** come from [Last.fm](https://www.last.fm/api) and [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API), looked up track → album → artist, then normalised to a controlled vocabulary.
- **Mood tags** come from sonic analysis: [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) supplies the acoustic features and an LLM (DeepSeek by default) interprets them using the **GEMS-9** (Geneva Emotional Music Scale) framework.

Everything is done from a web UI: browse the library, review AI suggestions, edit tags.

## Features

- **Genre tagging** — Last.fm + MusicBrainz lookups with artist/album fallbacks, AI-assisted normalisation, canonical genre list.
- **Mood tagging** — GEMS-9 mood tags derived from AudioMuse-AI sonic features plus a lyrics sample (`.lrc`).
- **Review UI** — a swipe-style interface for accepting or rejecting AI-selected genre and mood suggestions.
- **Library browser** — artists, albums, tracks, search, inline editing.
- **Navidrome integration** — now playing, cover art, artist info.
- **Scheduled jobs** — background tagging runs on a schedule, with a daily AI request budget.
- **Docker** — the image is built and pushed to GHCR on every push to `main`.

## How it works

    music library (read/write — tags are written back to the files)
      |
      +-- genre:  Last.fm -> MusicBrainz (track -> album -> artist)
      |           -> normalise to the canonical genre list -> write genre tags
      |
      +-- mood:   AudioMuse-AI   /external/search -> /external/get_score
      |           -> cache <track>.json next to the audio file
      |           -> LLM (GEMS-9 prompt) -> 4-7 lowercase mood tags -> write the `mood` tag
      |
      +-- review: low confidence -> swipe UI -> apply or discard

The `<track>.json` file is only a cache of the sonic features: delete it and the next run
re-fetches the features from AudioMuse-AI.

## Requirements

- Docker + Docker Compose
- A music library on disk (Taggy edits the files' tags — the mount must be read-write)
- A Navidrome server (browsing, now playing, cover art)
- A [Last.fm API key](https://www.last.fm/api/account/create)
- A MusicBrainz User-Agent — `ProjectName/Version (contact email)`
- [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) reachable over the network, with an API token — for mood features
- An OpenAI-compatible LLM endpoint (DeepSeek by default) — for mood interpretation

## Quick start

Copy `.env.example` to `.env`, fill in the values, then:

    services:
      taggy:
        image: ghcr.io/lucasnasc2/taggy:latest
        container_name: taggy
        restart: unless-stopped
        volumes:
          - ${MUSIC_PATH}:/app/music
          - ${DATA_PATH:-./data}:/app/data
          - ${GENRE_SEED_PATH:-./genre_list_seed.txt}:/app/genre_list.txt:ro
        environment:
          - FLASK_ENV=${FLASK_ENV:-development}
          - LASTFM_API_KEY=${LASTFM_API_KEY}
          - USER_AGENT=${USER_AGENT}
          - NAVIDROME_URL=${NAVIDROME_URL}
          - NAVIDROME_USERNAME=${NAVIDROME_USERNAME}
          - NAVIDROME_PASSWORD=${NAVIDROME_PASSWORD}
          - AUDIOMUSE_URL=${AUDIOMUSE_URL:-http://audiomuse-ai-flask-app:8000}
          - AUDIOMUSE_API_TOKEN=${AUDIOMUSE_API_TOKEN}
          - DEEPSEEK_API_KEY=${DEEPSEEK_API_KEY}
          - DEEPSEEK_BASE_URL=${DEEPSEEK_BASE_URL:-https://api.deepseek.com}
          - DEEPSEEK_MODEL=${DEEPSEEK_MODEL:-deepseek-chat}
          - MAX_AI_REQUESTS_PER_DAY=${MAX_AI_REQUESTS_PER_DAY:-10}
        networks:
          - proxy
    networks:
      proxy:
        external: true

Then `docker compose up -d` and open `http://localhost:5000`.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `MUSIC_PATH` | — | Host path to the music library → `/app/music` |
| `DATA_PATH` | `./data` | Host path for Taggy data (stats, lists, logs) → `/app/data` |
| `GENRE_SEED_PATH` | `./genre_list_seed.txt` | Seed genre vocabulary → `/app/genre_list.txt` (read-only) |
| `NAVIDROME_URL` / `NAVIDROME_USERNAME` / `NAVIDROME_PASSWORD` | — | Navidrome (Subsonic API) |
| `LASTFM_API_KEY` | — | Last.fm API key |
| `USER_AGENT` | — | MusicBrainz User-Agent |
| `DEEPSEEK_API_KEY` | — | LLM API key (any OpenAI-compatible endpoint) |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | LLM base URL |
| `DEEPSEEK_MODEL` | `deepseek-chat` | LLM model |
| `DEEPSEEK_REASONER_MODEL` | `deepseek-reasoner` | Reasoning model |
| `AI_RULE_GENERATION_ENABLED` | `true` | Let the LLM generate genre-normalisation rules |
| `MAX_AI_REQUESTS_PER_DAY` | `10` | Daily LLM request budget |
| `AUDIOMUSE_URL` | — | e.g. `http://audiomuse-ai-flask-app:8000` |
| `AUDIOMUSE_API_TOKEN` | — | AudioMuse API token (see its `app_config.API_TOKEN`) |
| `SCAN_MODE` | `lenient` | `strict` or `lenient` genre matching |
| `MAX_GENRES` | `3` | Max genre tags per track |
| `SCHEDULE_HOURS` | `8` | Background scan interval |
| `FLASK_ENV` | `development` | `production` in deployments |

More knobs live in `config.py`.

## Repository layout

    app.py, wsgi.py       entry points
    config.py             all settings (env)
    services/             tagger, mood analysis, AudioMuse client, Navidrome client, AI helpers
    routes/               Flask blueprints (genres, moods, suggestions, browser)
    templates/ static/    UI
    genre_list_seed.txt   canonical genre vocabulary (seed)
    .github/workflows/    CI -> ghcr.io/lucasnasc2/taggy

## Notes

- **AudioMuse-AI API used**: `/external/search` (by title/artist) and `/external/get_score?id=<navidrome track id>`.
- **Mood taxonomy**: Geneva Emotional Music Scale (GEMS-9).
- **Files are modified**: Taggy writes `genre` and `mood` tags into the audio files themselves (mutagen). Back up your library, or test on a copy first.
- The sonic cache version is stored in the `.json` (currently `2.0`); a version bump invalidates old caches.
