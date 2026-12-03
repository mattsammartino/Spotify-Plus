"""Crate weekly automation.

Runs on GitHub Actions every week. Rebuilds:
  * Weekly Picks         (new-to-you songs from your recent listening + Last.fm similar tracks)
  * Genre Top 10s        (Last.fm's current chart, sorted by genre)
  * Forgotten Favourites (optional)

Settings live in config.json at the top of the repository.

Needs these GitHub secrets (see SETUP.md):
  SPOTIFY_CLIENT_ID, SPOTIFY_REFRESH_TOKEN, LASTFM_API_KEY
If Spotify hands back a new refresh token, it is written to new_refresh_token.txt
so the next workflow step can save it back into the SPOTIFY_REFRESH_TOKEN secret.
"""

import datetime
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
REFRESH_TOKEN = os.environ.get("SPOTIFY_REFRESH_TOKEN", "").strip()
LASTFM_KEY = os.environ.get("LASTFM_API_KEY", "").strip()

session = requests.Session()
_access_token = None


def log(msg):
    print(msg, flush=True)


# ------------------------------------------------------------------ matching helpers
def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\s*[\(\[].*?[\)\]]", "", s)
    s = re.sub(r"\s+-\s+.*(remaster|version|edit|mix|live).*$", "", s)
    s = s.replace("&", "and")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def key(artist, name):
    return norm(artist) + "|" + norm(name)


def today():
    return datetime.date.today().strftime("%-d %b %Y")


# ------------------------------------------------------------------ Spotify
def refresh_access_token():
    global _access_token
    r = session.post(
        "https://accounts.spotify.com/api/token",
        data={"grant_type": "refresh_token", "refresh_token": REFRESH_TOKEN, "client_id": CLIENT_ID},
        timeout=30,
    )
    if r.status_code != 200:
        sys.exit(
            "Spotify rejected the automation key (%s). Create a new one in the web app's "
            "Automation tab and update the SPOTIFY_REFRESH_TOKEN secret." % r.text[:200]
        )
    j = r.json()
    _access_token = j["access_token"]
    new_rt = j.get("refresh_token")
    if new_rt and new_rt != REFRESH_TOKEN:
        (ROOT / "new_refresh_token.txt").write_text(new_rt, encoding="utf-8")
        log("Spotify issued a new automation key; it will be saved back to GitHub.")


def sp(path, method="GET", body=None, attempt=0):
    url = path if path.startswith("http") else "https://api.spotify.com/v1" + path
    r = session.request(method, url, headers={"Authorization": "Bearer " + _access_token}, json=body, timeout=30)
    if r.status_code == 429 and attempt < 5:
        time.sleep(int(r.headers.get("Retry-After", "2")) + 1)
        return sp(path, method, body, attempt + 1)
    if r.status_code == 401 and attempt < 1:
        refresh_access_token()
        return sp(path, method, body, attempt + 1)
    if r.status_code >= 500 and attempt < 3:
        time.sleep(3)
        return sp(path, method, body, attempt + 1)
    if r.status_code == 204 or not r.content:
        if not r.ok:
            raise RuntimeError("Spotify error %s on %s" % (r.status_code, path))
        return None
    if not r.ok:
        raise RuntimeError("Spotify error %s on %s: %s" % (r.status_code, path, r.text[:300]))
    return r.json()


def sp_all(path, max_items=500):
    out, url = [], path
    while url and len(out) < max_items:
        j = sp(url)
        out.extend(j.get("items") or [])
        url = j.get("next")
    return out[:max_items]


def top_tracks(time_range):
    return (sp("/me/top/tracks?time_range=%s&limit=50" % time_range) or {}).get("items") or []


def recent_tracks():
    j = sp("/me/player/recently-played?limit=50") or {}
    return [i["track"] for i in j.get("items") or [] if i.get("track")]


ME = None


def find_or_create_playlist(name, description):
    for p in sp_all("/me/playlists?limit=50", 1000):
        if p and p.get("name") == name and (p.get("owner") or {}).get("id") == ME["id"]:
            try:
                sp("/playlists/%s" % p["id"], "PUT", {"description": description})
            except RuntimeError:
                pass
            return p
    return sp("/me/playlists", "POST", {"name": name, "description": description, "public": False})


def replace_playlist(pid, uris):
    sp("/playlists/%s/items" % pid, "PUT", {"uris": uris[:100]})
    for i in range(100, len(uris), 100):
        sp("/playlists/%s/items" % pid, "POST", {"uris": uris[i:i + 100]})


