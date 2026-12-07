#!/bin/bash
# Native service template. Docker projects use container-aware status instead.
set -u

APP_BIN="${TRIM_APPDEST}/server/myapp"
PID_FILE="${TRIM_PKGVAR}/myapp.pid"
LOG_FILE="${TRIM_PKGVAR}/myapp.log"
LOCK_FILE="${TRIM_PKGVAR}/myapp.lock"
SOCKET_FILE="${TRIM_APPDEST}/app.sock"
# Set this to a lightweight HTTP route that returns success when ready.
HEALTH_PATH="/app/myapp/"

fail() {
  printf '%s\n' "$1" > "$TRIM_TEMP_LOGFILE"
  return 1
}

is_running() {
  [ -f "$PID_FILE" ] || return 1
  IFS= read -r pid < "$PID_FILE" || return 1
  [[ "$pid" =~ ^[1-9][0-9]*$ && "$pid" != 1 ]] || return 1
  kill -0 "$pid" 2>/dev/null
}

is_ready() {
  [ -S "$SOCKET_FILE" ] &&
    curl --fail --silent --max-time 1 --noproxy '*' --unix-socket "$SOCKET_FILE" \
      "http://localhost$HEALTH_PATH" > /dev/null 2>&1
}

wait_for_exit() {
  local process_id=$1 remaining=$2
  while kill -0 "$process_id" 2>/dev/null; do
    [ "$remaining" -gt 0 ] || return 1
    sleep 1
    remaining=$((remaining - 1))
  done
}

stop_process() {
  local process_id=$1
  kill "$process_id" 2>/dev/null || true
  if wait_for_exit "$process_id" 20; then
    return 0
  fi
  kill -KILL "$process_id" 2>/dev/null || true
  wait_for_exit "$process_id" 2
}

start_app() {
  if ! command -v curl > /dev/null; then
    fail "curl is required for the application health check."
    return 1
  fi
  if is_running; then
    if is_ready; then
      return 0
    fi
    fail "The application process is running but its health check failed. Check the application log."
    return 1
  fi

  if [ ! -x "$APP_BIN" ]; then
    fail "Application executable is missing or not executable."
    return 1
  fi
  if ! rm -f "$PID_FILE" "$SOCKET_FILE"; then
    fail "Could not remove stale application PID or Socket files."
    return 1
  fi

  # Write the PID before exec so a failed PID write cannot orphan the service.
  # Close the lifecycle lock in the child so it is released when start exits.
  (
    printf '%s\n' "$BASHPID" > "$PID_FILE" || exit 1
    exec nohup "$APP_BIN" \
      --socket "$SOCKET_FILE" \
      --config "$TRIM_PKGETC/config.json"
  ) 9>&- >>"$LOG_FILE" 2>&1 &
  local process_id=$!
  local deadline=$((SECONDS + 20))
  local reason="Application service did not become ready. Check the application log and health route."

  while [ "$SECONDS" -lt "$deadline" ] && kill -0 "$process_id" 2>/dev/null; do
    if [ -S "$SOCKET_FILE" ]; then
      # The fnOS gateway worker must be able to connect to this Unix Socket.
      if ! chmod 0666 "$SOCKET_FILE"; then
        reason="Could not set application Socket permissions. Check the application log and Socket owner."
        break
      fi
      if is_ready; then
        return 0
      fi
    fi
    sleep 1
  done

  if stop_process "$process_id"; then
    if ! rm -f "$PID_FILE" "$SOCKET_FILE"; then
      reason="$reason Could not remove the PID or Socket file."
    fi
  else
    reason="$reason The process is still running. Retry stopping it before starting again."
  fi
  fail "$reason"
}

stop_app() {
  if is_running && ! stop_process "$pid"; then
    fail "Application process did not stop. Check the application log and retry."
    return 1
  fi
  if ! rm -f "$PID_FILE" "$SOCKET_FILE"; then
    fail "Could not remove the application PID or Socket file."
    return 1
  fi
}

with_lifecycle_lock() {
  if ! command -v flock > /dev/null; then
    fail "flock is required to serialize application start and stop."
    return 1
  fi
  if ! mkdir -p "$TRIM_PKGVAR" || ! { exec 9>"$LOCK_FILE"; }; then
    fail "Could not open the application lifecycle lock in the data directory."
    return 1
  fi
  if ! flock -w 50 9; then
    fail "Another start or stop operation is in progress. Retry when it finishes."
    return 1
  fi
  "$1"
}

case "${1:-}" in
  start)
    with_lifecycle_lock start_app
    ;;
  stop)
    with_lifecycle_lock stop_app
    ;;
  status)
    if is_running; then
      exit 0
    fi
    exit 3
    ;;
  *)
    exit 1
    ;;
esac
