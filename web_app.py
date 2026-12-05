"""CineMind Flask web application."""
import json, os, re, time, urllib.parse, urllib.request, urllib.error
from datetime import timedelta
from flask import Flask, jsonify, render_template, request, session
from recommender import MovieRecommender
from ai_layer import parse_preferences
import db
import users

app = Flask(__name__)
app.secret_key = users.secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30), MAX_CONTENT_LENGTH=64 * 1024)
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
            "rated": g("Rated"), "runtime": g("Runtime"), "imdb_rating": g("imdbRating"), "awards": g("Awards"), "imdb_id": g("imdbID"), "metascore": g("Metascore"),
            "critic_ratings": [{"source": str(x.get("Source","")), "value": str(x.get("Value",""))} for x in d.get("Ratings", []) if isinstance(x,dict)]}

@app.get("/api/details")
def details():
    title = request.args.get("title", "")
    if title in DETAILS and ("awards" in DETAILS[title] or title in _NO_DETAILS): return jsonify(DETAILS[title])
    if title in engine.title_to_id and title not in _NO_DETAILS:
        found = _fetch_omdb(title)       # fetched live the first time a movie is opened, then kept in memory
        if found: DETAILS[title] = {**DETAILS.get(title, {}), **found}; return jsonify(DETAILS[title])
        if found == {}: _NO_DETAILS.add(title)
    return jsonify(DETAILS.get(title, {}))


# Watchmode enrichment is optional; never expose the API key to browsers.
_WM_CACHE = {}
_WM_CALLS = []
_WM_LOGOS = {}
def _wm_get(path, params):
    key = os.environ.get("WATCHMODE_API_KEY")
    if not key: raise ValueError("Watchmode not configured")
    now = time.time()
    _WM_CALLS[:] = [t for t in _WM_CALLS if now-t < 86400]
    if len(_WM_CALLS) >= 70: raise ValueError("Daily request budget reached")
    _WM_CALLS.append(now)
    req = urllib.request.Request("https://api.watchmode.com/v1/" + path + "?" + urllib.parse.urlencode(params), headers={"X-API-Key": key})
    with urllib.request.urlopen(req, timeout=6) as response:
        return json.load(response)

@app.get("/api/watchmode")
def watchmode():
    title = request.args.get("title", "")
    if title not in engine.title_to_id: return jsonify(error="movie_not_in_catalog"), 404
    if not os.environ.get("WATCHMODE_API_KEY"): return jsonify(error="watchmode_key_missing"), 503
    now = time.time()
    cached = _WM_CACHE.get(title)
    if cached and now-cached[0] < 7*86400: return jsonify(cached[1])
    if _rate_limited(12, 60, "watchmode"): return jsonify({}), 429
    match = re.match(r"^(.*?)\s*\((\d{4})\)$", title)
    name, year = (match.group(1), int(match.group(2))) if match else (title, None)
    name = re.sub(r"^(.*), (The|A|An)$", r"\2 \1", name)
    try:
        found = _wm_get("autocomplete-search/", {"search_value":name, "search_type":3})
        normalize = lambda x: re.sub(r"[^\w]", "", str(x).casefold())
        candidates = [x for x in found.get("results", []) if x.get("type") == "movie" and normalize(x.get("name")) == normalize(name) and (year is None or str(x.get("year")) == str(year))]
        data = {"error":"movie_not_matched"}
        if candidates:
            ident = int(candidates[0]["id"])
            d = _wm_get(f"title/{ident}/details/", {})
            data = {k:d.get(k) for k in ("trailer","backdrop","poster","plot_overview","runtime_minutes","user_rating")}
            try:
                region = os.environ.get("WATCHMODE_REGION", "IN")
                sources = _wm_get(f"title/{ident}/sources/", {"regions":region})
                data["sources"] = [{k:x.get(k) for k in ("name","type","web_url","region")} for x in sources if isinstance(x,dict) and x.get("region")==region][:20]
                data["region"] = region
                if not _WM_LOGOS:
                    try:
                        for item in _wm_get("sources/", {}):
                            if isinstance(item, dict) and item.get("logo_100px"):
                                _WM_LOGOS[item.get("id")] = item["logo_100px"]
                    except Exception:
                        pass
                for entry, source in zip(data["sources"], [x for x in sources if isinstance(x,dict) and x.get("region")==region][:20]):
                    entry["logo"] = _WM_LOGOS.get(source.get("source_id"), "")
            except Exception:
                pass
        _WM_CACHE[title] = (now,data)
        return jsonify(data)
    except urllib.error.HTTPError as e:
        return jsonify(error="watchmode_http_error", upstream_status=e.code), 503
    except Exception as e:
        return jsonify(error="watchmode_request_failed", kind=type(e).__name__), 503



