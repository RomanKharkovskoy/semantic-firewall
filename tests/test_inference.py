import sys
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from serve import analyze


@pytest.fixture
def request_data():
    return {
        "provider": "PricingService",
        "consumer": "CheckoutService",
        "diff": "--- old\n+++ new\n-old()\n+new()\n",
        "provider_old": "old()",
        "provider_new": "new()",
        "consumer_code": "use()",
        "semantic_features": {
            "change_kind": "calculation",
            "consumer_usage": "direct",
            "possible_conflict": "yes",
            "context_sufficient": "yes",
            "explanation": "Changed calculation",
        },
    }


def test_prediction_uses_training_features_and_threshold(request_data):
    model = Mock()
    model.predict_proba.return_value = np.array([[0.2, 0.8]])
    result = analyze(request_data, model, 0.75)
    row = model.predict_proba.call_args.args[0].iloc[0].to_dict()
    assert row == {
        "lines_added": 1,
        "lines_deleted": 1,
        "diff_chars": len(request_data["diff"]),
        "change_kind": "calculation",
        "consumer_usage": "direct",
        "possible_conflict": "yes",
        "context_sufficient": "yes",
    }
    assert result["probability"] == 0.8 and result["warning"] is True


def test_insufficient_context_is_not_safe_prediction(request_data):
    request_data["semantic_features"]["context_sufficient"] = "no"
    model = Mock()
    result = analyze(request_data, model, 0.5)
    assert result["status"] == "insufficient_context" and result["warning"] is None
    model.predict_proba.assert_not_called()


def test_bad_features_and_missing_llm_key_are_errors(request_data):
    request_data["semantic_features"]["change_kind"] = []
    with pytest.raises(ValueError):
        analyze(request_data, Mock(), 0.5)
    del request_data["semantic_features"]
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        analyze(request_data, Mock(), 0.5)


def test_llm_path_uses_existing_prompt_and_features(request_data, monkeypatch):
    import serve

    features = request_data.pop("semantic_features")
    extractor = Mock(return_value={"features": features})
    monkeypatch.setattr(serve, "extract_message", extractor)
    model = Mock()
    model.predict_proba.return_value = np.array([[0.8, 0.2]])
    assert analyze(request_data, model, 0.5, "key")["warning"] is False
    assert "old()" in extractor.call_args.args[0]
