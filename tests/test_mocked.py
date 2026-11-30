"""Offline test: run the handler against mocked Seerr, Navidrome and Home Assistant."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambda"))
import lambda_function as L

calls = []
inc = {"id": 27205, "mediaType": "movie", "title": "Inception", "releaseDate": "2010-07-15", "popularity": 48,
       "mediaInfo": {"status": 5, "jellyfinMediaId": "2bca"}}
dune = {"id": 693134, "mediaType": "movie", "title": "Dune: Part Two", "releaseDate": "2024-02-27", "popularity": 90}


def fake_http(m, u, b=None, h=None):
    import urllib.parse as up
    calls.append((m, u.split("?")[0], b))
    q = dict(up.parse_qsl(u.split("?", 1)[1])) if "?" in u else {}
    if "search?" in u:
        return {"results": [inc] if "inception" in u.lower() else [dune]}
    if u.endswith("/request") or "webhook" in u:
        return {}
    if "search3" in u:
        if q.get("query") in ("mr brightside", "brightside"):
            return {"subsonic-response": {"status": "ok", "searchResult3": {"song": [
                {"id": "x", "title": "Mr. Brightside (Jacques Lu Cont remix)", "artist": "The Killers"},
                {"id": "s1", "title": "Mr. Brightside", "artist": "The Killers"}]}}}
        return {"subsonic-response": {"status": "ok", "searchResult3": {}}}
    if "getSimilarSongs2" in u:
        return {"subsonic-response": {"status": "ok", "similarSongs2": {"song": [{"id": "s2"}, {"id": "s3"}]}}}
    return {"subsonic-response": {"status": "ok", "song": {"id": "s1", "title": "Mr. Brightside", "artist": "The Killers"}}}


L._http = fake_http


def ev(intent, q=None, tok=None, attrs=None):
    e = {"request": {"type": "IntentRequest", "intent": {"name": intent, "slots": {"query": {"value": q}} if q else {}}},
         "session": {"attributes": attrs or {}}}
    if tok:
        e["context"] = {"AudioPlayer": {"token": tok, "offsetInMilliseconds": 5000}}
    return e


def say(r):
    return r["response"]["outputSpeech"]["text"]


assert say(L.lambda_handler(ev("WatchIntent", "inception"), None)) == "Putting Inception on the TV."
assert say(L.lambda_handler(ev("RequestIntent", "dune part two"), None)).startswith("Requested the movie Dune")
r = L.lambda_handler(ev("PlayMusicIntent", "mister brightside"), None)
tok = r["response"]["directives"][0]["audioItem"]["stream"]["token"]
assert tok.startswith("nd|0|s1,"), tok                      # original, not the remix
r = L.lambda_handler({"request": {"type": "AudioPlayer.PlaybackNearlyFinished", "token": tok}}, None)
assert r["response"]["directives"][0]["playBehavior"] == "ENQUEUE"
r = L.lambda_handler(ev("AMAZON.NextIntent", tok=tok), None)
assert r["response"]["directives"][0]["audioItem"]["stream"]["token"].startswith("nd|1|")
assert len(L.make_token(0, ["x" * 22] * L.QUEUE_MAX)) <= 1024
print("all mocked checks passed")
