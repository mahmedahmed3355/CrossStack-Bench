#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail aggregate
# forge-mutant: requirement a delete is remembered so late upserts cannot bring the order back
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/aggregate.py')
text = path.read_text()
for old, new in [('                self.orders[order_id] = (lsn, new)      # a delete is remembered with its LSN', '                if new is None:\n                    self.orders.pop(order_id, None)\n                else:\n                    self.orders[order_id] = (lsn, new)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
