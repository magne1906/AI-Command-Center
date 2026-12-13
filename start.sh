#!/bin/sh
cd "$(dirname "$0")" || exit 1
export AICC_SUPERVISED=1
echo "Starting AI Command Center..."
python main.py --open
status=$?
while [ "$status" -eq 75 ]; do
  echo "Restarting AI Command Center..."
  python main.py
  status=$?
done
exit "$status"
