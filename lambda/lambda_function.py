"""Spotty - custom Alexa skill for Dylan's apartment.

"Alexa, ask spotty box to ..."
  request <title> / request the movie|show <title>   -> Seerr request
  play <song|artist|album> / shuffle my music         -> Navidrome streamed to this Echo
  play|watch <title> on the TV                        -> Jellyfin deep link on the Roku (via HA webhook)
  play the song|album|artist <x> on the TV            -> Music Assistant on the Roku
  open <app> on the TV / turn off the TV              -> Roku via HA webhook

No third-party deps: stdlib only. Fill in the CONFIG block.
"""
import difflib
import hashlib
import json
import logging
import random
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request

# ---------------- CONFIG ----------------
SEERR_URL = "https://requests.example.com"
SEERR_API_KEY = "PASTE_SEERR_API_KEY"
# Navidrome must be reachable on HTTPS port 443 (Alexa audio requirement)
ND_URL = "https://music.example.com"
ND_USER = "alexa"
ND_PASS = "PASTE_NAVIDROME_PASSWORD"
# Home Assistant webhook (Nabu Casa remote URL + a long random webhook id)
HA_WEBHOOK = "https://YOUR-INSTANCE.ui.nabu.casa/api/webhook/YOUR-RANDOM-WEBHOOK-ID"
QUEUE_MAX = 40            # song ids that fit in a 1024-char AudioPlayer token
STREAM_FORMAT = "mp3"     # Echo can't play Opus; Navidrome transcodes
STREAM_BITRATE = 192
# ----------------------------------------

log = logging.getLogger()
log.setLevel(logging.INFO)
TIMEOUT = 6


# ---------- HTTP helpers ----------
def _http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Accept": "application/json", "User-Agent": "home-media-alexa/1.0"}
    if data is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read()
        return json.loads(raw) if raw[:1] in (b"{", b"[") else {}


def seerr(method, path, body=None):
    return _http(method, f"{SEERR_URL}/api/v1/{path}", body, {"X-Api-Key": SEERR_API_KEY})


def ha(payload):
    _http("POST", HA_WEBHOOK, payload)


def _nd_auth():
    salt = secrets.token_hex(6)
    tok = hashlib.md5((ND_PASS + salt).encode()).hexdigest()
    return {"u": ND_USER, "t": tok, "s": salt, "v": "1.16.1", "c": "alexa-home-media", "f": "json"}


def nd(endpoint, **params):
    q = urllib.parse.urlencode({**_nd_auth(), **params}, doseq=True)
    res = _http("GET", f"{ND_URL}/rest/{endpoint}?{q}")["subsonic-response"]
    if res.get("status") != "ok":
        raise RuntimeError(res.get("error"))
    return res


def nd_url(endpoint, **params):
    q = urllib.parse.urlencode({**_nd_auth(), **params})
    return f"{ND_URL}/rest/{endpoint}?{q}"


