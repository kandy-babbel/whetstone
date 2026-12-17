#!/bin/sh
# Installs Whetstone into a repository, or into a harness around a clone of one.
#
#   sh install.sh                                  # here, in a repository you may commit to
#   sh install.sh --harness <repository> [dir]     # a harness of your own around a clone
#   sh install.sh --plan                           # planning only, here: a repository, or a harness
#   sh install.sh --plan --harness <repository> [dir]   # planning only, in a harness of your own
#
# Options:
#   --plan          install Whetstone's planning (the whetstone-planner bundle), with its builder
#                   from the release after 0.11.1 on, instead of its review; it can share a
#                   repository or a harness with the review or not
#   --adr-folder P  with --plan: a folder of the repository that holds its ADRs, relative
#                   to its root; repeat it for several (default: the folders already
#                   configured, else docs/adr)
#   --version V     the Whetstone bundle version to install (default: the one below)
#   --base-ref R    the branch pull requests merge into (default: the one already
#                   configured, else what origin/HEAD names, else origin/main)
#   --catalog URL   where the catalogs are (default: this release on GitHub)
#   --no-defaults   do not add Spec Kit's own catalogs back
#
# It runs only Spec Kit, git, python3 and the shell. It is safe to run again, and running
# it again over an older Whetstone upgrades it: the catalogs are pointed at --catalog and
# the bundle is updated in place, keeping your config. It adds Whetstone's ask and deny
# rules to your own .claude/settings.local.json, never to the shared settings.json, and
# with --plan sets up the tool gate there for your own sessions: its one PreToolUse hook,
# running a copy of the gate kept outside the project, disableAllHooks false and
# plansDirectory .whetstone/plans. It commits nothing in a repository of
# yours; in a harness it makes the one commit that holds the install. Read it before you run it.
set -eu

VERSION=0.11.1
CATALOG=https://raw.githubusercontent.com/kandy-babbel/whetstone/main/catalog
SPECKIT=https://raw.githubusercontent.com/github/spec-kit/main
HARNESS=
TARGET=
BASE_REF=
ADR_FOLDERS=
DEFAULTS=1
PLAN=0

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
usage() {
    cat <<'USAGE'
Installs Whetstone into a repository, or into a harness around a clone of one.

  sh install.sh                                  # here, in a repository you may commit to
  sh install.sh --harness <repository> [dir]     # a harness of your own around a clone
  sh install.sh --plan                           # planning only, here: a repository, or a harness
  sh install.sh --plan --harness <repository> [dir]   # planning only, in a harness of your own

Options:
  --plan          install Whetstone's planning (the whetstone-planner bundle), with its builder
                  from the release after 0.11.1 on, instead of its review; it can share a
                  repository or a harness with the review or not
  --adr-folder P  with --plan: a folder of the repository that holds its ADRs, relative
                  to its root; repeat it for several (default: the folders already
                  configured, else docs/adr)
  --version V     the Whetstone bundle version to install (default: the one below)
  --base-ref R    the branch pull requests merge into (default: the one already
                  configured, else what origin/HEAD names, else origin/main)
  --catalog URL   where the catalogs are (default: this release on GitHub)
  --no-defaults   do not add Spec Kit's own catalogs back

It runs only Spec Kit, git, python3 and the shell. It is safe to run again, and running
it again over an older Whetstone upgrades it: the catalogs are pointed at --catalog and
the bundle is updated in place, keeping your config. It adds Whetstone's ask and deny
rules to your own .claude/settings.local.json, never to the shared settings.json, and
with --plan sets up the tool gate there for your own sessions: its one PreToolUse hook,
running a copy of the gate kept outside the project, disableAllHooks false and
plansDirectory .whetstone/plans. It commits nothing in a repository of
yours; in a harness it makes the one commit that holds the install. Read it before you run it.
USAGE
}

while [ $# -gt 0 ]; do
    case $1 in
        --harness) [ $# -ge 2 ] || die "--harness needs the repository to clone"; HARNESS=$2; shift 2
                   if [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then TARGET=$1; shift; fi ;;
        --version) [ $# -ge 2 ] || die "--version needs a value"; VERSION=$2; shift 2 ;;
        --base-ref) [ $# -ge 2 ] || die "--base-ref needs a value"; BASE_REF=$2; shift 2 ;;
        --adr-folder) [ $# -ge 2 ] || die "--adr-folder needs a folder, relative to the repository's root"
                      # Relative, plain segments only: each becomes a YAML scalar and a permission rule.
                      f=${2#./}; while [ "${f%/}" != "$f" ]; do f=${f%/}; done
                      case /$f/ in
                          //|*//*|*/./*|*/../*|*/-*|*[!A-Za-z0-9._/-]*)
                              die "--adr-folder takes a folder relative to the repository's root, in letters, digits, '.', '_', '-' (not first) and '/', not '$2'" ;;
                      esac
                      case " $ADR_FOLDERS " in *" $f "*) ;; *) ADR_FOLDERS=${ADR_FOLDERS:+$ADR_FOLDERS }$f ;; esac
                      shift 2 ;;
        --catalog) [ $# -ge 2 ] || die "--catalog needs a URL"; CATALOG=$2; shift 2 ;;
        --no-defaults) DEFAULTS=0; shift ;;
        --plan) PLAN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown argument: $1" ;;
    esac
