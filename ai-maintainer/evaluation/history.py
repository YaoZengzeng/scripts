"""Collect public Kthena reviews locally. Never publish raw snapshots."""

import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

REVIEWER = "YaoZengzeng"
QUERY = """
number state mergedAt title
reviews(first:100, author:"YaoZengzeng") {
  totalCount nodes {state bodyText url}
}
reviewThreads(first:50, after:CURSOR) {
  pageInfo {hasNextPage endCursor}
  nodes {
    id isResolved isOutdated path
    comments(first:5) {
      totalCount nodes {author {login} bodyText url createdAt originalCommit {oid}}
    }
  }
}
"""


def gh(*args):
    return json.loads(
        subprocess.check_output(["gh", "api", "--hostname", "github.com", *args])
    )


def graph(fields):
    query = 'query {repository(owner:"volcano-sh",name:"kthena"){' + fields + "}}"
    return gh("graphql", "-f", "query=" + query)["data"]["repository"]


def collect(out):
    out.mkdir(exist_ok=True)
    ids = set()
    for page in range(1, 11):
        result = gh(
            f"search/issues?q=repo:volcano-sh/kthena+is:pr+reviewed-by:{REVIEWER}"
            f"+-author:{REVIEWER}&sort=created&order=asc&per_page=100&page={page}"
        )
        if result["incomplete_results"]:
            raise SystemExit("Incomplete GitHub search")
        ids.update(i["number"] for i in result["items"])
        if len(ids) == result["total_count"]:
            break
    if len(ids) != result["total_count"]:
        raise SystemExit("Search count mismatch; split the search by date.")
    (out / "ids.json").write_text(json.dumps(sorted(ids)))
    pending = [n for n in sorted(ids) if not (out / f"{n}.json").exists()]
    for i in range(0, len(pending), 6):
        batch = pending[i : i + 6]
        fields = " ".join(f"p{n}:pullRequest(number:{n}){{{QUERY}}}" for n in batch)
        for pr in graph(fields.replace("CURSOR", "null")).values():
            n = pr["number"]
            threads = pr.pop("reviewThreads")
            pr["roots"] = []
            while True:
                for thread in threads["nodes"]:
                    comments = thread["comments"]["nodes"]
                    if (
                        comments
                        and (comments[0]["author"] or {}).get("login") == REVIEWER
                    ):
                        pr["roots"].append(thread)
                info = threads["pageInfo"]
                if not info["hasNextPage"]:
                    break
                fields = f"pullRequest(number:{n}){{{QUERY}}}"
                threads = graph(
                    fields.replace("CURSOR", json.dumps(info["endCursor"]))
                )["pullRequest"]["reviewThreads"]
            if pr["reviews"]["totalCount"] != len(pr["reviews"]["nodes"]):
                raise SystemExit(f"Review pagination required: {n}")
            (out / f"{n}.json").write_text(json.dumps(pr, ensure_ascii=False))
        print(f"Collected {i + len(batch)}/{len(pending)}", flush=True)


def read(out):
    return [
        json.loads((out / f"{n}.json").read_text())
        for n in json.loads((out / "ids.json").read_text())
    ]


def remote_blobs(keys):
    keys = sorted(set(keys))
    result = {}
    for start in range(0, len(keys), 25):
        batch = keys[start : start + 25]
        fields = " ".join(
            f"f{i}:object(expression:{json.dumps(key)}){{oid}}"
            for i, key in enumerate(batch)
        )
        data = graph(fields)
        for i, key in enumerate(batch):
            result[key] = (data[f"f{i}"] or {}).get("oid")
    return result


def comparisons(prs, clone, ref, remote=False):
    """Measure path changes, not agreement or causality."""

    def git(*args):
        return subprocess.check_output(["git", "-C", clone, *args], text=True)

    revision = git(
        "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"
    ).strip()
    log = git("log", "--first-parent", "--merges", "--format=%P %s", revision)
    heads = {}
    for row in log.splitlines():
        match = re.match(r"^\w+ (\w+) Merge pull request #(\d+) ", row)
        if match:
            heads.setdefault(int(match[2]), match[1])
    outcomes = Counter()
    missing = []
    for pr in prs:
        if pr["state"] != "MERGED":
            continue
        for thread in pr["roots"]:
            original = thread["comments"]["nodes"][0]["originalCommit"]
            head = heads.get(pr["number"])
            if not head or not original:
                outcomes["unavailable"] += 1
                continue
            cmd = [
                "git",
                "-C",
                clone,
                "merge-base",
                "--is-ancestor",
                original["oid"],
                head,
            ]
            if subprocess.run(cmd, check=False, stderr=subprocess.DEVNULL).returncode:
                missing.append(
                    (
                        original["oid"] + ":" + thread["path"],
                        head + ":" + thread["path"],
                    )
                )
                continue
            changed = git(
                "--literal-pathspecs",
                "diff",
                "--no-ext-diff",
                "--name-only",
                original["oid"],
                head,
                "--",
                thread["path"],
            )
            outcomes["changed" if changed else "unchanged"] += 1
    if remote:
        blobs = remote_blobs(key for pair in missing for key in pair)
        for old, new in missing:
            if not blobs[old] or not blobs[new]:
                outcomes["unavailable"] += 1
            else:
                outcomes["changed" if blobs[old] != blobs[new] else "unchanged"] += 1
    else:
        outcomes["unavailable"] += len(missing)
    return {"revision": revision, "merged_root_paths": outcomes}


def summary(prs):
    roots = [t for p in prs for t in p["roots"]]
    reviews = [r for p in prs for r in p["reviews"]["nodes"]]

    def group(path):
        for prefix in (
            "pkg/kthena-router/",
            "pkg/model-serving-controller/",
            "pkg/autoscaler/",
            "test/e2e/",
            "docs/",
            "charts/",
            "python/",
        ):
            if path.startswith(prefix):
                return prefix
        return "other"

    return {
        "prs": len(prs),
        "states": Counter(p["state"] for p in prs),
        "paths": Counter(group(t["path"]) for t in roots),
        "root_years": Counter(
            t["comments"]["nodes"][0]["createdAt"][:4] for t in roots
        ),
        "distinct_commented_commits_per_pr": Counter(
            len(
                {
                    t["comments"]["nodes"][0]["originalCommit"]["oid"]
                    for t in p["roots"]
                    if t["comments"]["nodes"][0]["originalCommit"]
                }
            )
            for p in prs
        ),
        "reviews": Counter(r["state"] for r in reviews),
        "nonempty_review_bodies": sum(bool(r["bodyText"].strip()) for r in reviews),
        "prs_with_roots": sum(bool(p["roots"]) for p in prs),
        "roots": len(roots),
        "resolved": sum(t["isResolved"] for t in roots),
        "outdated": sum(t["isOutdated"] for t in roots),
        "with_replies": sum(t["comments"]["totalCount"] > 1 for t in roots),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--clone", type=Path)
    parser.add_argument(
        "--remote", action="store_true", help="Compare missing Git objects via GitHub"
    )
    parser.add_argument("--ref", default="origin/main")
    args = parser.parse_args()
    if args.collect:
        collect(args.out)
    prs = read(args.out)
    stats = summary(prs)
    if args.clone:
        stats.update(comparisons(prs, args.clone, args.ref, args.remote))
    print(json.dumps(stats, indent=2))
