# Crate — project notes for Claude

Personal Spotify playlist helper for Matt (Sydney, Australia; not a coder — explain steps in plain language, click by click).
Live site: https://mattsammartino.github.io/Spotify-Plus/ (GitHub Pages, deploys from `main`, root folder).

## What's here
- `index.html` — the whole web app (single file: HTML + CSS + JS). Spotify login uses PKCE in the browser; no server, no client secret.
- `config.json` — playlist names, genre definitions (keywords + fill_tag), which features the weekly job runs. Read by both the app and the job.
- `automation/weekly.py` — weekly job run by `.github/workflows/weekly.yml` (Mondays ~7am Sydney, plus manual "Run workflow"). Mirrors the app's Weekly Picks / Genre Top 10s / Forgotten Favourites logic in Python. Keep the two in sync when changing logic.
- `SETUP.md` — the user's setup guide.

## Data sources (and why)
- **Spotify Web API, Development Mode** (max 5 users, Premium required). Since Nov 2024 new apps can't use Recommendations, Related Artists, Audio Features or Spotify editorial/algorithmic playlists; Feb 2026 removed more (artist top tracks, popularity fields, search limit max 10). Playlist items use `/playlists/{id}/items` and items may be under `item` or `track`.
- **ListenBrainz** (free, CC0) for suggestions, genres and charts. Last.fm was dropped because its API needs a paid Pro subscription since 1 Dec 2026.
  - At most ONE request per second (code throttles to 1.1s). Send `Authorization: Token <user token>`.
  - `/1/metadata/lookup/` (POST, ≤50, needs token) → MBIDs; `/1/lb-radio/artist/{mbid}` → similar-artist recordings (MBIDs only); `/1/metadata/recording/` (POST) → names; `/1/metadata/artist/?inc=tag` → genre tags; `/1/stats/sitewide/recordings?range=week` → chart; `/1/lb-radio/tags` → popular songs for a tag.
  - No per-country charts.
- Billboard was considered for genre charts but has no official API; user chose to stay on ListenBrainz for now.

## Secrets (GitHub → Settings → Secrets and variables → Actions)
`SPOTIFY_CLIENT_ID`, `SPOTIFY_REFRESH_TOKEN` (made in the app's Settings tab), `LISTENBRAINZ_TOKEN`, `GH_PAT` (fine-grained, this repo only, Secrets read/write — lets the job save a rotated Spotify refresh token). Never print or commit any of these.

## Working rules
- Matt allows pushing directly to `main` (granted 3 Dec 2026). Test with mocked responses first, push to `main`, then tell him what changed and to hard-refresh the live site (Ctrl+Shift+R) after a minute or two. If something breaks, revert the commit on `main`. Don't open pull requests unless he asks.
- Spotify, ListenBrainz and GitHub Pages may not be reachable from a cloud session; say what couldn't be tested and test logic with mocked responses.
- Keep the UI style (dark #121212, green accent, selectable song rows, floating selection bar, mobile first). Don't use Spotify's logo or exact brand green, and don't put "Spotify" in the app name.
- Layout (since 4 Dec 2026): fixed glass bottom nav — Home (`tab-suggest`), Search (`tab-search`), Playlists (`tab-weekly` / `tab-forgotten` / `tab-sort` via the `.subnav` sub-tabs), Top 10s (`tab-genres`), Settings (`tab-auto`). Switch pages with `showTab(name)`. Fixed elements (selection bar, toasts) must sit above the nav (`--nav-h`); bottom sheets sit above everything.

## Ideas parked for later
- Weekly Picks: option to prefer artists the user doesn't already listen to.
- Billboard genre charts in the weekly job (Terms-of-Use risk; user to decide).
