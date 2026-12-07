"""Reproducible offline ranking evaluation; no external API calls."""
import json
import numpy as np
import pandas as pd
from recommender import MovieRecommender

def evaluate(seeds=(42,43,44,45,46), k=10):
    base=MovieRecommender()
    rows=[]
    for seed in seeds:
        rng=np.random.default_rng(seed)
        hold=[]
        for _, group in base.ratings.groupby("userId"):
            if len(group)>1:
                hold.extend(rng.choice(group.index, max(1,int(len(group)*.2)), replace=False))
        train=base.ratings.drop(hold)
        test=base.ratings.loc[hold]
        model=MovieRecommender.__new__(MovieRecommender)
        model.movies,model.ratings=model._clean(base.movies[["movieId","title","genres","poster_path"]],train)
        model._build_models()
        for name,alpha in [("popularity",None),("content",0),("hybrid_025",.25),("default",.5),("hybrid_075",.75),("collaborative",1)]:
            scores=[]; covered=set()
            for uid, group in test.groupby("userId"):
                relevant=set(group.loc[group.rating>=4,"movieId"])
                if not relevant: continue
                seen=train[train.userId==uid]
                if alpha is None:
                    ids=model.movies.loc[~model.movies.movieId.isin(seen.movieId)].sort_values("quality",ascending=False).movieId.head(k).tolist()
                else:
                    profile={model.id_to_title[m]:r for m,r in zip(seen.movieId,seen.rating)}
                    ids=[model.title_to_id[t] for t in model.recommend_for_ratings(profile,k,alpha).title]
                hits=np.array([int(i in relevant) for i in ids])
                dcg=sum(h/np.log2(j+2) for j,h in enumerate(hits))
                ideal=sum(1/np.log2(j+2) for j in range(min(k,len(relevant))))
                scores.append([hits.sum()/k,hits.sum()/len(relevant),float(hits.any()),dcg/ideal])
                covered.update(ids)
            if scores:
                p,r,h,d=np.mean(scores,axis=0)
                rows.append(dict(seed=seed,model=name,precision=float(p),recall=float(r),hit_rate=float(h),ndcg=float(d),coverage=len(covered)/len(model.movies),users=len(scores)))
    return rows

if __name__=="__main__":
    rows=evaluate()
    print(json.dumps(rows,indent=2))
