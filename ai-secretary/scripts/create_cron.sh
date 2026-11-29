#!/usr/bin/env bash
# Creates the four scheduled messages with the Hermes CLI. Safe to run again:
# jobs that already exist (matched by name) are skipped.
#
# Run on the VM:  docker compose exec secretary bash /opt/secretary/scripts/create_cron.sh
#
# Times are read in the profile time zone (config.yaml: timezone: Europe/Moscow).
# Failure notices (a job that could not run or deliver) go to the operator's
# alert chat when OPERATOR_ALERT_CHAT is set in .env, so the owner never sees them.
set -euo pipefail

existing="$(hermes cron list --all 2>/dev/null || true)"
fail=()
if [ -n "${OPERATOR_ALERT_CHAT:-}" ]; then fail=(--failure-deliver "telegram:${OPERATOR_ALERT_CHAT}"); fi

add() {  # name, schedule, skill, prompt
  if grep -qF "$1" <<<"$existing"; then echo "exists: $1"; return; fi
  hermes cron create "$2" "$4" --name "$1" --skill "$3" --deliver telegram "${fail[@]}"
  echo "created: $1"
}

add "Утренний план (будни)"      "0 9 * * 1-5"  morning-plan    "Send the morning plan for today."
add "Утренний план (выходные)"   "0 11 * * 6,0" morning-plan    "Send the morning plan for today."
add "Итог дня"                   "0 22 * * *"   evening-summary "Send the evening summary for today."
add "Отчёт по мастерам за месяц" "5 9 1 * *"    monthly-report  "Send last month's report per master."

# Feed mode only: one combined message with yesterday's result of every branch, sent at 08:50 with
# whatever has arrived by then. A branch whose result is missing is named in the message.
if [ "${YCLIENTS_MODE:-}" = "feed" ]; then
  add "Результат по точкам за вчера" "50 8 * * *" daily-results "Send yesterday's combined result of all branches."
fi

# Weekly cost line to the operator (no model call; Mondays 10:00)
if [ -n "${OPERATOR_ALERT_CHAT:-}" ]; then
  if grep -qF "Расход за неделю" <<<"$existing"; then echo "exists: Расход за неделю"; else
    hermes cron create "0 10 * * 1" --name "Расход за неделю" --no-agent --script cost_line.sh \
      --deliver "telegram:${OPERATOR_ALERT_CHAT}"
    echo "created: Расход за неделю"
  fi
fi

hermes cron list