# ---------- text helpers ----------
def norm(s):
    s = (s or "").lower().replace("&", "and")
    s = re.sub(r"^(the|a|an) ", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def close(a, b):
    a, b = norm(a), norm(b)
    return bool(a) and (a == b or a in b or b in a)


def ssml_safe(s):
    return re.sub(r"[<>&]", " ", s or "")


# ---------- response builders ----------
def speak(text, end=True, directives=None, attrs=None, reprompt=None):
    resp = {"outputSpeech": {"type": "PlainText", "text": text}, "shouldEndSession": end}
    if reprompt:
        resp["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    if directives:
        resp["directives"] = directives
    return {"version": "1.0", "sessionAttributes": attrs or {}, "response": resp}


def bare(directives=None):
    r = {"version": "1.0", "response": {}}
    if directives:
        r["response"]["directives"] = directives
        r["response"]["shouldEndSession"] = True
    return r


# ---------- Seerr: search / request / watch ----------
STATUS = {2: "already requested", 3: "already downloading", 4: "partly in the library", 5: "already in the library"}


def title_of(r):
    return r.get("title") or r.get("name") or "that"


def year_of(r):
    d = r.get("releaseDate") or r.get("firstAirDate") or ""
    return d[:4]


def search_media(query, kind=None, prefer_available=False):
    q = urllib.parse.quote(query, safe="")
    results = seerr("GET", f"search?query={q}&page=1&language=en").get("results", [])
    results = [r for r in results if r.get("mediaType") in ("movie", "tv")]
    if kind:
        results = [r for r in results if r["mediaType"] == kind] or results
    if not results:
        return None

    def score(r):
        exact = norm(title_of(r)) == norm(query)
        avail = bool((r.get("mediaInfo") or {}).get("jellyfinMediaId"))
        return ((2 if avail and prefer_available else 0) + (3 if exact else 0) + (1 if close(title_of(r), query) else 0),
                r.get("popularity", 0))
    return sorted(results[:8], key=score, reverse=True)[0]


def describe(r):
    y = year_of(r)
    return f"{title_of(r)}{', ' + y if y else ''}"


def do_request(r):
    info = r.get("mediaInfo") or {}
    st = info.get("status", 1)
    if st in STATUS:
        return st
    body = {"mediaType": r["mediaType"], "mediaId": r["id"]}
    if r["mediaType"] == "tv":
        body["seasons"] = "all"
    seerr("POST", "request", body)
    return 0


def request_flow(query, kind=None):
    if not query:
        return speak("What should I request?", end=False, reprompt="Say, request, then the title.")
    r = search_media(query, kind)
    if not r:
        return speak(f"I couldn't find anything called {query}.")
    st = do_request(r)
    what = "show" if r["mediaType"] == "tv" else "movie"
    if st == 0:
        return speak(f"Requested the {what} {describe(r)}.")
    if st in (4, 5) and (r.get("mediaInfo") or {}).get("jellyfinMediaId"):
        return speak(f"{describe(r)} is {STATUS[st]}. Want me to put it on the TV?", end=False,
                     attrs={"pending": {"do": "watch", "item": r["mediaInfo"]["jellyfinMediaId"],
                                        "type": "series" if r["mediaType"] == "tv" else "movie",
                                        "title": title_of(r)}},
                     reprompt="Should I put it on the TV?")
    return speak(f"{describe(r)} is {STATUS[st]}.")


def tv_play(item_id, media_type, title):
    ha({"action": "tv_play", "item_id": item_id, "media_type": media_type})
    verb = "Opening" if media_type == "series" else "Putting"
    return speak(f"{verb} {title} on the TV.")


def watch_flow(query, kind=None):
    if not query:
        return speak("What do you want to watch?", end=False, reprompt="Say, watch, then the title.")
    r = search_media(query, kind, prefer_available=True)
    if not r:
        return speak(f"I couldn't find anything called {query}.")
    info = r.get("mediaInfo") or {}
    jid = info.get("jellyfinMediaId")
    if jid and info.get("status") in (4, 5):
        return tv_play(jid, "series" if r["mediaType"] == "tv" else "movie", title_of(r))
    if info.get("status") in (2, 3):
        return speak(f"{describe(r)} isn't in the library yet. It's {STATUS[info['status']]}.")
    return speak(f"{describe(r)} isn't in the library. Want me to request it?", end=False,
                 attrs={"pending": {"do": "request", "query": query, "kind": r["mediaType"]}},
                 reprompt="Should I request it?")


# ---------- Navidrome on the Echo ----------
def make_token(idx, ids):
    return f"nd|{idx}|{','.join(ids)}"


def parse_token(tok):
    try:
        tag, idx, ids = (tok or "").split("|", 2)
        if tag == "nd":
            return int(idx), [i for i in ids.split(",") if i]
    except ValueError:
        pass
    return None, []


def song_meta(song_id):
    try:
        return nd("getSong", id=song_id)["song"]
    except Exception:
        return {"id": song_id}


def play_directive(idx, ids, behavior="REPLACE_ALL", prev_token=None, offset=0):
    sid = ids[idx]
    s = song_meta(sid)
    stream = {"url": nd_url("stream", id=sid, format=STREAM_FORMAT, maxBitRate=STREAM_BITRATE),
              "token": make_token(idx, ids), "offsetInMilliseconds": offset}
    if behavior == "ENQUEUE":
        stream["expectedPreviousToken"] = prev_token
    item = {"stream": stream,
            "metadata": {"title": s.get("title", "Song"), "subtitle": s.get("artist", ""),
                         "art": {"sources": [{"url": nd_url("getCoverArt", id=s.get("coverArt", sid), size=512)}]}}}
    return {"type": "AudioPlayer.Play", "playBehavior": behavior, "audioItem": item}


def as_list(x):
    return x if isinstance(x, list) else ([x] if x else [])


def artist_songs(artist_id):
    songs = []
    try:
        name = nd("getArtist", id=artist_id)["artist"]["name"]
        songs = [s["id"] for s in as_list(nd("getTopSongs", artist=name, count=50).get("topSongs", {}).get("song"))]
    except Exception:
        pass
    if len(songs) < 10:
        albums = as_list(nd("getArtist", id=artist_id)["artist"].get("album"))
        random.shuffle(albums)
        for al in albums[:6]:
            songs += [s["id"] for s in as_list(nd("getAlbum", id=al["id"])["album"].get("song"))]
    songs = list(dict.fromkeys(songs))
    random.shuffle(songs)
    return songs


def radio_after(song_id):
    try:
        sim = as_list(nd("getSimilarSongs2", id=song_id, count=QUEUE_MAX).get("similarSongs2", {}).get("song"))
        if not sim:
            sim = as_list(nd("getSimilarSongs", id=song_id, count=QUEUE_MAX).get("similarSongs", {}).get("song"))
        return [s["id"] for s in sim if s["id"] != song_id]
    except Exception:
        return []


def random_songs():
    return [s["id"] for s in as_list(nd("getRandomSongs", size=QUEUE_MAX).get("randomSongs", {}).get("song"))]


# Alexa transcribes titles the way they're spoken ("mister brightside"), library tags use the
# written form ("Mr. Brightside"): search the written form, then fall back to the longest word.
SPOKEN = [(r"\bmister\b", "mr"), (r"\bmisses\b", "mrs"), (r"\bdoctor\b", "dr"), (r"\bsaint\b", "st"),
          (r"\band\b", "&"), (r"\bversus\b", "vs"), (r"\bfeaturing\b", "feat")]


def query_variants(query):
    q = query.lower().strip()
    out = [q]
    alt = q
    for pat, rep in SPOKEN:
        alt = re.sub(pat, rep, alt)
    out.append(alt)
    words = [w for w in re.findall(r"[a-z0-9']+", alt) if w not in ("the", "a", "an", "mr", "mrs", "dr", "st")]
    if words:
        out.append(max(words, key=len))   # longest distinctive word, e.g. "brightside"
    return list(dict.fromkeys(v for v in out if v))


def search3_any(query, **counts):
    """search3 with spoken-form fallbacks; returns the first non-empty result."""
    res = {}
    for v in query_variants(query):
        res = nd("search3", query=v, **counts).get("searchResult3", {}) or {}
        if any(res.get(k) for k in ("artist", "album", "song")):
            return res
    return res


def resolve_music(query, kind="any"):
    """Return (ids, spoken description) from a spoken query."""
    query = query_variants(query)[1]   # normalized spoken form ("mister" -> "mr")
    res = search3_any(query, artistCount=5, albumCount=5, songCount=20)
    artists, albums, songs = as_list(res.get("artist")), as_list(res.get("album")), as_list(res.get("song"))
    # "X by Y" for songs/albums
    m = re.match(r"(.+?) by (.+)", query)
    if m and kind in ("any", "song", "album"):
        t, a = m.groups()
        sub = search3_any(t, artistCount=0, albumCount=5, songCount=20)
        if kind in ("any", "song"):
            for s in as_list(sub.get("song")):
                if close(s.get("artist"), a) and close(s.get("title"), t):
                    return [s["id"]] + radio_after(s["id"]), f"{s['title']} by {s.get('artist', '')}"
        if kind in ("any", "album"):
            for al in as_list(sub.get("album")):
                if close(al.get("artist"), a):
                    ids = [s["id"] for s in as_list(nd("getAlbum", id=al["id"])["album"].get("song"))]
                    return ids, f"the album {al['name']} by {al.get('artist', '')}"
    if kind in ("any", "artist"):
        for ar in artists:
            if kind == "artist" or norm(ar["name"]) == norm(query):
                return artist_songs(ar["id"]), f"songs by {ar['name']}"
    if kind in ("any", "album"):
        for al in albums:
            if kind == "album" or norm(al["name"]) == norm(query):
                ids = [s["id"] for s in as_list(nd("getAlbum", id=al["id"])["album"].get("song"))]
                return ids, f"the album {al['name']} by {al.get('artist', '')}"
    if songs and kind in ("any", "song"):
        s = max(songs, key=lambda x: (norm(x["title"]) == norm(query),
                                      difflib.SequenceMatcher(None, norm(x["title"]), norm(query)).ratio()))
        return [s["id"]] + radio_after(s["id"]), f"{s['title']} by {s.get('artist', '')}"
    return [], ""


def echo_music(query, kind="any"):
    if not query and kind != "shuffle":
        return speak("What should I play?", end=False, reprompt="Say, play, then a song, artist, or album.")
    try:
        if kind == "shuffle":
            ids, desc = random_songs(), "a shuffle of your library"
        else:
            ids, desc = resolve_music(query, kind)
    except Exception:
        log.exception("navidrome")
        return speak("I couldn't reach the music server.")
    ids = list(dict.fromkeys(ids))[:QUEUE_MAX]
    if not ids:
        return speak(f"I couldn't find {query} in your music.")
    return speak(f"Playing {ssml_safe(desc)}.", directives=[play_directive(0, ids)])


def tv_music(query, kind):
    if not query:
        return speak("What should I play on the TV?", end=False, reprompt="Say, play the song, then the title, on the TV.")
    ha({"action": "tv_music", "query": query, "media_type": {"song": "track"}.get(kind, kind)})
    return speak(f"Playing {query} on the TV.")


# ---------- audio player events / transport ----------
def ap_token(event):
    return ((event.get("context") or {}).get("AudioPlayer") or {}).get("token")


def ap_offset(event):
    return ((event.get("context") or {}).get("AudioPlayer") or {}).get("offsetInMilliseconds", 0)


def step(event, delta):
    idx, ids = parse_token(ap_token(event))
    if idx is None:
        return None
    n = idx + delta
    if n < 0 or n >= len(ids):
        return None
    return play_directive(n, ids)


def scrobble(event, submission):
    idx, ids = parse_token(event["request"].get("token"))
    if idx is not None and ids:
        try:
            nd("scrobble", id=ids[idx], submission=str(submission).lower())
        except Exception:
            pass


def handle_audio_event(event):
    t = event["request"]["type"]
    if t == "AudioPlayer.PlaybackNearlyFinished":
        tok = event["request"].get("token")
        idx, ids = parse_token(tok)
        if idx is not None and idx + 1 < len(ids):
            return bare([play_directive(idx + 1, ids, "ENQUEUE", tok)])
    elif t == "AudioPlayer.PlaybackStarted":
        scrobble(event, False)
    elif t == "AudioPlayer.PlaybackFinished":
        scrobble(event, True)
    elif t == "AudioPlayer.PlaybackFailed":
        log.error("playback failed: %s", json.dumps(event["request"].get("error")))
    return bare()


def handle_playback_controller(event):
    t = event["request"]["type"].split(".")[-1]
    if t == "NextCommandIssued":
        d = step(event, 1)
    elif t == "PreviousCommandIssued":
        d = step(event, -1)
    elif t == "PlayCommandIssued":
        idx, ids = parse_token(ap_token(event))
        d = play_directive(idx, ids, offset=ap_offset(event)) if idx is not None else None
    else:  # PauseCommandIssued
        d = {"type": "AudioPlayer.Stop"}
    return bare([d] if d else None)


# ---------- intents ----------
def slot(event, name="query"):
    s = (event["request"].get("intent", {}).get("slots") or {}).get(name) or {}
    res = (((s.get("resolutions") or {}).get("resolutionsPerAuthority") or [{}])[0])
    if res.get("status", {}).get("code") == "ER_SUCCESS_MATCH":
        return res["values"][0]["value"]["name"]
    return (s.get("value") or "").strip()


HELP = ("You can say: request Dune, watch Inception on the TV, play Mr. Brightside, "
        "play songs by Taylor Swift, play the album Rumours on the TV, open YouTube on the TV, or shuffle my music.")


def handle_intent(event):
    name = event["request"]["intent"]["name"]
    attrs = (event.get("session") or {}).get("attributes") or {}
    q = slot(event)

    routes = {
        "RequestIntent": lambda: request_flow(q),
        "RequestMovieIntent": lambda: request_flow(q, "movie"),
        "RequestShowIntent": lambda: request_flow(q, "tv"),
        "WatchIntent": lambda: watch_flow(q),
        "WatchMovieIntent": lambda: watch_flow(q, "movie"),
        "WatchShowIntent": lambda: watch_flow(q, "tv"),
        "PlayMusicIntent": lambda: echo_music(q, "any"),
        "PlaySongIntent": lambda: echo_music(q, "song"),
        "PlayArtistIntent": lambda: echo_music(q, "artist"),
        "PlayAlbumIntent": lambda: echo_music(q, "album"),
        "ShuffleMusicIntent": lambda: echo_music("", "shuffle"),
        "TvSongIntent": lambda: tv_music(q, "track"),
        "TvArtistIntent": lambda: tv_music(q, "artist"),
        "TvAlbumIntent": lambda: tv_music(q, "album"),
    }
    if name in routes:
        return routes[name]()

    if name == "OpenAppIntent":
        app = slot(event, "app")
        if not app:
            return speak("Which app?", end=False, reprompt="Say, open Jellyfin on the TV.")
        ha({"action": "tv_open", "app": app})
        return speak(f"Opening {app} on the TV.")
    if name == "TvOffIntent":
        ha({"action": "tv_off"})
        return speak("Turning off the TV.")

    if name == "AMAZON.YesIntent" and attrs.get("pending"):
        p = attrs["pending"]
        if p["do"] == "watch":
            return tv_play(p["item"], p["type"], p["title"])
        if p["do"] == "request":
            return request_flow(p["query"], p.get("kind"))
    if name == "AMAZON.NoIntent":
        return speak("Okay.")

    # transport
    if name in ("AMAZON.PauseIntent", "AMAZON.StopIntent", "AMAZON.CancelIntent"):
        if ap_token(event):
            return bare([{"type": "AudioPlayer.Stop"}])
        return speak("Okay.")
    if name == "AMAZON.ResumeIntent":
        idx, ids = parse_token(ap_token(event))
        if idx is None:
            return speak("There's nothing to resume.")
        return bare([play_directive(idx, ids, offset=ap_offset(event))])
    if name in ("AMAZON.NextIntent", "AMAZON.PreviousIntent"):
        d = step(event, 1 if name == "AMAZON.NextIntent" else -1)
        return bare([d]) if d else speak("That's the end of the queue.")
    if name == "AMAZON.StartOverIntent":
        idx, ids = parse_token(ap_token(event))
        return bare([play_directive(idx, ids)]) if idx is not None else speak("There's nothing playing.")
    if name in ("AMAZON.ShuffleOnIntent", "AMAZON.ShuffleOffIntent", "AMAZON.LoopOnIntent",
                "AMAZON.LoopOffIntent", "AMAZON.RepeatIntent"):
        return speak("Sorry, I can't do that yet.")
    if name == "AMAZON.HelpIntent":
        return speak(HELP, end=False, reprompt="What would you like?")
    return speak("Sorry, I didn't get that. " + HELP, end=False, reprompt="What would you like?")


# ---------- entry point ----------
def lambda_handler(event, context):
    rtype = event["request"]["type"]
    log.info("request %s %s", rtype, json.dumps(event["request"].get("intent", {}).get("name")))
    try:
        if rtype == "LaunchRequest":
            return speak("Spotty here. What would you like?", end=False, reprompt=HELP)
        if rtype == "IntentRequest":
            return handle_intent(event)
        if rtype.startswith("AudioPlayer."):
            return handle_audio_event(event)
        if rtype.startswith("PlaybackController."):
            return handle_playback_controller(event)
        if rtype == "System.ExceptionEncountered":
            log.error("exception: %s", json.dumps(event["request"].get("error")))
            return bare()
        return bare()
    except urllib.error.HTTPError as e:
        log.exception("http error")
        return speak(f"Something went wrong talking to the server, error {e.code}.")
    except Exception:
        log.exception("unhandled")
        return speak("Sorry, something went wrong.")