@app.route("/api/reviews", methods=["GET", "POST"])
def reviews():
    body = request.get_json(silent=True) or {} if request.method == "POST" else {}
    title = body.get("title") if request.method == "POST" else request.args.get("title", "")
    if not isinstance(title, str) or title not in engine.title_to_id:
        return jsonify(error="Unknown movie"), 404
    uid = session.get("uid")
    if request.method == "POST":
        if not uid or not users.get_user(uid): return jsonify(error="Sign in to write a review."), 401
        if _rate_limited(5, 60, "reviews"): return jsonify(error="Please wait before posting again."), 429
        review = body.get("review", "")
        if not isinstance(review, str) or not 5 <= len(review.strip()) <= 500:
            return jsonify(error="Write between 5 and 500 characters."), 400
    con = users.connect()
    try:
        with con:
            con.execute("""CREATE TABLE IF NOT EXISTS movie_reviews (
                user_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                title TEXT NOT NULL, review TEXT NOT NULL, updated_at REAL NOT NULL,
                PRIMARY KEY(user_id,title))""")
            if request.method == "POST":
                con.execute("INSERT INTO movie_reviews VALUES (?,?,?,?) ON CONFLICT(user_id,title) DO UPDATE SET review=excluded.review, updated_at=excluded.updated_at", (uid,title,review.strip(),time.time()))
            rows = con.execute("SELECT a.username,r.review,r.user_id FROM movie_reviews r JOIN accounts a ON a.id=r.user_id WHERE r.title=? ORDER BY r.updated_at DESC LIMIT 5", (title,)).fetchall()
        return jsonify(reviews=[{"username":x[0],"review":x[1],"mine":x[2]==uid} for x in rows])
    finally:
        con.close()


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
def _rate_limited(limit=10, window=60, bucket="ai"):
    """Allow `limit` AI requests per IP per `window` seconds (protects a paid OpenAI key)."""
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
    key = (bucket, ip); now = time.time(); recent = [t for t in _hits.get(key, []) if now - t < window]
    if len(recent) >= limit:
        _hits[key] = recent; return True
    _hits[key] = recent + [now]; return False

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

# ---------------- accounts ----------------
def _clean_state(body):
    """Keep only known movie titles and sane values, so a stored state can never hold junk."""
    known = engine.title_to_id
    out = {}
    for k in ("watched", "wish", "liked", "disliked"):
        v = body.get(k, []); v = v if isinstance(v, list) else []
        out[k] = [t for t in dict.fromkeys(v[:700]) if isinstance(t, str) and t in known]
    mine = body.get("mine", {}); mine = mine if isinstance(mine, dict) else {}
    out["mine"] = {}
    for t, r in list(mine.items())[:700]:
        try: r = float(r)
        except (TypeError, ValueError): continue
        if t in known and 1 <= r <= 5: out["mine"][t] = r
    return out

def _json_only():
    return None if request.is_json else (jsonify(error="Send JSON."), 415)

def _login(uid):
    session.clear(); session["uid"] = uid; session.permanent = True

@app.get("/api/me")
def me():
    row = users.get_user(session.get("uid")) if session.get("uid") else None
    if not row: session.clear(); return jsonify(user=None, persistent=users.is_persistent())
    return jsonify(user=row[1], state=users.get_state(row[0]), persistent=users.is_persistent())

@app.post("/api/register")
def register():
    if (bad := _json_only()): return bad
    if _rate_limited(10, 60, "auth"): return jsonify(error="Too many attempts. Please wait a minute."), 429
    b = request.get_json(silent=True) or {}
    try: uid, name = users.create_user(b.get("username"), b.get("password"))
    except ValueError as e: return jsonify(error=str(e)), 400
    _login(uid); return jsonify(user=name, state=None)

@app.post("/api/login")
def login():
    if (bad := _json_only()): return bad
    if _rate_limited(10, 60, "auth"): return jsonify(error="Too many attempts. Please wait a minute."), 429
    b = request.get_json(silent=True) or {}
    found = users.verify(b.get("username"), b.get("password"))
    if not found:
        locked = isinstance(b.get("username"), str) and users.locked(b["username"])
        return jsonify(error="Too many wrong passwords for this account. Try again in 15 minutes." if locked else "Wrong username or password."), 401
    _login(found[0]); return jsonify(user=found[1], state=users.get_state(found[0]))

@app.post("/api/logout")
def logout():
    session.clear(); return jsonify(ok=True)

@app.put("/api/state")
def put_state():
    if (bad := _json_only()): return bad
    if not session.get("uid"): return jsonify(error="Log in first."), 401
    if _rate_limited(60, 60, "state"): return jsonify(error="Too many requests."), 429
    users.save_state(session["uid"], _clean_state(request.get_json(silent=True) or {}))
    return jsonify(ok=True)

@app.post("/api/account/delete")
def delete_account():
    if (bad := _json_only()): return bad
    uid = session.get("uid")
    if not uid: return jsonify(error="Log in first."), 401
    if not users.check_password(uid, (request.get_json(silent=True) or {}).get("password")): return jsonify(error="Wrong password."), 401
    users.delete_user(uid); session.clear(); return jsonify(ok=True)

if __name__=="__main__":
    app.run(debug=True,port=5000)