done

# Planning has no base_ref; the review takes its ADR folders from each FREEZE, not from a setting.
if [ "$PLAN" = 1 ]; then
    BUNDLE=whetstone-planner
    [ -z "$BASE_REF" ] || die "--base-ref is the review's setting; --plan has none"
else
    BUNDLE=whetstone
    [ -z "$ADR_FOLDERS" ] || die "--adr-folder is the planner's setting: add --plan (the review reads the ADR folders from each FREEZE)"
fi

# 0. Spec Kit takes catalogs over HTTPS only, localhost included; refuse anything
# else now, before a catalog is touched.
for u in "$CATALOG" "$SPECKIT"; do
    case $u in
        https://?*) ;;
        *) die "a catalog must be an https:// URL, not $u (Spec Kit refuses anything else)" ;;
    esac
done

# 1. Tools. Planning runs no uv.
if [ "$PLAN" = 1 ]; then TOOLS="git python3 specify"; else TOOLS="git python3 uv specify"; fi
for t in $TOOLS; do
    command -v "$t" >/dev/null 2>&1 || case $t in
        specify) die "specify is missing. Install Spec Kit: uv tool install specify-cli --from git+https://github.com/github/spec-kit.git" ;;
        uv) die "uv is missing: https://docs.astral.sh/uv/getting-started/installation/" ;;
        *) die "$t is missing" ;;
    esac
done
command -v claude >/dev/null 2>&1 || say "note: claude is not on PATH; the runs need Claude Code 2.1.329 or later"
if [ "$PLAN" = 1 ]; then
    command -v gh >/dev/null 2>&1 || say "note: gh is not on PATH; planning reads a GitHub issue with it (a Linear one needs LINEAR_API_KEY instead)"
fi

# Git's repository variables (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE and the like) would point
# every git call below at another repository than the one here: they are cleared.
unset $(git rev-parse --local-env-vars)

