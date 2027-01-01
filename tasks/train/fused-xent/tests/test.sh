#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# check.py always writes /logs/verifier/reward.json (zeros first) and scores.json (gated, ungated,
# full completion). Nothing left over from the agent may keep running, and the hidden files stay root-only.
pkill -KILL -u 1000
chown -R root:root /tests && chmod -R go-rwx /tests
mkdir -p /logs/verifier
rm -f /logs/verifier/check.log
install -m 600 /dev/null /logs/verifier/check.log   # holds expected values while tests run

cd /tests
python3 /tests/check.py > /logs/verifier/check.log 2>&1
chmod 644 /logs/verifier/check.log
cat /logs/verifier/check.log
