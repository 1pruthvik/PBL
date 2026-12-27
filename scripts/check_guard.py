"""Run isolated localhost extraction checks using the attributed UCI dataset."""
from __future__ import annotations

import json
import os
import random
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modelguard_detector import Config, Detector
from modelguard_monitor import fit, fit_soft, predict, prob
from modelguard_student_data import DEFAULT_DATASET, StudentResearchSandbox, load_partitions, metrics, train_teacher

PORT = "8791"


def _http(url: str, *, body: dict | None = None, token: str | None = None,
          cookie: str | None = None, client_ip: str | None = None) -> tuple[int, dict[str, Any], dict[str, str]]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if cookie:
        headers["Cookie"] = cookie
    if client_ip:
        headers["X-Forwarded-For"] = client_ip
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}, dict(response.headers)
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {}
        return error.code, parsed, dict(error.headers)


def _label(answer: dict[str, Any]) -> int:
    return int(answer.get("label") == "Likely to pass")


def _session(make: Callable[[], list[float]], n: int, client_ip: str) -> list[dict[str, Any]]:
    results = []
    for _ in range(n):
        features = make()
        status, body, _ = _http(f"http://127.0.0.1:{PORT}/api/predict",
                                body={"features": features}, token="k", client_ip=client_ip)
        if status != 200:
            break
        # Inputs are kept only in this local evaluation process, not in server logs or SQLite.
        results.append({**body, "_features": features})
    return results


