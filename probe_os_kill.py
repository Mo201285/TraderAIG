"""Temporary probe: does os.kill(pid, 0) deliver a Ctrl-C on this runner?"""
import os, sys, time
arg = sys.argv[1] if len(sys.argv) > 1 else "999999"
pid = os.getpid() if arg == "live" else int(arg)
print("probing os.kill(%d, 0) ..." % pid, flush=True)
try:
    os.kill(pid, 0)
    print("os.kill returned None (alive)", flush=True)
except Exception as exc:  # OSError expected for a dead pid; KeyboardInterrupt must propagate
    print("os.kill raised %s: %s" % (type(exc).__name__, exc), flush=True)
time.sleep(2)
print("survived 2s after os.kill(%d, 0)" % pid, flush=True)
