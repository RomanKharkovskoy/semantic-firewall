import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    precision_score,
    recall_score,
    roc_curve,
)
from sklearn.model_selection import GridSearchCV, StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 0.125
CAT = ["change_kind", "consumer_usage", "possible_conflict", "context_sufficient"]
NUM = ["lines_added", "lines_deleted", "diff_chars"]


def validate_splits(frame):
    if (frame.groupby("family_id")["split"].nunique() > 1).any():
        raise ValueError("family crosses splits")


def choose_threshold(y, scores, limit):
    fpr, tpr, thresholds = roc_curve(y, scores, drop_intermediate=False)
    allowed = np.flatnonzero(fpr <= limit + 1e-12)
    best = allowed[np.argmax(tpr[allowed])]
    return float(thresholds[best]) if np.isfinite(thresholds[best]) else 1.0000001


def score(y, probability, threshold):
    prediction = probability >= threshold
    tn, fp, fn, tp = confusion_matrix(y, prediction, labels=[0, 1]).ravel()
    return {
        "recall": float(recall_score(y, prediction, zero_division=0)),
        "precision": float(precision_score(y, prediction, zero_division=0)),
        "fpr": float(fp / (fp + tn)),
        "average_precision": float(average_precision_score(y, probability)),
        "tn": int(tn),
        "fp": int(fp),
        "fn": int(fn),
        "tp": int(tp),
    }


def main():
    df = pd.read_csv(ROOT / "data/processed/pairs.csv")
    validate_splits(df)
    with (ROOT / "data/llm_features.jsonl").open(encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    cache = {item["pair_id"]: item for item in items}
    if len(cache) != len(items):
        raise ValueError("duplicate pair_id in LLM features")
    records = []
    for pair in df.pair_id:
        rec = cache[pair]
        if rec["pair_id"] != pair:
            raise ValueError(f"feature mismatch: {pair}")
        records.append(rec["features"])
    features = pd.DataFrame(records)
    df = pd.concat([df, features], axis=1)
    df["diff_text"] = df.diff_path.map(lambda p: (ROOT / p).read_text())
    train = df[df.split == "train"].copy()
    val = df[df.split == "validation"].copy()
    test = df[df.split == "test"].copy()
    cv = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=42)
    folds = list(cv.split(train, train.label, train.family_id))
    pipeline = Pipeline(
        [
            (
                "features",
                ColumnTransformer(
                    [
                        (
                            "diff",
                            TfidfVectorizer(token_pattern=r"(?u)\b\w+\b", ngram_range=(1, 2)),
                            "diff_text",
                        ),
                        ("consumer", OneHotEncoder(handle_unknown="ignore"), ["consumer"]),
                    ]
                ),
            ),
            ("model", LogisticRegression(max_iter=2000, random_state=42)),
        ]
    )
    base = GridSearchCV(
        pipeline,
        {"model__C": [0.1, 1, 10], "model__class_weight": [None, "balanced"]},
        cv=folds,
        scoring="average_precision",
        n_jobs=1,
        refit=True,
    )
    base.fit(train, train.label)
    models = {"baseline": base.best_estimator_}
    choices = {}
    for name, cols in [("static", NUM), ("llm_catboost", NUM + CAT)]:
        x = train[cols]
        best = None
        for depth in (2, 4, 6):
            scores = []
            for a, b in folds:
                model = CatBoostClassifier(
                    iterations=250,
                    depth=depth,
                    learning_rate=0.05,
                    loss_function="Logloss",
                    verbose=False,
                    random_seed=42,
                    thread_count=2,
                    allow_writing_files=False,
                )
                model.fit(
                    x.iloc[a],
                    train.label.iloc[a],
                    cat_features=CAT if name == "llm_catboost" else [],
                )
                scores.append(
                    average_precision_score(
                        train.label.iloc[b], model.predict_proba(x.iloc[b])[:, 1]
                    )
                )
            mean = float(np.mean(scores))
            if best is None or mean > best[0]:
                best = (mean, depth)
        model = CatBoostClassifier(
            iterations=250,
            depth=best[1],
            learning_rate=0.05,
            loss_function="Logloss",
            verbose=False,
            random_seed=42,
            thread_count=2,
            allow_writing_files=False,
        )
        model.fit(x, train.label, cat_features=CAT if name == "llm_catboost" else [])
        models[name] = model
        choices[name] = {"depth": best[1], "cv_average_precision": best[0]}
    output = ROOT / "artifacts/hw3"
    output.mkdir(parents=True, exist_ok=True)
    results = {
        "fpr_limit": LIMIT,
        "baseline_parameters": base.best_params_,
        "baseline_cv_average_precision": float(base.best_score_),
        "selection": choices,
        "models": {},
    }
    predictions = test[["pair_id", "scenario_id", "family_id", "consumer", "label"]].copy()
    for name, model in models.items():
        cols = NUM if name == "static" else NUM + CAT

        val_p = model.predict_proba(val if name == "baseline" else val[cols])[:, 1]
        threshold = choose_threshold(val.label, val_p, LIMIT)
        test_p = model.predict_proba(test if name == "baseline" else test[cols])[:, 1]
        results["models"][name] = {
            "threshold": threshold,
            "validation": score(val.label, val_p, threshold),
            "test": score(test.label, test_p, threshold),
        }
        predictions[name + "_probability"] = test_p
        predictions[name + "_prediction"] = (test_p >= threshold).astype(int)
        joblib.dump(model, output / f"{name}.joblib")
    results["always_breaking"] = {"test": score(test.label, np.ones(len(test)), 0.5)}
    results["feature_importance"] = dict(
        zip(NUM + CAT, [float(v) for v in models["llm_catboost"].feature_importances_], strict=True)
    )
    predictions.to_csv(output / "test_predictions.csv", index=False)
    (output / "metrics.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
