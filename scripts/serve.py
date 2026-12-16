import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import joblib
import pandas as pd
from dotenv import load_dotenv
from extract_features import CHOICES, extract_message, make_message_from_content

ROOT = Path(__file__).resolve().parents[1]
MAX_BODY = 1_000_000
COLUMNS = ["lines_added", "lines_deleted", "diff_chars", *CHOICES]


def analyze(data, model, threshold, key=None):
    if not isinstance(data, dict):
        raise ValueError("request must be an object")
    names = ("provider", "consumer", "diff", "provider_old", "provider_new", "consumer_code")
    if any(not isinstance(data.get(name), str) or not data[name].strip() for name in names):
        raise ValueError(
            "provider, consumer, diff, provider_old, provider_new and consumer_code are required strings"
        )
    features = data.get("semantic_features")
    if features is None:
        if not key:
            raise RuntimeError("LLM_API_KEY is not configured")
        message = make_message_from_content(
            data["diff"], data["provider_old"], data["provider_new"], data["consumer_code"]
        )
        features = extract_message(message, key)["features"]
    if (
        not isinstance(features, dict)
        or any(
            not isinstance(features.get(k), str) or features[k] not in choices
            for k, choices in CHOICES.items()
        )
        or not isinstance(features.get("explanation"), str)
    ):
        raise ValueError("invalid semantic_features")
    if features["context_sufficient"] == "no":
        return {
            "provider": data["provider"],
            "consumer": data["consumer"],
            "status": "insufficient_context",
            "probability": None,
            "warning": None,
            "explanation": features["explanation"],
        }
    diff = data["diff"]
    values = {
        "lines_added": sum(
            line.startswith("+") and not line.startswith("+++") for line in diff.splitlines()
        ),
        "lines_deleted": sum(
            line.startswith("-") and not line.startswith("---") for line in diff.splitlines()
        ),
        "diff_chars": len(diff),
        **{k: features[k] for k in CHOICES},
    }
    probability = float(
        model.predict_proba(pd.DataFrame([values], columns=COLUMNS), thread_count=1)[0, 1]
    )
    return {
        "provider": data["provider"],
        "consumer": data["consumer"],
        "status": "ok",
        "probability": probability,
        "threshold": threshold,
        "warning": probability >= threshold,
        "explanation": features["explanation"],
    }


def create_handler(model, threshold, key):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, value):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, {"status": "ok"})
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/predict":
                return self.reply(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY:
                    raise ValueError("invalid Content-Length (maximum 1000000 bytes)")
                data = json.loads(self.rfile.read(length))
                result = analyze(data, model, threshold, key)
            except (ValueError, UnicodeDecodeError) as exc:
                return self.reply(400, {"error": str(exc)})
            except RuntimeError as exc:
                return self.reply(503, {"error": str(exc)})
            self.reply(200, result)

        def log_message(self, format, *args):
            pass

    return Handler


def main():
    load_dotenv(ROOT / ".env")
    path = Path(os.environ.get("MODEL_DIR", ROOT / "artifacts/hw3"))
    model = joblib.load(path / "llm_catboost.joblib")
    threshold = json.loads((path / "metrics.json").read_text())["models"]["llm_catboost"][
        "threshold"
    ]
    server = ThreadingHTTPServer(
        (os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))),
        create_handler(model, threshold, os.environ.get("LLM_API_KEY")),
    )
    print(f"Serving on {server.server_address}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
