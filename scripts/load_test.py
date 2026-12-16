import argparse
import csv
import json
import platform
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def percentile(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int((len(ordered) - 1) * p))]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000/predict")
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 4, 16])
    parser.add_argument("--output", default="reports/hw4_load.json")
    args = parser.parse_args()
    if args.requests < 1 or any(n < 1 for n in args.concurrency):
        parser.error("requests and concurrency must be positive")
    with (ROOT / "data/processed/pairs.csv").open() as f:
        row = next(csv.DictReader(f))
    with (ROOT / "data/llm_features.jsonl").open() as f:
        features = next(
            json.loads(line)["features"]
            for line in f
            if json.loads(line)["pair_id"] == row["pair_id"]
        )
    data = {"provider": row["provider"], "consumer": row["consumer"], "semantic_features": features}
    for key, col in [
        ("diff", "diff_path"),
        ("provider_old", "provider_old_path"),
        ("provider_new", "provider_new_path"),
        ("consumer_code", "consumer_code_path"),
    ]:
        data[key] = (ROOT / row[col]).read_text()
    payload = json.dumps(data).encode()

    def send(_):
        start = time.perf_counter()
        try:
            request = Request(args.url, data=payload, headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=30) as response:
                result = json.load(response)
                ok = response.status == 200 and result.get("status") == "ok"
        except (HTTPError, URLError, TimeoutError, ValueError, OSError):
            ok = False
        return (time.perf_counter() - start) * 1000, ok

    for _ in range(10):
        if not send(0)[1]:
            raise SystemExit("Warm-up failed")
    results = []
    for workers in args.concurrency:
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            responses = list(pool.map(send, range(args.requests)))
        elapsed = time.perf_counter() - start
        latencies = [latency for latency, ok in responses if ok]
        results.append(
            {
                "concurrency": workers,
                "requests": args.requests,
                "success": len(latencies),
                "errors": args.requests - len(latencies),
                "seconds": round(elapsed, 3),
                "rps": round(len(latencies) / elapsed, 2),
                "p50_ms": round(statistics.median(latencies), 2) if latencies else None,
                "p95_ms": round(percentile(latencies, 0.95), 2) if latencies else None,
                "p99_ms": round(percentile(latencies, 0.99), 2) if latencies else None,
            }
        )
    report = {
        "platform": platform.platform(),
        "python_client": platform.python_version(),
        "pair_id": row["pair_id"],
        "payload_bytes": len(payload),
        "warmup_requests": 10,
        "results": results,
    }
    (ROOT / args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
