"""Crate weekly automation.

Runs on GitHub Actions every week. Rebuilds:
  * Weekly Picks         (new-to-you songs from your recent listening + ListenBrainz similar artists)
  * Genre Top 10s        (ListenBrainz's weekly chart, sorted by genre)
  * Forgotten Favourites (optional)

Settings live in config.json at the top of the repository.

Needs these GitHub secrets (see SETUP.md):
  SPOTIFY_CLIENT_ID, SPOTIFY_REFRESH_TOKEN, LISTENBRAINZ_TOKEN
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
LB_TOKEN = os.environ.get("LISTENBRAINZ_TOKEN", "").strip()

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
        def same(t):
            n_artist = norm(artist)
            return any(norm(a["name"]) and (norm(a["name"]) == n_artist or n_artist.startswith(norm(a["name"]) + " ")) for a in t["artists"])
        exact = [t for t in items if same(t) and norm(t["name"]) == norm(name)]
        loose = [t for t in items if same(t)]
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


# ------------------------------------------------------------------ ListenBrainz (free, open music data)
# They ask clients to make at most one call per second.
LB = "https://api.listenbrainz.org/1"
_last_lb = 0.0


def lb(path, method="GET", body=None):
    global _last_lb
    headers = {"Authorization": "Token " + LB_TOKEN, "User-Agent": "Crate/1.0 (personal playlist helper)"}
    for attempt in range(5):
        wait = _last_lb + 1.1 - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_lb = time.time()
        try:
            r = session.request(method, LB + path, headers=headers, json=body, timeout=60)
        except requests.RequestException:
            time.sleep(3)
            continue
        if r.status_code == 429:
            time.sleep(float(r.headers.get("X-RateLimit-Reset-In", "5")) + 1)
            continue
        if r.status_code >= 500:
            time.sleep(3)
            continue
        if r.status_code == 204:
            return None
        if r.status_code == 401:
            sys.exit("ListenBrainz rejected the LISTENBRAINZ_TOKEN secret. Copy your token again from listenbrainz.org/settings.")
        if not r.ok:
            raise RuntimeError("ListenBrainz error %s on %s: %s" % (r.status_code, path, r.text[:200]))
        return r.json()
    raise RuntimeError("ListenBrainz kept failing on %s" % path)


def as_list(x):
    if isinstance(x, list):
        return x
    return [x] if x else []


_lookup_cache = {}


def lookup_many(tracks):
    """[{name, artist}] -> [{'r': recording_mbid, 'a': [artist_mbids]} or None], batches of 50."""
    todo = [t for t in tracks if key(t["artist"], t["name"]) not in _lookup_cache]
    for i in range(0, len(todo), 50):
        chunk = todo[i:i + 50]
        j = lb("/metadata/lookup/", "POST", {"recordings": [
            {"artist_name": str(t["artist"])[:120], "recording_name": str(t["name"])[:120]} for t in chunk]})
        arr = as_list(j)
        for k, t in enumerate(chunk):
            m = next((x for x in arr if isinstance(x, dict) and x.get("index") == k), arr[k] if k < len(arr) else None)
            ok = isinstance(m, dict) and m.get("recording_mbid")
            _lookup_cache[key(t["artist"], t["name"])] = {"r": m["recording_mbid"], "a": as_list(m.get("artist_mbids"))} if ok else None
    return [_lookup_cache.get(key(t["artist"], t["name"])) for t in tracks]


def recording_names(mbids):
    """recording_mbids -> {mbid: {name, artist}} using the first credited artist."""
    out, ids = {}, list(dict.fromkeys(m for m in mbids if m))
    for i in range(0, len(ids), 100):
        j = lb("/metadata/recording/", "POST", {"recording_mbids": ids[i:i + 100], "inc": "artist"}) or {}
        for rid, v in j.items():
            rec, art = (v or {}).get("recording") or {}, (v or {}).get("artist") or {}
            first = (as_list(art.get("artists")) or [{}])[0]
            artist = first.get("name") or art.get("name")
            if rec.get("name") and artist:
                out[rid] = {"name": rec["name"], "artist": artist}
    return out


_tag_cache = {}


def artist_tags_by_mbid(mbids):
    need = list(dict.fromkeys(m for m in mbids if m and m not in _tag_cache))
    for i in range(0, len(need), 40):
        chunk = need[i:i + 40]
        j = lb("/metadata/artist/?artist_mbids=%s&inc=tag" % ",".join(chunk))
        for it in as_list(j):
            aid = isinstance(it, dict) and (it.get("artist_mbid") or it.get("mbid"))
            if not aid:
                continue
            t = it.get("tag")
            raw = t if isinstance(t, list) else as_list((t or {}).get("artist"))
            tags = sorted(({"name": str(x.get("tag") or x.get("name") or "").lower(), "count": float(x.get("count") or 1)} for x in raw if isinstance(x, dict)),
                          key=lambda x: -x["count"])
            _tag_cache[aid] = [x["name"] for x in tags if x["name"]][:8]
        for aid in chunk:
            _tag_cache.setdefault(aid, [])
    return {m: _tag_cache.get(m, []) for m in mbids if m}


# ------------------------------------------------------------------ features
def gather_similar(seeds, known, per_artist_cap=2):
    looks = lookup_many(seeds)
    seed_artists = []
    for l in looks:
        a = l and l["a"] and l["a"][0]
        if a and a not in seed_artists:
            seed_artists.append(a)
    scores = {}
    for sa in seed_artists[:10]:
        try:
            j = lb("/lb-radio/artist/%s?mode=easy&max_similar_artists=10&max_recordings_per_artist=4&pop_begin=0&pop_end=100" % sa)
        except RuntimeError as e:
            log("  radio failed for one artist: %s" % e)
            continue
        data = (j or {}).get("payload", j) if isinstance(j, dict) else {}
        for artist_mbid, recs in (data or {}).items():
            own = artist_mbid == sa or artist_mbid in seed_artists
            for r in as_list(recs):
                if not isinstance(r, dict) or not r.get("recording_mbid"):
                    continue
                cur = scores.setdefault(r["recording_mbid"], {"mbid": r["recording_mbid"], "artist": r.get("similar_artist_name") or artist_mbid,
                                                             "score": 0.0, "listens": float(r.get("total_listen_count") or 0)})
                cur["score"] += 0.4 if own else 1.0
    ranked = sorted(scores.values(), key=lambda c: (-c["score"], -c["listens"]))
    per, pick = {}, []
    for c in ranked:
        a = norm(c["artist"])
        per[a] = per.get(a, 0) + 1
        if per[a] <= per_artist_cap:
            pick.append(c)
        if len(pick) >= 90:
            break
    names = recording_names([c["mbid"] for c in pick])
    return [names[c["mbid"]] for c in pick if c["mbid"] in names and key(names[c["mbid"]]["artist"], names[c["mbid"]]["name"]) not in known]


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
    pl = find_or_create_playlist(name, "Crate weekly picks · %s · based on your recent listening + ListenBrainz similar artists" % today())
    replace_playlist(pl["id"], uris)
    log("Updated '%s' with %d songs." % (name, len(uris)))


def classify(tags, genres):
    for tag in tags:
        for g in genres:
            for kw in g["keywords"]:
                if tag == kw or re.search(r"(^|[^a-z])" + re.escape(kw) + r"($|[^a-z])", tag):
                    return g["name"]
    return None


def chart_tracks(size):
    out = []
    for rng in ("week", "month"):
        offset = 0
        while len(out) < size:
            j = lb("/stats/sitewide/recordings?range=%s&count=100&offset=%d" % (rng, offset))
            recs = as_list(((j or {}).get("payload") or {}).get("recordings"))
            if not recs:
                break
            for r in recs:
                if r.get("track_name") and r.get("artist_name"):
                    out.append({"name": r["track_name"], "artist": r["artist_name"], "artist_mbid": (as_list(r.get("artist_mbids")) or [None])[0]})
            if len(recs) < 100:
                break
            offset += 100
        if out:
            break
    return out[:size]


def tag_top_tracks(tag, count):
    try:
        j = lb("/lb-radio/tags?tag=%s&pop_begin=60&pop_end=100&count=%d" % (requests.utils.quote(tag), count))
    except RuntimeError:
        return []
    ids = [r["recording_mbid"] for r in as_list(j) if isinstance(r, dict) and r.get("recording_mbid")]
    names = recording_names(ids)
    return [names[i] for i in ids if i in names]


def genre_charts():
    log("== Genre top 10s")
    genres = CONFIG.get("genres") or []
    enabled = [g for g in genres if g.get("enabled")]
    if not enabled:
        log("No genres enabled in config.json; skipping.")
        return
    chart = chart_tracks(CONFIG.get("chart_size", 200))
    if not chart:
        log("ListenBrainz chart not available; skipping.")
        return
    tags = artist_tags_by_mbid([t["artist_mbid"] for t in chart])

    def genre_of(t):
        return classify(tags.get(t["artist_mbid"], []), genres) if t["artist_mbid"] else None

    for g in enabled:
        picks, per = [], {}
        for t in chart:
            if genre_of(t) != g["name"]:
                continue
            a = norm(t["artist"])
            per[a] = per.get(a, 0) + 1
            if per[a] <= 2:
                picks.append(t)
        if len(picks) < 15:
            have = {key(p["artist"], p["name"]) for p in picks}
            for c in tag_top_tracks(g["fill_tag"], 40):
                if key(c["artist"], c["name"]) not in have:
                    picks.append(c)
        uris = resolve_many(picks, 10)
        if not uris:
            log("  %s: nothing found" % g["name"])
            continue
        name = "%s %s" % (CONFIG["genre_playlist_prefix"], g["name"])
        pl = find_or_create_playlist(name, "Top %s on ListenBrainz this week · %s · built by Crate" % (g["name"], today()))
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
    missing = [n for n, v in (("SPOTIFY_CLIENT_ID", CLIENT_ID), ("SPOTIFY_REFRESH_TOKEN", REFRESH_TOKEN), ("LISTENBRAINZ_TOKEN", LB_TOKEN)) if not v]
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
