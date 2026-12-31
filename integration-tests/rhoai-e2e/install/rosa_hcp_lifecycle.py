#!/usr/bin/env python3
"""ROSA HCP lifecycle for rhoai-e2e on external clusters (EC2-level start/stop).

At PLR start we bring an existing external cluster up before install/tests run (a
hibernated one is resumed). Cluster creation is a prerequisite - the S3 install-data
path only loads credentials for an existing cluster; it does not create one.
At PLR end the cluster is stopped (shutdown) only when STOP_CLUSTER_POST_BUILD=true.

Mirrors the cluster-operations skill hibernation path: hosted clusters cannot be
stopped via OCM/rosa (``rosa hibernate cluster`` is unsupported on HCP), so the
worker EC2 instances are stopped (hibernate) or terminated so the machine pools
provision replacements (start). EC2 API terms are start/stop/terminate; "resume"
is used only in prose to mean "bring an existing cluster back up".

"Zero running worker EC2s" is not a supported NodePool scale-to-zero
(KCS 7135707; RHAI-60313 proposed).

Start is automatic for external (non-EPHC) clusters: if every worker of the
cluster is in ``stopped`` state, terminate them and wait for replacements.
Stop is opt-in only (STOP_CLUSTER_POST_BUILD=true); otherwise the cluster stays
running.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from install.kubeconfig_cluster_label import cluster_label_from_kubeconfig
from k8s.external_kubeconfig import _PIPELINE_RUN_FINALLY_PHASE_REASONS, wait_for_external_cluster_idle
from k8s.rosa_hcp_install_credentials import _ensure_boto3
from k8s.vault_runtime import VAULT_AUTH_MOUNT, load_hcp_install_aws_credentials, load_ocm_access_token
from steps.tekton_incluster import namespace_from_env, pipeline_run_name_from_env
from suite.errors import AppError
from suite.its_trigger_params import is_external_cluster_source, is_s3_install_cluster_source, s3_install_cluster_name

DEFAULT_AWS_REGION = "us-west-2"
CLUSTER_NAME_MARKER = ".rhoai-e2e-rosa-hcp-cluster-name"
DEFAULT_OCM_URL = "https://api.openshift.com"
DEFAULT_START_TIMEOUT_SEC = 2400
DEFAULT_STOP_TIMEOUT_SEC = 600
# Konflux forbids runAfter under spec.finally (admission webhook), so the finally
# stop waits for the .collect-diagnostics-done marker on the shared workspace
# (same pattern as publish-results) and aborts when the marker does not appear
# in time. Set the wait to 0 to skip the wait.
DEFAULT_STOP_WAIT_DIAGNOSTICS_SEC = 600
_POLL_START_SEC = 30
_POLL_STOP_SEC = 15
_INSTANCE_STATES = ("pending", "running", "stopping", "stopped")


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _marker_file(tests_shared: str, name: str) -> Path:
    return Path(tests_shared) / name


def _read_marker(tests_shared: str, name: str) -> str:
    marker = _marker_file(tests_shared, name)
    if not marker.is_file():
        return ""
    try:
        return marker.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_marker(tests_shared: str, name: str, content: str) -> None:
    if not tests_shared:
        return
    try:
        Path(tests_shared).mkdir(parents=True, exist_ok=True)
        _marker_file(tests_shared, name).write_text(f"{content}\n", encoding="utf-8")
    except OSError as exc:
        print(f"WARN: could not write marker {name}: {exc}", flush=True)


def resolve_rosa_hcp_cluster_name(cluster_source: str, bootstrap_kubeconfig: Path | None = None) -> str:
    override = _env("ROSA_HCP_CLUSTER_NAME")
    if override:
        return override
    source = (cluster_source or "").strip()
    if is_s3_install_cluster_source(source):
        return s3_install_cluster_name(source)
    if bootstrap_kubeconfig is not None and bootstrap_kubeconfig.is_file():
        try:
            label = cluster_label_from_kubeconfig(bootstrap_kubeconfig)
            if label:
                return label
        except Exception as exc:
            print(f"WARN: cluster label from kubeconfig failed: {exc}")
    tests_shared = _env("TESTS_SHARED")
    if tests_shared:
        marked = _read_marker(tests_shared, CLUSTER_NAME_MARKER)
        if marked:
            return marked
    return ""


def _aws_region() -> str:
    return _env("ROSA_HCP_AWS_REGION") or _env("AWS_DEFAULT_REGION") or DEFAULT_AWS_REGION


def _ec2_client(aws_env: dict[str, str]):
    _ensure_boto3()
    import boto3

    kwargs: dict[str, str] = {
        "region_name": _aws_region(),
        "aws_access_key_id": aws_env["AWS_ACCESS_KEY_ID"],
        "aws_secret_access_key": aws_env["AWS_SECRET_ACCESS_KEY"],
    }
    session_token = aws_env.get("AWS_SESSION_TOKEN", "").strip()
    if session_token:
        kwargs["aws_session_token"] = session_token
    return boto3.client("ec2", **kwargs)


def _worker_instances(ec2, cluster_name: str, states: tuple[str, ...]) -> list[dict]:
    workers: list[dict] = []
    next_token: str | None = None
    while True:
        kwargs: dict = {
            "Filters": [
                {"Name": "tag:api.openshift.com/name", "Values": [cluster_name]},
                {"Name": "instance-state-name", "Values": list(states)},
            ]
        }
        if next_token:
            kwargs["NextToken"] = next_token
        response = ec2.describe_instances(**kwargs)
        for reservation in response.get("Reservations", []):
            for instance in reservation.get("Instances", []):
                profile = (instance.get("IamInstanceProfile") or {}).get("Arn", "")
                if "worker" not in profile.lower():
                    continue
                workers.append(instance)
        next_token = response.get("NextToken")
        if not next_token:
            break
    return workers


def _instance_id(instance: dict) -> str:
    return str(instance.get("InstanceId", "") or "")


def _instance_state(instance: dict) -> str:
    return str((instance.get("State") or {}).get("Name", "") or "")


def _ocm_url() -> str:
    return _env("ROSA_HCP_OCM_URL") or DEFAULT_OCM_URL


def _ocm_node_pool() -> str:
    return _env("ROSA_HCP_NODE_POOL") or "workers"


def _ocm_request(token: str, method: str, path: str, body: dict | None = None) -> dict:
    url = _ocm_url().rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/merge-patch+json" if method.upper() == "PATCH" else "application/json"
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8") or ""
    return json.loads(raw) if raw.strip() else {}


def _ocm_cluster_id(token: str, cluster: str) -> str:
    query = urllib.parse.quote(f"name='{cluster}'")
    doc = _ocm_request(token, "GET", f"/api/clusters_mgmt/v1/clusters?search={query}")
    for item in doc.get("items") or []:
        cid = str(item.get("id") or "")
        if cid:
            return cid
    return ""


def _ocm_pool_state(token: str, cluster_id: str, pool: str) -> dict:
    return _ocm_request(token, "GET", f"/api/clusters_mgmt/v1/clusters/{cluster_id}/node_pools/{pool}")


def _ocm_pool_replicas(token: str, cluster_id: str, pool: str, replicas: int) -> dict:
    return _ocm_request(token, "PATCH", f"/api/clusters_mgmt/v1/clusters/{cluster_id}/node_pools/{pool}", {"replicas": int(replicas)})


def _pool_blocked_by_budget(pool_state: dict) -> bool:
    message = str((pool_state.get("status") or {}).get("message") or "")
    return "maxUnhealthy" in message


def _ocm_nudge(cluster: str) -> tuple[bool, int | None]:
    """Unblock a fully-hibernated pool: scale replicas down one, then back up.

    The machine-set controller refuses to provision replacements once unhealthy
    machines exceed maxUnhealthy (3-of-3 dead on a 3-replica pool, budget 2).
    Deleting one dead machine brings the count back inside budget and lets the
    reconciler replace the rest. Returns (ok, desired_replicas) - True when the
    pool is healthy or the nudge was issued; False with None when a pre-mutation
    failure prevented the nudge (caller may retry); False with the desired replica
    count when a scale-down PATCH was attempted (caller must not re-nudge).
    """
    if _env("ROSA_HCP_OCM_NUDGE", "true") != "true":
        print("WARN: ROSA_HCP_OCM_NUDGE != true; skipping OCM pool nudge", flush=True)
        return False, None
    token = load_ocm_access_token(auth_dir=VAULT_AUTH_MOUNT)
    if not token:
        print(
            "WARN: OCM API token unavailable (Vault apps/data/rhods-ci/openshift:ocm-api-token; "
            "override with ROSA_HCP_OCM_TOKEN); cannot nudge the node pool",
            flush=True,
        )
        return False, None
    pool = _ocm_node_pool()
    try:
        cluster_id = _ocm_cluster_id(token, cluster)
        if not cluster_id:
            print(f"WARN: OCM cluster {cluster!r} not found", flush=True)
            return False, None
        state = _ocm_pool_state(token, cluster_id, pool)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        print(f"WARN: OCM pool read failed for {cluster!r}: {exc}", flush=True)
        return False, None
    desired = int(state.get("replicas") or 3)
    current = int((state.get("status") or {}).get("current_replicas") or 0)
    if current >= desired:
        print(f"OCM pool {pool!r}: {current}/{desired} current; no nudge needed", flush=True)
        return True, desired
    down = max(2, desired - 1)
    print(f"OCM pool {pool!r}: behind ({current}/{desired}); nudging {desired} -> {down} -> {desired}", flush=True)
    try:
        _ocm_pool_replicas(token, cluster_id, pool, down)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        # The request may have landed remotely despite the local error; always
        # attempt restoration so the pool is not silently left at the reduced count.
        print(f"WARN: OCM scale-down to {down} failed ({exc}); attempting restore to {desired}", flush=True)
        _ocm_try_restore(token, cluster_id, pool, desired)
        return False, desired
    try:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            state = _ocm_pool_state(token, cluster_id, pool)
            current = int((state.get("status") or {}).get("current_replicas") or 0)
            print(f"nudge wait: {current}/{down}", flush=True)
            if current >= down:
                break
            time.sleep(20)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        print(f"WARN: OCM nudge poll failed for {cluster!r}: {exc}", flush=True)
    finally:
        # Restore the original size no matter what happened after the scale-down;
        # otherwise the pool is left under-provisioned.
        if not _ocm_try_restore(token, cluster_id, pool, desired):
            return False, desired
    return True, desired


def _ocm_try_restore(token: str, cluster_id: str, pool: str, desired: int) -> bool:
    try:
        _ocm_pool_replicas(token, cluster_id, pool, desired)
        print(f"OCM pool {pool!r}: scaled back to {desired}; machine-set will provision replacements", flush=True)
        return True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        print(
            f"ERROR: OCM pool restore to {desired} failed for pool {pool!r}: {exc}; pool may be left short - restore manually",
            flush=True,
        )
        return False


def _rosa_hcp_identity(cluster_source: str, cluster: str) -> str:
    """Return "s3" | "ocm" | "unknown" for the cluster's ROSA HCP identity.

    An S3 install-data source is a ROSA HCP cluster by construction. For
    tenant-Secret sources, confirm via OCM that a cluster of that name exists
    and that its record has hypershift.enabled=true. Unknown (no OCM access,
    not found, or not hypershift) means "do not touch".
    """
    if is_s3_install_cluster_source((cluster_source or "").strip()):
        return "s3"
    token = load_ocm_access_token(auth_dir=VAULT_AUTH_MOUNT)
    if not token:
        return "unknown"
    try:
        cluster_id = _ocm_cluster_id(token, cluster)
        if not cluster_id:
            return "unknown"
        record = _ocm_request(token, "GET", f"/api/clusters_mgmt/v1/clusters/{cluster_id}")
    except Exception as exc:
        print(f"WARN: OCM identity check for {cluster!r} failed: {exc}", flush=True)
        return "unknown"
    if (record.get("hypershift") or {}).get("enabled") is True:
        return "ocm"
    return "unknown"


def _wait_for_replacements(
    ec2,
    cluster: str,
    target_running: int,
    *,
    nudge_attempted: bool = False,
    handled: set[str] | None = None,
) -> int:
    timeout = _env_int("ROSA_HCP_START_TIMEOUT_SEC", DEFAULT_START_TIMEOUT_SEC)
    deadline = time.monotonic() + timeout
    nudged = nudge_attempted
    handled_ids = set(handled) if handled is not None else set()
    while time.monotonic() < deadline:
        try:
            current = _worker_instances(ec2, cluster, _INSTANCE_STATES)
        except Exception as exc:
            print(f"WARN: EC2 describe-instances during start wait failed: {exc}")
            time.sleep(_POLL_START_SEC)
            continue
        # A worker that flips to stopped mid-wait (including replacement
        # machines created by the pool) needs the same terminate-and-replace
        # treatment. The running target stays fixed at the original capacity;
        # replacement machines are expected to be healed by the pool itself.
        newly_stopped = [
            _instance_id(i)
            for i in current
            if _instance_state(i) == "stopped" and _instance_id(i) not in handled_ids
        ]
        if newly_stopped:
            print(f"terminating {len(newly_stopped)} worker(s) that turned stopped mid-wait: {', '.join(newly_stopped)}", flush=True)
            try:
                ec2.terminate_instances(InstanceIds=newly_stopped)
            except Exception as exc:
                print(f"WARN: EC2 terminate-instances failed mid-wait; will retry next poll: {exc}")
            else:
                handled_ids.update(newly_stopped)
        target = target_running
        states = [_instance_state(i) for i in current]
        running = states.count("running")
        pending = states.count("pending")
        transient = states.count("stopping") + states.count("stopped")
        print(f"start wait: running={running}/{target} pending={pending} stopping/stopped={transient}", flush=True)
        if running >= target and pending == 0 and transient == 0:
            print(f"ROSA HCP cluster {cluster!r}: replacement workers running")
            return 0
        if not nudged and running == 0 and pending == 0 and transient == 0:
            # Fully-dead pool: the machine-set may be blocked by maxUnhealthy; the
            # OCM nudge is harmless when the pool is healthy and a no-op otherwise.
            ok, attempted = _ocm_nudge(cluster)
            if ok or attempted is not None:
                # Nudge issued (or a PATCH was attempted on the pool): do not
                # scale down again.
                nudged = True
            # Pre-mutation failure (token/read/cluster-id): keep nudged False so a
            # later poll retries the remediation within the start deadline.
            else:
                print("WARN: OCM nudge not issued; will retry within the start deadline", flush=True)
        time.sleep(_POLL_START_SEC)
    print(f"ERROR: timed out after {timeout}s waiting for ROSA HCP cluster {cluster!r} workers to come up", file=sys.stderr)
    print(
        "Hint: the pool is likely blocked by the maxUnhealthy remediation budget after full\n"
        "hibernation. If the automatic OCM nudge did not run (no token readable by this\n"
        "pipeline), nudge the node pool manually as an OCM operator:\n"
        "  PATCH /api/clusters_mgmt/v1/clusters/<cluster-id>/node_pools/workers {\"replicas\": 2}\n"
        "  PATCH /api/clusters_mgmt/v1/clusters/<cluster-id>/node_pools/workers {\"replicas\": 3}\n"
        "or expose an OCM token to the pipeline (ROSA_HCP_OCM_TOKEN, or the AppRole must be\n"
        "able to read apps/data/rhods-ci/openshift:ocm-api-token).",
        file=sys.stderr,
    )
    return 1


def start(cluster_source: str, bootstrap_kubeconfig: Path | None = None) -> int:
    if not is_external_cluster_source(cluster_source):
        print("CLUSTER_SOURCE is empty or EPHC; no ROSA HCP lifecycle action")
        return 0
    cluster = resolve_rosa_hcp_cluster_name(cluster_source, bootstrap_kubeconfig)
    if not cluster:
        print(f"WARN: could not resolve ROSA HCP cluster name from CLUSTER_SOURCE={cluster_source!r}; skipping start")
        return 0
    # Record the resolved name for the finally stop (covers tenant-Secret sources
    # even if the refreshed kubeconfig is missing later).
    _write_marker(_env("TESTS_SHARED"), CLUSTER_NAME_MARKER, cluster)
    aws_env = load_hcp_install_aws_credentials(auth_dir=VAULT_AUTH_MOUNT)
    if not aws_env.get("AWS_ACCESS_KEY_ID") or not aws_env.get("AWS_SECRET_ACCESS_KEY"):
        print("WARN: Vault AWS credentials unavailable; cannot check for a stopped ROSA HCP cluster; proceeding")
        return 0
    try:
        ec2 = _ec2_client(aws_env)
        workers = _worker_instances(ec2, cluster, _INSTANCE_STATES)
    except Exception as exc:
        print(f"ERROR: EC2 describe-instances failed for cluster {cluster!r}: {exc}", file=sys.stderr)
        return 1
    stopped = [i for i in workers if _instance_state(i) == "stopped"]
    running_before = sum(1 for i in workers if _instance_state(i) == "running")
    if not stopped:
        if not workers:
            # Fully-dead pool: nothing to terminate. Only attempt the OCM nudge for
            # a confirmed ROSA HCP cluster - other external clusters (e.g. tenant
            # Secrets whose name has no hypershift record) must be left alone.
            identity = _rosa_hcp_identity(cluster_source, cluster)
            if identity == "unknown":
                print(
                    f"cluster {cluster!r} (source {cluster_source!r}) is not a confirmed ROSA HCP cluster; "
                    "leaving it unchanged",
                    flush=True,
                )
                return 0
            nudge_ok, desired = _ocm_nudge(cluster)
            if not nudge_ok:
                print(
                    f"ERROR: no worker instances visible for ROSA HCP cluster {cluster!r} and the OCM nudge\n"
                    "failed or is unavailable. Refresh the ocm-api-token in Vault (same as the Jenkins rebuild\n"
                    "flow) or expose ROSA_HCP_OCM_TOKEN; or nudge the node pool manually (2 then 3 replicas).",
                    file=sys.stderr,
                )
                return 1
            print("OCM nudge issued; waiting for replacement workers ...", flush=True)
            return _wait_for_replacements(ec2, cluster, desired or 3, nudge_attempted=True)
        transitioning = [i for i in workers if _instance_state(i) in ("pending", "stopping")]
        if transitioning:
            # Mid-resume from another attempt: wait for the transitional workers
            # instead of reporting success while nothing is running.
            target = running_before + len(transitioning)
            print(
                f"ROSA HCP cluster {cluster!r}: no stopped workers; {len(transitioning)} pending/stopping "
                f"worker(s); waiting for them to become running (target {target}) ...",
                flush=True,
            )
            return _wait_for_replacements(ec2, cluster, target, handled=set())
        print(f"ROSA HCP cluster {cluster!r}: no stopped workers ({len(workers)} worker instance(s) visible); nothing to start")
        return 0
    transitional = [i for i in workers if _instance_state(i) in ("pending", "stopping")]
    target_running = running_before + len(stopped) + len(transitional)
    ids = [_instance_id(i) for i in stopped]
    print(f"ROSA HCP cluster {cluster!r}: terminating {len(ids)} stopped worker(s) so machine pools provision replacements: {', '.join(ids)}", flush=True)
    try:
        ec2.terminate_instances(InstanceIds=ids)
    except Exception as exc:
        print(f"ERROR: EC2 terminate-instances failed for {cluster!r}: {exc}", file=sys.stderr)
        return 1
    return _wait_for_replacements(ec2, cluster, target_running, handled=set(ids))


def _wait_for_diagnostics_marker(tests_payload_dir: str, timeout: int) -> bool:
    marker = Path(tests_payload_dir) / ".collect-diagnostics-done"
    if timeout <= 0:
        return True
    if marker.is_file():
        print(f"collect-diagnostics marker already present ({marker})", flush=True)
        return True
    print(f"waiting up to {timeout}s for collect-diagnostics marker {marker} ...", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker.is_file():
            print("collect-diagnostics marker found", flush=True)
            return True
        time.sleep(2)
    print(f"ERROR: collect-diagnostics marker not found after {timeout}s;", flush=True)
    print("refusing to stop workers while diagnostics may still be collecting (abort stop)", flush=True)
    return False


def _lock_marker_path(tests_shared: str) -> Path:
    return Path(tests_shared) / ".rhoai-e2e-cluster-acquired"


def _lock_marker_acquired(tests_shared: str) -> bool:
    return _lock_marker_path(tests_shared).is_file()


def stop(cluster_source: str, bootstrap_kubeconfig: Path | None = None) -> int:
    if not is_external_cluster_source(cluster_source):
        print("CLUSTER_SOURCE is empty or EPHC; no ROSA HCP lifecycle action")
        return 0
    # Check ownership before waiting on diagnostics: a run that failed before
    # acquisition returns immediately instead of idling through the marker wait.
    tests_shared = _env("TESTS_SHARED")
    if tests_shared and not _lock_marker_acquired(tests_shared):
        # This PLR never passed external-cluster-ready's idle-lock wait (e.g. it
        # failed before acquisition while another run owns the shared cluster) —
        # do not stop its workers.
        print(
            f"external-cluster-ready idle-lock not acquired by this run (no {_lock_marker_path(tests_shared)});"
            " refusing to stop shared ROSA HCP workers",
            flush=True,
        )
        return 0
    tests_payload_dir = _env("TESTS_PAYLOAD_DIR")
    if tests_payload_dir:
        marker_ok = _wait_for_diagnostics_marker(
            tests_payload_dir,
            _env_int("ROSA_HCP_STOP_WAIT_DIAGNOSTICS_SEC", DEFAULT_STOP_WAIT_DIAGNOSTICS_SEC),
        )
        if not marker_ok:
            return 1
    # A run that co-joined with FORCE_CLUSTER_RUN (or any leftover active run on
    # the same cluster) must not stop workers in use by the other run. The Konflux
    # idle check is mandatory: if the namespace cannot be resolved the stop is
    # refused (the pipeline wires NAMESPACE explicitly).
    namespace = namespace_from_env(required=False)
    if not namespace:
        print("cannot determine the Konflux namespace; refusing to stop shared ROSA HCP workers", flush=True)
        return 0
    try:
        plr_name = _env("PIPELINE_RUN_NAME") or pipeline_run_name_from_env(required=False)
        # A run in StoppedRunningFinally/CancelledRunningFinally (no completionTime yet)
        # may still be collecting diagnostics on the cluster; treat it as active so this
        # stop does not power down workers from under it. Scoped to stop - the shared
        # idle helper used by start/assert is unchanged.
        wait_for_external_cluster_idle(
            namespace=namespace,
            cluster_source=cluster_source,
            cluster_id="",
            exclude_pipelinerun=plr_name,
            force=False,
            timeout_sec=0,
            poll_interval_sec=5,
            extra_active_reasons=_PIPELINE_RUN_FINALLY_PHASE_REASONS,
        )
    except AppError as exc:
        print(f"refusing to stop shared ROSA HCP workers on {cluster_source!r}: {exc}", flush=True)
        return 0
    except Exception as exc:
        print(f"WARN: could not verify other users of {cluster_source!r}; refusing to stop: {exc}", flush=True)
        return 0
    cluster = resolve_rosa_hcp_cluster_name(cluster_source, bootstrap_kubeconfig)
    if not cluster:
        print(f"WARN: could not resolve ROSA HCP cluster name from CLUSTER_SOURCE={cluster_source!r}; skipping stop")
        return 0
    aws_env = load_hcp_install_aws_credentials(auth_dir=VAULT_AUTH_MOUNT)
    if not aws_env.get("AWS_ACCESS_KEY_ID") or not aws_env.get("AWS_SECRET_ACCESS_KEY"):
        print("WARN: Vault AWS credentials unavailable; cannot stop ROSA HCP cluster; leaving it running")
        return 0
    try:
        ec2 = _ec2_client(aws_env)
    except Exception as exc:
        print(f"ERROR: EC2 client setup failed for cluster {cluster!r}: {exc}", file=sys.stderr)
        return 1
    timeout = _env_int("ROSA_HCP_STOP_TIMEOUT_SEC", DEFAULT_STOP_TIMEOUT_SEC)
    deadline = time.monotonic() + timeout
    requested: set[str] = set()
    while time.monotonic() < deadline:
        try:
            current = _worker_instances(ec2, cluster, ("running", "pending", "stopping", "stopped"))
        except Exception as exc:
            print(f"WARN: EC2 describe-instances during stop wait failed: {exc}")
            time.sleep(_POLL_STOP_SEC)
            continue
        running_ids = [
            _instance_id(i)
            for i in current
            if _instance_state(i) == "running" and _instance_id(i) not in requested
        ]
        if running_ids:
            print(f"ROSA HCP cluster {cluster!r}: stopping {len(running_ids)} worker(s): {', '.join(running_ids)}", flush=True)
            try:
                ec2.stop_instances(InstanceIds=running_ids)
            except Exception as exc:
                print(f"ERROR: EC2 stop-instances failed for {cluster!r}: {exc}", file=sys.stderr)
                return 1
            requested.update(running_ids)
            time.sleep(_POLL_STOP_SEC)
            continue
        states = [_instance_state(i) for i in current]
        if not any(s in ("running", "pending", "stopping") for s in states):
            print(f"ROSA HCP cluster {cluster!r}: all workers stopped")
            return 0
        print(f"stop wait: {', '.join(states)}", flush=True)
        time.sleep(_POLL_STOP_SEC)
    print(f"ERROR: timed out after {timeout}s waiting for ROSA HCP cluster {cluster!r} workers to stop", file=sys.stderr)
    return 1


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("start", "stop"):
        print("usage: python -m install.rosa_hcp_lifecycle {start|stop}", file=sys.stderr)
        return 2
    cluster_source = _env("CLUSTER_SOURCE")
    bootstrap = Path(_env("KUBECONFIG_BOOTSTRAP", "/credentials/bootstrap/kubeconfig"))
    try:
        if sys.argv[1] == "start":
            return start(cluster_source, bootstrap)
        return stop(cluster_source, bootstrap)
    except Exception as exc:
        print(f"ERROR: rosa_hcp_lifecycle {sys.argv[1]} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
