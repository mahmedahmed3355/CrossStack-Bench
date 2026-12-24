# Shared by the scripts in this folder: settings, paths and helpers.

cd /app || exit 1
set -a
. deploy/launcher.env
set +a

RUN=/app/run
LOGS=/app/logs
mkdir -p "$RUN" "$LOGS"

# log MESSAGE: add a line to logs/supervisor.log
log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOGS/supervisor.log"
}

# alive PID: whether the process exists. One that has exited but was not collected yet does not count.
alive() {
    case "$(ps -o stat= -p "${1:-0}" 2>/dev/null)" in
        "" | Z*) return 1 ;;
    esac
}
