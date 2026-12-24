#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail histogram
# forge-mutant: requirement an observation equal to a bound counts in that bucket
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/histogram.py')
text = path.read_text()
for old, new in [('bisect.bisect_left(self.bounds, value)', 'bisect.bisect_right(self.bounds, value)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
