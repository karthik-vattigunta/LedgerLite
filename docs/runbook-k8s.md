# LedgerLite on Kubernetes: runbook

## One-time setup (kind)
```bash
kind create cluster --name ledgerlite
kubectl apply -f deploy/k8s/base/00-namespace.yaml
kubectl create secret generic postgres-credentials -n ledgerlite \
  --from-literal=POSTGRES_USER=ledger \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 16)"
helm repo add traefik https://traefik.github.io/charts && helm repo update
helm install traefik traefik/traefik --namespace traefik --create-namespace
docker build -t ledgerlite-accounts:dev .
kind load docker-image ledgerlite-accounts:dev --name ledgerlite
```

## Deploy (dev)
```bash
kubectl diff -k deploy/k8s/overlays/dev      # review the changes first
kubectl apply -k deploy/k8s/overlays/dev
kubectl rollout status deployment/accounts -n ledgerlite
```

## Reach the API (through the ingress)
```bash
kubectl port-forward -n traefik svc/traefik 8080:80
curl -H "Host: ledgerlite.local" http://127.0.0.1:8080/v1/health
```

## Rolling update
Preferred: change `newTag:` in `deploy/k8s/overlays/dev/kustomization.yaml`, then:
```bash
kubectl apply -k deploy/k8s/overlays/dev
kubectl rollout status deployment/accounts -n ledgerlite
```
Quick (causes drift from Git, so re-apply -k afterwards):
```bash
kubectl set image deployment/accounts accounts=ledgerlite-accounts:<tag> -n ledgerlite
kubectl annotate deployment/accounts kubernetes.io/change-cause="<why>" -n ledgerlite --overwrite
kubectl rollout status deployment/accounts -n ledgerlite
```
Safety: `maxUnavailable: 0` + readiness probe = old pods keep serving until new pods are Ready.
Tested: a broken image (`ImagePullBackOff`) never received traffic; the old pod kept serving.

## Rollback
```bash
kubectl rollout history deployment/accounts -n ledgerlite
kubectl rollout undo deployment/accounts -n ledgerlite                    # previous revision
kubectl rollout undo deployment/accounts -n ledgerlite --to-revision=<N>  # a specific one
kubectl apply -k deploy/k8s/overlays/dev                                  # afterwards: make the cluster match Git again
```

## Troubleshooting
```bash
kubectl get pods -n ledgerlite
kubectl get events -n ledgerlite --sort-by=.lastTimestamp | tail
kubectl describe pod <pod> -n ledgerlite
kubectl logs deploy/accounts -n ledgerlite
```

| Symptom | Likely cause |
|---|---|
| `CreateContainerConfigError` | config problem, e.g. `runAsNonRoot` with a non-numeric user (fix: `runAsUser: 10001`) |
| `ErrImagePull` / `ImagePullBackOff` | wrong image tag, or the image was not loaded into kind |
| `CrashLoopBackOff` | the app starts and crashes; read `kubectl logs` |
| pod stays `0/1 Running` | readiness probe failing; check `/v1/health` |
| `field is immutable` on `job/migrate` | Jobs cannot be edited: `kubectl delete job migrate -n ledgerlite`, then apply again |

## Security notes
- The DB password exists only in the Secret `postgres-credentials`, never in Git. Base64 is not encryption.
- NetworkPolicy `postgres-allow-accounts-only`: only `app=accounts` and `app=accounts-migrate` pods may reach Postgres on 5432.
- Test it: this must time out:
  `kubectl run intruder -n ledgerlite --rm -i --restart=Never --image=busybox:1.36 -- nc -zv -w 3 postgres 5432`
- ingress-nginx is retired (March 2026); this setup uses Traefik.
