"""Kubernetes fixtures for the real Kthena data path. No cluster-wide install."""

import json
import os

MODEL = os.getenv("MODEL", "Qwen/Qwen3-0.6B")
IMAGES = {
    "router": os.getenv("ROUTER_IMAGE", "ghcr.io/volcano-sh/kthena-router:latest"),
    "runtime": os.getenv("RUNTIME_IMAGE", "ghcr.io/volcano-sh/runtime:latest"),
    "redis": os.getenv("REDIS_IMAGE", "redis:7.4-alpine"),
    "vllm": os.getenv("VLLM_IMAGE", "vllm/vllm-openai:v0.13.0"),
    "sglang": os.getenv("SGLANG_IMAGE", "lmsysorg/sglang:v0.5.19"),
}
ENGINES = {"vllm": ("vLLM", 8000), "sglang": ("SGLang", 30000)}
MODES = ("memory", "redis")


def env(**values):
    return [{"name": k, "value": str(v)} for k, v in values.items()]


def probe(port, path="/health"):
    return {
        "httpGet": {"port": port, "path": path},
        "periodSeconds": 3,
        "timeoutSeconds": 3,
    }


def pod(name, containers, **spec):
    for c in containers:
        c.setdefault("imagePullPolicy", "IfNotPresent")
        if c["name"] in ("router", "memory", "redis-runtime") and c["image"].endswith(
            ":latest"
        ):
            c["imagePullPolicy"] = "Always"
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name},
        "spec": {
            "restartPolicy": "Never",
            "terminationGracePeriodSeconds": 8,
            "automountServiceAccountToken": False,
            "containers": containers,
            **spec,
        },
    }


def redis():
    return pod(
        "index",
        [
            {
                "name": "index",
                "image": IMAGES["redis"],
                "args": ["redis-server", "--save", "", "--appendonly", "no"],
                "readinessProbe": {"tcpSocket": {"port": 6379}, "periodSeconds": 2},
            }
        ],
    )


def backend(engine, name, ns, redis_ip, modes=MODES, reset=False):
    _, port = ENGINES[engine]
    events = {"publisher": "zmq", "endpoint": "tcp://*:5557", "topic": ""}
    if engine == "vllm":
        events.update(enable_kv_cache_events=True, topic="kv-events")
        module = "vllm.entrypoints.openai.api_server"
        args = [
            "--model",
            MODEL,
            "--enable-prefix-caching",
            "--block-size",
            "16",
            "--enable-prompt-tokens-details",
            "--enforce-eager",
            "--max-model-len",
            "4096",
            "--gpu-memory-utilization",
            "0.72",
            "--max-num-seqs",
            "16",
        ]
    else:
        module = "sglang.launch_server"
        args = [
            "--model-path",
            MODEL,
            "--page-size",
            "16",
            "--enable-cache-report",
            "--enable-metrics",
            "--disable-cuda-graph",
            "--context-length",
            "4096",
            "--mem-fraction-static",
            "0.72",
            "--max-running-requests",
            "16",
        ]
    args += [
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
        "--served-model-name",
        MODEL,
        "--kv-events-config",
        json.dumps(events),
    ]
    server = {
        "name": "engine",
        "image": IMAGES[engine],
        "command": ["python3", "-m", module],
        "args": args,
        "readinessProbe": probe(port),
        "resources": {"limits": {"nvidia.com/gpu": 1}},
        "volumeMounts": [{"name": "shm", "mountPath": "/dev/shm"}],
        "env": env(
            HF_ENDPOINT=os.getenv("HF_ENDPOINT", "https://huggingface.co"),
            VLLM_WORKER_MULTIPROC_METHOD="spawn",
        ),
    }
    if reset and engine == "vllm":
        server["env"] += env(VLLM_SERVER_DEV_MODE=1)
    volumes = [{"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": "2Gi"}}]
    if os.getenv("MODEL_HOST_DIR"):
        volumes.append(
            {
                "name": "model",
                "hostPath": {"path": os.environ["MODEL_HOST_DIR"], "type": "Directory"},
            }
        )
        server["volumeMounts"].append(
            {"name": "model", "mountPath": "/weights", "readOnly": True}
        )
        args[1] = "/weights"
    containers = [server]
    for mode, listen in (("memory", 8900), ("redis", 8901)):
        if mode not in modes:
            continue
        variables = {"KV_EVENT_SYNC_MODE": mode}
        if mode == "redis":
            variables.update(REDIS_HOST=redis_ip, REDIS_PORT=6379)
        # File-source ModelServer "pool" represents an endpoint as "pool:<name>".
        containers.append(
            {
                "name": "memory" if mode == "memory" else "redis-runtime",
                "image": IMAGES["runtime"],
                "env": env(**variables),
                "args": [
                    "--port",
                    str(listen),
                    "--engine",
                    engine,
                    "--engine-base-url",
                    f"http://127.0.0.1:{port}",
                    "--pod",
                    f"pool:{name}.{ns}",
                    "--model",
                    MODEL,
                ],
                "readinessProbe": probe(listen),
            }
        )
    return pod(
        name,
        containers,
        volumes=volumes,
        nodeSelector=json.loads(os.getenv("NODE_SELECTOR", "{}")),
    )


