"""Offline regression tests for the test oracle and isolation guarantees."""

import json
import unittest
from unittest.mock import Mock, patch

import manifests as m
from checks import Case, evidence, usage, verify
from run import Run


class OracleTest(unittest.TestCase):
    def test_request_and_owner_binding(self):
        log = """
KVCacheAware.Score: called for model="x", pods=[pool:b pool:a]
KVCacheAware.Score: generated 25 block hashes from 400 tokens (blockSize=16)
KVCacheAware.Score: completed in 1ms, finalScores=map[pool:a.kv-test:96 pool:b.kv-test:32]
{"request_id":"other","selected_pod":"pool:b"}
{"request_id":"real","selected_pod":"pool:a"}
"""
        row = evidence(log, "real", 0, "kv-test")
        row.update(tokens=400, cached=384)
        case = Case("longest", "", "a")
        verify(case, row)
        for change in (
            {"selected": "b"},
            {"scores": {"a": 100}},
            {"cached": None},
            {"cached": 0},
            {"scores": {"a": 80, "b": 90}},
        ):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                verify(case, {**row, **change})
        for invalid in (
            log + log,
            log.replace("pool:a.kv-test", "pool:a.other"),
            log.replace("pool:b pool:a", "pool:a"),
        ):
            with self.assertRaises(AssertionError):
                evidence(invalid, "real", 0, "kv-test")

    def test_failed_lookup_is_not_a_cold_miss(self):
        with self.assertRaises(AssertionError):
            verify(Case("cold", ""), {"scores": None, "block_size": 16, "cached": 0})

    def test_stream_requires_usage_and_done(self):
        frames = 'data: {"choices":[{}]}\n\ndata: {"usage":{"prompt_tokens":99}}\n\n'
        self.assertIsNone(usage(frames + "data: [DONE]\n", True)["cached"])
        for bad in (frames, 'data: {"choices":[{}]}\n\ndata: [DONE]\n'):
            with self.assertRaises(AssertionError):
                usage(bad, True)

    def test_no_replay_on_missing_score(self):
        cluster = Mock()
        cluster.logs.return_value = ""
        run = Run(cluster, "vllm", ["memory"], 0)
        with (
            patch("run.submit", return_value={}) as send,
            patch.object(run, "save") as save,
            patch("run.time.monotonic", side_effect=[0, 10]),
        ):
            run.check("memory-main", "local", Case("cold", ""), 0)
            send.assert_called_once()
            self.assertEqual(save.call_args.args[0]["status"], "FAIL")


class FixtureTest(unittest.TestCase):
    def test_runtime_identity_and_modes(self):
        for engine in m.ENGINES:
            for modes in (m.MODES, ("memory",), ("redis",)):
                pods = [
                    m.backend(engine, name, "demo", "10.0.0.3", modes) for name in "ab"
                ]
                containers = [c for p in pods for c in p["spec"]["containers"]]
                self.assertEqual(
                    sum(
                        c.get("resources", {})
                        .get("limits", {})
                        .get("nvidia.com/gpu", 0)
                        for c in containers
                    ),
                    2,
                )
                for p in pods:
                    name = p["metadata"]["name"]
                    sidecars = p["spec"]["containers"][1:]
                    self.assertEqual(len(sidecars), len(modes))
                    for c in sidecars:
                        self.assertIn(f"pool:{name}.demo", c["args"])
                        env = {v["name"]: v["value"] for v in c["env"]}
                        self.assertIn(env["KV_EVENT_SYNC_MODE"], modes)
                        self.assertEqual(
                            "REDIS_HOST" in env, env["KV_EVENT_SYNC_MODE"] == "redis"
                        )
                for mode in modes:
                    cm, _ = m.router(
                        engine,
                        mode,
                        "main",
                        "demo",
                        {"a": "10.0.0.1", "b": "10.0.0.2"},
                        "10.0.0.3",
                    )
                    server = json.loads(cm["data"]["server.json"])
                    self.assertEqual(
                        [ep["name"] for ep in server["spec"]["endpoints"]], ["a", "b"]
                    )
                    self.assertEqual(server["spec"]["model"], m.MODEL)
