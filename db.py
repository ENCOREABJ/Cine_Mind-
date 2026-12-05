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
        if has_view:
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
