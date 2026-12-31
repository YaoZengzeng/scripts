"""kubectl transport and isolated fixture lifecycle."""

import contextlib
import json
import math
import re
import selectors
import subprocess
import time
import uuid
from pathlib import Path
from urllib import error, request


def remaining(deadline, limit):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("suite time budget exhausted")
    return min(seconds, limit)


class Cluster:
    def __init__(self, context, out, deadline):
        self.cli = ["kubectl", "--context", context]
        self.ns = "kvcheck-" + uuid.uuid4().hex[:12]
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=False)
        self.deadline = deadline
        self.containers = {}

    def kubectl(self, *args, data=None, limit=40, scoped=True):
        cmd = self.cli + (["-n", self.ns] if scoped else []) + list(args)
        proc = subprocess.run(
            cmd,
            check=False,
            input=data,
            text=True,
            capture_output=True,
            timeout=remaining(self.deadline, limit),
        )
        if proc.returncode:
            raise RuntimeError(f"{' '.join(cmd)}: {proc.stderr.strip()}")
        return proc.stdout

    def create(self, *resources):
        for obj in resources:
            if obj["kind"] == "Pod":
                name = obj["metadata"]["name"]
                obj["spec"]["activeDeadlineSeconds"] = math.ceil(
                    remaining(self.deadline, 1800)
                )
                self.containers[name] = [c["name"] for c in obj["spec"]["containers"]]
            path = self.out / (obj["metadata"]["name"] + "-" + obj["kind"] + ".json")
            path.write_text(json.dumps(obj, indent=2))
        body = json.dumps({"apiVersion": "v1", "kind": "List", "items": resources})
        self.kubectl("create", "-f", "-", data=body)

    def wait(self, *names, limit=120):
        end = min(self.deadline, time.monotonic() + limit)
        while True:
            pods = json.loads(self.kubectl("get", "pods", "-o", "json"))["items"]
            ips = {}
            for pod in pods:
                name = pod["metadata"]["name"]
                if name not in names:
                    continue
                status = pod["status"]
                containers = status.get("containerStatuses", [])
                if status["phase"] in ("Failed", "Succeeded") or any(
                    "terminated" in c["state"] for c in containers
                ):
                    raise RuntimeError(f"{name}: container exited before readiness")
                if any(
                    c["type"] == "Ready" and c["status"] == "True"
                    for c in status.get("conditions", [])
                ):
                    ips[name] = status["podIP"]
            if set(ips) == set(names):
                return ips
            if time.monotonic() >= end:
                raise TimeoutError(f"not ready: {set(names) - ips.keys()}")
            time.sleep(3)

    def logs(self, name, container="router"):
        text = self.kubectl(
            "logs", name, "-c", container, "--limit-bytes=4000000", limit=12
        )
        (self.out / f"{name}-{container}.log").write_text(text)
        return text

    def diagnostics(self):
        for resource in ("pods", "events"):
            with contextlib.suppress(Exception):
                data = self.kubectl("get", resource, "-o", "json", limit=6)
                (self.out / f"{resource}.json").write_text(data)
        for pod, containers in self.containers.items():
            for container in containers:
                with contextlib.suppress(Exception):
                    self.logs(pod, container)

    @contextlib.contextmanager
    def namespace(self):
        print(f"namespace={self.ns} output={self.out}", flush=True)
        self.kubectl("create", "namespace", self.ns, scoped=False)
        try:
            yield
        finally:
            # Always reserve a separate cleanup window, even after SIGINT or a test timeout.
            self.deadline = time.monotonic() + 25
            try:
                self.diagnostics()
            finally:
                self.deadline = time.monotonic() + 60
                self.kubectl(
                    "delete",
                    "namespace",
                    self.ns,
                    "--wait=true",
                    "--timeout=50s",
                    scoped=False,
                    limit=58,
                )

    @contextlib.contextmanager
    def forward(self, name, port):
        cmd = self.cli + [
            "-n",
            self.ns,
            "port-forward",
            "--address=127.0.0.1",
            "pod/" + name,
            f":{port}",
        ]
        with (self.out / f"{name}-forward.log").open("a") as log:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log, text=True)
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    if not sel.select(timeout=remaining(self.deadline, 20)):
                        raise TimeoutError(f"port-forward timeout: {name}")
                    line = proc.stdout.readline()
                match = re.search(r"127\.0\.0\.1:(\d+)", line)
                if not match:
                    raise RuntimeError(f"port-forward failed: {name}; see {log.name}")
                yield f"http://127.0.0.1:{match[1]}"
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()


def post(url, body, request_id, deadline):
    req = request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Request-ID": request_id},
    )
    try:
        with request.build_opener(request.ProxyHandler({})).open(
            req, timeout=remaining(deadline, 35)
        ) as response:
            return response.read().decode()
    except error.HTTPError as exc:
        raise RuntimeError(f"{url}: {exc.code} {exc.read(600)!r}") from exc
