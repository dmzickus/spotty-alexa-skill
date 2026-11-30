"""Generate skill-package/interactionModels/custom/en-US.json (the Alexa interaction model)."""
import json, os
INVOCATION = "spotty box"   # Alexa needs at least two words

def I(name, utts, slots=None):
    d = {"name": name, "samples": utts}
    d["slots"] = slots if slots is not None else ([{"name": "query", "type": "AMAZON.SearchQuery"}] if any("{query}" in u for u in utts) else [])
    return d

tv = ["on the tv", "on the t.v.", "on tv"]
def ontv(prefixes):
    return [f"{p} {{query}} {t}" for p in prefixes for t in tv]

intents = [
 I("RequestIntent", ["request {query}", "add {query}", "download {query}", "get {query} for the library", "put in a request for {query}"]),
 I("RequestMovieIntent", ["request the movie {query}", "add the movie {query}", "download the movie {query}"]),
 I("RequestShowIntent", ["request the show {query}", "request the tv show {query}", "request the series {query}", "add the show {query}", "download the show {query}"]),
 I("WatchIntent", ontv(["play", "watch", "put on", "start"]) + ["watch {query}", "put on {query}"]),
 I("WatchMovieIntent", ontv(["play the movie", "watch the movie", "put on the movie"]) + ["watch the movie {query}"]),
 I("WatchShowIntent", ontv(["play the show", "watch the show", "put on the show", "play the series"]) + ["watch the show {query}"]),
 I("TvSongIntent", ontv(["play the song", "play the track"])),
 I("TvArtistIntent", ontv(["play songs by", "play music by", "play the artist"])),
 I("TvAlbumIntent", ontv(["play the album"])),
 I("PlayMusicIntent", ["play {query}", "listen to {query}", "play some {query}"]),
 I("PlaySongIntent", ["play the song {query}", "play the track {query}"]),
 I("PlayArtistIntent", ["play songs by {query}", "play music by {query}", "play the artist {query}", "shuffle {query}"]),
 I("PlayAlbumIntent", ["play the album {query}", "play the record {query}"]),
 I("ShuffleMusicIntent", ["shuffle my music", "play some music", "play music", "shuffle everything", "play random music", "shuffle my library"], []),
 I("OpenAppIntent", [f"{v} {{app}}{t}" for v in ["open", "launch", "switch to", "go to"] for t in ["", " on the tv", " on tv"]]
   + ["switch the tv to {app}", "put the tv on {app}"], [{"name": "app", "type": "TV_APP"}]),
 I("TvOffIntent", ["turn off the tv", "turn the tv off", "shut off the tv"], []),
]
for b in ["AMAZON.CancelIntent", "AMAZON.HelpIntent", "AMAZON.StopIntent", "AMAZON.NavigateHomeIntent", "AMAZON.FallbackIntent",
          "AMAZON.PauseIntent", "AMAZON.ResumeIntent", "AMAZON.NextIntent", "AMAZON.PreviousIntent", "AMAZON.StartOverIntent",
          "AMAZON.LoopOnIntent", "AMAZON.LoopOffIntent", "AMAZON.ShuffleOnIntent", "AMAZON.ShuffleOffIntent", "AMAZON.RepeatIntent",
          "AMAZON.YesIntent", "AMAZON.NoIntent"]:
    intents.append({"name": b, "samples": []})
apps = {"Moonfin": ["moon fin", "moonfin", "the movie app"], "Jellyfin": ["jelly fin", "jellyfin"], "YouTube": ["you tube"],
        "Netflix": [], "Hulu": [], "Disney Plus": ["disney", "disney+"], "HBO Max": ["max", "hbo"], "Prime Video": ["amazon prime", "prime"],
        "Spotify Music": ["spotify"], "Peacock TV": ["peacock"], "Paramount Plus": ["paramount"], "Tubi": [], "The Roku Channel": ["roku channel"],
        "PlayStation 5": ["playstation", "ps5", "the playstation"], "Plex": [], "F1 TV": ["f1", "formula one"], "Backdrops": [],
        "Live TV": ["antenna", "live tv"], "Home": ["home screen", "the home screen"]}
types = [{"name": "TV_APP", "values": [{"name": {"value": k, "synonyms": v}} for k, v in apps.items()]}]
model = {"interactionModel": {"languageModel": {"invocationName": INVOCATION, "intents": intents, "types": types}}}
out = os.path.join(os.path.dirname(__file__), "..", "skill-package", "interactionModels", "custom", "en-US.json")
json.dump(model, open(out, "w"), indent=2)
print(sum(len(i["samples"]) for i in intents), "utterances ->", os.path.normpath(out))
