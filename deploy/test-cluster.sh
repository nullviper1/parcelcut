#!/usr/bin/env bash
# This integration test only creates resources in a fresh, disposable kind cluster.
set -euo pipefail
test -x "$RUNNER_TEMP/kind"
export KUBECONFIG="$RUNNER_TEMP/pc-kubeconfig"
KIND="$RUNNER_TEMP/kind"
"$KIND" create cluster --name pc-test --wait 140s --image kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5
trap '"$KIND" delete cluster --name pc-test' EXIT
test "$(kubectl config current-context)" = kind-pc-test
docker pull postgres:17-alpine
# Export only the runner architecture. Multi-platform indexes can reference
# layers that are absent from the hosted Docker containerd content store.
for image in parcelcut:local postgres:17-alpine; do
  archive="$RUNNER_TEMP/${image%%:*}.tar"
  docker image save --platform linux/amd64 --output "$archive" "$image"
  "$KIND" load image-archive "$archive" --name pc-test
done
kubectl create namespace pc-trial
pc() { kubectl --namespace pc-trial "$@"; }
trap 'pc get pods -o wide || true; pc get events --sort-by=.metadata.creationTimestamp | tail -20 || true' ERR
umask 077
python -c 'from pathlib import Path; import secrets; p=secrets.token_urlsafe(32); Path("private/password").write_text(p); Path("private/url").write_text("postgresql+psycopg://merchant:"+p+"@pc-postgres:5432/ledger")'
pc create secret generic pc-test --from-file=password=private/password
pc create secret generic parcelcut-database --from-file=url=private/url
pc create configmap parcelcut-config --from-file=private/demo/config/
pc create configmap parcelcut-pin --from-file=root.pub=private/demo/root.pub
pc apply -f deploy/env.yaml
pc apply -f deploy/test-postgres.yaml
pc rollout status deployment/pc-postgres --timeout=120s
pc apply -f deploy/cluster.yaml
pc wait --for=condition=complete job/parcelcut-init --timeout=120s
pc rollout status deployment/parcelcut --timeout=160s
test "$(pc get deployment parcelcut -o jsonpath='{.status.readyReplicas}')" = 2
verify_pod() {
  local name="$1"
  shift
  kubectl --namespace pc-trial port-forward "pod/$name" 18377:8377 > "$RUNNER_TEMP/pc-forward.log" 2>&1 &
  local forward=$!
  for attempt in $(seq 1 25); do
    if curl -fsS http://127.0.0.1:18377/ready >/dev/null 2>&1; then break; fi
    sleep 1
  done
  python -m scripts.smoke --url http://127.0.0.1:18377 "$@"
  kill "$forward" || true
  wait "$forward" || true
}
mapfile -t pods < <(pc get pods -l app=parcelcut -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}')
test "${#pods[@]}" = 2
verify_pod "${pods[0]}"
verify_pod "${pods[1]}" --restart
pc rollout restart deployment/parcelcut
pc rollout status deployment/parcelcut --timeout=160s
verify_pod "$(pc get pods -l app=parcelcut --field-selector=status.phase=Running -o json | python -c 'import sys,json;print(next(p["metadata"]["name"] for p in json.load(sys.stdin)["items"] if not p["metadata"].get("deletionTimestamp")))')" --restart
echo 'Two replicas and a rolling restart verified'
