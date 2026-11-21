#!/usr/bin/env bash
# Weekly cost line for the operator (runs as a no-agent cron job; stdout is delivered as is).
# Installed into $HERMES_HOME/scripts/ by the container's init step.
echo "Секретарь: расход за 7 дней"
hermes insights --days 7 2>&1 | head -40
echo
secretary-ops stats --days 7 2>/dev/null || true
