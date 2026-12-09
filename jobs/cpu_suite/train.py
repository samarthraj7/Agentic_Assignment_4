"""Deterministic, dependency-free CPU evaluation workloads.

These small algorithmic benchmarks exercise different objective shapes without network access. They are
explicitly synthetic and are not presented as replacements for named public datasets.
"""
from __future__ import annotations

import json
import math
import os
import random


params = json.loads(os.environ.get("PARAMS", "{}"))
workload = str(params.get("workload", "tabular"))
rng = random.Random(int(params.get("seed", 0)))


def metric(step: int, **values: float) -> None:
    clean = {name: round(float(value), 6) for name, value in values.items()}
    print("METRIC " + json.dumps({"step": step, **clean}), flush=True)


def sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, value))))


def binary_sgd(rows: list[tuple[list[float], int]], lr: float, l2: float, epochs: int) -> tuple[float, float]:
    weights = [0.0] * len(rows[0][0])
    loss = accuracy = 0.0
    for epoch in range(1, epochs + 1):
        for features, label in rows:
            probability = sigmoid(sum(w * x for w, x in zip(weights, features, strict=True)))
            error = probability - label
            for index, value in enumerate(features):
                weights[index] -= lr * (error * value + l2 * weights[index])
        probabilities = [sigmoid(sum(w * x for w, x in zip(weights, features, strict=True)))
                         for features, _ in rows]
        loss = -sum(label * math.log(max(p, 1e-9)) + (1 - label) * math.log(max(1 - p, 1e-9))
                    for p, (_, label) in zip(probabilities, rows, strict=True)) / len(rows)
        accuracy = sum((p >= 0.5) == bool(label)
                       for p, (_, label) in zip(probabilities, rows, strict=True)) / len(rows)
        metric(epoch, loss=loss, accuracy=accuracy)
    return loss, accuracy


def tabular() -> tuple[float, float]:
    rows = []
    for _ in range(360):
        features = [rng.uniform(-1, 1) for _ in range(6)] + [1.0]
        score = 1.8 * features[0] - 1.2 * features[1] + 0.8 * features[2] + 0.4 * features[3]
        rows.append((features, int(score + rng.uniform(-0.35, 0.35) > 0)))
    return binary_sgd(rows, float(params.get("lr", 0.05)), float(params.get("l2", 0.001)),
                      int(params.get("epochs", 4)))


def image_patterns() -> tuple[float, float]:
    rows = []
    noise = float(params.get("noise", 0.15))
    for sample in range(320):
        label = sample % 2
        pixels = []
        for row in range(8):
            for column in range(8):
                on_pattern = (column in (3, 4)) if label else (row in (3, 4))
                pixels.append((1.0 if on_pattern else 0.0) + rng.uniform(-noise, noise))
        rows.append((pixels + [1.0], label))
    return binary_sgd(rows, float(params.get("lr", 0.02)), float(params.get("l2", 0.0005)),
                      int(params.get("epochs", 3)))


def sentiment() -> tuple[float, float]:
    positive = ["good fast clear", "safe reliable useful", "great simple accurate", "good stable result"]
    negative = ["bad slow confusing", "unsafe broken noisy", "poor complex wrong", "bad unstable result"]
    examples = [(text.split(), 1) for text in positive] + [(text.split(), 0) for text in negative]
    alpha = float(params.get("alpha", 1.0))
    counts = [{}, {}]
    totals = [0, 0]
    vocabulary = sorted({word for words, _ in examples for word in words})
    for words, label in examples:
        for word in words:
            counts[label][word] = counts[label].get(word, 0) + 1
            totals[label] += 1
    probes = [("good useful stable".split(), 1), ("great safe clear".split(), 1),
              ("bad broken slow".split(), 0), ("unsafe confusing wrong".split(), 0)]
    correct = 0
    loss = 0.0
    for words, label in probes:
        scores = []
        for candidate in (0, 1):
            score = math.log(0.5)
            denominator = totals[candidate] + alpha * len(vocabulary)
            for word in words:
                score += math.log((counts[candidate].get(word, 0) + alpha) / denominator)
            scores.append(score)
        probability = sigmoid(scores[1] - scores[0])
        correct += int((probability >= 0.5) == bool(label))
        loss -= math.log(max(probability if label else 1 - probability, 1e-9))
    accuracy = correct / len(probes)
    loss /= len(probes)
    metric(1, loss=loss, accuracy=accuracy)
    return loss, accuracy


def time_series() -> tuple[float, float]:
    alpha = float(params.get("alpha", 0.4))
    horizon = int(params.get("horizon", 12))
    series = [0.03 * step + math.sin(step / 4) + rng.uniform(-0.03, 0.03) for step in range(180)]
    split = len(series) - horizon
    level = series[0]
    for value in series[1:split]:
        level = alpha * value + (1 - alpha) * level
    predictions = []
    for value in series[split:]:
        predictions.append(level)
        level = alpha * value + (1 - alpha) * level
    mae = sum(abs(predicted - actual) for predicted, actual in zip(predictions, series[split:], strict=True)) / horizon
    metric(1, mae=mae, loss=mae)
    return mae, max(0.0, 1.0 - mae)


if workload == "tabular":
    final_loss, final_score = tabular()
elif workload == "image_patterns":
    final_loss, final_score = image_patterns()
elif workload == "sentiment":
    final_loss, final_score = sentiment()
elif workload == "time_series":
    final_loss, final_score = time_series()
else:
    raise ValueError(f"unknown workload: {workload}")

with open(os.path.join(os.environ.get("OUT_DIR", "."), "result.json"), "w", encoding="utf-8") as handle:
    json.dump({"workload": workload, "final_loss": final_loss, "final_score": final_score}, handle)
