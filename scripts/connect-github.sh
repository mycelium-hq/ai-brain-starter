#!/usr/bin/env bash
# connect-github.sh: connect the student's GitHub account with no typing in Terminal.
#
#   bash connect-github.sh            start, then wait for the browser sign-in
#   bash connect-github.sh start      install gh if missing, ask GitHub for a one-time
#                                     code, copy it, open the sign-in page, then return
#   bash connect-github.sh wait       wait for the sign-in to finish and say which
#                                     account is connected
#   bash connect-github.sh status     say which account is connected, change nothing
#   bash connect-github.sh switch     connect a different account (same as start, even
#                                     when one is already connected)
#
#   --lang en|es   language of the messages (default: from $LANG)
#
# Why two steps: Claude's own terminal cannot take typing, and `gh auth login`
# normally asks questions and waits for Enter. Here `gh` runs in the background
# with no questions (the --web device flow), and this script does the copying and
# browser opening itself. `start` returns as soon as the code is on the clipboard,
# so Claude can tell the student what to do while `wait` watches for the result.
# Refs mycelium-hq/tickets#8444.

# exit-contract: NOT-A-CHECKER -- connects GitHub; exit codes: 0 connected or code shown, 1 failed, 4 still waiting
set -u

ACTION="all"
LANG_CODE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    start|wait|status|switch|all) ACTION="$1" ;;
    --lang) shift; LANG_CODE="${1:-}" ;;
    --lang=*) LANG_CODE="${1#--lang=}" ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
if [[ -z "$LANG_CODE" ]]; then
  case "${LC_ALL:-${LANG:-}}" in es*) LANG_CODE="es" ;; *) LANG_CODE="en" ;; esac
fi

STATE_DIR="${CONNECT_GITHUB_STATE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/ai-brain-starter/connect-github}"
WAIT_SECONDS="${CONNECT_GITHUB_WAIT_SECONDS:-540}"
DEVICE_URL="https://github.com/login/device"

say() { # say <english> <spanish>
  if [[ "$LANG_CODE" == "es" ]]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi
}

have() { command -v "$1" >/dev/null 2>&1; }

# A token in the environment overrides any sign-in and makes `gh auth login`
# refuse, so the student's own browser sign-in is what counts here.
unset GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN

connected_login() {
  # Prints the active github.com account, or nothing when none is signed in.
  # --active needs gh 2.40+; an older gh rejects it, so read the plain status then.
  local out
  out="$(gh auth status --hostname github.com --active 2>&1)" \
    || case "$out" in *"unknown flag"*) out="$(gh auth status --hostname github.com 2>&1)" ;; esac
  printf '%s\n' "$out" \
    | sed -n 's/.*Logged in to github\.com account \([A-Za-z0-9-]*\).*/\1/p' | head -1
}

install_gh() {
  have gh && return 0
  say "Installing the GitHub app for the Terminal (gh). This takes a minute." \
      "Instalando la app de GitHub para la Terminal (gh). Toma un minuto."
  if [[ "$(uname -s)" == "Darwin" ]]; then
    if ! have brew; then
      for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        [[ -x "$b" ]] && eval "$("$b" shellenv)" && break
      done
    fi
    if have brew; then
      brew install gh >/dev/null 2>&1 || true
    fi
  elif have apt-get; then
    sudo -n apt-get install -y gh >/dev/null 2>&1 || true
  elif have dnf; then
    sudo -n dnf install -y gh >/dev/null 2>&1 || true
  fi
  if ! have gh; then
    say "Could not install gh by itself. Install it from https://cli.github.com, then run this step again." \
        "No se pudo instalar gh sola. Instálala desde https://cli.github.com y vuelve a correr este paso."
    return 1
  fi
}

copy_to_clipboard() {
  if have pbcopy; then printf '%s' "$1" | pbcopy && return 0; fi
  if have wl-copy; then printf '%s' "$1" | wl-copy && return 0; fi
  if have xclip; then printf '%s' "$1" | xclip -selection clipboard && return 0; fi
  if have xsel; then printf '%s' "$1" | xsel --clipboard --input && return 0; fi
  return 1
}

open_browser() {
  if have open; then open "$1" >/dev/null 2>&1 && return 0; fi
  if have xdg-open; then xdg-open "$1" >/dev/null 2>&1 && return 0; fi
  return 1
}

