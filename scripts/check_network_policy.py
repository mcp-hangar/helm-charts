#!/usr/bin/env python3
"""Assert who the mcp-hangar chart's NetworkPolicy admits to the service port.

Behind a gateway that enforces its own access policy, such as the XBackend of a
kube-agentic-networking Gateway, a pod that reaches Hangar's Service directly
skips that policy (mcp-hangar/mcp-hangar#2310). `networkPolicy.gatewayOnly`
narrows ingress to the gateway's pods (mcp-hangar/helm-charts#436).

This renders the chart and reads the ingress rules back out of the
NetworkPolicy, so it checks what a cluster would receive: the default shapes
still admit the release namespace, the gateway-only shape admits the gateway's
pods and the helm test pod and nothing else, and each shape that would break
the promise, or leave the gateway unreachable through it, fails to render.

Usage: scripts/check_network_policy.py [HELM]    (HELM defaults to `helm`)
"""

from __future__ import annotations

import json
import subprocess
import sys

import yaml

CHART = "mcp-hangar"
PORT = [{"port": 8080, "protocol": "TCP"}]

GATEWAY_LABELS = {"gateway.networking.k8s.io/gateway-name": "agents-gw"}
GATEWAY_ONLY = [
    "--set", "networkPolicy.gatewayOnly.enabled=true",
    "--set-json", f"networkPolicy.gatewayOnly.podSelector={json.dumps(GATEWAY_LABELS)}",
    "--set", "networkPolicy.allowMonitoring=false",
    "--set-json", 'config.trustedHosts=["agents-gw.example.internal:10001"]',
]


def _namespace(name: str) -> dict[str, object]:
    return {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": name}}}


RELEASE_NAMESPACE = {"ports": PORT, "from": [_namespace("default")]}
MONITORING = {"ports": PORT, "from": [_namespace("monitoring")]}
APPROVERS = {"ports": PORT, "from": [_namespace("approvers")]}
TEST_POD = {
    "ports": PORT,
    "from": [{"podSelector": {"matchLabels": {
        "app.kubernetes.io/instance": "t", "app.kubernetes.io/component": "test-connection",
    }}}],
}


def _gateway(namespace: str) -> dict[str, object]:
    return {"ports": PORT, "from": [{**_namespace(namespace), "podSelector": {"matchLabels": GATEWAY_LABELS}}]}


# name -> (helm args, the exact ingress rules; None when no policy is rendered).
RENDERS: dict[str, tuple[list[str], list[dict[str, object]] | None]] = {
    "defaults admit the release namespace and monitoring": ([], [RELEASE_NAMESPACE, MONITORING]),
    "ci-values.yaml is unchanged": (["-f", f"{CHART}/ci-values.yaml"], [RELEASE_NAMESPACE, MONITORING]),
    "ci-cluster-values.yaml is unchanged": (["-f", f"{CHART}/ci-cluster-values.yaml"], [RELEASE_NAMESPACE, MONITORING]),
    "networkPolicy off renders none": (["--set", "networkPolicy.enabled=false"], None),
    "gateway-only admits the gateway and the test pod, nothing else": (GATEWAY_ONLY, [_gateway("default"), TEST_POD]),
    "gateway-only in another namespace": (
        [*GATEWAY_ONLY, "--set", "networkPolicy.gatewayOnly.namespace=agent-gateway"],
        [_gateway("agent-gateway"), TEST_POD],
    ),
    "gateway-only keeps additionalIngress, for approvers": (
        [*GATEWAY_ONLY, "--set-json", f"networkPolicy.additionalIngress={json.dumps([APPROVERS])}"],
        [_gateway("default"), TEST_POD, APPROVERS],
    ),
    "gateway-only accepts MCP_TRUSTED_HOSTS from extraEnv": (
        [*GATEWAY_ONLY[:-2], "--set-json", 'extraEnv=[{"name":"MCP_TRUSTED_HOSTS","value":"agents-gw:10001"}]'],
        [_gateway("default"), TEST_POD],
    ),
}

# name -> (helm args, a phrase the failure must contain).
REFUSED: dict[str, tuple[list[str], str]] = {
    "gateway-only with an empty podSelector": (
        [*GATEWAY_ONLY, "--set-json", "networkPolicy.gatewayOnly.podSelector={}"],
        "networkPolicy.gatewayOnly.podSelector is empty",
    ),
    "gateway-only with allowMonitoring on": (
        [*GATEWAY_ONLY, "--set", "networkPolicy.allowMonitoring=true"],
        "networkPolicy.allowMonitoring is true",
    ),
    "gateway-only without trusted hosts": (
        [*GATEWAY_ONLY, "--set-json", "config.trustedHosts=[]"],
        "config.trustedHosts is empty",
    ),
    "gateway-only with the NetworkPolicy off": (
        [*GATEWAY_ONLY, "--set", "networkPolicy.enabled=false"],
        "networkPolicy.enabled is false",
    ),
}


def _render(helm: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([helm, "template", "t", CHART, *args], capture_output=True, text=True, check=False)


def _ingress(manifest: str) -> list[dict[str, object]] | None:
    policies = [doc for doc in yaml.safe_load_all(manifest) if doc and doc["kind"] == "NetworkPolicy"]
    if not policies:
        return None
    [policy] = policies
    return policy["spec"]["ingress"]


def main() -> int:
    helm = sys.argv[1] if len(sys.argv) > 1 else "helm"
    failures: list[str] = []

    for name, (args, expected) in RENDERS.items():
        result = _render(helm, args)
        if result.returncode != 0:
            failures.append(f"{name}: did not render: {result.stderr.strip()}")
            continue
        got = _ingress(result.stdout)
        if got != expected:
            failures.append(f"{name}: ingress is {got!r}, expected {expected!r}")
        else:
            print(f"ok  {name}")

    for name, (args, phrase) in REFUSED.items():
        result = _render(helm, args)
        if result.returncode == 0:
            failures.append(f"{name}: rendered, and it must fail")
        elif phrase not in result.stderr:
            failures.append(f"{name}: failed without saying {phrase!r}: {result.stderr.strip()}")
        else:
            print(f"ok  {name}: refused")

    for failure in failures:
        print(f"::error::{failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
