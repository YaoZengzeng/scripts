#!/usr/bin/env python3
"""Run serial, isolated two-GPU Kthena KV-cache correctness tests."""

import argparse
import contextlib
import json
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import manifests as m
from checks import Case, evidence, usage, verify
from cluster import Cluster, post, remaining


def cases(label, reset=False):
    def prompt(mark):
        return f"{mark} {label} " + " red orange green blue" * 100

    shared = f"shared {label} " + " water earth" * 60
    longer = shared + " ocean coast" * 150
    tie = prompt("both")
    warm = [
        Case("repeat-a", prompt("alpha"), "a"),
        Case("repeat-b", prompt("beta"), "b"),
        Case("common", shared + " hill" * 60, "a"),
        Case("longest", longer, "b"),
        Case("chat", prompt("dialogue"), "a", chat=True),
        Case("stream", prompt("stream"), "b", chat=True, stream=True),
        Case("both", tie, "a"),
        Case("both", tie, "b"),
        Case("late", prompt("snapshot"), "b"),
    ]
    main = [
        Case("cold", prompt("unseen")),
        Case("short", "Hi"),
        Case("second-turn", prompt("unseen")),
        warm[0],
        warm[1],
        Case("partial", warm[0].text + " new tail" * 40, "a"),
        Case("suffix-only", prompt("different")),
        *warm[3:6],
        Case("both", tie),
    ]
    groups = {
        "main": main,
        "late": [warm[-1]],
        "wrong-block": [Case("wrong-block", tie)],
        "no-fallback": [Case("no-fallback", warm[1].text)],
    }
    if reset:
        groups["reset"] = [
            Case("cleared", warm[0].text),
            Case("retained", warm[1].text, "b"),
        ]
    return warm, groups


def submit(url, case, request_id, deadline):
    route, payload = case.payload()
    return usage(post(url + route, payload, request_id, deadline), case.stream)