def router(engine, mode, variant, ns, ips, redis_ip):
    name = f"{mode}-{variant}"
    kind, port = ENGINES[engine]
    kv = {"blockSizeToHash": 16, "maxBlocksToMatch": 128, "indexMode": mode}
    if mode == "memory":
        kv["runtimePort"] = 8900
    if variant == "late":
        kv["maxBlocksToMatch"] = 4
        kv["tokenizerService"] = {
            "enabled": True,
            "endpoint": "http://127.0.0.1:1",
            "fallbackToEngine": True,
        }
        if mode == "redis":
            del kv["indexMode"]  # Redis is the default.
    elif variant == "wrong-block":
        kv["blockSizeToHash"] = 32
    elif variant == "no-fallback":
        kv["tokenizerService"] = {
            "enabled": True,
            "endpoint": "http://127.0.0.1:1",
            "fallbackToEngine": False,
        }
    elif variant != "main":
        raise ValueError(variant)
    config = {
        "scheduler": {
            "pluginConfig": [
                {"name": "least-request", "args": {"maxWaitingRequests": 10}},
                {"name": "kvcache-aware", "args": kv},
            ],
            "plugins": {
                "Filter": {"enabled": ["least-request"]},
                "Score": {
                    "enabled": [
                        {"name": "least-request", "weight": 1},
                        {"name": "kvcache-aware", "weight": 10},
                    ]
                },
            },
        },
        "sessionSticky": {"backend": "memory"},
        "accessLog": {"includeUpstreamUsage": True},
    }
    resources = {
        "server.json": (
            "ModelServer",
            {
                "model": MODEL,
                "inferenceEngine": kind,
                "endpoints": [
                    {"name": key, "address": ip, "port": port}
                    for key, ip in ips.items()
                ],
            },
        ),
        "route.json": (
            "ModelRoute",
            {
                "modelName": MODEL,
                "rules": [
                    {"name": "default", "targetModels": [{"modelServerName": "pool"}]}
                ],
            },
        ),
    }
    data = {"router.yaml": json.dumps(config)}
    for path, (resource, spec) in resources.items():
        data[path] = json.dumps(
            {
                "apiVersion": "networking.serving.volcano.sh/v1alpha1",
                "kind": resource,
                "metadata": {"name": "pool", "namespace": ns},
                "spec": spec,
            }
        )
    cm = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": name},
        "data": data,
    }
    variables = {
        "POD_NAMESPACE": ns,
        "POD_NAME": name,
        "ACCESS_LOG_ENABLED": "true",
        "ACCESS_LOG_FORMAT": "json",
        "ACCESS_LOG_OUTPUT": "stdout",
    }
    if mode == "redis":
        variables.update(REDIS_HOST=redis_ip, REDIS_PORT=6379)
    items = [
        {"key": p, "path": "resources/" + p if p in resources else p} for p in data
    ]
    container = {
        "name": "router",
        "image": IMAGES["router"],
        "env": env(**variables),
        "args": [
            "--config-source=file",
            "--config-dir=/suite/resources",
            "--router-config=/suite/router.yaml",
            "--port=8080",
            "--v=4",
        ],
        "volumeMounts": [{"name": "config", "mountPath": "/suite", "readOnly": True}],
        "readinessProbe": probe(8080, "/readyz"),
    }
    return cm, pod(
        name,
        [container],
        volumes=[{"name": "config", "configMap": {"name": name, "items": items}}],
    )
