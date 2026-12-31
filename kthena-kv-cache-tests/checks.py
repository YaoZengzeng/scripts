"""Evidence from three independent sources: score logs, access logs and engine usage."""

import json
import re
from dataclasses import dataclass

from manifests import MODEL


@dataclass(frozen=True)
class Case:
    name: str
    text: str
    owner: str = ""
    chat: bool = False
    stream: bool = False

    def payload(self):
        body = {
            "model": MODEL,
            "max_tokens": 8,
            "temperature": 0,
            "stream": self.stream,
        }
        if self.stream:
            body["stream_options"] = {"include_usage": True}
        if self.chat:
            body["messages"] = [{"role": "user", "content": self.text}]
            return "/v1/chat/completions", body
        body["prompt"] = self.text
        return "/v1/completions", body


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def usage(raw, stream):
    if stream:
        frames = [
            line[5:].strip() for line in raw.splitlines() if line.startswith("data:")
        ]
        require(frames and frames[-1] == "[DONE]", "incomplete SSE stream")
        items = [json.loads(frame) for frame in frames[:-1]]
    else:
        items = [json.loads(raw)]
    require(all(not item.get("error") for item in items), "engine returned an error")
    require(any(item.get("choices") for item in items), "empty completion")
    reports = [item["usage"] for item in items if item.get("usage")]
    require(reports, "missing usage")
    stats = reports[-1]
    total = stats["prompt_tokens"]
    cached = (stats.get("prompt_tokens_details") or {}).get("cached_tokens")
    require(
        total > 0 and (cached is None or 0 <= cached <= total),
        f"invalid usage: {stats}",
    )
    return {"tokens": total, "cached": cached}


def evidence(log, request_id, index, ns):
    # Only one client per router; count the serial score calls separately from stdout access logs.
    calls = log.split("KVCacheAware.Score: called for model=")[1:]
    require(
        len(calls) == index + 1,
        f"expected {index + 1} scoring calls, found {len(calls)}",
    )
    call = calls[index]
    candidates = re.search(r"pods=\[([^]]*)\]", call)
    require(
        candidates and sorted(candidates[1].split()) == ["pool:a", "pool:b"],
        "KV scheduler did not see both backends",
    )
    records = [
        json.loads(s) for s in log.splitlines() if s.startswith("{") and request_id in s
    ]
    records = [entry for entry in records if entry.get("request_id") == request_id]
    require(len(records) == 1, f"missing or duplicate access log for {request_id}")
    selected = records[0].get("selected_pod")
    require(selected in ("pool:a", "pool:b"), f"unexpected selected_pod: {selected}")
    blocks = re.search(
        r"generated (\d+) block hashes from (\d+) tokens \(blockSize=(\d+)\)", call
    )
    scores = re.search(r"finalScores=map\[([^]]*)\]", call)
    owners = {}
    if scores:
        for pair in scores[1].split():
            key, value = pair.rsplit(":", 1)
            require(key in (f"pool:a.{ns}", f"pool:b.{ns}"), f"unexpected owner {key}")
            owners[key[5]] = int(value)
    return {
        "selected": selected[-1],
        "scores": owners if scores else None,
        "blocks": int(blocks[1]) if blocks else None,
        "tokenized": int(blocks[2]) if blocks else None,
        "block_size": int(blocks[3]) if blocks else None,
        "fallback": "falling back to engine" in call,
        "failed_tokenizer": "tokenization failed (err=tokenizer service" in call,
    }


def verify(case, row):
    scores = row["scores"]
    if case.name == "no-fallback":
        require(
            row["failed_tokenizer"]
            and not row["fallback"]
            and scores is None
            and row["blocks"] is None,
            "expected failed tokenization and no KV scoring",
        )
        return
    size = 32 if case.name == "wrong-block" else 16
    require(
        scores is not None and row["block_size"] == size,
        "no successful KV index lookup",
    )
    limit = 4 if case.name == "late" else 128
    require(
        row["blocks"] == min(limit, (row["tokenized"] + size - 1) // size),
        "wrong block count or maxBlocksToMatch",
    )
    require(row["fallback"] == (case.name == "late"), "unexpected tokenizer fallback")
    if case.name in ("both", "wrong-block"):
        if case.name == "both":
            require(
                scores.get("a", 0) >= 90 and scores.get("a") == scores.get("b"),
                "expected identical warm scores on both workers",
            )
        else:
            require(not scores, "mismatched block sizes should not match")
        require(
            row["cached"] is not None and row["cached"] >= row["tokens"] * 0.85,
            "both workers should have real engine cache hits",
        )
        return
    if not case.owner:
        require(not scores, "unexpected prefix ownership")
        require(row["cached"] in (None, 0), "unexpected engine cache hit")
        if case.name == "short":
            require(row["tokenized"] < 16, "short input is not sub-block")
        return
    other = "b" if case.owner == "a" else "a"
    best, second = scores.get(case.owner, 0), scores.get(other, 0)
    require(row["selected"] == case.owner, f"expected backend {case.owner}")
    require(best > second and best >= 70, "preferred owner did not win KV scoring")
    if case.name == "longest":
        require(0 < second < best, "shorter shared prefix not found on second worker")
    if case.name == "late":
        require(
            row["blocks"] == 4 and best == 100, "truncated warm prefix should score 100"
        )
    if case.name == "partial":
        require(best < 100, "uncached extension was counted as a hit")
    if case.name in (
        "repeat-a",
        "repeat-b",
        "late",
        "partial",
        "second-turn",
        "retained",
    ):
        require(second == 0, "unrelated worker received KV credit")
    require(
        row["cached"] is not None and row["cached"] >= row["tokens"] * 0.65,
        "missing or insufficient engine-reported cache reuse",
    )