_search_cache = {}


def resolve_track(artist, name):
    k = key(artist, name)
    if k in _search_cache:
        return _search_cache[k]

    def clean(s):
        return re.sub(r"[\"':]", " ", str(s))

    hit = None
    for q in ("track:%s artist:%s" % (clean(name), clean(artist)), "%s %s" % (clean(name), clean(artist))):
        try:
            j = sp("/search?" + requests.compat.urlencode({"type": "track", "limit": 5, "q": q}))
        except RuntimeError:
            j = None
        items = ((j or {}).get("tracks") or {}).get("items") or []
        exact = [t for t in items if any(norm(a["name"]) == norm(artist) for a in t["artists"]) and norm(t["name"]) == norm(name)]
        loose = [t for t in items if any(norm(a["name"]) == norm(artist) for a in t["artists"])]
        hit = (exact or loose or [None])[0]
        if hit:
            break
    _search_cache[k] = hit["uri"] if hit else None
    return _search_cache[k]


def resolve_many(cands, want):
    out = []
    for c in cands:
        if len(out) >= want:
            break
        uri = resolve_track(c["artist"], c["name"])
        if uri and uri not in out:
            out.append(uri)
    return out


# ------------------------------------------------------------------ Last.fm
_last_lfm = 0.0


def lfm(**params):
    global _last_lfm
    wait = _last_lfm + 0.25 - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_lfm = time.time()
    params.update(api_key=LASTFM_KEY, format="json")
    for attempt in range(3):
        try:
            r = session.get("https://ws.audioscrobbler.com/2.0/", params=params, timeout=30)
            j = r.json()
        except (requests.RequestException, ValueError):
            time.sleep(2)
            continue
        if "error" in j:
            if j["error"] == 6:  # not found
                return None
            if j["error"] in (8, 11, 16, 29) and attempt < 2:  # temporary / rate limit
                time.sleep(3)
                continue
            raise RuntimeError("Last.fm error %s: %s" % (j["error"], j.get("message")))
        return j
    return None


def as_list(x):
    if isinstance(x, list):
        return x
    return [x] if x else []


def similar_tracks(artist, track, limit=20):
    j = lfm(method="track.getsimilar", artist=artist, track=track, limit=limit, autocorrect=1)
    out = []
    for t in as_list(((j or {}).get("similartracks") or {}).get("track")):
        a = (t.get("artist") or {}).get("name")
        if a:
            out.append({"name": t["name"], "artist": a, "match": float(t.get("match") or 0)})
    return out


_tag_cache = {}


def artist_tags(artist):
    k = norm(artist)
    if k not in _tag_cache:
        try:
            j = lfm(method="artist.gettoptags", artist=artist, autocorrect=1)
        except RuntimeError:
            j = None
        _tag_cache[k] = [str(t["name"]).lower() for t in as_list(((j or {}).get("toptags") or {}).get("tag"))[:8]]
    return _tag_cache[k]


# ------------------------------------------------------------------ features
def gather_similar(seeds, known, per_artist_cap=2):
    scores = {}
    for s in seeds:
        sims = similar_tracks(s["artist"], s["name"])
        for rank, t in enumerate(sims):
            k = key(t["artist"], t["name"])
            if k in known:
                continue
            cur = scores.setdefault(k, {"name": t["name"], "artist": t["artist"], "score": 0.0, "hits": 0})
            cur["score"] += t["match"] * (1 - rank / 40)
            cur["hits"] += 1
    ranked = sorted(scores.values(), key=lambda c: (-c["hits"], -c["score"]))
    per, out = {}, []
    for c in ranked:
        a = norm(c["artist"])
        per[a] = per.get(a, 0) + 1
        if per[a] <= per_artist_cap:
            out.append(c)
    return out


def seed_of(t):
    return {"name": t["name"], "artist": t["artists"][0]["name"]}


def weekly_picks():
    log("== Weekly picks")
    short, medium, long_, recent = top_tracks("short_term"), top_tracks("medium_term"), top_tracks("long_term"), recent_tracks()
    if not short:
        log("Not enough recent listening yet; skipping.")
        return
    known = {key(t["artists"][0]["name"], t["name"]) for t in short + medium + long_ + recent}
    cands = gather_similar([seed_of(t) for t in short[:15]], known)
    uris = resolve_many(cands[:80], CONFIG.get("weekly_size", 30))
    if not uris:
        log("No new songs found this week.")
        return
    name = CONFIG["weekly_playlist_name"]
    pl = find_or_create_playlist(name, "Crate weekly picks · %s · based on your recent listening + Last.fm similar tracks" % today())
    replace_playlist(pl["id"], uris)
    log("Updated '%s' with %d songs." % (name, len(uris)))


