"""Fetch, render and serve a single PR walkthrough."""

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urljoin


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def group(path):
    if path.startswith("test/e2e/"):
        return "E2E"
    if path.endswith("_test.go") or "/tests/" in path:
        return "UT"
    if path.startswith("docs/") or is_markdown(path):
        return "文档"
    if path.startswith(("client-go/", "charts/kthena/crds/")) or "zz_generated" in path:
        return "生成文件"
    if path.startswith("charts/"):
        return "Helm"
    if path.startswith("examples/"):
        return "示例"
    if path.startswith("pkg/kthena-router/"):
        return "Router · " + path.split("/")[2]
    if path.startswith("pkg/"):
        return path.split("/")[1]
    return "其他"


def is_markdown(path):
    return path.lower().endswith((".md", ".mdx", ".markdown"))


def render_markdown(source, url):
    from markdown_it import MarkdownIt

    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    tokens = md.parse(source)
    for block in tokens:
        for token in block.children or []:
            if token.type == "image":
                # Never load remote resources just by opening a walkthrough.
                token.type = "text"
                token.content = f"[图片：{token.content}]"
            elif token.type == "link_open":
                href = urljoin(url, token.attrGet("href"))
                if not href.lower().startswith(("https://", "http://")):
                    token.attrs.clear()
                    continue
                token.attrSet("href", href)
                token.attrSet("target", "_blank")
                token.attrSet("rel", "noopener noreferrer")
    return md.renderer.render(tokens, md.options, {})


def fetch(args):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo) or args.number < 1:
        raise SystemExit("Expected OWNER/REPO and a positive PR number")
    path = f"repos/{args.repo}/pulls/{args.number}"
    pr = api(path)
    files = []
    # Keep only display fields; raw file URLs may contain temporary credentials.
    keys = ("filename", "previous_filename", "status", "additions", "deletions", "patch")
    for page in range(1, (pr["changed_files"] + 99) // 100 + 1):
        for item in api(f"{path}/files?per_page=100&page={page}"):
            name = item["filename"]
            file = dict(group=group(name), **{k: item[k] for k in keys if k in item})
            if is_markdown(name) and item["status"] != "removed":
                try:
                    blob = api(f"repos/{args.repo}/git/blobs/{item['sha']}")
                    file["markdown"] = base64.b64decode(blob["content"]).decode("utf-8")
                except (subprocess.CalledProcessError, UnicodeDecodeError) as exc:
                    print(f"{name}: Markdown unavailable, showing diff only: {exc}", file=sys.stderr)
            files.append(file)
    current = api(path)
    if (len(files) != pr["changed_files"] or len({f["filename"] for f in files}) != len(files)
            or any(pr[k]["sha"] != current[k]["sha"] for k in ("head", "base"))):
        raise SystemExit("Incomplete or changed PR; check GitHub's 3000-file limit or retry")
    data = dict(repo=args.repo, number=args.number, title=pr["title"], url=pr["html_url"],
                base=pr["base"]["sha"], head=pr["head"]["sha"], files=files)
    args.snapshot.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for i, f in enumerate(files, 1):
        print(i, f["group"], f["filename"], "+" + str(f["additions"]), "-" + str(f["deletions"]))


def build(args):
    data = json.loads(args.snapshot.read_text(encoding="utf-8"))
    story = json.loads(args.story.read_text(encoding="utf-8"))
    if not story.get("before") or not story.get("after") or not story.get("steps"):
        raise SystemExit("Expected before, after and nonempty steps")
    for n, step in enumerate(story["steps"]):
        if (not step.get("title") or not step.get("detail") or (n and not step.get("via"))
                or not step.get("files") or any(type(i) is not int or not 1 <= i <= len(data["files"])
                                               for i in step["files"])):
            raise SystemExit(f"Invalid step {n + 1}: check fields and file numbers")
    summaries = story.get("fileSummaries")
    if summaries is not None:
        if not isinstance(summaries, dict):
            raise SystemExit("Expected fileSummaries keyed by snapshot filename")
        for file in data["files"]:
            summary = summaries.get(file["filename"])
            if not isinstance(summary, str) or not summary.strip():
                raise SystemExit(f"Missing file summary: {file['filename']}")
    else:
        print("Legacy story without fileSummaries: file summaries hidden", file=sys.stderr)
    data["story"] = story
    for file in data["files"]:
        if "markdown" in file:
            url = f"https://github.com/{data['repo']}/blob/{data['head']}/{quote(file['filename'])}"
            file["preview"] = render_markdown(file.pop("markdown"), url)
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    args.output.write_text(template.replace("/*SNAPSHOT*/", payload), encoding="utf-8")
    print(args.output)


def serve(args):
    page = args.output.read_bytes()
    route = "/" + secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != route:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):
            pass  # Keep the random route out of access logs.

    with ThreadingHTTPServer((args.bind, args.port), Handler) as server:
        print(f"PID {os.getpid()} http://127.0.0.1:{server.server_port}{route}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for action in (fetch, build, serve):
        cmd = commands.add_parser(action.__name__)
        cmd.set_defaults(run=action)
        if action == fetch:
            cmd.add_argument("repo")
            cmd.add_argument("number", type=int)
        if action != serve:
            cmd.add_argument("snapshot", type=Path)
        if action == build:
            cmd.add_argument("story", type=Path)
        if action != fetch:
            cmd.add_argument("output", type=Path)
        if action == serve:
            cmd.add_argument("--bind", default="127.0.0.1")
            cmd.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    args.run(args)