pid_running() { [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null; }

report_connected() {
  local login="$1"
  # Let plain `git push` use this sign-in too, so publishing needs no password.
  gh auth setup-git --hostname github.com >/dev/null 2>&1 || true
  say "Connected: your Claude now uses the GitHub account \"$login\"." \
      "Conectado: tu Claude ahora usa la cuenta de GitHub \"$login\"."
  say "If that is not your account, ask Claude to connect GitHub again with \"switch\"." \
      "Si esa no es tu cuenta, pídele a Claude que conecte GitHub otra vez con \"switch\"."
}

do_status() {
  if ! have gh; then
    say "GitHub is not connected yet (gh is not installed)." \
        "GitHub todavía no está conectado (gh no está instalada)."
    return 1
  fi
  local login; login="$(connected_login)"
  if [[ -n "$login" ]]; then
    say "Connected to GitHub as \"$login\"." "Conectado a GitHub como \"$login\"."
    return 0
  fi
  say "GitHub is not connected yet." "GitHub todavía no está conectado."
  return 1
}

do_start() {
  local force="$1"
  install_gh || return 1

  if [[ "$force" != "1" ]]; then
    local login; login="$(connected_login)"
    if [[ -n "$login" ]]; then
      report_connected "$login"
      return 3   # already connected: nothing to wait for
    fi
  fi

  mkdir -p "$STATE_DIR"
  local old_pid; old_pid="$(cat "$STATE_DIR/pid" 2>/dev/null || true)"
  # Only our own earlier sign-in, never a process that reused the id.
  if pid_running "$old_pid" && ps -p "$old_pid" -o command= 2>/dev/null | grep -q "auth login"; then
    kill "$old_pid" 2>/dev/null
  fi
  rm -f "$STATE_DIR/pid" "$STATE_DIR/log"

  # No questions, no Enter: --web asks GitHub for a device code and then waits
  # in the background until the student approves it in the browser.
  nohup gh auth login --web --hostname github.com --git-protocol https \
    </dev/null >"$STATE_DIR/log" 2>&1 &
  echo $! >"$STATE_DIR/pid"
  disown 2>/dev/null || true

  local code="" i
  for ((i = 0; i < 60; i++)); do
    code="$(grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}' "$STATE_DIR/log" 2>/dev/null | head -1)"
    [[ -n "$code" ]] && break
    pid_running "$(cat "$STATE_DIR/pid")" || break
    sleep 0.5
  done
  if [[ -z "$code" ]]; then
    say "GitHub did not answer. Check the internet connection and try again." \
        "GitHub no respondió. Revisa la conexión a internet e inténtalo otra vez."
    sed -n '1,5p' "$STATE_DIR/log" >&2
    return 1
  fi

  local copied=0 opened=0 paste="Ctrl+V"
  [[ "$(uname -s)" == "Darwin" ]] && paste="Command+V"
  copy_to_clipboard "$code" && copied=1
  open_browser "$DEVICE_URL" && opened=1

  say "Your one-time code is: $code" "Tu código de un solo uso es: $code"
  if [[ $opened -eq 1 ]]; then
    say "1. A GitHub page just opened in your browser." \
        "1. Se acaba de abrir una página de GitHub en tu navegador."
  else
    say "1. Open this page in your browser: $DEVICE_URL" \
        "1. Abre esta página en tu navegador: $DEVICE_URL"
  fi
  if [[ $copied -eq 1 ]]; then
    say "2. The code is already copied: click the first box and paste it ($paste), then click Continue." \
        "2. El código ya está copiado: haz clic en la primera casilla y pégalo ($paste), luego haz clic en Continue."
  else
    say "2. Type the code $code in the boxes, then click Continue." \
        "2. Escribe el código $code en las casillas y haz clic en Continue."
  fi
  say "3. Click the green Authorize button. When the page says you are all set, come back here." \
      "3. Haz clic en el botón verde Authorize. Cuando la página diga que todo está listo, vuelve aquí."
  say "If the page shows a GitHub account that is not yours: click your picture at the top right, sign out, sign in with yours, and paste the code again." \
      "Si la página muestra una cuenta de GitHub que no es la tuya: haz clic en tu foto arriba a la derecha, cierra sesión, entra con la tuya y pega el código otra vez."
  return 0
}

do_wait() {
  local pid; pid="$(cat "$STATE_DIR/pid" 2>/dev/null || true)"
  local waited=0
  while pid_running "$pid" && [[ $waited -lt $WAIT_SECONDS ]]; do
    sleep 2; waited=$((waited + 2))
  done
  if pid_running "$pid"; then
    say "Still waiting for you to approve the code on the GitHub page." \
        "Todavía esperando a que apruebes el código en la página de GitHub."
    return 4
  fi
  local login; login="$(connected_login)"
  if [[ -n "$login" ]]; then
    rm -f "$STATE_DIR/pid"
    report_connected "$login"
    return 0
  fi
  if grep -qiE 'expired|expir' "$STATE_DIR/log" 2>/dev/null; then
    say "The code expired before it was approved. Run this step again for a new code." \
        "El código venció antes de aprobarlo. Corre este paso otra vez para un código nuevo."
  else
    say "GitHub did not finish connecting. Run this step again for a new code." \
        "GitHub no terminó de conectarse. Corre este paso otra vez para un código nuevo."
  fi
  return 1
}

case "$ACTION" in
  status) do_status ;;
  start)  do_start 0; rc=$?; [[ $rc -eq 3 ]] && exit 0; exit "$rc" ;;
  switch) do_start 1 ;;
  wait)   do_wait ;;
  all)
    do_start 0; rc=$?
    [[ $rc -eq 3 ]] && exit 0
    [[ $rc -ne 0 ]] && exit "$rc"
    do_wait
    ;;
esac