def classify(tags, genres):
    for tag in tags:
        for g in genres:
            for kw in g["keywords"]:
                if tag == kw or re.search(r"(^|[^a-z])" + re.escape(kw) + r"($|[^a-z])", tag):
                    return g["name"]
    return None


def chart_tracks(country, size):
    out = []
    page = 1
    while len(out) < size and page <= 10:
        if country:
            j = lfm(method="geo.gettoptracks", country=country, limit=50, page=page)
        else:
            j = lfm(method="chart.gettoptracks", limit=50, page=page)
        tracks = as_list(((j or {}).get("tracks") or {}).get("track"))
        if not tracks:
            break
        for t in tracks:
            a = t.get("artist") or {}
            artist = a.get("name") or a.get("#text")
            if artist:
                out.append({"name": t["name"], "artist": artist})
        page += 1
    return out[:size]


def genre_charts():
    log("== Genre top 10s")
    genres = CONFIG.get("genres") or []
    enabled = [g for g in genres if g.get("enabled")]
    if not enabled:
        log("No genres enabled in config.json; skipping.")
        return
    country = CONFIG.get("chart_country") or ""
    chart = chart_tracks(country, CONFIG.get("chart_size", 200))
    genre_of = {}
    for t in chart:
        a = norm(t["artist"])
        if a not in genre_of:
            genre_of[a] = classify(artist_tags(t["artist"]), genres)
    for g in enabled:
        picks, per = [], {}
        for t in chart:
            a = norm(t["artist"])
            if genre_of.get(a) != g["name"]:
                continue
            per[a] = per.get(a, 0) + 1
            if per[a] <= 2:
                picks.append(t)
        if len(picks) < 15:
            j = lfm(method="tag.gettoptracks", tag=g["fill_tag"], limit=40)
            have = {key(p["artist"], p["name"]) for p in picks}
            for t in as_list(((j or {}).get("tracks") or {}).get("track")):
                c = {"name": t["name"], "artist": (t.get("artist") or {}).get("name", "")}
                if c["artist"] and key(c["artist"], c["name"]) not in have:
                    picks.append(c)
        uris = resolve_many(picks, 10)
        if not uris:
            log("  %s: nothing found" % g["name"])
            continue
        name = "%s %s" % (CONFIG["genre_playlist_prefix"], g["name"])
        pl = find_or_create_playlist(name, "Top %s on Last.fm's %s chart · %s · built by Crate" % (g["name"], country or "global", today()))
        replace_playlist(pl["id"], uris)
        log("  %s: %d songs" % (g["name"], len(uris)))


def forgotten_favourites():
    log("== Forgotten favourites")
    lately = {t["uri"] for t in top_tracks("short_term") + top_tracks("medium_term") + recent_tracks()}
    uris = [t["uri"] for t in top_tracks("long_term") if t["uri"] not in lately]
    if not uris:
        log("Nothing forgotten; skipping.")
        return
    name = CONFIG["forgotten_playlist_name"]
    pl = find_or_create_playlist(name, "Songs you loved but haven't played lately · %s · built by Crate" % today())
    replace_playlist(pl["id"], uris)
    log("Updated '%s' with %d songs." % (name, len(uris)))


def main():
    global ME
    missing = [n for n, v in (("SPOTIFY_CLIENT_ID", CLIENT_ID), ("SPOTIFY_REFRESH_TOKEN", REFRESH_TOKEN), ("LASTFM_API_KEY", LASTFM_KEY)) if not v]
    if missing:
        sys.exit("Missing GitHub secret(s): " + ", ".join(missing) + ". See SETUP.md step 6.")
    refresh_access_token()
    ME = sp("/me")
    log("Logged in as %s" % (ME.get("display_name") or ME["id"]))
    auto = CONFIG.get("automation") or {}
    failures = 0
    for flag, fn in (("weekly_picks", weekly_picks), ("genre_charts", genre_charts), ("forgotten_favourites", forgotten_favourites)):
        if auto.get(flag):
            try:
                fn()
            except Exception as e:  # keep going so one failure doesn't block the others
                failures += 1
                log("!! %s failed: %s" % (flag, e))
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
