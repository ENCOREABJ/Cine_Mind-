-- CineMind database schema (SQLite; plain SQL, easy to port to PostgreSQL/MySQL)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS movies (
    movie_id    INTEGER PRIMARY KEY,
    title       TEXT    NOT NULL UNIQUE,
    poster_url  TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS genres (
    genre_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE
);

-- many-to-many: a movie has several genres; `position` keeps their original order
CREATE TABLE IF NOT EXISTS movie_genres (
    movie_id    INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    genre_id    INTEGER NOT NULL REFERENCES genres(genre_id) ON DELETE CASCADE,
    position    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (movie_id, genre_id)
);

-- extra facts about a movie (filled from data/details.csv, which fetch_details_omdb.py creates)
CREATE TABLE IF NOT EXISTS movie_details (
    movie_id    INTEGER PRIMARY KEY REFERENCES movies(movie_id) ON DELETE CASCADE,
    year        TEXT    NOT NULL DEFAULT '',
    rated       TEXT    NOT NULL DEFAULT '',
    runtime     TEXT    NOT NULL DEFAULT '',
    director    TEXT    NOT NULL DEFAULT '',
    actors      TEXT    NOT NULL DEFAULT '',
    plot        TEXT    NOT NULL DEFAULT '',
    imdb_rating TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS ratings (
    user_id     INTEGER NOT NULL REFERENCES users(user_id)   ON DELETE CASCADE,
    movie_id    INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    rating      REAL    NOT NULL CHECK (rating BETWEEN 0.5 AND 5),
    PRIMARY KEY (user_id, movie_id)
);

CREATE INDEX IF NOT EXISTS idx_ratings_movie ON ratings(movie_id);
CREATE INDEX IF NOT EXISTS idx_mg_genre      ON movie_genres(genre_id);

-- handy view: one row per movie with its genres as "A|B|C" and rating stats
CREATE VIEW IF NOT EXISTS movie_overview AS
SELECT m.movie_id, m.title, m.poster_url,
       (SELECT GROUP_CONCAT(name, '|') FROM (
            SELECT g.name FROM movie_genres mg JOIN genres g USING (genre_id)
            WHERE mg.movie_id = m.movie_id ORDER BY mg.position)) AS genres,
       ROUND(AVG(r.rating), 2) AS avg_rating,
       COUNT(r.rating)         AS num_ratings
FROM movies m LEFT JOIN ratings r USING (movie_id)
GROUP BY m.movie_id;