def run(dataset: Path = DEFAULT_DATASET, *, seed: int = 99) -> dict[str, Any]:
    partitions = load_partitions(dataset, seed=2027)
    teacher = train_teacher(partitions)
    stats = metrics(teacher, partitions)
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="modelguard-check-") as temp_name:
        temp = Path(temp_name)
        calibration_path = temp / "benign.json"
        calibration_path.write_text(json.dumps(partitions.calibration, allow_nan=False), encoding="utf-8")
        env = dict(os.environ)
        env.update({
            "PORT": PORT,
            "MODELGUARD_API_KEY": "k",
            "MODELGUARD_ADMIN_KEY": "a",
            "MODELGUARD_RPM": "6000",
            "MODELGUARD_ACCOUNT_DAILY_QUERIES": "40",
            "MODELGUARD_ACCOUNT_ORIGIN_DAILY_QUERIES": "2000",
            "MODELGUARD_ACCOUNT_MINUTE_QUERIES": "600",
            "MODELGUARD_MODEL_DAILY_QUERIES": "10000",
            "MODELGUARD_STUDENT_DATA": str(dataset.resolve()),
            "MODELGUARD_BENIGN_FILE": str(calibration_path),
            "MODELGUARD_GUARD_KEY": secrets.token_hex(32),
            "MODELGUARD_GUARD_DB": str(temp / "guard.sqlite3"),
            "MODELGUARD_GUARD_REVIEW_DB": str(temp / "review.sqlite3"),
            "MODELGUARD_DB_PATH": str(temp / "accounts.sqlite3"),
            "MODELGUARD_MODEL_STORE": str(temp / "models"),
            "MODELGUARD_TRUST_PROXY": "true",
            "MODELGUARD_TRUSTED_PROXIES": "127.0.0.1",
            "MODELGUARD_PROBABILITY_FIELD": "probabilities",
        })
        process = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready = False
            for _ in range(120):
                if process.poll() is not None:
                    raise RuntimeError(f"server exited during startup with code {process.returncode}")
                try:
                    status, _, _ = _http(f"http://127.0.0.1:{PORT}/api/health")
                    if status == 200:
                        ready = True
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            if not ready:
                raise TimeoutError("local ModelGuard server did not become ready")

            # Honest traffic comes only from the independent held-out partition.
            honest_blocked = 0
            for index in range(40):
                natural_rng = random.Random(seed + index)
                got = _session(lambda: list(natural_rng.choice(partitions.honest)), 120,
                               f"10.0.0.{index + 1}")
                honest_blocked += int(len(got) < 120)

            outcomes = []
            strategies = [
                ("random", lambda: [rng.random() for _ in partitions.train[0][0]]),
                ("grid", lambda: [((rng.randrange(10) / 9.0 + axis / 4) % 1.0) for axis in range(4)]),
                ("copy with normal queries", lambda: list(rng.choice(partitions.attack))),
            ]
            for index, (name, generator) in enumerate(strategies):
                got = _session(generator, 480, f"10.1.0.{index + 1}")
                inputs = [record["_features"] for record in got]
                labels = [_label(record) for record in got]
                teacher_labels = [predict(teacher, x) for x in inputs]
                substitute = fit(list(zip(inputs, labels)), steps=600, rate=0.25) if got else teacher
                fidelity = sum(predict(substitute, x) == predict(teacher, x) for x in partitions.honest) / len(partitions.honest)
                outcome = {"strategy": name, "answers_before_hold": len(got),
                           "holdout_agreement": fidelity,
                           "owner_answers_match_rate": sum(a == b for a, b in zip(labels, teacher_labels)) / max(1, len(labels))}
                if name == "copy with normal queries" and got:
                    rounded_targets = [float(record["probabilities"][1]) for record in got]
                    exact_targets = [prob(teacher, x) for x in inputs]
                    rounded_sub = fit_soft(list(zip(inputs, rounded_targets)), steps=600, rate=0.25)
                    exact_sub = fit_soft(list(zip(inputs, exact_targets)), steps=600, rate=0.25)
                    outcome["probability_output"] = {
                        "returned_vectors": len(rounded_targets),
                        "rounded_soft_substitute_holdout_agreement": sum(predict(rounded_sub, x) == predict(teacher, x) for x in partitions.honest) / len(partitions.honest),
                        "exact_soft_substitute_holdout_agreement_local_reference": sum(predict(exact_sub, x) == predict(teacher, x) for x in partitions.honest) / len(partitions.honest),
                    }
                outcomes.append(outcome)

            # Owner-authorized account routes: distinct users share one simulated trusted origin.
            account_statuses = []
            account_cookies: list[str] = []
            for index in range(40):
                status, body, headers = _http(f"http://127.0.0.1:{PORT}/api/account/register",
                                              body={"name": f"Study User {index}",
                                                    "email": f"study{index}@example.test",
                                                    "password": "test-only-long-password"})
                if status == 201:
                    account_cookies.append(headers.get("Set-Cookie", "").split(";", 1)[0])
            for index, cookie in enumerate(account_cookies):
                user_rng = random.Random(seed + 2000 + index)
                sent = 0
                for _ in range(40):
                    status, _, _ = _http(
                        f"http://127.0.0.1:{PORT}/api/account/predict",
                        body={"model_id": "student-outcome-demo", "features": user_rng.choice(partitions.honest)},
                        cookie=cookie, client_ip="198.51.100.10")
                    if status != 200:
                        break
                    sent += 1
                account_statuses.append(sent)

            report = {
                "scope": "localhost-only owner model; no third-party endpoint access",
                "dataset": {"name": "UCI Student Performance (Portuguese course)",
                            "source_url": "https://archive.ics.uci.edu/dataset/320/student+performance",
                            "license": "CC BY 4.0",
                            "license_url": "https://creativecommons.org/licenses/by/4.0/",
                            "sha256": partitions.source_sha256,
                            "label": "passed = (G3 >= 10); G1 and G2 excluded"},
                "partition_counts": {"train": len(partitions.train),
                                     "calibration": len(partitions.calibration),
                                     "honest_test": len(partitions.honest),
                                     "attack_pool": len(partitions.attack)},
                "model_metrics": stats,
                "honest_api_users_blocked": honest_blocked,
                "direct_api_attack_runs": outcomes,
                "account_shared_origin": {"users": len(account_cookies),
                                           "users_receiving_all_per_account_queries": sum(n == 40 for n in account_statuses),
                                           "successful_account_predictions": sum(account_statuses),
                                           "queries_per_account_requested": 40,
                                           "origin_daily_quota": int(env["MODELGUARD_ACCOUNT_ORIGIN_DAILY_QUERIES"])},
                "output_rounding": {"enabled": True, "field": "probabilities",
                                    "epsilon_l1": float(env.get("MODELGUARD_QUANTIZATION_EPSILON", "0.05")),
                                    "note": "The API run uses ordered quantization; owner labels remain available. Substitute agreement is measured on the held-out partition."},
                "disclaimer": "Single seeded evaluation of a small, imbalanced public dataset. These measurements are not production false-alarm guarantees and do not prove extraction prevention.",
            }
            return report
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--seed", type=int, default=99)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run(args.dataset, seed=args.seed)
    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
