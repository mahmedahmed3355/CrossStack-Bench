#!/bin/bash
# Apply every step in order, one per milestone.
set -e
for step in "$(dirname "$0")"/steps/*.sh; do bash "$step"; done
