"""Build data/cinemind.db from data/movies.csv and data/ratings.csv.   Usage:  python create_database.py"""
import db

db.build_database()
con = db.connect()
for table in ("movies", "genres", "movie_genres", "movie_details", "users", "ratings"):
    print(f"{table:<13}", con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], "rows")
print("\nSaved to", db.DB_PATH)
