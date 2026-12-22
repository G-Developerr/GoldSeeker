"""Trains the assistant's topic classifier from `nlu_examples.json` and writes `agent_nlu_model.json`.

Only needed after changing the examples, the cues or `agent_nlu.features`:

    pip install scikit-learn        # not a dependency of the app
    python tools/train_nlu.py       # from backend/

It also prints the accuracy on examples left out of training (5-fold cross-validation).
"""

from __future__ import annotations

import base64
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))

from app.services import agent_nlu as nlu  # noqa: E402


def main() -> None:
    data = json.loads((HERE / "nlu_examples.json").read_text(encoding="utf-8"))
    coins = [nlu.Coin(*c) for c in data["coins"]]
    y = np.array([i for i, _ in data["examples"]])
    rows = [nlu.question_features(q, coins) for _, q in data["examples"]]
    seen = Counter(k for r in rows for k in r)
    rows = [{k: v for k, v in r.items() if seen[k] > 1} for r in rows]
    vec = DictVectorizer()
    x = vec.fit_transform(rows)

    hits = []
    for train, test in StratifiedKFold(5, shuffle=True, random_state=1).split(x, y):
        m = LogisticRegression(C=3, max_iter=200).fit(x[train], y[train])
        hits.append((m.predict(x[test]) == y[test]).mean())
    print(f"{len(y)} examples, {x.shape[1]} features, cross-validated accuracy {np.mean(hits):.1%}")

    m = LogisticRegression(C=3, max_iter=300).fit(x, y)
    scale = float(np.abs(m.coef_).max() / 127)
    weights = np.round(m.coef_.T / scale).astype(np.int8)
    used = np.abs(weights).max(axis=1) > 0
    out = {
        "intents": [str(c) for c in m.classes_],
        "features": [str(n) for n, u in zip(vec.get_feature_names_out(), used, strict=True) if u],
        "weights": base64.b64encode(weights[used].tobytes()).decode(),
        "scale": round(scale, 8),
        "bias": [round(float(b), 4) for b in m.intercept_],
    }
    nlu.MODEL_FILE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {nlu.MODEL_FILE.name}: {nlu.MODEL_FILE.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
