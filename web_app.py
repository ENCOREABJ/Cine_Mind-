"""CineMind Flask web application."""
import json, os, re, time, urllib.parse, urllib.request
from flask import Flask, jsonify, render_template, request
from recommender import MovieRecommender
from ai_layer import parse_preferences
import db

app = Flask(__name__)
engine = MovieRecommender()
DETAILS = db.load_details()      # director, cast and plot per title (empty until details.csv exists)

@app.get("/")
def home():
    movies = engine.movies.fillna({"avg_rating": 0, "num_ratings": 0}).sort_values("title")
    return render_template("index.html", movies=movies.rename(columns={"num_ratings":"n"})[["title","genres","n","avg_rating","poster_path"]].fillna({"n":0,"poster_path":""}).to_dict("records"))

_NO_DETAILS = set()      # titles OMDb does not know (so we do not ask again until restart)

def _fetch_omdb(title):
    """Ask OMDb for one movie's details. Needs the OMDB_API_KEY environment variable (set it on Render)."""
    key = os.environ.get("OMDB_API_KEY")
    if not key: return None
    m = re.match(r"^(.*?)\s*\((\d{4})\)$", title)
    params = {"apikey": key, "t": m.group(1) if m else title, "type": "movie", "plot": "short"}
    if m: params["y"] = m.group(2)
    try:
        with urllib.request.urlopen("https://www.omdbapi.com/?" + urllib.parse.urlencode(params), timeout=6) as r:
            d = json.load(r)
    except Exception:
        return None                      # network problem: try again next time
    if d.get("Response") == "False":
        if "limit" in str(d.get("Error", "")).lower(): return None
        return {}
    g = lambda k: "" if d.get(k) in (None, "N/A") else str(d[k])
    return {"director": g("Director"), "actors": g("Actors"), "plot": g("Plot"), "year": g("Year"),
            "rated": g("Rated"), "runtime": g("Runtime"), "imdb_rating": g("imdbRating")}

@app.get("/api/details")
def details():
    title = request.args.get("title", "")
    if title in DETAILS: return jsonify(DETAILS[title])
    if title in engine.title_to_id and title not in _NO_DETAILS:
        found = _fetch_omdb(title)       # fetched live the first time a movie is opened, then kept in memory
        if found: DETAILS[title] = found; return jsonify(found)
        if found == {}: _NO_DETAILS.add(title)
    return jsonify({})

@app.get("/api/similar")
def similar():
    title=request.args.get("title","")
    if title not in engine.title_to_id: return jsonify(results=[])
    try: n=min(max(int(request.args.get("n",12)),1),20)
    except ValueError: n=12
    df=engine.similar_movies(title,n=n).fillna(0)
    return jsonify(results=df.to_dict("records"))

@app.post("/api/recommend")
def recommend():
    body=request.get_json(silent=True) or {}
    raw=body.get("ratings") or {}
    if not isinstance(raw,dict): return jsonify(results=[],error="ratings must be an object of title: number."),400
    ratings={}
    for title,r in raw.items():
        try: v=float(r)
        except (TypeError,ValueError): return jsonify(results=[],error="Ratings must be numbers."),400
        if not 0.5<=v<=5: return jsonify(results=[],error="Ratings must be between 0.5 and 5."),400
        ratings[str(title)]=v
    try:
        n=min(max(int(body.get("n",6)),1),20)
        alpha=float(body.get("alpha",0.5)); alpha=min(max(alpha,0.0),1.0) if alpha==alpha else 0.5
    except (TypeError,ValueError): return jsonify(results=[],error="n and alpha must be numbers."),400
    exclude=body.get("exclude") or []
    exclude={str(x) for x in exclude[:700]} if isinstance(exclude,list) else set()   # e.g. movies the visitor already watched
    if not ratings: return jsonify(results=[])
    df=engine.recommend_for_ratings(ratings,n=min(n+len(exclude),len(engine.title_to_id)),alpha=alpha).fillna(0)
    df=df[~df["title"].isin(exclude)].head(n).copy()
    top=float(df["score"].max()) if len(df) else 1.0
    df["match"]=(df["score"].clip(lower=0)/top).round(3) if top else 0
    return jsonify(results=df.to_dict("records"))

_hits = {}
def _rate_limited(limit=10, window=60):
    """Allow `limit` AI requests per IP per `window` seconds (protects a paid OpenAI key)."""
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
    now = time.time(); recent = [t for t in _hits.get(ip, []) if now - t < window]
    if len(recent) >= limit:
        _hits[ip] = recent; return True
    _hits[ip] = recent + [now]; return False

@app.post("/api/ai-recommend")
def ai_recommend():
    body=request.get_json(silent=True) or {}
    if _rate_limited(): return jsonify(results=[],error="Too many requests. Please wait a minute."),429
    prompt=str(body.get("prompt","")).strip()[:300]
    if not prompt: return jsonify(results=[],error="Enter what you want to watch."),400
    n=min(max(int(body.get("n",10)),1),20)
    parsed,source=parse_preferences(prompt,list(engine.title_to_id.keys()))
    df=engine.recommend_for_prompt(prompt,n=n,parsed=parsed).fillna(0)
    top=float(df["score"].max()) if len(df) else 1.0
    if top:
        df["match"]=(df["score"].clip(lower=0)/top).round(3)
    return jsonify(results=df.to_dict("records"),preferences=parsed,source=source)

if __name__=="__main__":
    app.run(debug=True,port=5000)
