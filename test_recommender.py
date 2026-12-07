import unittest
import numpy as np
from recommender import MovieRecommender

class RecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=MovieRecommender()
        cls.title=cls.engine.movies.title.iloc[0]
    def test_default_weights(self):
        e=self.engine
        np.testing.assert_allclose(e._combined_sim(.5),.5*e.content_sim_df+.3*e.genre_sim+.2*e.cf_sim.clip(lower=0))
    def test_continuity(self):
        e=self.engine
        np.testing.assert_allclose(e._combined_sim(.5-1e-8),e._combined_sim(.5+1e-8),atol=1e-6)
    def test_cf_endpoint(self):
        np.testing.assert_allclose(self.engine._combined_sim(1),self.engine.cf_sim.clip(lower=0))
    def test_similar_excludes_seed(self):
        result=self.engine.similar_movies(self.title,5)
        self.assertEqual(len(result),5)
        self.assertNotIn(self.title,result.title.tolist())
    def test_unknown_title(self):
        with self.assertRaises(ValueError):
            self.engine.similar_movies("not a catalogue title")
    def test_personal_excludes_rated(self):
        result=self.engine.recommend_for_ratings({self.title:5},5)
        self.assertNotIn(self.title,result.title.tolist())
    def test_empty_profile(self):
        self.assertTrue(self.engine.recommend_for_ratings({}).empty)
    def test_prompt_returns_catalogue(self):
        result=self.engine.recommend_for_prompt("funny comedy",5)
        self.assertEqual(len(result),5)
        self.assertTrue(set(result.title)<=set(self.engine.movies.title))
    def test_scores_finite(self):
        self.assertTrue(np.isfinite(self.engine.similar_movies(self.title).score).all())

if __name__=="__main__":
    unittest.main()