class Run:
    def __init__(self, cluster, engine, modes, settle, reset=False):
        self.k = cluster
        self.engine = engine
        self.modes = modes
        self.settle = settle
        self.reset = reset
        self.rows = []
        self.started = time.monotonic()

    def save(self, row):
        row["elapsed_s"] = round(time.monotonic() - self.started, 2)
        self.rows.append(row)
        with (self.k.out / "results.jsonl").open("a") as output:
            output.write(json.dumps(row) + "\n")
        print(
            self.engine,
            row["mode"],
            row["case"],
            row["status"],
            row.get("error", ""),
            flush=True,
        )

    def check(self, pod, url, case, index):
        if case.name == "second-turn":
            time.sleep(remaining(self.k.deadline, self.settle))
        request_id = uuid.uuid4().hex
        row = {
            "engine": self.engine,
            "mode": pod.split("-")[0],
            "router": pod,
            "case": case.name,
            "request_id": request_id,
            "expected": case.owner or "either",
        }
        try:
            row.update(submit(url, case, request_id, self.k.deadline))
            # Poll only the log. A retry of the request would populate the cache under test.
            end = time.monotonic() + 8
            while True:
                log = self.k.logs(pod)
                try:
                    row.update(evidence(log, request_id, index, self.k.ns))
                    break
                except AssertionError:
                    if time.monotonic() >= end:
                        raise
                    time.sleep(0.4)
            if case.name == "second-turn":
                cold = next(
                    r for r in self.rows if r["router"] == pod and r["case"] == "cold"
                )
                if cold["status"] != "PASS":
                    raise AssertionError("cold request did not establish a valid owner")
                case = Case(case.name, case.text, cold["selected"])
                row["expected"] = case.owner
            verify(case, row)
            row["status"] = "PASS"
        except (AssertionError, ValueError, KeyError, RuntimeError, OSError) as exc:
            row.update(status="FAIL", error=str(exc))
        self.save(row)

    def deploy(self, variants):
        objects = []
        for mode in self.modes:
            for variant in variants:
                objects.extend(
                    m.router(
                        self.engine, mode, variant, self.k.ns, self.ips, self.redis_ip
                    )
                )
        self.k.create(*objects)
        names = [obj["metadata"]["name"] for obj in objects if obj["kind"] == "Pod"]
        self.k.wait(*names)
        for name in names:
            mode = name.split("-")[0]
            end = time.monotonic() + 25
            while True:
                log = self.k.logs(name)
                if f"config indexMode={mode}," in log and (
                    mode != "memory"
                    or all(
                        f"streaming KV events of pod pool:{key}.{self.k.ns} " in log
                        for key in self.ips
                    )
                ):
                    break
                if time.monotonic() > end:
                    raise RuntimeError(
                        f"{name}: wrong index mode or missing Runtime stream"
                    )
                time.sleep(1)

    def execute(self):
        self.redis_ip = None
        if "redis" in self.modes:
            self.k.create(m.redis())
            self.redis_ip = self.k.wait("index")["index"]
        self.k.create(
            *(
                m.backend(
                    self.engine, name, self.k.ns, self.redis_ip, self.modes, self.reset
                )
                for name in "ab"
            )
        )
        self.ips = self.k.wait("a", "b", limit=720)
        self.deploy(["main"])
        plans = {
            mode: cases(mode + "-" + uuid.uuid4().hex[:10], self.reset)
            for mode in self.modes
        }
        with contextlib.ExitStack() as stack:
            urls = {
                name: stack.enter_context(
                    self.k.forward(name, m.ENGINES[self.engine][1])
                )
                for name in self.ips
            }
            for mode, (warm, _) in plans.items():
                for case in warm:
                    stats = submit(
                        urls[case.owner], case, uuid.uuid4().hex, self.k.deadline
                    )
                    with (self.k.out / "warmup.jsonl").open("a") as output:
                        output.write(
                            json.dumps(
                                dict(
                                    mode=mode, name=case.name, owner=case.owner, **stats
                                )
                            )
                            + "\n"
                        )
        # These routers must learn pre-existing KV ownership without a second warmup.
        self.deploy(["late", "wrong-block", "no-fallback"])
        time.sleep(remaining(self.k.deadline, self.settle))
        for mode, (_, groups) in plans.items():
            for variant, probes in groups.items():
                if variant == "reset":
                    continue
                name = f"{mode}-{variant}"
                with self.k.forward(name, 8080) as url:
                    for i, case in enumerate(probes):
                        self.check(name, url, case, i)
        if self.reset:
            path = "/reset_prefix_cache" if self.engine == "vllm" else "/flush_cache"
            with self.k.forward("a", m.ENGINES[self.engine][1]) as url:
                post(url + path, {}, uuid.uuid4().hex, self.k.deadline)
            time.sleep(remaining(self.k.deadline, self.settle))
            for mode, (_, groups) in plans.items():
                name = f"{mode}-main"
                with self.k.forward(name, 8080) as url:
                    for i, case in enumerate(
                        groups["reset"], start=len(groups["main"])
                    ):
                        self.check(name, url, case, i)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", help="required for a real run")
    parser.add_argument("--engine", choices=["all", *m.ENGINES], default="all")
    parser.add_argument("--mode", choices=["all", *m.MODES], default="all")
    parser.add_argument("--plan", action="store_true", help="offline, no kubectl calls")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="test engine cache invalidation; enables vLLM dev endpoints on test pods",
    )
    parser.add_argument(
        "--budget", type=int, default=1800, help="total seconds including cleanup"
    )
    parser.add_argument(
        "--settle", type=int, default=3, help="event propagation window (seconds)"
    )
    parser.add_argument(
        "--out", type=Path, default=Path("results") / uuid.uuid4().hex[:10]
    )
    args = parser.parse_args()
    if not 180 <= args.budget <= 1800 or not 0 <= args.settle <= 60:
        parser.error("use 180..1800s budget and 0..60s settle")
    engines = list(m.ENGINES) if args.engine == "all" else [args.engine]
    modes = m.MODES if args.mode == "all" else [args.mode]
    groups = cases("plan", args.reset)[1]
    expected = len(engines) * len(modes) * sum(map(len, groups.values()))
    plan = {
        "engines": engines,
        "modes": modes,
        "cases": [c.name for g in groups.values() for c in g],
        "expected": expected,
        "peak_gpus": 2,
        "model": m.MODEL,
        "images": m.IMAGES,
        "budget": args.budget,
        "context": args.context,
    }
    print(json.dumps(plan, indent=2), flush=True)
    if args.plan:
        return 0
    if not args.context:
        parser.error("specify --context NAME or --plan")
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "plan.json").write_text(json.dumps(plan, indent=2))
    start = time.monotonic()
    rows, errors = [], []
    for engine in engines:
        k = Cluster(args.context, args.out / engine, start + args.budget - 90)
        run = Run(k, engine, modes, args.settle, args.reset)
        try:
            with k.namespace():
                try:
                    run.execute()
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    AssertionError,
                    subprocess.SubprocessError,
                ) as exc:
                    errors.append(f"{engine}: {exc}")
                    print(errors[-1], file=sys.stderr)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            errors.append(f"{engine}: check namespace {k.ns}: {exc}")
            print(errors[-1], file=sys.stderr)
            break
        finally:
            rows.extend(run.rows)
    passed = sum(row["status"] == "PASS" for row in rows)
    summary = {
        "expected": expected,
        "passed": passed,
        "failed": len(rows) - passed,
        "not_run": expected - len(rows),
        "errors": errors,
        "seconds": round(time.monotonic() - start, 1),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return int(bool(errors) or passed != expected)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
