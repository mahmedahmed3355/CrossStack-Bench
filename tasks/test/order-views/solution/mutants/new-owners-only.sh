#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail service
# forge-mutant: requirement every customer apply_batch returns is invalidated
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/service.py')
text = path.read_text()
for old, new in [('            for customer in self.view.apply_batch(events, through_lsn):\n                self.cache.invalidate(("totals", customer))', '            self.view.apply_batch(events, through_lsn)\n            for event in events:\n                if event.get("row"):\n                    self.cache.invalidate(("totals", event["row"]["customer"]))')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
