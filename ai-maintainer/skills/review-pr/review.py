"""Kthena review snapshots, inline anchors and knowledge drift (Python 3.10+)."""

import argparse
import json
import re
import subprocess
from pathlib import Path

REPO = "volcano-sh/kthena"
CARDS = Path(__file__).resolve().parent / "knowledge"
AREAS = {
    "router": ("pkg/kthena-router/", "cmd/kthena-router/", "test/e2e/router/"),
    "cache": (
        "python/kthena/runtime/",
        "python/kthena/tests/",
        "pkg/kthena-tokenizer/",
        "python/kthena/tokenizer/",
        "pkg/kthena-router/scheduler/",
    ),
    "controllers": (
        "pkg/controller/",
        "pkg/model-",
        "pkg/webhook/",
        "cmd/kthena-controller-manager/",
        "test/e2e/controller",
    ),
    "scaling": ("pkg/autoscaler/", "test/e2e/autoscaler/"),
    "verification": ("test/", "benchmark/", ".github/workflows/"),
    "documentation": ("docs/", "README"),
    "attempts": (
        "pkg/kthena-router/connectors/",
        "pkg/kthena-router/accesslog/",
        "pkg/kthena-router/providers/",
        "pkg/kthena-router/router/",
    ),
    "contracts": (
        "pkg/apis/",
        "charts/",
        "client-go/",
        "examples/",
        "cli/",
        "pkg/kthena-router/filesource/",
        "AGENTS.md",
        "CONTRIBUTING.md",
    ),
}


def areas(path):
    matches = {name for name, prefixes in AREAS.items() if path.startswith(prefixes)}
    if re.search(r"kvcache|kv_cache|prefix.cache|multimodal|tokenizer", path):
        matches.add("cache")
    if "autoscal" in path:
        matches.add("scaling")
    if "schedulerprofile" in path or "modelserver" in path:
        matches.add("router")
    if path.endswith("_test.go") or Path(path).name.startswith("test_"):
        matches.add("verification")
    return matches


def api(route, *, pages=False, payload=None):
    cmd = ["gh", "api", "--hostname", "github.com", f"repos/{REPO}/{route}"]
    if pages:
        cmd += ["--paginate", "--jq", ".[] | @json"]
    if payload is not None:
        cmd += ["--method", "POST", "--input", "-"]
    raw = subprocess.check_output(
        cmd, text=True, input=json.dumps(payload) if payload else None
    )
    return (
        [json.loads(row) for row in raw.split("\n") if row]
        if pages
        else json.loads(raw)
    )


def snapshot(number):
    pr = api(f"pulls/{number}")
    result = {
        key: pr[key] for key in ("number", "title", "body", "state", "changed_files")
    }
    result.update(base=pr["base"]["sha"], head=pr["head"]["sha"])
    return result


def discussion(number):
    result = []
    for route in (
        f"pulls/{number}/comments",
        f"issues/{number}/comments",
        f"pulls/{number}/reviews",
    ):
        for item in api(route + "?per_page=100", pages=True):
            if item.get("body"):
                result.append(
                    {k: item.get(k) for k in ("html_url", "path", "line", "body")}
                )
    return result


def save(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def collect(number, out):
    pr = snapshot(number)
    files = api(f"pulls/{number}/files?per_page=100", pages=True)
    if len(files) != pr["changed_files"]:
        raise SystemExit("Incomplete file list; inspect the full git diff instead.")
    comments = discussion(number)
    if pr != snapshot(number):
        raise SystemExit("PR changed during collection.")
    comparison = api(f"compare/{pr['base']}...{pr['head']}?per_page=1")
    save(out / "pr.json", dict(pr, merge_base=comparison["merge_base_commit"]["sha"]))
    save(out / "discussion.json", comments)
    for i, item in enumerate(files, 1):
        path = item["filename"]
        cards = areas(path) | areas(item.get("previous_filename", ""))
        save(out / f"file-{i}.json", item)
        status = "" if item.get("patch") else " [fetch diff]"
        print(i, path, *[f"knowledge/{c}.md" for c in sorted(cards)], status)


def added_lines(patch):
    line = None
    for row in patch.split("\n"):
        if match := re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", row):
            line = int(match[1])
        elif line is not None and row.startswith(("+", " ")):
            if row.startswith("+"):
                yield line
            line += 1


def validate(findings, files, existing):
    if not isinstance(findings, list):
        raise SystemExit("Expected a JSON array.")
    anchors = {f["filename"]: set(added_lines(f.get("patch") or "")) for f in files}
    seen = {" ".join(c["body"].split()).casefold() for c in existing}
    for f in findings:
        if not isinstance(f, dict) or set(f) != {"path", "line", "body"}:
            raise SystemExit("Expected path, line and body only.")
        if type(f["line"]) is not int or f["line"] not in anchors.get(f["path"], set()):
            raise SystemExit("Not an added RIGHT-side line.")
        body = " ".join(f["body"].split()).casefold()
        if not body or body in seen:
            raise SystemExit("Empty or duplicate comment.")
        seen.add(body)
    return [dict(f, side="RIGHT") for f in findings]


def check(out, post):
    pr = load(out / "pr.json")
    pr.pop("merge_base")
    number = pr["number"]
    if type(number) is not int or number <= 0:
        raise SystemExit("Invalid PR number.")
    files = [load(out / f"file-{i}.json") for i in range(1, pr["changed_files"] + 1)]
    existing = load(out / "discussion.json")
    comments = validate(load(out / "findings.json"), files, existing)
    if not comments:
        return
    payload = {"commit_id": pr["head"], "event": "COMMENT", "comments": comments}
    if not post:
        print(json.dumps(payload, ensure_ascii=False))
        return
    if (
        pr["state"] != "open"
        or existing != discussion(number)
        or pr != snapshot(number)
    ):
        raise SystemExit("Closed PR or stale snapshot; collect again.")
    print(api(f"pulls/{number}/reviews", payload=payload)["html_url"])


def drift(clone, sha):
    def git(*args):
        return subprocess.check_output(["git", "-C", clone, *args], text=True).strip()

    base = (CARDS / "baseline").read_text().strip()
    head = git("rev-parse", "--verify", "--end-of-options", sha + "^{commit}")
    git("merge-base", "--is-ancestor", base, head)
    print(f"{base}..{head}")
    changes = git("diff", "--no-renames", "--name-only", base, head, "--")
    for path in changes.splitlines():
        print(",".join(sorted(areas(path))) or "unmapped", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    fetch = sub.add_parser("collect")
    fetch.add_argument("number", type=int)
    fetch.add_argument("out", type=Path)
    verify = sub.add_parser("check")
    verify.add_argument("out", type=Path)
    verify.add_argument("--post", action="store_true")
    diff = sub.add_parser("drift")
    diff.add_argument("clone", type=Path)
    diff.add_argument("sha")
    args = parser.parse_args()
    if args.action == "collect":
        collect(args.number, args.out)
    elif args.action == "check":
        check(args.out, args.post)
    else:
        drift(args.clone, args.sha)


if __name__ == "__main__":
    main()
