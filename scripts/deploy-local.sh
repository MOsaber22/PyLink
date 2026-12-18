#!/usr/bin/env bash
set -euo pipefail

env_file=${PAYLINK_DEPLOY_ENV:-"$HOME/.config/paylink/.env"}
state=${PAYLINK_DEPLOY_STATE:-"$HOME/.local/state/paylink"}
mkdir -p "$state"
if [[ ! -f "$env_file" ]]; then
    printf 'Missing deployment environment file: %s\n' "$env_file" >&2
    exit 1
fi

recorded_release() {
    if [[ -f "$state/$1" ]]; then
        cat "$state/$1"
    fi
}

start_release() {
    local sha=$1
    [[ "$sha" =~ ^[a-f0-9]{40}$ ]] || return 1
    local compose_file="$state/releases/$sha/compose.yaml"
    local -a compose=(docker compose --project-name paylink --env-file "$env_file" -f "$compose_file")
    export PAYLINK_IMAGE="paylink-local:$sha"
    "${compose[@]}" up --detach --no-build --wait --wait-timeout 90 &&
        "${compose[@]}" exec -T api python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/health/db", timeout=5).close()'
}

set_active() {
    local next=$1 old=$2
    if [[ -n "$old" && "$next" != "$old" ]]; then
        printf '%s\n' "$old" > "$state/previous.tmp"
        mv "$state/previous.tmp" "$state/previous"
    fi
    printf '%s\n' "$next" > "$state/current.tmp"
    mv "$state/current.tmp" "$state/current"
}

current=$(recorded_release current)
requested=${1:-}
if [[ "$requested" == "rollback" ]]; then
    previous=$(recorded_release previous)
    if [[ -z "$previous" ]]; then
        printf 'No previous successful release is recorded.\n' >&2
        exit 1
    fi
    start_release "$previous"
    set_active "$previous" "$current"
    printf 'Restored release %s.\n' "$previous"
    exit 0
fi

if [[ ! "$requested" =~ ^[a-f0-9]{40}$ || "$(git rev-parse HEAD)" != "$requested" ]]; then
    printf 'Provide the SHA of the checked-out commit, or use rollback.\n' >&2
    exit 1
fi
docker build -t "paylink-local:$requested" .
mkdir -p "$state/releases/$requested"
cp compose.yaml "$state/releases/$requested/compose.yaml"
if start_release "$requested"; then
    set_active "$requested" "$current"
    printf 'Deployed and verified release %s.\n' "$requested"
else
    printf 'Deployment health check failed.\n' >&2
    if [[ -n "$current" && "$current" != "$requested" ]]; then
        start_release "$current" || printf 'Automatic restore failed. Inspect Docker Compose logs.\n' >&2
    fi
    exit 1
fi