# Your own ignore rules, core.excludesFile, as git reads it here from your config
# (GIT_CONFIG_GLOBAL included), for wgit below; empty when it is not set. Read again after
# the install moves to another folder. It stops the install, with git's own reason, when
# git cannot read your config: without your ignore rules, files you ignore would count.
read_excludes() {
    rx_rc=0
    EXCLUDES=$(
        global=${GIT_CONFIG_GLOBAL-}; keep=${GIT_CONFIG_GLOBAL+1}
        for v in $(env | sed -n 's/^\(GIT_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
        [ -z "$keep" ] || export GIT_CONFIG_GLOBAL="$global"
        git config --path --get core.excludesFile
    ) || rx_rc=$?
    [ "$rx_rc" -le 1 ] || die "git could not read your core.excludesFile; fix your git config and run this again"
}
read_excludes

# Git for reading, as Whetstone's own steps run it: no user or system config or attributes,
# hooks, replace refs or grafts, and none of your GIT_* variables; your own ignore rules
# stay (core.excludesFile, or git's default per-user ignore file). Cloning and the
# harness commit keep your config (credentials, identity).
wgit() (
    for v in $(env | sed -n 's/^\(GIT_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
    if [ -n "$EXCLUDES" ]; then set -- -c "core.excludesFile=$EXCLUDES" "$@"; fi
    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ATTR_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 \
        GIT_NO_REPLACE_OBJECTS=1 GIT_GRAFT_FILE=/dev/null git -c core.hooksPath=/dev/null \
        -c core.fsmonitor=false -c core.attributesFile=/dev/null -c advice.graftFileDeprecated=false "$@"
)

# A repo entry at the root, directory or link, makes the project a harness. This is the
# one test of a valid one, the same as core's repo.py layout_errors() and the planner's
# preflight.py harness_stops(): repo/ is a directory and
# not a link, repo/.git is a directory and not a link, and git agrees that repo/ is the
# root of a repository of its own.
check_harness() {
    ch_next="make repo/ a local clone (git clone <repository> repo), or install into a new harness with --harness <repository> <dir>"
    [ ! -L repo ] || die "repo/ is a symbolic link, so this is no valid harness: $ch_next"
    [ -d repo ] || die "repo is not a directory, so this is no valid harness: $ch_next"
    { [ -d repo/.git ] && [ ! -L repo/.git ]; } \
        || die "repo/.git is not a directory, so repo/ is no local clone (a plain folder, a worktree or a link): $ch_next"
    ch_top=$(wgit -C repo rev-parse --show-toplevel 2>/dev/null) || die "git cannot read the repository in repo/: $ch_next"
    ch_common=$(wgit -C repo rev-parse --git-common-dir 2>/dev/null) || die "git cannot read the repository in repo/: $ch_next"
    case $ch_common in /*) ;; *) ch_common=repo/$ch_common ;; esac
    [ "$(cd "$ch_top" 2>/dev/null && pwd -P)" = "$(cd repo && pwd -P)" ] \
        || die "git sees $ch_top as the repository under repo/, not repo/ itself: $ch_next"
    [ "$(cd "$ch_common" 2>/dev/null && pwd -P)" = "$(cd repo/.git && pwd -P)" ] \
        || die "repo/ shares its git directory with $ch_common: $ch_next"
}

# merge_rules [check] [gate] [ask RULE...] [deny RULE...]: adds the rules missing from
# permissions.ask and permissions.deny in .claude/settings.local.json, your own file, keeping
# every other key and entry, and takes the same rules out of the shared .claude/settings.json,
# where earlier installs put them. With gate, it also copies the tool gate out of the project,
# to $XDG_STATE_HOME/whetstone/gate/bin/ (~/.local/state by default) under a name its content
# gives, so that no checkout or edit in the project changes it, and sets up its one hook in
# the local file, by the absolute paths of this python3, of that copy and of this folder (an
# older gate hook is replaced); a deny rule on the gate's folder there, which keeps the Edit
# and Write tools off the copy, its log and its session records; and disableAllHooks false,
# plansDirectory .whetstone/plans.
# It says what it changed. With check it changes nothing and only checks the files. It
# writes nothing when a file is not a JSON object or those keys have the wrong type.
merge_rules() {
    python3 -I -B - "$@" <<'EOF'
import hashlib, importlib.util, json, os, shlex, shutil, sys
SHARED, LOCAL = os.path.join(".claude", "settings.json"), os.path.join(".claude", "settings.local.json")
GATE_FILE = ".specify/extensions/whetstone-plan/scripts/gate.py"
GATES = (GATE_FILE, os.path.join("whetstone", "gate", "bin", "gate-"))  # what an older gate hook runs
LOCAL_SET = {"disableAllHooks": False, "plansDirectory": ".whetstone/plans"}
def die(path, why):
    sys.exit(f"install.sh: {path} {why}; fix it and run this again")
def load(path):
    if os.path.islink(path):
        die(path, "is a symbolic link, which this would replace")
    try:
        with open(path, encoding="utf-8") as f:
            settings = json.load(f)
    except FileNotFoundError:
        settings = {}
    except (OSError, ValueError) as e:
        die(path, f"cannot be read as JSON ({e})")
    if not isinstance(settings, dict):
        die(path, "is not a JSON object")
    return settings
def save(path, settings):
    tmp = path + ".whetstone-new"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except OSError as e:
        die(path, f"cannot be written ({e})")
def permissions(path, settings):
    perms = settings.get("permissions", {})
    if not isinstance(perms, dict):
        die(path, 'has a "permissions" that is not an object')
    for kind in want:
        have = perms.get(kind, [])
        if not isinstance(have, list) or not all(isinstance(r, str) for r in have):
            die(path, f'has a "permissions.{kind}" that is not a list of strings')
    return perms
want, kind, check, gate = {"ask": [], "deny": []}, "ask", False, False
for a in sys.argv[1:]:
    if a in want:
        kind = a
    elif a == "check":
        check = True
    elif a == "gate":
        gate = True
    else:
        want[kind].append(a)
if gate:  # the gate's folder as the gate itself names it, so the copy and the rule go where it keeps its state
    spec = importlib.util.spec_from_file_location("whetstone_gate", GATE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    STATE = os.path.abspath(module.state_dir(os.environ))
    BIN = os.path.join(STATE, "bin")
    want["deny"].append(f"Edit(/{STATE}/**)")

shared, local = load(SHARED), load(LOCAL)
moved, added = [], []
perms = permissions(SHARED, shared)
for kind, wanted in want.items():
    gone = [r for r in perms.get(kind, []) if r in wanted]
    if gone:
        perms[kind] = [r for r in perms[kind] if r not in wanted]
        moved += [f"took out of permissions.{kind} in {SHARED}, into {LOCAL}: {r}" for r in gone]
perms = permissions(LOCAL, local)
for kind, wanted in want.items():
    new = [r for r in dict.fromkeys(wanted) if r not in perms.get(kind, [])]
    if new:
        perms[kind] = perms.get(kind, []) + new
        local["permissions"] = perms
        added += [f"added to permissions.{kind} in {LOCAL}: {r}" for r in new]
hooks = local.get("hooks", {})
if not isinstance(hooks, dict):
    die(LOCAL, 'has a "hooks" that is not an object')
for event, have in hooks.items():
    if not isinstance(have, list) or not all(isinstance(e, dict) for e in have):
        die(LOCAL, f'has a "hooks.{event}" that is not a list of objects')
if check:
    sys.exit(0)
if gate:
    with open(GATE_FILE, "rb") as f:
        code = f.read()
    copy = os.path.join(BIN, f"gate-{hashlib.sha256(code).hexdigest()[:16]}.py")
    try:
        os.makedirs(BIN, mode=0o700, exist_ok=True)
        with open(copy + ".new", "wb") as f:
            f.write(code)
        os.replace(copy + ".new", copy)
    except OSError as e:
        sys.exit(f"install.sh: the tool gate could not be copied to {copy} ({e}); fix it and run this again")
    command = shlex.join([sys.executable, "-I", "-B", copy, "you", "PreToolUse", os.getcwd()])
    entry = {"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 60, "onFailure": "block"}]}
    # One gate hook, as it is written here: any other entry that runs a gate (an older
    # install's, one for another event, one edited by hand) is taken out.
    def is_gate(e):
        return isinstance(e.get("hooks"), list) and any(
            isinstance(h, dict) and any(g in str(h.get("command", "")) for g in GATES) for h in e["hooks"])
    for event in list(hooks):
        kept = [e for e in hooks[event] if not is_gate(e) or (event == "PreToolUse" and e == entry)]
        if len(kept) != len(hooks[event]):
            added.append(f"took an older tool gate hook out of hooks.{event} in {LOCAL}")
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    if entry not in hooks.get("PreToolUse", []):
        hooks["PreToolUse"] = hooks.get("PreToolUse", []) + [entry]
        added.append(f"added the tool gate's hook to {LOCAL}: {command}")
    if hooks:
        local["hooks"] = hooks
    for key, value in LOCAL_SET.items():
        if key not in local or local[key] != value or type(local[key]) is not type(value):
            local[key] = value
            added.append(f"set {key} to {json.dumps(value)} in {LOCAL}")
# Your file first: if this stops between the two, the rules are in both files, not in neither.
if added:
    save(LOCAL, local)
if moved:
    save(SHARED, shared)
for line in moved + added:
    print(line)
EOF
}

# 2. Where. In a harness the install sits at its root and the repository is the clone at repo/.
IN_HARNESS=0
if [ -n "$HARNESS" ]; then
    [ -d "$HARNESS" ] && HARNESS=$(cd "$HARNESS" && pwd)     # a local path, before we move
    [ -n "$TARGET" ] || TARGET=whetstone-$(basename "$HARNESS" .git)
    [ -e "$TARGET" ] && [ ! -d "$TARGET/.git" ] && die "$TARGET exists and is not a git repository"
    mkdir -p "$TARGET"
    cd "$TARGET"
    read_excludes
    [ -d .git ] || git init -q
    if [ -e repo ] || [ -L repo ]; then check_harness; fi
    IN_HARNESS=1
else
    [ "$(wgit rev-parse --show-toplevel 2>/dev/null)" = "$(pwd -P)" ] || die "run this from the root of a git repository, or use --harness <repository>"
    if [ -e repo ] || [ -L repo ]; then
        check_harness
        [ "$PLAN" = 1 ] || die "this is a harness (repo/ is a clone): install the review here with sh install.sh --harness <repository> ."
        IN_HARNESS=1
    fi
fi
ROOT=$(pwd)
# A settings file the rules or the hooks cannot go into stops the install before it changes anything.
merge_rules check

# 2b. uv from proto needs a pinned version here, or every core step fails. Planning runs no uv.
[ "$PLAN" = 1 ] || case $(command -v uv) in
    */.proto/shims/*|"${PROTO_HOME:-$HOME/.proto}"/shims/*)
        if ! grep -qs '^uv *=' .prototools; then
            UV=$(ls "${PROTO_HOME:-$HOME/.proto}/tools/uv" 2>/dev/null | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1)
            [ -n "$UV" ] || die "uv comes from proto but no version is installed: proto install uv"
            printf 'uv = "%s"\n' "$UV" >> .prototools
            say "note: uv comes from proto; pinned uv = $UV in .prototools (commit it)"
        fi ;;
esac

# 3. Spec Kit project.
if [ ! -d .specify ]; then
    specify init --here --force --non-interactive --integration claude --script sh --ignore-agent-tools
fi

# 4. Catalogs and the bundle.
# A catalog already registered under our name is replaced when its URL differs,
# and left alone when it is the same. Bundle, extension and preset catalogs are
# removed by name, workflow and step catalogs by their index in the list.
catalog_url() {   # file key name -> "index url" of that entry, or nothing
    [ -f "$1" ] || return 0
    python3 -I - "$@" <<'EOF'
import sys
path, key, name = sys.argv[1:4]
entries, cur = [], None
for line in open(path, encoding="utf-8"):
    s = line.rstrip("\n")
    if s.startswith("- "):
        cur = {}
        entries.append(cur)
        s = "  " + s[2:]
    if cur is not None and s.startswith("  ") and not s.startswith("   ") and ":" in s:
        k, v = s.strip().split(":", 1)
        cur[k.strip()] = v.strip().strip("'\"")
for i, e in enumerate(entries):
    if e.get(key) == name:
        print(i, e.get("url", ""))
        break
EOF
}
add_catalog() {   # kind url -- add arguments (own variable names: sh functions share variables with their caller)
    ac_kind=$1 ac_url=$2; shift 3
    case $ac_kind in
        step) specify workflow step catalog add "$ac_url" "$@" ;;
        *) specify $ac_kind catalog add "$ac_url" "$@" ;;
    esac
}
set_catalog() {   # kind file key name url -- add arguments
    kind=$1 file=$2 key=$3 name=$4 url=$5; shift 6
    found=$(catalog_url "$file" "$key" "$name")
    was=
    if [ -n "$found" ]; then
        was=${found#* }
        [ "$was" = "$url" ] && return 0
        case $kind in
            bundle|extension|preset) specify $kind catalog remove "$name" ;;
            workflow) specify workflow catalog remove "${found%% *}" ;;
            step) specify workflow step catalog remove "${found%% *}" ;;
        esac
    fi
    # Spec Kit can only refuse a catalog once the old one is gone (same name): put the old one back then.
    if ! add_catalog "$kind" "$url" -- "$@"; then
        if [ -n "$was" ] && add_catalog "$kind" "$was" -- "$@"; then
            die "Spec Kit refused the $kind catalog $url; the one it replaced ($was) is back in place"
        fi
        die "Spec Kit refused the $kind catalog $url${was:+, and the one it replaced ($was) could not be put back: add it again or run this again with a good --catalog}"
    fi
    [ -z "$was" ] || say "replaced the $kind catalog '$name' (was $was)"
}
# Planning has a preset and no workflow step; the review has a step and no preset.
set_catalog bundle .specify/bundle-catalogs.yml id whetstone "$CATALOG/bundles.json" -- --id whetstone
set_catalog extension .specify/extension-catalogs.yml name whetstone "$CATALOG/extensions.json" -- --name whetstone --install-allowed --priority 1
set_catalog workflow .specify/workflow-catalogs.yml name whetstone "$CATALOG/workflows.json" -- --name whetstone
if [ "$PLAN" = 1 ]; then
    set_catalog preset .specify/preset-catalogs.yml name whetstone "$CATALOG/presets.json" -- --name whetstone --install-allowed --priority 1
else
    set_catalog step .specify/step-catalogs.yml name whetstone "$CATALOG/steps.json" -- --name whetstone
fi
if [ "$DEFAULTS" = 1 ]; then
    set_catalog extension .specify/extension-catalogs.yml name default "$SPECKIT/extensions/catalog.json" -- --name default --install-allowed --priority 2
    set_catalog workflow .specify/workflow-catalogs.yml name default "$SPECKIT/workflows/catalog.json" -- --name default
    if [ "$PLAN" = 1 ]; then
        set_catalog preset .specify/preset-catalogs.yml name default "$SPECKIT/presets/catalog.json" -- --name default --install-allowed --priority 2
    else
        set_catalog step .specify/step-catalogs.yml name default "$SPECKIT/workflows/step-catalog.json" -- --name default
    fi
fi

installed() {
    [ -f .specify/bundle-records.json ] || return 0
    python3 -I - "$BUNDLE" <<'EOF'
import json, sys
recs = json.load(open(".specify/bundle-records.json")).get("bundles", [])
print(next((b.get("version", "") for b in recs if b.get("bundle_id") == sys.argv[1]), ""))
EOF
}
CONFIG=.specify/extensions/whetstone-core/whetstone-core-config.yml
PLAN_CONFIG=.specify/extensions/whetstone-plan/whetstone-plan-config.yml
OLD=$(installed)
if [ "$OLD" = "$VERSION" ]; then
    say "$BUNDLE $VERSION is already installed here."
elif [ -n "$OLD" ]; then
    # bundle install refuses an installed bundle; update keeps the config files.
    say "Upgrading $BUNDLE $OLD to $VERSION."
    specify bundle update "$BUNDLE"
    NOW=$(installed)
    [ "$NOW" = "$VERSION" ] || die "the catalog at $CATALOG gave $BUNDLE $NOW, not $VERSION; point --catalog at the $VERSION release"
else
    specify bundle install "$BUNDLE" --version "$VERSION"
fi
# The builder came after the planner: a $VERSION installed, or in a catalog, from before it has
# none. Its rule and what is said of it below come only with the extension itself.
BUILDER=
[ ! -f .specify/extensions/whetstone-build/scripts/build.py ] || BUILDER=1

# config_set file key value: sets a key of a YAML config to a single-quoted string, so a
# branch named like a number or a boolean (2024, on) is read as the string it is. The key's
# line is replaced where it stands, comments around it kept; a missing key is added at the
# end. A file that already says so is not written.
config_set() {
    python3 -I - "$@" <<'PY'
import re, sys
path, key, value = sys.argv[1:]
with open(path, encoding="utf-8") as f:
    lines = f.read().splitlines(keepends=True)
line = f"{key}: '" + value.replace("'", "''") + "'\n"
at = [i for i, text in enumerate(lines) if re.match(re.escape(key) + r"\s*:", text)]
if at == [] or [lines[i] for i in at] != [line]:
    for i in reversed(at[1:]):
        del lines[i]
    if at:
        lines[at[0]] = line
    else:
        lines[-1:] = [lines[-1].rstrip("\n") + "\n"] if lines else []
        lines.append(line)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
PY
}

# append_line file line: adds the line at the end of the file, on a line of its own.
append_line() {
    [ ! -s "$1" ] || [ -z "$(tail -c 1 "$1")" ] || printf '\n' >> "$1"
    printf '%s\n' "$2" >> "$1"
}

# 5. Working files stay out of git; no compiled Python under the install.
touch .gitignore
for line in '.review/' '.specify/workflows/runs/' '.specify/**/.cache/' '.specify/.*.lock' '__pycache__/' \
        '.claude/settings.local.json' '.whetstone/'; do
    [ "$PLAN" = 1 ] && [ "$line" = .review/ ] && continue
    [ "$line" = .whetstone/ ] && [ "$PLAN" = 0 ] && continue
    grep -qxF -- "$line" .gitignore || append_line .gitignore "$line"
done
for d in .specify .claude; do
    [ -d "$d" ] || continue
    find "$d" -name __pycache__ -type d -prune -exec rm -rf {} +
done

# 6. The clone, in a harness.
if [ "$IN_HARNESS" = 1 ]; then
    grep -qxF -- 'repo/' .gitignore || append_line .gitignore 'repo/'
    if [ ! -e repo ] && [ ! -L repo ]; then
        git clone "$HARNESS" repo
        check_harness
    fi
    REPO=repo
else
    REPO=.
fi

# 7. Settings.
if [ "$PLAN" = 1 ]; then
    # adr_folders <get|set> [folder...], in the planner's config: a YAML block list of plain
    # scalars, one "  - <folder>" a line. get prints one folder a line; set replaces the list,
    # or adds it at the end, keeping every other line.
    adr_folders() {
        python3 -I - "$PLAN_CONFIG" "$@" <<'EOF'
import os, re, shutil, sys
path, mode, given = sys.argv[1], sys.argv[2], sys.argv[3:]
def die(why):
    sys.exit(f"install.sh: {why}")
def value(s):   # a plain scalar, without its comment
    return re.split(r"\s#", s, maxsplit=1)[0].strip()
def folder(f):  # relative to the repository's root, in plain segments, as --adr-folder takes it
    f = f[2:] if f.startswith("./") else f
    f = f.rstrip("/")
    if not f or any(p in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._-]*", p) for p in f.split("/")):
        die(f"adr_folders in {path} lists {f!r}: list folders relative to the repository's root, in letters, "
            "digits, '.', '_', '-' (not first) and '/', and run this again")
    return f
with open(path, encoding="utf-8") as f:
    lines = f.read().splitlines(keepends=True)
keys = [i for i, line in enumerate(lines) if re.match(r"adr_folders\s*:", line)]
if len(keys) > 1:
    die(f"{path} sets adr_folders more than once; keep one and run this again")
items, start, end = [], None, None
if keys:
    start = end = keys[0]
    rest = value(lines[start].split(":", 1)[1])
    if rest not in ("", "[]"):
        die(f"adr_folders in {path} must be a block list, one '  - <folder>' a line; fix it and run this again")
    j = start + 1
    while rest == "" and j < len(lines):
        s = lines[j].strip()
        if re.match(r"-(\s|$)", s):
            items.append(value(s[1:]))
            end = j
        elif s and not s.startswith("#"):
            break
        j += 1
if mode == "get":
    if start is None:
        die(f"{path} has no adr_folders: add it, or run this again with --adr-folder <folder>")
    print("\n".join(dict.fromkeys(folder(i) for i in items)))
    sys.exit(0)
block = ["adr_folders:\n"] + [f"  - {f}\n" for f in given]
if start is None:
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines += block
else:
    lines[start:end + 1] = block
tmp = path + ".whetstone-new"
with open(tmp, "w", encoding="utf-8") as f:
    f.write("".join(lines))
shutil.copymode(path, tmp)
os.replace(tmp, path)
EOF
    }
    # The ADR folders a FREEZE pins, relative to the repository's root (repo/ in a harness).
    # --adr-folder replaces them; without it the config keeps the folders it has, which in a
    # new install are the template's, docs/adr.
    [ -f "$PLAN_CONFIG" ] || die "$PLAN_CONFIG is missing after the install: copy .specify/extensions/whetstone-plan/whetstone-plan-config.template.yml to it and run this again"
    [ -z "$ADR_FOLDERS" ] || adr_folders set $ADR_FOLDERS
    ADR_FOLDERS=$(adr_folders get)
    ADR_FOLDERS=$(printf '%s\n' "$ADR_FOLDERS" | tr '\n' ' ')
    ADR_FOLDERS=${ADR_FOLDERS% }
    for f in $ADR_FOLDERS; do
        [ -d "$REPO/$f" ] || say "note: there is no $f in the repository yet; freeze sign refuses an ADR folder that is missing at the commit it reads"
    done
else
    [ -f "$CONFIG" ] || die "$CONFIG is missing after the install"
    # An install that was here before keeps its base_ref as it is written, unless --base-ref
    # gives another; a new one gets origin's default.
    if [ -n "$BASE_REF" ] || [ -z "$OLD" ] || ! grep -q '^base_ref:' "$CONFIG"; then
        if [ -z "$BASE_REF" ]; then
            BASE_REF=$(wgit -C "$REPO" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)
            [ -n "$BASE_REF" ] || BASE_REF=origin/main
        fi
        config_set "$CONFIG" base_ref "$BASE_REF"
    fi
    # Where the review reads the approved spec: the repository's history, or the harness's
    # at its current branch. A setting already there is kept.
    if [ "$IN_HARNESS" = 1 ]; then
        grep -q '^spec_source:' "$CONFIG" || append_line "$CONFIG" "spec_source: harness"
        if ! grep -q '^spec_ref:' "$CONFIG"; then
            SPEC_REF=$(wgit symbolic-ref -q --short HEAD || true)
            if [ -n "$SPEC_REF" ]; then
                config_set "$CONFIG" spec_ref "$SPEC_REF"
            else
                say "note: the harness is on no branch, so spec_ref stays HEAD; set it in $CONFIG"
            fi
        fi
    else
        grep -q '^spec_source:' "$CONFIG" || append_line "$CONFIG" "spec_source: repo"
    fi
fi

# 7b. Claude Code rules, in your own .claude/settings.local.json at the install root, which
# stays out of git: no checkout changes them, and the project's shared settings are left as
# they are. Ask rules make Claude Code ask you before every direct specify workflow resume
# (drive.py resume is not asked, but refuses a run paused at a gate) and, with --plan, every
# planning verdict, every direct specify workflow run of a planning workflow, every build.py
# command where the builder is installed (it starts an agent that runs the repository's code, or
# is your own decision) and freeze sign; no permission mode approves them on its own. With --plan, deny rules keep the Edit and
# Write tools off the intent tier, the ADR folders, Spec Kit's and Whetstone's own files,
# Claude Code's settings and the tool gate's own folder, and the tool gate's hook sends every
# tool call that may change something to the Decision API, with your sessions' rules and
# these ask and deny rules; a freeze sign runs only when the message you typed to start the
# turn asks for it. The path rules are relative to where Claude Code starts: the install
# root. The planning agents keep their own deny rules and gate hooks.
if [ "$PLAN" = 1 ]; then
    if [ "$IN_HARNESS" = 1 ]; then ADR_ROOT=./repo; else ADR_ROOT=.; fi
    set --
    for f in $ADR_FOLDERS; do set -- "$@" "Edit($ADR_ROOT/$f/**)"; done
    merge_rules gate ask \
        "Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict *)" \
        "Bash(specify workflow run whetstone-plan*)" \
        "Bash(specify workflow run whetstone-design*)" \
        "Bash(specify workflow resume *)" \
        ${BUILDER:+"Bash(python3 -I -B .specify/extensions/whetstone-build/scripts/build.py *)"} \
        "Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign*)" \
        deny "Edit(./specs/intent/**)" "$@" "Edit(./.specify/scripts/**)" "Edit(./.specify/extensions/**)" \
        "Edit(./.specify/workflows/**)" "Edit(./.specify/presets/**)" "Edit(./.specify/templates/**)" \
        "Edit(./.specify/integrations/**)" "Edit(./.specify/extensions.yml)" \
        "Edit(./.specify/init-options.json)" "Edit(./.specify/integration.json)" \
        "Edit(./.claude/**)" "Edit(~/.claude/**)"
else
    merge_rules ask "Bash(specify workflow resume *)"
fi

# 7c. In a harness, point agents at the skills. The harness is yours, so AGENTS.md gets a
# short section and CLAUDE.md imports it (Claude Code reads only CLAUDE.md). A repository's
# own AGENTS.md and CLAUDE.md are left alone. Neither reaches the review's agents, whose
# flags exclude every CLAUDE.md; the planning agents read them.
if [ "$IN_HARNESS" = 1 ]; then
    if [ "$PLAN" = 1 ]; then
        if ! grep -qs 'speckit-whetstone-plan-scope' AGENTS.md; then
            [ -s AGENTS.md ] && printf '\n' >> AGENTS.md
            cat >> AGENTS.md <<'EOF'
## Planning with Whetstone

This directory is a Whetstone harness around the clone in `repo/`. The specs for
that repository's issues live here, under `specs/`. To scope an issue, use the
`speckit-whetstone-plan-scope` skill (`/speckit-whetstone-plan-scope #<issue>`, or
`ABC-123` for a Linear issue); it reads a GitHub issue from the repository that
`repo/`'s origin names. Once a person has
signed the intent with `freeze sign`, design it with the
`speckit-whetstone-plan-design` skill. These two skills are yours to run.

The code under `repo/` is read-only: read it there, and never write, switch
branches or commit in it. Never write `specs/intent/` or the ADR folders: a person
writes those.
EOF
        fi
        # A section of its own, so that an upgrade adds it to the AGENTS.md of an older install.
        if [ -n "$BUILDER" ] && ! grep -qs 'speckit-whetstone-build-story' AGENTS.md; then
            printf '\n' >> AGENTS.md
            cat >> AGENTS.md <<'EOF'
## Building a story with Whetstone

When a person asks to build a story of a designed feature, use the
`speckit-whetstone-build-story` skill (`/speckit-whetstone-build-story <feature> US1`).
Its agent writes the code in a clone of its own, outside this harness: do not edit that
clone. Only when the person asks, run the command its report gives as `bring`, which
fetches the built branch into `repo/`. Never push it.
EOF
        fi
    elif ! grep -qs 'speckit-whetstone-core-review' AGENTS.md; then
        [ -s AGENTS.md ] && printf '\n' >> AGENTS.md
        cat >> AGENTS.md <<'EOF'
## Code review with Whetstone

This directory is a Whetstone harness around the clone in `repo/`. To review a
branch of that repository, use the `speckit-whetstone-core-review` skill
(`/speckit-whetstone-core-review <branch>`). The review's other `speckit-whetstone-*`
skills are steps of a run: do not run them directly.
EOF
    fi
    grep -qsxF '@AGENTS.md' CLAUDE.md || append_line CLAUDE.md '@AGENTS.md'
fi

# 8. The commit, in a harness only. Hooks stay off. It commits .specify/, .claude/,
# .gitignore, .prototools, AGENTS.md and CLAUDE.md, all that git does not ignore in them:
# anything else in the harness, a spec you are writing among it, is left as it is.
if [ "$IN_HARNESS" = 1 ]; then
    if [ "$PLAN" = 1 ]; then MESSAGE="Whetstone $VERSION planning harness"; else MESSAGE="Whetstone $VERSION harness"; fi
    # Named only when they hold a file git tracks or does not ignore: git refuses a path it is
    # given by name that holds none, as .claude/ with only your own settings.local.json.
    INSTALLED=
    for p in .specify .claude .gitignore .prototools AGENTS.md CLAUDE.md; do
        [ -n "$(git ls-files -co --exclude-standard -- "$p")" ] && INSTALLED="$INSTALLED $p"
    done
    [ -n "$INSTALLED" ] && git add -A -- $INSTALLED
    if [ -n "$INSTALLED" ] && ! git diff --cached --quiet -- $INSTALLED; then
        if git config user.email >/dev/null; then
            git -c core.hooksPath=/dev/null commit -q -m "$MESSAGE" -- $INSTALLED
        else
            git -c core.hooksPath=/dev/null -c user.name=whetstone -c user.email=whetstone@localhost commit -q -m "$MESSAGE" -- $INSTALLED
        fi
    fi
fi

if [ "$PLAN" = 1 ]; then
    say ""
    say "Whetstone's planning ($BUNDLE $VERSION) is installed in $ROOT"
    say "  ADR folders: ${ADR_FOLDERS:-none}  ($PLAN_CONFIG)"
    [ "$IN_HARNESS" = 0 ] || say "  the repository you plan for is cloned at $ROOT/repo; specs go in $ROOT/specs"
    say ""
    say "Next:"
    say "  1. Vet and install the grill and critique Spec Kit extensions, which Intent mode needs (extensions/whetstone-plan/README.md, Requirements)."
    if [ "$IN_HARNESS" = 1 ]; then
        say "  2. Commit what they add, in the harness."
    else
        say "  2. Commit .specify/, .claude/ (its skills) and .gitignore."
    fi
    say "  3. Set TYPESAFE_API_KEY where you start Claude Code: without it, the tool gate in .claude/settings.local.json"
    say "     denies every call your sessions make here but reads. Its hook names this folder and the gate's copy outside"
    say "     it by their full paths: if you move the folder, or upgrade Whetstone, run this again."
    say "  4. In Claude Code, from $ROOT:  /speckit-whetstone-plan-scope #<issue>  (Linear: ABC-123)"
    say "     Once you have signed its intent:  /speckit-whetstone-plan-design <feature>"
    [ -z "$BUILDER" ] || say "     Once you have committed its design:  /speckit-whetstone-build-story <feature> US1"
    exit 0
fi

say ""
say "Whetstone $VERSION is installed in $ROOT"
say "  $(grep -m1 '^base_ref:' "$CONFIG")  ($CONFIG)"
if [ "$IN_HARNESS" = 1 ]; then
    say "  the repository under review is cloned at $ROOT/repo"
    say ""
    say "Next:"
    say "  1. Lock down Claude Code: README, section 'Lock down Claude Code'."
    say "  2. Check out the branch to review:  git -C repo fetch && git -C repo checkout -B <branch> origin/<branch>"
    say "  3. Run, from $ROOT:  specify workflow run whetstone"
else
    say ""
    say "Next:"
    say "  1. Commit .specify/, .claude/ (its skills), .gitignore (and .prototools if written) to the branch other branches start from."
    say "  2. Lock down Claude Code: README, section 'Lock down Claude Code'."
    say "  3. Run, on a branch with a change:  specify workflow run whetstone"
fi
