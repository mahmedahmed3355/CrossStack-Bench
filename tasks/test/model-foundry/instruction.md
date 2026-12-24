You are taking over the platform in `/app`: it trains churn models, keeps them in a registry and serves
predictions. It was written in a hurry and never worked reliably. Make it match the documents in `docs/`,
starting with `docs/OVERVIEW.md`. They are the reference for everything, also for the parts that were
never written.

What we know, by area:

1. **Training.** Validation numbers look better than they should, and `model.pt` is not the model of the best
   epoch. A run that was killed and resumed ends with other numbers than one that was not.
2. **Registry.** Publishing from two workers at once loses versions. Rolling back does not go back to what was
   in production. Several commands in the document do not exist yet.
3. **Jobs.** A job is lost when its worker dies, there are no retries, and priorities do nothing. Cancelling
   is not implemented.
4. **Serving.** Under load, clients get the scores of somebody else. A new production version needs a
   restart, and sometimes the API stops answering predictions until it is restarted.
5. **Cache.** Old scores show up after a promotion. When Redis has a problem, so do the predictions.
6. **Deployment.** `deploy/start.sh` says "started" when nothing works, nothing is restarted after a crash, and
   there is no `deploy/stop.sh`.

You may change anything under /app/foundry and /app/deploy, and add files there. Keep the command lines, the
HTTP API and the file layouts as documented. Do not change `docs/`, `data/` or `configs/`.

Everything needed is installed: Python with PyTorch, FastAPI and redis-py, and `redis-server`. There is no
network. Each area is checked on its own, so finished areas count even if others are not.
