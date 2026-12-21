#!/usr/bin/env bash
# deploy/kubernetes/router.yaml on a kind cluster, in demo mode, so nothing is sent to Jev. It checks
# what reading the file cannot: that the pod starts under its security context and becomes ready, that
# the network policy holds, and that replacing the pod does not cut an answer.
#
# It creates its own cluster and talks only to that cluster's context, never the current one.
set -euo pipefail
cd "$(dirname "$0")/.."
. e2e/kind.env
k() { kubectl --context "kind-$KIND_CLUSTER" "$@"; }
ok() { echo "ok   $*"; }
fail() { echo "FAIL $*"; exit 1; }
image=$(sed -n 's/^ *image: //p' deploy/kubernetes/router.yaml)

kind create cluster --name "$KIND_CLUSTER" --image "$KIND_NODE_IMAGE" --wait 120s
# The manifest is applied as it is: the cluster has its image before it is ever published.
docker build -t "$image" .
kind load docker-image --name "$KIND_CLUSTER" "$image"
k create secret generic jev-router --from-literal=ROUTER_API_KEY=made-up-for-this-cluster
# A Service named router would put ROUTER_PORT=tcp://... in every pod's environment, unless the
# manifest turns those variables off.
k create service clusterip router --tcp=80:80
k apply -f deploy/kubernetes/router.yaml
for pod in client stranger; do
  k run "$pod" --image="$image" --labels="jev-router-client=$([ $pod = client ] && echo true || echo no)" \
    --command -- sleep infinity
done
k wait --for=condition=Ready pod/client pod/stranger --timeout=60s
k rollout status deployment/jev-router --timeout=90s
ok "the pod starts under its security context and is ready, beside a Service named router"

for pod in client stranger; do k exec -i "$pod" -- sh -c 'cat > /tmp/ask.py' < e2e/ask.py; done
# The policy's agent learns of a new pod a moment after it starts; refusing it until then is right.
for _ in $(seq 10); do
  answer=$(k exec client -- python /tmp/ask.py made-up-for-this-cluster)
  [ "$answer" = unreachable ] || break
done
[ "$answer" = "200 retrieve done" ] || fail "a client got: $answer"
[ "$(k exec client -- python /tmp/ask.py wrong)" = 401 ] || fail "a wrong key is not refused"
ok "a pod with the client label gets an answer with the key from the Secret, and 401 without it"
[ "$(k exec stranger -- python /tmp/ask.py made-up-for-this-cluster)" = unreachable ] \
  || fail "the network policy lets any pod in"
ok "a pod without the label does not reach the router"

k exec client -- python /tmp/ask.py made-up-for-this-cluster --repeat 30 > /tmp/during & asking=$!
sleep 2
k rollout restart deployment/jev-router
k rollout status deployment/jev-router --timeout=90s
kill -0 "$asking" 2> /dev/null || fail "the questions ended before the rollout did: this proves nothing"
wait "$asking" || true
sort /tmp/during | uniq -c
[ "$(sort -u /tmp/during)" = "200 retrieve done" ] || fail "the rollout broke a request"
ok "every question asked during a rollout was answered"
