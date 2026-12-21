#!/bin/zsh
# Restart the freefall brain serve WITH confirm-traffic instrumentation.
PY=/Applications/Freefall.app/Contents/Resources/brain/python/bin/python
kill 69785 2>/dev/null
sleep 1
rm -f ~/.freefall/control-8765.sock
nohup "$PY" -c '
import sys, runpy
sys.path.insert(0, "/tmp/freefall_instr")
argv = sys.argv[1:]
import fflog
fflog.install()
sys.argv = ["freefall"] + argv
runpy.run_module("freefall", run_name="__main__")
' serve >> /tmp/freefall_brain.log 2>&1 &
echo "instrumented serve pid: $!"
