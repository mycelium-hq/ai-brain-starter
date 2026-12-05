#!/usr/bin/env python3
"""block-git-mutation-mid-operation.py

PreToolUse(Bash) hook. Refuse any git command that mutates history, refs, the
index or the working tree while the TARGET repository has an operation already
in flight -- a paused rebase, an unresolved merge, a stopped cherry-pick /
revert, or an active bisect.

WHY (incident 2026-07-28). A `git rebase -i` on `main` stalled
at 23:07 the night before and sat paused for 22+ hours. HEAD was detached the
whole time. Every session that day committed onto it -- ~22 commits between
12:05 and 21:09 -- and not one noticed. One session then branched from an
earlier point, and six commits from four different sessions fell off `main`.

The gap, stated precisely: `session-lock.py` already knows the word "rebase" --
it is in that hook's gated-verb list, so it stops you LAUNCHING a rebase while
a sibling session is live. It has no check for a rebase already in flight.
**The existing guard blocks the verb; nothing blocked the state.** A session was
prevented from starting a rebase, and then allowed to commit into someone
else's.

Liveness is the wrong signal and cannot be repaired. A session that starts a
rebase and then goes idle -- usage limit, closed terminal, crash -- leaves the
repo mid-operation while looking exactly like "no session" to a heartbeat
check. This hook therefore reads GIT STATE ONLY. It never consults session
liveness, and it fires the same whether zero or ten siblings are alive.

Routine pre-commit checks did not surface it either: `git status --porcelain`
and `git rev-parse --abbrev-ref HEAD` both returned survivable-looking answers
while `.git` was mid-rebase. You had to already suspect the problem to ask the
question that revealed it. That is what this hook asks, every time, for free.

WHAT IT CHECKS
  Resolves the git-dir the command would actually act on (honoring `-C <path>`,
  `--git-dir`, an inline `GIT_DIR=`, AND a `cd` earlier in the same command --
  see WHICH REPOSITORY below -- and handling a `.git` FILE that points
  elsewhere: the incident repo keeps its working tree in one place and its
  git-dir in a separate mirror directory, so a naive `<cwd>/.git` guess finds
  nothing). Then looks for:
      rebase-merge/     paused interactive / merge-backend rebase
      rebase-apply/     paused am-backend rebase, or a stopped `git am`
      MERGE_HEAD        merge stopped at conflicts
      CHERRY_PICK_HEAD  cherry-pick stopped at conflicts
      REVERT_HEAD       revert stopped at conflicts
      BISECT_LOG        bisect in progress
  Any present + a mutating verb -> BLOCK (exit 2).

  In a linked worktree this deliberately uses `--git-dir`, not
  `--git-common-dir`: in-flight operation state is per-worktree, so the
  per-worktree git-dir is the correct place to look.

WHICH REPOSITORY (added 2026-08-22, after this hook blocked the wrong repo)
  The hook read `-C`, `--git-dir` and `GIT_DIR`, but not the shell's own `cd`.
  So for the single most common shape an agent emits --

      cd /other/repo && git commit -m ...

  -- the `cd` segment was parsed, found not to be a git call, and discarded;
  the `git commit` segment then resolved against the SESSION cwd. That is the
  wrong repository, and it failed in BOTH directions:

    FALSE BLOCK  session cwd mid-rebase, `cd`-target clean -> refused a commit
                 to a repo that had nothing in flight, citing an unrelated
                 repo's rebase. Measured 2026-08-22. This is the direction that
                 does the lasting damage, because the only way past it is the
                 bypass var, so it teaches everyone to set
                 GIT_INFLIGHT_OP_BYPASS=1 reflexively -- and then the guard is
                 gone for the case it exists to catch.
    FALSE ALLOW  session cwd clean, `cd`-target mid-rebase -> the commit was
                 PERMITTED straight into a paused rebase. Measured the same
                 day. This is the 2026-07-28 incident walking through the front
                 door of the guard written to stop it.

  So the cwd is now tracked across shell segments. Rules, and why each one:
    `cd X && git ...`   -> X. `&&` runs the right side only if `cd` SUCCEEDED,
                           so X is not a guess.
    `cd X ; git ...`    -> X *and* the previous cwd. `;` runs the right side
                           whether or not `cd` worked, so the repo is genuinely
                           ambiguous; both are checked and either one being
                           mid-operation blocks. Conservative on purpose -- the
                           ambiguous case must not be the one that loses work.
    `cd X || git ...`   -> previous cwd. The right side runs only if `cd`
                           FAILED, so the cwd did not move.
    `cd X | git ...`    -> previous cwd. A pipeline component is a subshell;
                           its `cd` does not escape.
  Bare `cd` resolves to $HOME. `cd -` does NOT: tracking $OLDPWD across the
  ambiguous separators is more machinery than that shape is worth, and a wrong
  OLDPWD is a wrong repository, so it takes the fallback below.

  TRACKING IS ABANDONED (falling back to the session cwd -- i.e. exactly what
  this hook did before any of this existed, so the fallback cannot regress it)
  the moment the shell stops being readable:
    - (no longer: an unquoted `( ... )` subshell. Since tickets#7909 its body
      is walked as a scoped child: it starts in the cwd its segment reached,
      its own `cd` stays inside it, so in `(cd /a && git commit) && git push`
      the push is judged at the ORIGINAL cwd, and `git commit -m "fix (bug)"`
      is still just a quoted word.)
    - a heredoc that never reaches its closing delimiter line. A heredoc
      BODY is data whose lines look exactly like segments; measured 2026-08-23,
      `cat <<EOF > f` / `cd /clean && echo hi` / `EOF` / `git commit` moved the
      tracked cwd off a line the shell only wrote to a FILE and ALLOWED the
      commit into the stalled cwd. Since tickets#7909 the parser skips closed
      heredoc bodies (and `#` comment tails, the same class) exactly, so they
      no longer cost the tracking; only one it cannot close still does.
    - a `cd` whose destination is not a literal path -- `cd $VAR`,
      `cd "$(...)"`, a glob, `cd -`, `popd`, a Windows drive-relative path, or
      more than one operand.
  Command substitution is NOT a bail: `$(...)`, backticks, `<(...)` and
  `>(...)` bodies are read as segments of their own (a commit hidden in one is
  still a commit, tickets#7909). Each starts in the cwd its command reached,
  and a `cd` inside one stays inside it.

DETACHED HEAD gets its own, softer path (a warning, not a block) with its own
message. Committing to a plain detached HEAD is survivable -- you can recover a
commit from the reflog. Committing into a STALLED REBASE's detached HEAD is how
work leaves history, because the next `--abort` moves the branch out from under
it. Same symptom on the surface, different severity underneath; identical
messages would flatten exactly the distinction that cost six commits.

WHAT IS DELIBERATELY NOT BLOCKED
  - The RESOLUTION forms: `git rebase|merge|cherry-pick|revert|am
    --abort|--continue|--skip|--quit` and `git bisect reset`. Blocking these
    would trap the repo in the stuck state with the bypass env var as the only
    exit, which trains everyone to disable the guard. Whoever owns the
    operation must be able to end it.
  - Taking a side on a conflicted PATH: `git checkout --ours|--theirs <path>`
    and the `git restore` spelling. Same principle one step earlier, and the
    step that was missing until 2026-08-23. `checkout` and `restore` are both
    mutating verbs, so the guard allowed `--continue` while blocking every way
    to REACH it -- the resolution an operation stops for cannot be performed at
    all. MYC-3779's fourth reporter hit exactly this and bypassed, on a rebase
    they had started themselves seconds earlier. An escape hatch that does not
    reach the exit is not an escape hatch. (`git add` was already allowed: it
    is not a mutating verb by this hook's reckoning.)
  - `git tag` and `git branch`: both were the moves that actually PRESERVED
    work during the incident (a tag anchored an orphan commit; an unrelated
    session branching off it is the only reason six stranded commits survived).
    Neither touches operation state.
  - `git fetch`, `git status`, `git log` and every other read: recovery starts
    with reading.

DELIBERATELY NOT A JUDGMENT CALL THIS HOOK MAKES: whether to `--abort` or
`--continue`. In the incident, `--continue` would have force-moved `main` to a
22-hour-stale base; `--abort` was correct. That determination needs the
operation's intent, which lives with whoever started it. The hook reports the
state and stops; it never suggests a resolution verb.

KNOWN GAPS (documented, low-incidence -- stated so nobody reads this hook as
total coverage). A `git` buried inside another program's argument is not parsed:
`bash -c "git commit"`, `ssh host git commit`, a git call written as data in a
quoted heredoc, or a script this hook never sees. Substitutions nested
hundreds deep exhaust Python's recursion limit, and the hook then fails open
like any other error. A Windows ABSOLUTE path written with backslashes
(`C:\\Program Files\\Git\\cmd\\git.exe commit`) is also missed, because the command
arrives as a Bash string and `shlex` correctly treats a backslash as an escape;
parsing it would mean guessing the quoting dialect per command, which would
break ordinary POSIX quoting for everyone to catch a form that a Bash tool
call essentially never emits. Bare `git`, `git.exe` (any case), and
forward-slash paths ARE covered, which is what Git Bash / WSL / PATH
invocations actually look like.

The parser reads leading env assignments, transparent wrappers (`env`/`sudo`/
...), `-C`, `--git-dir`, `GIT_DIR`, `GIT_WORK_TREE` and a preceding `cd`, which
is the shape real sessions and agents emit. The incidents this exists for were
plain `git commit` calls, reached either directly or through a `cd`.

Fails OPEN on any error (missing git, unreadable dir, timeout). A correctness
guard that hard-fails would block every git command in the repo on a transient
hiccup; the failure mode it prevents is rare, and the cost of a false block on
every commit is not worth trading for it.

Bypass: `GIT_INFLIGHT_OP_BYPASS=1` (env or inline prefix). Document why.

BYPASS POLICY (decided 2026-08-23, MYC-3779 predicate 4). The bypass stays
self-serviceable, and every use of it is now LOUD.

  Why self-serviceable stays. The guard refuses to judge `--abort` vs
  `--continue` on purpose; that call belongs to whoever owns the operation. A
  bypass only a second party can grant would, in the one case that matters --
  an abandoned operation whose owner is gone -- leave the repo with no exit at
  all. The hook already declines to trap a repo (it never blocks the resolution
  verbs) and this is the same principle one level up.

  Why that was not enough before. MYC-3779 measured three subagents in one
  session independently setting this var. Each had verified its own worktree was
  clean and each was factually right; the guard was evaluating a DIFFERENT repo
  and was unfalsifiable from where they stood. The honest reading is that the
  scoping bug manufactured those bypasses -- which is why the fix is the
  cwd tracking above, not a harder-to-reach escape hatch. Making a correct
  guard harder to bypass would have punished the agents for the guard's error.

  What changed anyway. A bypass that leaves no trace is a comment, not a
  control. The bypass is now evaluated AFTER the repository check rather than
  before it, so the log records what it actually SUPPRESSED -- repo, marker,
  subcommand -- instead of merely that someone had the variable exported. A
  bypass that suppresses nothing writes nothing. Blocks are recorded too, so a
  guard that has gone quiet is distinguishable from one that never fires
  (a dead guard and a healthy one otherwise emit the same signal).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

BYPASS_VAR = "GIT_INFLIGHT_OP_BYPASS"
HOOK_NAME = "block-git-mutation-mid-operation"

# Fire telemetry (MYC-285). Fail-open: a missing _lib must never break a
# fail-open guard, and a telemetry error must never turn an allow into a block.
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_lib"))
    from guard_telemetry import log_fire
except Exception:  # pragma: no cover - telemetry is never load-bearing
    def log_fire(*_a, **_k):
        return

# Route the two plain `shlex.split(x) / except ValueError: x.split()` parses
# below (`_cd_targets`, `_git_invocations`) through the shared linear-time
# tokenizer: a bare shlex.split costs the SQUARE of one token's length
# (CPython builds each token via string-attribute concatenation), and this
# hook parses every segment of every Bash command. Aliased to `shell_tokens`,
# not `tokens`, because both call sites assign their OWN local named `tokens`
# -- importing under that same name would make Python treat it as a local in
# each function and raise UnboundLocalError on the very call that assigns it.
# Fail-open to the historical inline parse if _lib is unavailable, same shape
# as the telemetry import above.
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_lib"))
    from shell_parse import tokens as shell_tokens
except Exception:  # pragma: no cover - degrade to the historical inline parse
    def shell_tokens(seg):
        try:
            return shlex.split(seg)
        except ValueError:
            return seg.split()

# Split a command into sequential segments on shell separators so each piece is
# evaluated independently (mirrors session-lock.py / check-cd-outside-worktree.py).
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Transparent wrappers to skip before identifying `git`
# (`env FOO=x git commit`, `command git commit`, `sudo git commit`).
WRAPPER_PREFIXES = {"env", "command", "exec", "builtin", "nohup", "sudo", "time"}
# Shell reserved words that can stand in front of a command in a segment:
# `if git commit`, `then git commit`, `do git commit`, `{ git commit; }`,
# `! git commit`. Skipped exactly like a wrapper (tickets#7909 review).
RESERVED_PREFIXES = {"{", "}", "!", "if", "then", "else", "elif", "do",
                     "while", "until"}

# git subcommands that mutate history / refs / index / working tree. Kept tight
# on purpose: every entry is something that, run into a paused rebase, either
# lands work on a doomed detached HEAD or destroys the operation's state.
MUTATING_SUBCOMMANDS = {
    "commit", "push", "merge", "rebase", "reset", "checkout", "switch",
    "cherry-pick", "revert", "pull", "am", "apply", "stash", "restore",
    "clean", "rm", "mv", "gc", "prune", "filter-branch", "update-ref",
}

# Subcommands that OWN an in-flight operation and can therefore end it.
RESOLVABLE_SUBCOMMANDS = {"rebase", "merge", "cherry-pick", "revert", "am"}
RESOLUTION_FLAGS = {"--abort", "--continue", "--skip", "--quit"}

# Taking a side on a conflicted PATH. `git checkout --ours <f>` /
# `--theirs <f>` (and the `git restore` spelling) are how a human or an agent
# actually resolves the conflict an operation stopped on -- and both verbs sit
# in MUTATING_SUBCOMMANDS, so until now the guard blocked every route from
# "stopped at a conflict" to "`--continue`", while cheerfully allowing
# `--continue` itself. That is an outage with a good error message: the only
# way forward was the bypass, on the one repo where the guard is RIGHT.
#
# Narrow on purpose. The side flags are meaningless outside a conflicted path,
# so `--ours` cannot smuggle a branch switch: `git checkout --ours main` is a
# PATHSPEC operation, not a checkout of `main`. Bare `git checkout <branch>`
# stays blocked (it abandons the operation), and so does bare `git commit`
# (that IS the 2026-07-28 incident; every operation has a `--continue` that
# concludes it properly). Neither of these verbs can create a commit, so
# neither can land work on the doomed detached HEAD this hook exists to
# protect.
CONFLICT_SIDE_SUBCOMMANDS = {"checkout", "restore"}
CONFLICT_SIDE_FLAGS = {"--ours", "--theirs"}

# git global options that consume the FOLLOWING token as their value.
GIT_GLOBAL_VALUE_OPTS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
}

# Marker -> (description, the verb that OWNS this operation). The owning verb is
# tracked separately from whatever verb got blocked: the resolution hint must
# name the in-flight operation (`git rebase --abort`), never the command the
# session happened to run (`git commit --abort` is not a thing, and printing it
# would send someone chasing a nonexistent command mid-incident).
IN_FLIGHT_MARKERS = [
    ("rebase-merge", "interactive/merge-backend rebase, paused", "rebase"),
    ("rebase-apply", "rebase (am backend) or `git am`, paused", "rebase"),
    ("MERGE_HEAD", "merge stopped at conflicts", "merge"),
    ("CHERRY_PICK_HEAD", "cherry-pick stopped at conflicts", "cherry-pick"),
    ("REVERT_HEAD", "revert stopped at conflicts", "revert"),
    ("BISECT_LOG", "bisect in progress", "bisect"),
    # LAST on purpose. `.git/sequencer` is the multi-commit cherry-pick/revert
    # queue, and it OUTLIVES the per-stop markers above: when a sequence stops
    # on a conflict you get CHERRY_PICK_HEAD *and* sequencer, and the entry
    # above wins with the more specific message. But once the conflict is
    # resolved and COMMITTED, git clears CHERRY_PICK_HEAD while the remaining
    # picks stay queued, leaving `sequencer` as the only evidence that the
    # operation is still in flight. Verified empirically: after
    # `git cherry-pick A B` stops on A and the resolution is committed,
    # sequencer is present and all six markers above are absent, so without
    # this entry the guard goes quiet mid-sequence and a commit lands inside
    # someone else's unfinished cherry-pick.
    ("sequencer", "multi-commit cherry-pick/revert sequence, mid-run", "cherry-pick"),
]

# Shell builtins that move the working directory. `pushd` moves it too; `popd`
# moves it back to a stack this hook never saw, so it is unresolvable by
# construction and is listed to force the fallback rather than be mistaken for
# a non-cd command.
CD_BUILTINS = {"cd", "pushd"}
UNRESOLVABLE_CD_BUILTINS = {"popd"}
CD_FLAGS = {"-L", "-P", "-e", "-@"}

# A destination containing any of these is not a literal path: the shell would
# expand it and this hook would resolve the pre-expansion text to the wrong
# directory. `$`/backtick are substitution, the rest are globs.
UNRESOLVABLE_PATH_CHARS = ("$", "`", "*", "?", "[")

# A Windows drive-relative destination. Found by the pre-push doubt-pass, not by
# a failing test. `shlex` eats the backslashes in `cd C:\repo` (it is a POSIX
# tokenizer and a backslash is an escape), leaving `C:repo` -- which `isabs`
# rejects on BOTH platforms, so it got joined onto the base, produced a
# directory that does not exist, failed the isdir check and made the hook SKIP
# the git call entirely. Skipping is the false-allow direction. Treat any
# `X:`-prefixed destination that is not already absolute as unresolvable so it
# takes the documented session-cwd fallback instead.
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

# Sentinel: the segment is not a `cd` at all (distinct from a `cd` we could not
# resolve, which must abandon tracking -- collapsing the two would silently
# turn every unreadable `cd` into "cwd unchanged", the false-allow direction).
NOT_A_CD = object()

GIT_TIMEOUT_SEC = 5


def _segment_inline_bypass(seg: str, var: str) -> bool:
    """True iff `<var>=1` is a leading assignment of THIS segment, i.e. it
    prefixes the very git call the segment holds.

    Per segment, never a union across the command (tickets#152). The old check
    honored the token if it led ANY newline-split piece, so a heredoc body line,
    a comment tail, bare trailing text, `export` AFTER the commit, or a prefix on
    an unrelated `true` all waved through the real `git commit` beside it --
    quoting the guard's own block message next to a commit disarmed it. A
    quoted token is not an assignment (`echo 'X=1'`), and `export X=1; git ...`
    is not honored either: write it as a prefix on the git call itself.
    """
    tokens = shell_tokens(seg.strip())
    for tok in tokens:
        if not (ENV_ASSIGN_RE.match(tok) or tok in WRAPPER_PREFIXES):
            return False
        if tok == f"{var}=1":
            return True
    return False


# A heredoc opener and its delimiter word (`<<EOF`, `<<-'EOF'`, `<< "EOF"`),
# never a here-string (`<<<`).
HEREDOC_OPEN_RE = re.compile(
    r"(?<!<)<<(?!<)(-?)[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)"
)


def _heredoc_delims(text: str):
    """The heredoc openers on one line of shell text: [(delimiter, expands,
    strip_tabs)]. `expands` is False for a quoted delimiter (`<<'EOF'`), whose
    body is fully literal; an unquoted one runs `$(...)` inside its body."""
    out = []
    for m in HEREDOC_OPEN_RE.finditer(text):
        word = m.group(2)
        delim = re.sub(r"[\\'\"]", "", word)
        if delim:
            out.append((delim, delim == word, m.group(1) == "-"))
    return out


def _skip_heredoc_bodies(s: str, i: int, pending, on_body):
    """`i` is just past the newline that ends a line holding heredoc openers.
    Return (index just past the last body's delimiter line, terminated),
    calling on_body(body) for each body that expands substitutions.

    An UNTERMINATED heredoc skips nothing: its lines are scanned as commands.
    That can only over-block, never hide a git call, which is the right way for
    a guard to be wrong (a `<<` inside `$((x<<2))` is the shape that does it).
    """
    j = i
    found = []
    for delim, expands, strip_tabs in pending:
        k = j
        while True:
            if k >= len(s):
                return i, False              # unterminated -> skip nothing
            nl = s.find("\n", k)
            line_end = len(s) if nl < 0 else nl
            line = s[k:line_end]
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                found.append((s[j:k], expands))
                j = line_end + 1 if nl >= 0 else len(s)
                break
            k = line_end + 1
    for body, expands in found:
        if expands:
            on_body(body)
    return j, True


def _walk(s: str, i: int, closer):
    """Walk one shell level of `s` from `i` -- the whole command, or the body of
    a `$( )`, `<( )` or `>( )` when `closer` is ")".

    Returns (segments, separators, children, end, unreadable):
      segments/separators  this level split on the shell's own list operators;
                           separators[k] FOLLOWS segments[k]
      children             [(segment_index, (segments, separators, children))]
                           for every substitution body found in that segment
      end                  index just past the closing `)` (len(s) at top level)
      unreadable           True iff this level holds something cwd tracking
                           cannot follow (see UNREADABLE in `_parse`)
    """
    segs, seps, children, cur = [], [], [], []
    n, quote, unreadable = len(s), None, False
    pending = []                             # heredocs opened on this line

    def cut(sep):
        segs.append("".join(cur)); seps.append(sep); cur.clear()

    def add_child(body_walk):
        children.append((len(segs), body_walk[:3]))
        return body_walk[4]

    def scan_heredoc_body(body):
        # An unquoted heredoc body is data, but its $( ) and ` ` still RUN.
        nonlocal unreadable
        for sub in _substitutions_only(body):
            unreadable |= add_child(sub)

    while i < n:
        c = s[i]
        if quote == "'":                     # single quotes: nothing is special
            cur.append(c); i += 1
            if c == "'":
                quote = None
            continue
        if c == "\\" and i + 1 < n:
            if s[i + 1] == "\n":             # line continuation: the shell deletes it
                i += 2; continue
            cur.append(s[i:i + 2]); i += 2; continue
        if c == '"':
            quote = None if quote == '"' else '"'
            cur.append(c); i += 1; continue
        if quote is None and s.startswith("$'", i):
            # ANSI-C quoting: backslash escapes INSIDE, so `$'it\'s'` does not
            # end at the escaped quote (reading it as a plain '...' left a
            # phantom open quote that swallowed the git call after it).
            j = i + 2
            while j < n and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            cur.append(s[i:j + 1]); i = j + 1; continue
        if quote is None and c == "'":
            quote = "'"; cur.append(c); i += 1; continue
        # Substitutions RUN, unquoted and inside double quotes alike.
        if s.startswith("$(", i) or (quote is None and s[i:i + 2] in ("<(", ">(")):
            sub = _walk(s, i + 2, ")")
            unreadable |= add_child(sub)
            cur.append(s[i:sub[3]]); i = sub[3]; continue
        if c == "`":
            j = i + 1
            while j < n and s[j] != "`":
                j += 2 if s[j] == "\\" else 1
            body = re.sub(r"\\([\\`$])", r"\1", s[i + 1:min(j, n)])
            unreadable |= add_child(_walk(body, 0, None))
            end = min(j + 1, n)
            cur.append(s[i:end]); i = end; continue
        if quote == '"':
            cur.append(c); i += 1; continue

        # ---- unquoted from here on ----
        if c == "#" and (not cur or cur[-1].isspace()):
            # A comment: the shell never runs the tail, so it is dropped here,
            # operators, `cd`s and `git`s in it included.
            while i < n and s[i] != "\n":
                i += 1
            continue
        if c == ")" and closer == ")":
            segs.append("".join(cur))
            return segs, seps, children, i + 1, unreadable or bool(pending)
        if c == "\n":
            if pending:
                # Heredoc BODIES are data, never segments. Skipped exactly, so
                # the common `git commit -m "$(cat <<'EOF' ... EOF\n)"` keeps
                # its cwd tracking; only one that never closes is unreadable.
                i, terminated = _skip_heredoc_bodies(s, i + 1, pending, scan_heredoc_body)
                unreadable |= not terminated
                pending = []
                cut("\n"); continue
            cut("\n"); i += 1; continue
        two = s[i:i + 2]
        if two in ("&&", "||"):
            cut(two); i += 2; continue
        if two == "|&":                      # pipe stdout+stderr: still a pipe
            cut("|"); i += 2; continue
        if c == "&":
            # `2>&1`, `>&2`, `<&3`, `&>f`, `&>>f` are redirects, not background.
            if (cur and cur[-1] in "<>") or s[i + 1:i + 2] == ">":
                cur.append(c); i += 1; continue
            cut("&"); i += 1; continue
        if c in ";|":
            cut(c); i += 1; continue
        if c == "(":
            # A `( )` subshell is a scoped child, like a substitution: it starts
            # in the cwd its segment reached, and its own `cd` stays inside it.
            # (It used to drop tracking for the WHOLE command, which falsely
            # blocked `cd /clean && (git commit)` from a stalled session cwd.)
            sub = _walk(s, i + 1, ")")
            unreadable |= add_child(sub)
            cur.append(s[i:sub[3]]); i = sub[3]; continue
        if c == ")":
            unreadable = True                # a `)` with no `(`: e.g. a case arm
            cut(c); i += 1; continue
        if two == "<<" and s[i + 2:i + 3] != "<":
            line_end = s.find("\n", i)
            pending.extend(_heredoc_delims(s[i:len(s) if line_end < 0 else line_end])
                           if not pending else [])
        cur.append(c); i += 1
    segs.append("".join(cur))
    # An unclosed quote or substitution is a shape we could not read.
    return segs, seps, children, n, unreadable or quote is not None or closer is not None


def _substitutions_only(body: str):
    """Walk results for each `$( )` / backtick in heredoc BODY text, which is
    data apart from those."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\":
            i += 2; continue
        if body.startswith("$(", i):
            sub = _walk(body, i + 2, ")")
            out.append(sub); i = sub[3]; continue
        if c == "`":
            j = i + 1
            while j < n and body[j] != "`":
                j += 2 if body[j] == "\\" else 1
            inner = re.sub(r"\\([\\`$])", r"\1", body[i + 1:min(j, n)])
            out.append(_walk(inner, 0, None)); i = min(j + 1, n); continue
        i += 1
    return out


def _parse(command: str):
    """Every command segment the shell would RUN, with how to place it.

    Returns (segments, unreadable). Each segment is (text, sep_after, parent,
    group): `parent` is the index of the segment whose substitution holds this
    one (None at top level), and `group` numbers each separately walked body so
    a `cd` in one substitution never leaks into another.

    WHY A WALKER (tickets#7909). This used to be a split on `&&`, `||`, `;`,
    newline and `|`, and two shapes walked straight past it into a stalled
    rebase with no bypass anywhere:
        git status & git commit -m b    -- a lone `&` was not a split point, so
                                           the commit hid in the status segment
        echo "$(git commit -m inner)"   -- substitution bodies were never read
    Adding those as two more special cases is how the next one gets missed, so
    the walker follows the shell's own rules instead: the list operators
    (`&&` `||` `;` `&` `|` `|&` newline, and `( )`), quoting, escapes, line
    continuations, comments, heredoc bodies, and every place a command RUNS
    inside a word -- `$( )`, backticks, `<( )`, `>( )`, in or out of double
    quotes. `2>&1`-style redirects are not a background `&`.

    QUOTE AWARENESS IS LOAD-BEARING, not tidiness. With cwd tracking on top of
    a plain regex split, `echo "a ; cd /elsewhere" && git commit` yielded a
    phantom `cd /elsewhere` segment cut out of text the shell never executes;
    the tracker followed it and a commit into a PAUSED REBASE was ALLOWED
    (measured 2026-08-23). Segments keep their quotes, so each one is balanced
    and tokenizes cleanly.

    Comments and heredoc bodies look like segments but never run as one; both
    were measured planting a phantom `cd` (2026-08-23), so both are dropped
    exactly rather than split.

    A bare `( )` subshell is walked as a scoped child, like a substitution.

    UNREADABLE (the cwd tracker falls back to the session cwd): a `)` with no
    `(` (a case arm), a heredoc that never closes, an unclosed quote or
    substitution. Git calls are still found in all of them;
    only the cwd guess is dropped.
    """
    flat = []
    groups = [0]

    def emit(level, parent):
        level_segs, level_seps, level_children = level
        group = groups[0]; groups[0] += 1
        base = len(flat)
        for k, text in enumerate(level_segs):
            sep = level_seps[k] if k < len(level_seps) else None
            flat.append((text, sep, parent, group))
        for local_idx, child in level_children:
            emit(child, base + local_idx)

    segs, seps, children, _end, unreadable = _walk(command, 0, None)
    emit((segs, seps, children), None)
    return flat, unreadable


def _cd_targets(segment: str, bases):
    """Where a `cd` segment would land, relative to each of `bases`.

    Returns NOT_A_CD when the segment is not a cd, None when it is a cd whose
    destination cannot be resolved literally, else a list of absolute paths
    (one per base, since a RELATIVE `cd` means something different from each).
    """
    tokens = shell_tokens(segment)

    i = 0
    while i < len(tokens) and (
        ENV_ASSIGN_RE.match(tokens[i]) or tokens[i] in WRAPPER_PREFIXES
        or tokens[i] in RESERVED_PREFIXES
    ):
        i += 1
    if i >= len(tokens):
        return NOT_A_CD
    builtin = tokens[i]
    if builtin in UNRESOLVABLE_CD_BUILTINS:
        return None
    if builtin not in CD_BUILTINS:
        return NOT_A_CD

    rest = []
    seen_ddash = False
    for tok in tokens[i + 1:]:
        if not seen_ddash and tok == "--":
            seen_ddash = True
            continue
        if not seen_ddash and not rest and tok in CD_FLAGS:
            continue
        rest.append(tok)

    if not rest:
        # Bare `cd` is $HOME; bare `pushd` swaps the top of a stack we cannot see.
        if builtin == "pushd":
            return None
        home = os.path.expanduser("~")
        return [os.path.normpath(home)] if home and home != "~" else None
    if len(rest) > 1:
        return None

    dest = rest[0]
    if dest == "-":
        # $OLDPWD. Deliberately NOT resolved: tracking it correctly across the
        # ambiguous separators is more machinery than the shape is worth, and a
        # wrong OLDPWD is a wrong repository. Falls back to the session cwd.
        return None
    if any(c in dest for c in UNRESOLVABLE_PATH_CHARS):
        return None

    dest = os.path.expanduser(dest)
    if os.path.isabs(dest):
        return [os.path.normpath(dest)]
    if WINDOWS_DRIVE_RE.match(dest) or "\\" in dest:
        return None  # drive-relative / backslashed: not resolvable here
    return [os.path.normpath(os.path.join(b, dest)) for b in bases]


def _cwd_candidates_by_segment(segments, unreadable: bool, session_cwd: str):
    """Per segment from `_parse`, the working directories a command there could
    run in. Index-aligned with `segments`, which `_git_invocations` walks too.

    Usually a single directory; more than one only for the genuinely ambiguous
    `cd X ; git ...`, where the caller checks every candidate and blocks if ANY
    is mid-operation. A substitution body starts in the directory its own
    segment runs in, and a `cd` inside it stays inside it (its own group).
    """
    if unreadable:
        return [[session_cwd] for _ in segments]

    out = []
    state = {}   # group -> [current candidates, still tracking?]
    for idx, (seg, sep, parent, group) in enumerate(segments):
        if group not in state:
            start = [session_cwd] if parent is None else list(out[parent])
            state[group] = [start, True]
        current, tracking = state[group]
        out.append(list(current))
        if not tracking:
            continue

        targets = _cd_targets(seg, current)
        if targets is NOT_A_CD:
            continue
        if targets is None:
            # An unreadable `cd`: stop guessing and fall back to the session cwd
            # for the rest of this level -- byte-for-byte the behavior this
            # hook had before cwd tracking existed, so it cannot regress it.
            state[group] = [[session_cwd], False]
            continue

        if sep == "&&":
            state[group][0] = targets              # cd must have succeeded
        elif sep in (";", "\n"):
            state[group][0] = targets + [p for p in current if p not in targets]
        # `||` / `|` / `&` / end: the cd did not apply to what follows
    return out


def _is_git_exe(token: str) -> bool:
    """True iff `token` invokes git, on every platform this ships to.

    A bare `basename(token) != "git"` test is inert on Windows, where the
    command is `git.exe` (and `C:\\Program Files\\Git\\cmd\\git.exe` for an
    absolute invocation) -- the guard would silently never fire for an entire
    platform, which is worse than not shipping it there. Case-folded because
    Windows paths are case-insensitive.
    """
    base = os.path.basename(token.replace("\\", "/")).lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base == "git"


def _git_invocations(segments):
    """Yield (segment_index, subcommand, args, workdir_override, gitdir_override)
    for each git call in `segments` (from `_parse`). Skips leading env
    assignments and transparent wrappers so `FOO=1 sudo git commit` is still
    seen as a commit.

    The segment index is what lets the caller look up the working directory a
    preceding `cd` put this call in; it indexes the same list, so it stays
    correct even when earlier segments are skipped."""
    for seg_index, (seg, _sep, _parent, _group) in enumerate(segments):
        seg = seg.strip()
        if not seg:
            continue
        tokens = shell_tokens(seg)

        # Leading env assignments are skipped to find `git`, but GIT_DIR /
        # GIT_WORK_TREE are READ on the way past: `GIT_DIR=/other/repo git
        # commit` retargets git entirely, and a guard that resolved the repo
        # from cwd alone would clear the WRONG repository and allow the commit.
        # A false ALLOW is the failure mode that loses work, so this is worth
        # the few lines. (A GIT_DIR exported into the session env needs no
        # handling here -- the `rev-parse` subprocess inherits it already.)
        i = 0
        env_git_dir = None
        env_work_tree = None
        while i < len(tokens) and (
            ENV_ASSIGN_RE.match(tokens[i]) or tokens[i] in WRAPPER_PREFIXES
            or tokens[i] in RESERVED_PREFIXES
        ):
            if ENV_ASSIGN_RE.match(tokens[i]):
                k, _, v = tokens[i].partition("=")
                if k == "GIT_DIR":
                    env_git_dir = v
                elif k == "GIT_WORK_TREE":
                    env_work_tree = v
            i += 1
        if i >= len(tokens):
            continue
        if not _is_git_exe(tokens[i]):
            continue
        i += 1

        # An explicit flag outranks the env assignment, matching git itself.
        workdir_override = env_work_tree
        gitdir_override = env_git_dir
        # Walk git's global options to find the real subcommand.
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--") and "=" in tok:
                key, _, val = tok.partition("=")
                if key == "--git-dir":
                    gitdir_override = val
                elif key == "-C":
                    workdir_override = val
                i += 1
                continue
            if tok in GIT_GLOBAL_VALUE_OPTS:
                val = tokens[i + 1] if i + 1 < len(tokens) else None
                if tok == "-C" and val:
                    workdir_override = val
                elif tok == "--git-dir" and val:
                    gitdir_override = val
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            break

        if i >= len(tokens):
            continue
        yield seg_index, tokens[i], tokens[i + 1:], workdir_override, gitdir_override


def _is_resolution(subcmd: str, args) -> bool:
    """The acts that ADVANCE or END an in-flight operation. Never blocked.

    Two families: the operation-level verbs (`git rebase --abort`,
    `git merge --continue`, `git bisect reset`) and the path-level ones that
    take a side on a conflict (`git checkout --ours <f>`). Allowing only the
    first is what MYC-3779's fourth reporter hit on 2026-08-22: the guard let
    them run `--continue` but blocked every way to REACH it, so the bypass was
    the only exit on the repo the guard was correctly protecting.
    """
    if subcmd in RESOLVABLE_SUBCOMMANDS:
        return any(a in RESOLUTION_FLAGS for a in args)
    if subcmd in CONFLICT_SIDE_SUBCOMMANDS:
        return any(a in CONFLICT_SIDE_FLAGS for a in args)
    if subcmd == "bisect":
        return bool(args) and args[0] in {"reset", "bad", "good", "skip", "log", "view"}
    return False


def _resolve_git_dir(workdir: str, gitdir_override):
    """Absolute git-dir the command would act on, or None. Uses `git rev-parse
    --git-dir` (not a `.git` path guess) so a `.git` FILE pointing at a mirror,
    a linked worktree, and a bare repo all resolve correctly."""
    if gitdir_override:
        return os.path.normpath(os.path.join(workdir, os.path.expanduser(gitdir_override)))
    try:
        out = subprocess.run(
            ["git", "-C", workdir, "rev-parse", "--git-dir"],
            capture_output=True, text=True,
            # A vault path carries non-ASCII; text=True alone decodes with the
            # console code page, so on a cp1252 Windows console reading it
            # raises UnicodeDecodeError INSIDE subprocess.run and this guard
            # dies on the very repos it protects.
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SEC,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    path = out.stdout.strip()
    if not path:
        return None
    return os.path.normpath(os.path.join(workdir, path))


def _in_flight(git_dir: str):
    """(marker, description, owning_verb) for the first in-flight operation
    found, else None."""
    for marker, desc, owner in IN_FLIGHT_MARKERS:
        if os.path.exists(os.path.join(git_dir, marker)):
            return marker, desc, owner
    return None


def _is_detached(git_dir: str) -> bool:
    """Read git-dir/HEAD directly -- no second subprocess. Attached HEAD is
    `ref: refs/heads/<branch>`; anything else is a raw SHA, i.e. detached."""
    try:
        with open(os.path.join(git_dir, "HEAD"), "r", encoding="utf-8", errors="replace") as f:
            return not f.read().strip().startswith("ref:")
    except OSError:
        return False


def _block_message(subcmd: str, marker: str, desc: str, owner: str,
                   git_dir: str, workdir: str, moved: bool = False,
                   ambiguous: bool = False, session_cwd: str = "") -> str:
    resolution = (
        "  git bisect reset\n" if owner == "bisect"
        else "  git %s --abort      # or --continue -- see above, it is a real choice\n" % owner
    )
    # Say HOW this directory was arrived at whenever it is not the session cwd.
    # Without it the block reads as though it were about the session's own repo,
    # which is exactly the confusion that made the old wrong-repo block look
    # like a bug in the guard rather than a real finding about another repo.
    provenance = ""
    if moved:
        provenance += (
            f"  reached via : a `cd` earlier in this same command\n"
            f"  session cwd : {session_cwd or '(unknown)'}  <- NOT the repo above\n"
        )
    if ambiguous:
        provenance += (
            "  ambiguity   : `;` runs the next command whether or not the `cd` "
            "succeeded, so every candidate directory was checked and this one "
            "is mid-operation. Use `&&` to pin it.\n"
        )
    return (
        f"BLOCKED: `git {subcmd}` would mutate a repository that has an "
        f"operation already IN FLIGHT.\n\n"
        f"  working dir : {workdir}\n"
        f"  git-dir     : {git_dir}\n"
        f"  in flight   : {marker}  ({desc})\n"
        + provenance +
        "\n"
        "HEAD is almost certainly detached onto that operation's temporary base. "
        "A commit here does NOT land on the branch you think it does -- it lands "
        "on the in-flight state, and the next `--abort` moves the branch out from "
        "under it. That is not hypothetical: on 2026-07-28 a rebase stalled for "
        "22+ hours, ~22 commits landed on its detached HEAD, and six commits from "
        "four different sessions fell off `main` when one session branched from an "
        "earlier point.\n\n"
        "This is a GIT-STATE check, not a session check. No sibling session needs "
        "to be alive for this to be dangerous -- an abandoned rebase is exactly "
        "the case a liveness lock cannot see.\n\n"
        "DO NOT `rm -rf` the operation directory (e.g. .git/rebase-merge). It "
        "holds an AUTOSTASH -- uncommitted work parked when the operation "
        "started. Deleting the directory drops that pointer silently and takes "
        "those changes with it. `--abort` and `--continue` both restore it; a "
        "hand-delete does not.\n\n"
        "`--abort` vs `--continue` is a judgment call, and it belongs to whoever "
        "owns this operation -- not to a passing session and not to this hook. "
        "Continuing a stale rebase can force a branch back to a days-old base. "
        "Find that person, or confirm the operation is abandoned, before ending "
        "it.\n\n"
        "Safe right now, without touching the operation:\n"
        f"  git -C {workdir} status\n"
        f"  git -C {workdir} branch --contains HEAD    # says '(no branch, rebasing <x>)'\n"
        f"  git -C {workdir} tag anchor/<what-this-is> # anchors a commit you already made\n"
        "  git branch <name>                          # a pushed branch is what actually preserves work\n\n"
        "Ending the operation is NOT blocked by this hook -- these run fine, "
        "once you know which one is right:\n"
        + resolution +
        f"\nBypass (document why): {BYPASS_VAR}=1\n"
    )


def _detached_warning(subcmd: str, git_dir: str, workdir: str) -> str:
    return (
        f"WARNING: `git {subcmd}` targets a repo whose HEAD is DETACHED (no "
        f"in-flight rebase/merge/cherry-pick found, so this is the survivable "
        f"case).\n"
        f"  working dir : {workdir}\n"
        f"  git-dir     : {git_dir}\n\n"
        "A commit here belongs to no branch. It is recoverable from the reflog, "
        "but it will not appear on any branch and it is a garbage-collection "
        "candidate once the reflog entry ages out.\n\n"
        "If this is deliberate (inspecting an old commit, a bisect run), carry "
        "on. If it is not, attach to a branch BEFORE mutating:\n"
        f"  git -C {workdir} switch -c <branch>   # keep this work on a real branch\n"
        f"  git -C {workdir} switch -              # or go back where you were\n\n"
        "Not blocking -- detached HEAD alone is a normal state. The blocking "
        "case is a detached HEAD that belongs to a PAUSED operation, which is "
        "reported separately."
    )


def main() -> int:
    # NOTE: the bypass is resolved here but APPLIED at the block site, so the
    # audit record can name what it suppressed. Returning early here would make
    # every bypass indistinguishable from every other -- including the ones that
    # suppressed nothing at all.
    bypass_env = os.environ.get(BYPASS_VAR) == "1"

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (json.JSONDecodeError, ValueError):
        return 0

    if payload.get("tool_name") != "Bash":
        return 0

    command = (payload.get("tool_input", {}) or {}).get("command", "") or ""
    if not command.strip():
        return 0

    # Cheapest possible reject: the overwhelming majority of Bash calls are not
    # git at all, and must cost nothing beyond this substring test. Case-folded
    # -- a case-sensitive test here silently skipped `GIT.EXE commit` on
    # Windows, defeating the whole hook before the parser ever ran.
    if "git" not in command.lower():
        return 0

    segs, unreadable = _parse(command)
    session_cwd = payload.get("cwd") or os.getcwd()
    seg_cwds = _cwd_candidates_by_segment(segs, unreadable, session_cwd)
    warnings = []
    warned_git_dirs = set()

    for seg_index, subcmd, args, workdir_override, gitdir_override in _git_invocations(segs):
        if subcmd not in MUTATING_SUBCOMMANDS:
            continue
        if _is_resolution(subcmd, args):
            continue  # ending the operation is exactly what should stay possible

        seg_text = segs[seg_index][0] if seg_index < len(segs) else ""
        bypassed = bypass_env or _segment_inline_bypass(seg_text, BYPASS_VAR)

        bases = seg_cwds[seg_index] if seg_index < len(seg_cwds) else [session_cwd]
        moved = bases != [session_cwd]
        ambiguous = len(bases) > 1
        seen_git_dirs = set()

        for base in bases:
            workdir = base
            if workdir_override:
                # An ABSOLUTE `-C` outranks the base outright -- os.path.join
                # already discards the left side for an absolute right side, so
                # every base collapses to the same target and the dedupe below
                # keeps this to one resolution.
                workdir = os.path.normpath(
                    os.path.join(base, os.path.expanduser(workdir_override))
                )
            if not os.path.isdir(workdir):
                continue

            git_dir = _resolve_git_dir(workdir, gitdir_override)
            if not git_dir or not os.path.isdir(git_dir):
                continue  # not a git repo (or unreadable) -> fail open
            if git_dir in seen_git_dirs:
                continue  # several candidate dirs, one underlying repository
            seen_git_dirs.add(git_dir)

            found = _in_flight(git_dir)
            if found:
                marker, desc, owner = found
                if bypassed:
                    # Honored -- and now on the record, with the thing it let
                    # through. This is the ONLY place a bypass is logged: one
                    # that suppressed nothing is not worth a line.
                    # `break`, not `return 0`: a bypass covers ITS git call
                    # only. Returning here let a bypassed (or phantom) call
                    # wave through every later git call in the command.
                    log_fire(HOOK_NAME, status="bypassed", subcmd=subcmd,
                             marker=marker, workdir=workdir, git_dir=git_dir,
                             via="env" if bypass_env else "inline")
                    break
                log_fire(HOOK_NAME, status="blocked", subcmd=subcmd,
                         marker=marker, workdir=workdir, git_dir=git_dir)
                sys.stderr.write(_block_message(
                    subcmd, marker, desc, owner, git_dir, workdir,
                    moved=moved, ambiguous=ambiguous, session_cwd=session_cwd,
                ))
                return 2

            # One warning per repository, not per candidate path that reaches it.
            if bypassed:
                continue
            if _is_detached(git_dir) and git_dir not in warned_git_dirs:
                warned_git_dirs.add(git_dir)
                warnings.append(_detached_warning(subcmd, git_dir, workdir))

    if warnings:
        log_fire(HOOK_NAME, status="warned", detail="detached-head")
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": "\n\n".join(warnings),
            }
        }))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Fail open, always. Blocking every git command in a repo because this
        # guard hit an unexpected input is a worse outcome than the rare miss.
        sys.exit(0)
