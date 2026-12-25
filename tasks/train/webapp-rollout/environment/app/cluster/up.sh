#!/bin/bash
# Starts a Kubernetes API server for development on https://127.0.0.1:6443, with everything in /tmp/cluster.
# There is no controller manager, scheduler or kubelet: see cluster/kubelet.py. Stop it with cluster/down.sh.
set -e
D=/tmp/cluster
if [ -f $D/pids ]; then "$(dirname "$0")/down.sh"; fi
rm -rf /tmp/cluster && mkdir -p $D ~/.kube
openssl genrsa -out $D/sa.key 2048 2> /dev/null
echo 'admin-token,admin,1,"system:masters"' > $D/tokens.csv
setsid etcd --data-dir $D/etcd --unsafe-no-fsync --listen-peer-urls http://127.0.0.1:2380 \
    --listen-client-urls http://127.0.0.1:2379 --advertise-client-urls http://127.0.0.1:2379 \
    < /dev/null > $D/etcd.log 2>&1 &
echo $! > $D/pids
setsid kube-apiserver --etcd-servers http://127.0.0.1:2379 --cert-dir $D/certs \
    --bind-address 127.0.0.1 --advertise-address 127.0.0.1 --secure-port 6443 \
    --token-auth-file $D/tokens.csv --authorization-mode RBAC \
    --service-account-key-file $D/sa.key --service-account-signing-key-file $D/sa.key \
    --service-account-issuer https://kubernetes.default.svc --service-cluster-ip-range 10.0.0.0/24 \
    --disable-admission-plugins ServiceAccount < /dev/null > $D/apiserver.log 2>&1 &
echo $! >> $D/pids
kubectl config set-cluster dev --server https://127.0.0.1:6443 --insecure-skip-tls-verify > /dev/null
kubectl config set-credentials admin --token admin-token > /dev/null
kubectl config set-context dev --cluster dev --user admin > /dev/null
kubectl config use-context dev > /dev/null
for _ in $(seq 300); do
    if kubectl get --raw /readyz > /dev/null 2>&1; then echo "the API server is ready"; exit 0; fi
    sleep 0.2
done
echo "the API server did not start, see $D/apiserver.log" >&2
exit 1
