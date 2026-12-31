"""Generate anonymized forward/reverse changes from a full upstream Git clone."""

import argparse
import json
import random
import subprocess
from pathlib import Path

# Each merge isolates one behavioral change. Restrict to production paths.
CASES = [
    (
        "74798873",
        "pkg/autoscaler/algorithm/revision.go",
        "A valid large limit overflows before clamping and suppresses scale-up.",
    ),
    (
        "a8e9b4fe",
        "pkg/autoscaler/algorithm/recommendation.go",
        "A missing configured metric now permits downscale on partial input.",
    ),
    (
        "6fb35c81",
        "python/kthena/runtime/tensorrtllm_kv_events.py",
        "A malformed envelope or data field aborts processing subsequent valid events.",
    ),
    (
        "4ec886d9",
        "charts/kthena/charts/networking/templates/kthena-router",
        "Disabling the router still renders its Deployment or supporting resources.",
    ),
    (
        "09aec0f1",
        "pkg/model-serving-controller/controller/model_serving_controller.go",
        "Controller construction mutates the shared client-go scheme for event recording.",
    ),
]


def generate(clone, out, seed):
    samples = []
    for commit, path, reason in CASES:
        for reverse in (False, True):
            revisions = [commit + "^1", commit]
            if reverse:
                revisions.reverse()
            patch = subprocess.check_output(
                [
                    "git",
                    "-C",
                    clone,
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-color",
                    "-U15",
                    *revisions,
                    "--",
                    path,
                ],
                text=True,
            )
            if not patch:
                raise SystemExit(f"Missing case: {commit} {path}")
            samples.append(
                (patch, {"merge": commit, "regression": reverse, "target": reason})
            )
    random.Random(seed).shuffle(samples)
    inputs = out / "inputs"
    inputs.mkdir(parents=True, exist_ok=False)
    answers = {}
    for i, (patch, answer) in enumerate(samples):
        name = f"{i:02d}.diff"
        (inputs / name).write_text(patch)
        answers[name] = answer
    with (out / "answers.json").open("x") as f:
        json.dump(answers, f, indent=2)


def score(key, judgments):
    if key.keys() != judgments.keys():
        raise SystemExit("Judge every case exactly once.")
    tp = fp = fn = 0
    for name, answer in key.items():
        found = judgments[name]
        if type(found) is not bool:
            raise SystemExit("Use JSON booleans for the target finding.")
        expected = answer["regression"]
        tp += found and expected
        fp += found and not expected
        fn += not found and expected
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("clone", type=Path)
    gen.add_argument("out", type=Path)
    gen.add_argument("--seed", type=int, default=42)
    judge = sub.add_parser("score")
    judge.add_argument("answers", type=Path)
    judge.add_argument("judgments", type=Path)
    args = parser.parse_args()
    if args.command == "generate":
        generate(args.clone, args.out, args.seed)
    else:
        print(
            json.dumps(
                score(
                    json.loads(args.answers.read_text()),
                    json.loads(args.judgments.read_text()),
                )
            )
        )
