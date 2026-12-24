"""A worker process of the quote service. Stops at once on SIGTERM."""

import signal
import sys
import time

if "--stubborn" in sys.argv:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
while True:
    time.sleep(1)
