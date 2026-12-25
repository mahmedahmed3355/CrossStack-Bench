The payments API in `/app` (FastAPI and SQLite) runs with several server processes, and it has cost us money. Make it work as described in `docs/SPEC.md`:

1. **Retries.** When a client sends a payment again with the same `Idempotency-Key`, the customer is sometimes charged twice: when both requests arrive
   at the same moment, when the other one goes to another process, or after a restart.
2. **Pages.** Clients that read all pages see some payments twice and miss others. A cursor that somebody has made up gives an error 500 or somebody's data.
3. **Edits.** `If-None-Match` does nothing, and when two people change a payment at the same time, one of the changes is lost.

Change `idempotency.py`, `listing.py` and `conditional.py` in `/app/payments`. The other files there, `docs/`, `examples/` and `tools/` stay as they are.

To try it:

    python tools/bank.py --delay 0.5 &                  # a pretend bank that prints every charge
    uvicorn payments.app:app --port 8000 &
    uvicorn payments.app:app --port 8001 &
    python tools/fill.py

The checks start their own servers, bank and database.
