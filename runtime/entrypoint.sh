#!/usr/bin/env bash
set -euo pipefail

python3 /opt/nexelpy-runtime/bootstrap.py

exec supervisord -c /tmp/nexelpy-supervisord.conf
