#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail threads
# forge-mutant: requirement a histogram snapshot comes from one set of observations
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/histogram.py')
text = path.read_text()
for old, new in [('        with self._lock:\n            return list(self.counts), self.sum, self.count', '        return list(self.counts), self.sum, self.count'), ('        with self._lock:\n            self.count += 1\n            self.counts[index] += 1\n            self.sum += value', '        self.count += 1\n        for i, bound in enumerate(self.bounds):\n            if i == index:\n                self.counts[i] += 1\n        self.sum += value')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
