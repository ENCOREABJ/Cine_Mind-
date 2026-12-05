"""SQLite storage for CineMind (replaces reading data/*.csv at runtime).

    python create_database.py        # (re)build data/cinemind.db from the CSV files
The app also builds the database automatically on first start if it is missing.
"""
import os
import sqlite3
from pathlib import Path

import pandas as pd

BASE = Path(__file__).parent
DATA_DIR = BASE / "data"
DB_PATH = Path(os.environ.get("CINEMIND_DB", DATA_DIR / "cinemind.db"))
SCHEMA = BASE / "schema.sql"


def connect(path=DB_PATH):
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA foreign_keys = ON")
    return con


def build_database(path=DB_PATH, movies_csv=DATA_DIR / "movies.csv", ratings_csv=DATA_DIR / "ratings.csv"):
    """Create the schema and load the CSV files into it. Replaces any existing database file."""
    movies = pd.read_csv(movies_csv, keep_default_na=False)
    ratings = pd.read_csv(ratings_csv)
    if "poster_path" not in movies:
        movies["poster_path"] = ""
    movies = movies.drop_duplicates("movieId").drop_duplicates("title")
    ratings = ratings.dropna().drop_duplicates(["userId", "movieId"])
    ratings = ratings[ratings["rating"].between(0.5, 5) & ratings["movieId"].isin(movies["movieId"])]

    target = str(path)
    tmp = ":memory:" if target == ":memory:" else target + ".tmp"
    if tmp != ":memory:" and os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))

    with con:
        con.executemany("INSERT INTO movies(movie_id, title, poster_url) VALUES (?,?,?)",
                        [(int(r.movieId), r.title, str(r.poster_path)) for r in movies.itertuples()])
        names = sorted({g for s in movies["genres"] for g in str(s).split("|") if g and g != "(no genres listed)"})
        con.executemany("INSERT INTO genres(name) VALUES (?)", [(n,) for n in names])
        gid = dict(con.execute("SELECT name, genre_id FROM genres"))
        links = []
        for r in movies.itertuples():
            seen = set()
            for pos, g in enumerate(str(r.genres).split("|")):
                if g in gid and g not in seen:
                    seen.add(g); links.append((int(r.movieId), gid[g], pos))
        con.executemany("INSERT INTO movie_genres(movie_id, genre_id, position) VALUES (?,?,?)", links)
        det_csv = Path(movies_csv).parent / "details.csv"
        if det_csv.exists():
            det = pd.read_csv(det_csv, keep_default_na=False, dtype=str)
            det = det[det["movieId"].astype(str).str.isdigit()].drop_duplicates("movieId")
            det = det[det["movieId"].astype(int).isin(movies["movieId"])]
            cols = ["year", "rated", "runtime", "director", "actors", "plot", "imdb_rating"]
            for c in cols:
                if c not in det: det[c] = ""
            con.executemany("INSERT INTO movie_details VALUES (?,?,?,?,?,?,?,?)",
                            [(int(r["movieId"]),) + tuple(str(r[c]) for c in cols) for _, r in det.iterrows()])
        con.executemany("INSERT INTO users(user_id) VALUES (?)", [(int(u),) for u in sorted(ratings["userId"].unique())])
        con.executemany("INSERT INTO ratings(user_id, movie_id, rating) VALUES (?,?,?)",
                        [(int(r.userId), int(r.movieId), float(r.rating)) for r in ratings.itertuples()])
    if tmp == ":memory:":
        return con
    con.close()
    os.replace(tmp, target)          # atomic swap, so a half-built file is never used
    return None


def ensure_database():
    """Return an open connection to a ready database, building it from the CSVs if needed."""
    if DB_PATH.exists():
        con = connect()
        has_view = con.execute("SELECT 1 FROM sqlite_master WHERE name='movie_overview'").fetchone()
        has_details = con.execute("SELECT 1 FROM sqlite_master WHERE name='movie_details'").fetchone()
        stale = False
        if has_details:                # details.csv was added or changed after the database was built
            csv = DATA_DIR / "details.csv"
            filled = con.execute("SELECT COUNT(*) FROM movie_details").fetchone()[0]
            stale = csv.exists() and (filled == 0 or csv.stat().st_mtime > DB_PATH.stat().st_mtime + 1)
        if has_view and has_details and not stale:
            return con
        con.close()                  # an older/flat database from before this schema: rebuild it
    try:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        build_database()
        return connect()
    except OSError:                  # read-only disk: fall back to an in-memory database
        return build_database(path=":memory:")


def load_frames(con=None):
    """The two tables the recommender needs, in the same shape the CSV files had."""
    con = con or ensure_database()
    movies = pd.read_sql_query(
        "SELECT movie_id AS movieId, title, COALESCE(genres, '') AS genres, poster_url AS poster_path "
        "FROM movie_overview ORDER BY movie_id", con)
    ratings = pd.read_sql_query(
        "SELECT user_id AS userId, movie_id AS movieId, rating FROM ratings ORDER BY user_id, movie_id", con)
    return movies, ratings


def load_details(con=None):
    """{movie title: {director, actors, plot, year, rated, runtime, imdb_rating}} for movies that have details."""
    con = con or ensure_database()
    rows = con.execute("SELECT m.title, d.director, d.actors, d.plot, d.year, d.rated, d.runtime, d.imdb_rating "
                       "FROM movie_details d JOIN movies m USING (movie_id)").fetchall()
    keys = ("director", "actors", "plot", "year", "rated", "runtime", "imdb_rating")
    return {r[0]: dict(zip(keys, r[1:])) for r in rows if any(r[1:4])}
