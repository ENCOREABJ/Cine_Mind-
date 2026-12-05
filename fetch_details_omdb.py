"""Download director, cast, plot, runtime, rating and year for every movie from OMDb.

Run it on your own computer (same key as the poster script):
1. Command Prompt:  set OMDB_API_KEY=your_key_here        PowerShell:  $env:OMDB_API_KEY="your_key_here"
2. python fetch_details_omdb.py
It writes data/details.csv. Progress is saved every 25 movies, so you can stop and run it again;
it only fetches movies it has not done yet (the free key allows about 1,000 requests a day).
Then upload data/details.csv to GitHub (the app rebuilds its database from it).
"""
import csv, json, os, re, sys, time
import urllib.parse, urllib.request
from pathlib import Path
import pandas as pd

KEY = os.environ.get("OMDB_API_KEY")
if not KEY:
    sys.exit("OMDB_API_KEY is not set. See the instructions at the top of this file.")
DATA = Path(__file__).parent / "data"
OUT = DATA / "details.csv"
FIELDS = ["movieId", "status", "omdb_title", "year", "rated", "runtime", "director", "actors", "plot", "imdb_rating"]
movies = pd.read_csv(DATA / "movies.csv", keep_default_na=False)
done = {}
if OUT.exists():
    done = {str(r["movieId"]): r for r in pd.read_csv(OUT, keep_default_na=False, dtype=str).to_dict("records")}


def clean(v):
    return "" if v in (None, "N/A") else str(v)


def lookup(title):
    """Returns a dict of details, {} if OMDb does not know the movie, or None if the daily limit is hit."""
    m = re.match(r"^(.*?)\s*\((\d{4})\)$", title)
    name, year = (m.group(1), m.group(2)) if m else (title, None)
    params = {"apikey": KEY, "t": name, "type": "movie", "plot": "short"}
    if year:
        params["y"] = year
    url = "https://www.omdbapi.com/?" + urllib.parse.urlencode(params)
    for _ in range(3):
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.load(resp)
        except Exception:
            time.sleep(1.5)
            continue
        err = data.get("Error", "")
        if "limit" in err.lower():
            return None
        if "invalid api key" in err.lower():
            sys.exit("OMDb rejected the key. Check that you clicked the activation link in your email.")
        if data.get("Response") == "False":
            return {}
        return {"omdb_title": clean(data.get("Title")), "year": clean(data.get("Year")), "rated": clean(data.get("Rated")),
                "runtime": clean(data.get("Runtime")), "director": clean(data.get("Director")), "actors": clean(data.get("Actors")),
                "plot": clean(data.get("Plot")), "imdb_rating": clean(data.get("imdbRating"))}
    return {}


def save():
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in done.values():
            w.writerow({k: r.get(k, "") for k in FIELDS})


todo = [r for r in movies.itertuples() if str(r.movieId) not in done]
print(f"Looking up details for {len(todo)} movies...")
for n, r in enumerate(todo, 1):
    d = lookup(r.title)
    if d is None:
        print("Daily limit reached. Progress is saved. Run this script again tomorrow to continue.")
        break
    done[str(r.movieId)] = {"movieId": r.movieId, "status": "ok" if d else "missing", **d}
    if n % 25 == 0:
        save(); print(f"  {n}/{len(todo)}")
    time.sleep(0.1)
save()
ok = sum(1 for r in done.values() if r.get("status") == "ok")
print(f"Done for now. {ok} of {len(movies)} movies have details. File: {OUT}")
print("Tip: open data/details.csv and compare omdb_title with your title for a few rows, because OMDb can match a different film with the same name.")
