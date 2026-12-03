#!/usr/bin/env bash
# The overlap check before a push: which open pull requests change the same files as a branch,
# and whether the branch merges with each of them.
#
#   tools/overlap.sh [<branch>]       # default: the checked-out branch
#   tools/overlap.sh --prs-file <file> [<branch>]
#
# It fetches the head of every open pull request of origin's repository (listed over GitHub's
# REST API, `gh api .../pulls`), checks that it is the head gh listed, and keeps those that change a file the branch changes, each
# against origin/main (`git diff --no-renames base...head`, so a renamed file counts under its
# old name as well). For each one it runs
# `git merge-tree --write-tree` of the branch with the pull request's head and decides by the
# exit code alone (0 clean, 1 conflict), never by git's message, which is in the locale's
# language (KONFLIKT, CONFLICT, ...). For each conflict it runs the same check of origin/main
# with that pull request, so the line says whether the conflict already exists without the
# branch.
#
# One line per pull request: its number, the shared files, and `clean` or the conflicting
# files. A file that conflicts with origin/main alone is the other pull request's to resolve
# and is named, not counted. Exit 0 means the branch adds no conflict, which is weaker than
# "merges cleanly": a file that conflicts against both counts as already conflicting, even if
# the branch changes how; read that pull request's line. Exit 1 when the branch adds a
# conflict, 2 when the check could not run: every command whose answer it needs stops the
# check when it fails, so a check that did not run never ends in 0.
#
# A convenience before a push, not the gate: the coordinator's merge-base and merge-tree check
# before every merge is. Two matching reads of a list GitHub pages by offset are a best effort,
# not a snapshot, and the caller's GH_HOST, gh login and clone configuration are trusted.
#
# Where gh does not run (a runner's placed session: its sandbox refuses gh, and a `maity` call
# runs outside it only as a command of its own, never from inside this script), the list comes
# from a file instead: what `maity gh pr list` printed, saved by the agent, passed with
# --prs-file. That command prints the line this script builds from gh's answer, and the file is
# checked line by line as gh's answer is, so the output is the same. gh is then not needed, and
# python3 is (tools/lib/read_once.py copies the file without blocking on a pipe). An
# empty file stops the check: `maity gh pr list` prints nothing when it fails, too. Save it fresh
# and whole right before the run: every listed head is verified against origin, but a pull
# request opened after the list was saved is not in it and not checked.
#
# MAITY_OVERLAP_NO_FETCH=1 skips `git fetch origin main` (the tests set it).
set -uo pipefail

die() {
  echo "overlap: $*" >&2
  exit 2
}

# Paths as git stores them, not quoted octal: one form for every list, and readable.
git() {
  command git -c core.quotePath=false "$@"
}

# Path lists, one path a line, sorted bytewise: `sort` follows the locale's collation
# otherwise. git itself keeps the reader's locale; only its exit codes are read.
paths() {
  LC_ALL=C sort -u
}

# The lines of list $1 that are (keep=1) or are not (keep=0) in list $2, in $1's order, one a
# line. Bash alone, no other program: no exit status of a helper can get lost on the way, as
# one inside `<(...)` would, outside pipefail.
pick() {
  local -A seen=()
  local line
  while IFS= read -r line; do
    [ -n "$line" ] && seen["p/$line"]=1
  done <<<"$2"
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    if [ -n "${seen["p/$line"]+x}" ]; then
      [ "$3" = 1 ] && printf '%s\n' "$line"
    else
      [ "$3" = 0 ] && printf '%s\n' "$line"
    fi
  done <<<"$1"
  return 0
}

# A list as the output names it: comma-separated.
named() {
  local list=${1%$'\n'}
  printf '%s' "${list//$'\n'/,}"
}

# The files $2 changes against its merge base with $1, sorted. No merge base (unrelated
# history) or any other failure stops the check: an empty list would read as "no file".
changed() {
  local out
  out=$(git diff --no-renames --name-only "$1...$2") || die "git diff $1...$2 failed"
  printf '%s\n' "$out" | sed '/^$/d' | paths || die "sorting the files of $2 failed"
}

# `pick` keeps a set in an associative array; bash 3 (macOS's own) has none.
[ "${BASH_VERSINFO[0]}" -ge 4 ] || die "needs bash 4 or newer"
# Every working variable of this run starts here, never from the caller's environment: an
# exported `prs` read as the list, a `snap` or `tmp` the exit trap removes, a `listed` that no
# longer converts to an associative array (Google's second closing review of #2389). Each is
# assigned or declared fresh before it is read; this makes the start explicit.
unset -v prs pr_count first listed_by snap tmp own base mine found conflicts merge_status \
  merge_files fetched ref theirs shared files already added number head fork name PAGE \
  all specs numbers listed own_row NOT_IN_NAME
USAGE="usage: tools/overlap.sh [--prs-file <file>] [<branch>]"
# Where gh does not run, the way to the same check.
NO_GH="where gh does not run, save what \`maity gh pr list\` prints to a file and pass --prs-file <file>"
# The bytes a branch name in the list may not hold, each named: the ASCII space and every ASCII
# control character (a NUL never reaches a bash variable; a saved list with one is refused below).
# Named, not `[:space:]` or `[:cntrl:]`: which bytes beyond ASCII those classes take is the
# platform's and the locale's to say. Git for Windows' bash in the C locale refused the row of
# `日本/ブランチ` with them and took `feat/café`; glibc's bash takes both. A byte named here is the
# same byte in every locale, and a byte beyond ASCII never equals one (tsk-enwdjj893ebj).
NOT_IN_NAME=$'\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x20\x7f'
prs_file=""
prs_file_given=0
branch=""
while [ "$#" -gt 0 ]; do
  # A second --prs-file, in either form, is refused like a second branch: which list was meant
  # is not for the script to guess.
  case $1 in
    --prs-file | --prs-file=*)
      [ "$prs_file_given" = 0 ] || die "more than one --prs-file given; $USAGE"
      ;;
  esac
  case $1 in
    --prs-file)
      [ "$#" -ge 2 ] || die "--prs-file needs a file; $USAGE"
      prs_file=$2
      prs_file_given=1
      shift 2
      ;;
    --prs-file=*)
      prs_file=${1#--prs-file=}
      prs_file_given=1
      shift
      ;;
    -*) die "unknown option $1; $USAGE" ;;
    *)
      [ -z "$branch" ] || die "more than one branch given; $USAGE"
      branch=$1
      shift
      ;;
  esac
done
[ "$prs_file_given" = 0 ] || [ -n "$prs_file" ] || die "--prs-file needs a file; $USAGE"
[ -n "$prs_file" ] || command -v gh >/dev/null || die "needs the gh CLI; $NO_GH"
[ -n "$branch" ] || branch=$(git branch --show-current)
[ -n "$branch" ] || die "no branch given and none checked out"
own=$(git rev-parse --verify --quiet "$branch^{commit}") || die "no branch $branch"

if [ "${MAITY_OVERLAP_NO_FETCH:-}" != 1 ]; then
  git fetch --quiet origin main || die "git fetch origin main failed"
fi
base=$(git rev-parse --verify --quiet origin/main) || die "no origin/main"

# A three-way merge of $1 and $2 by git's exit code: sets `merge_status` (0 clean, 1 conflict)
# and `merge_files` (the conflicting paths, one a line). Any other exit (a missing
# object, unrelated history, an old git without --write-tree) stops the check: it is never
# read as "clean". A conflict without a file stops it too, since nothing could be compared.
merge_check() {
  local out
  out=$(git merge-tree --write-tree --name-only --no-messages "$1" "$2" 2>/dev/null)
  merge_status=$?
  merge_files=""
  case $merge_status in
    0) ;;
    1)
      merge_files=$(printf '%s\n' "$out" | sed -n '2,$p' | sed '/^$/d' | paths) \
        || die "reading the conflicts of $1 and $2 failed"
      [ -n "$merge_files" ] || die "git merge-tree $1 $2 named a conflict but no file"
      ;;
    *) die "git merge-tree $1 $2 failed with exit $merge_status" ;;
  esac
}

mine=$(changed "$base" "$branch") || exit 2
if [ -z "$mine" ]; then
  echo "overlap: $branch changes no file against origin/main"
  exit 0
fi

# Every line of `prs` (one a pull request: number, head, fork flag, branch) as the list writes
# it, checked in bash: an answer of another shape (an error object instead of a list, a field
# GitHub renamed, a file of something else, a space, a carriage return or another control
# character in a branch name, which no git branch name holds) would otherwise read as fewer pull
# requests. Sets `pr_count`.
check_prs() {
  local line number="" head="" fork="" name=""
  local -A seen=()
  pr_count=0
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    # The four fields split at spaces, and the line must be exactly them joined by one space each:
    # no space before, after or doubled, no fifth field (it would end up in the name, which holds
    # no space). number, head and fork are matched by regexes that list their ASCII characters one
    # by one: a range such as 0-9 follows the locale's collation, and in a German or US English
    # UTF-8 locale it took an Arabic-Indic digit and accented letters (review A3202). The name is
    # only tested for the bytes it may not hold, so no class or range is asked about a byte beyond
    # ASCII.
    IFS=' ' read -r number head fork name <<<"$line" \
      || die "unexpected line in the list of open pull requests: $line"
    if ! { [ "$line" = "$number $head $fork $name" ] && [[ $number =~ ^[0123456789]+$ ]] \
      && [[ $head =~ ^([0123456789abcdef]{40}|[0123456789abcdef]{64})$ ]] \
      && [[ $fork =~ ^(true|false)$ ]] \
      && [ -n "$name" ] && [[ $name != *["$NOT_IN_NAME"]* ]]; }; then
      die "unexpected line in the list of open pull requests: $line"
    fi
    # A pull request on two pages: one opened while the pages were read moved the others along.
    [ -z "${seen[$number]+x}" ] \
      || die "pull request $number is listed twice; the list changed while it was read; run again"
    seen[$number]=1
    pr_count=$((pr_count + 1))
  done <<<"$prs"
}

# On exit, whatever stopped the run: the private copy of a saved list and the refs this run
# fetched into. One trap for both, set before either exists.
snap=""
tmp=""
# The refs are deleted in bash, one `git update-ref -d` each, not through `xargs`: `git` here is
# this script's function, which `xargs` cannot run (shellcheck SC2033).
cleanup() {
  local fetched_ref
  [ -z "$snap" ] || rm -f -- "$snap"
  [ -z "$tmp" ] || git for-each-ref --format="%(refname)" "$tmp" | while IFS= read -r fetched_ref; do
    git update-ref -d "$fetched_ref"
  done
}
trap cleanup EXIT

if [ -n "$prs_file" ]; then
  # What `maity gh pr list` printed: every open pull request of the repository the runner pinned
  # for this clone, in one answer or none, so the file is read once. That it is origin's is
  # checked by the heads fetched below. Nothing in the file (or blanks only) is no answer:
  # `maity gh pr list` prints nothing when it fails, so an empty file cannot tell "none open"
  # from "not listed", and "no open pull request" would end in 0.
  listed_by="the list in $prs_file"
  # One snapshot, from one open: tools/lib/read_once.py opens the path once without blocking,
  # checks that the file it opened is a regular file, and copies that same open file into a
  # private file of this run. A pipe or a device could block the read forever, or answer each
  # open differently, and a check of the path before a second open could be passed by a file
  # replaced in between (tsk-0z240rf1ay77); bash has no open that does not block on a pipe.
  # Its exit status reports a read error before any row is read. Everything after reads the
  # snapshot alone, never the file again (reviews of #2389). The snapshot is removed on exit
  # with the run's refs (`cleanup`).
  snap=$(mktemp) || die "cannot make a private copy of $prs_file"
  python3 -I "$(dirname -- "${BASH_SOURCE[0]}")/lib/read_once.py" "$prs_file" >"$snap"
  case $? in
    0) ;;
    3) die "cannot read the list of open pull requests $prs_file" ;;
    4) die "cannot read the list of open pull requests $prs_file: not a regular file" ;;
    5) die "reading the list of open pull requests $prs_file failed" ;;
    127) die "reading a saved list needs python3" ;;
    *) die "cannot make a private copy of $prs_file" ;;
  esac
  # The snapshot in one read: `read -d ''` stops at a NUL (status 0; `$(<file)` would drop it with
  # a warning, so `fal\0se` read as `false`) or at the end (status 1, `prs` holding every byte,
  # newlines included, and assigned even when empty). On a read error it also returns 1, but
  # drops what it read and leaves `prs` unassigned: so `prs` is unset first and must be set after
  # (4). Returning 0, 3 and 4 leaves status 1 to the redirection alone: the snapshot did not open.
  load_list() {
    unset -v prs
    IFS= read -r -d '' prs && return 3
    [ "${prs+x}" = x ] || return 4
    return 0
  }
  load_list <"$snap"
  case $? in
    0) ;;
    3) die "$prs_file holds a NUL byte; it is not a list \`maity gh pr list\` printed" ;;
    4) die "reading the private copy of $prs_file failed" ;;
    *) die "cannot read the private copy of $prs_file" ;;
  esac
  [ -n "${prs//[[:space:]]/}" ] \
    || die "$prs_file lists no pull request; \`maity gh pr list\` prints nothing both when it fails and when no pull request is open, so an empty list stops the check; if none is open, there is nothing to check against"
  check_prs
else
  # The open pull requests of origin's repository, over REST: `gh pr list` asks GitHub's GraphQL
  # API, which some sessions cannot reach (HTTP 403 in Claude Code's cloud sessions). Owner, name
  # and host are origin's (tools/lib/origin.sh), given to gh with --hostname, never gh's own
  # choice: another repository's pull requests are other changes or none, and another server's
  # empty list of a repository of the same name would read as "no open pull request" with
  # nothing to compare.
  listed_by="gh's list"
  # shellcheck source=tools/lib/origin.sh
  source "$(dirname -- "${BASH_SOURCE[0]}")/lib/origin.sh" || die "cannot read tools/lib/origin.sh"
  origin_read || die "$origin_error"
  # Every page: --paginate follows GitHub's links to the last one, and a page that fails ends gh
  # with an error. A deleted fork has no head repository (null), which counts as a fork.
  # Sets `prs` and `pr_count`.
  PAGE=100
  list_prs() {
    prs=$(gh api --hostname "$repo_host" --paginate "repos/$repo_owner/$repo_name/pulls?state=open&per_page=$PAGE" \
      --jq '.[] | "\(.number) \(.head.sha) \(.head.repo.full_name != .base.repo.full_name) \(.head.ref)"') \
      || die "listing the open pull requests of $repo_owner/$repo_name on $repo_host failed (gh api); $NO_GH"
    check_prs
  }
  list_prs
  # GitHub pages this list by offset: a pull request that closes on a page already read moves the
  # first one of the next page onto it, and no page returns that one. A list of a full page or
  # more may have taken more than one request (a skip can leave exactly $PAGE lines) and is read
  # again; the second read must be the first line for line, so a duplicate a set would merge
  # still counts. Fewer lines than a page were one request, which cannot shift. A skip leaves the
  # closed pull request in the first read and out of the second, so the two differ, unless the
  # same churn repeats in step with the second read: two reads are a best effort, not a snapshot.
  # Any other change between them stops the check too, and running again settles it.
  if [ "$pr_count" -ge "$PAGE" ]; then
    first=$prs
    list_prs
    [ "$prs" = "$first" ] || die "the list of open pull requests changed while it was read; run again"
  fi
fi

# Every listed pull request's head in one fetch, under refs of this run only, the branch's own
# included: a row is left out only after its head is verified (below).
tmp="refs/maity-overlap/$$"
all=()
specs=()
declare -A listed=() own_row=()
while read -r number head fork name; do
  [ -n "${number:-}" ] || continue
  all+=("$number")
  listed[$number]=$head
  specs+=("+refs/pull/$number/head:$tmp/$number")
  # The branch's own pull request, also while its pushed head is older than the branch: by its
  # head, or by its branch name in this repository. A fork's branch of the same name is another's.
  if [ "$head" = "$own" ] || { [ "$fork" = false ] && [ "$name" = "$branch" ]; }; then
    own_row[$number]=1
  fi
done <<<"$prs"
if [ "${#specs[@]}" -gt 0 ]; then
  git fetch --quiet --no-tags origin "${specs[@]}" || die "fetching the heads of pull requests ${all[*]} failed"
fi
# The head checked must be the head listed, or the check reads another change than the one
# listed: a push between the list and the fetch moves it (running again settles that), and this
# still holds should the list and origin ever name different repositories (another host, a
# renamed repository, a file saved in another clone). Every row is checked before any is left
# out as the branch's own: a row whose listed head is the branch's commit may be another pull
# request that shared that commit and has moved on since (review A3176).
numbers=()
for number in ${all[@]+"${all[@]}"}; do
  fetched=$(git rev-parse --verify --quiet "$tmp/$number^{commit}") || die "no fetched head of pull request $number"
  [ "$fetched" = "${listed[$number]}" ] \
    || die "pull request $number is at ${listed[$number]} in $listed_by but at $fetched on origin"
  [ -n "${own_row[$number]+x}" ] || numbers+=("$number")
done

found=0
conflicts=0
for number in ${numbers[@]+"${numbers[@]}"}; do
  ref="$tmp/$number"
  theirs=$(changed "$base" "$ref") || exit 2
  shared=$(pick "$mine" "$theirs" 1) || die "comparing the files of pull request $number failed"
  [ -n "$shared" ] || continue
  found=$((found + 1))
  shared=$(named "$shared") || die "naming the files of pull request $number failed"
  merge_check "$branch" "$ref"
  if [ "$merge_status" -eq 0 ]; then
    echo "#$number [$shared]: clean"
  else
    files=$merge_files
    merge_check "$base" "$ref"
    already=$merge_files
    # The conflicts the branch adds: files that conflict with it and not with origin/main alone.
    added=$(pick "$files" "$already" 0) || die "comparing the conflicts of pull request $number failed"
    if [ -n "$added" ]; then
      conflicts=$((conflicts + 1))
      echo "#$number [$shared]: CONFLICT in $(named "$added")${already:+ (and against origin/main alone in $(named "$already"))}"
    else
      echo "#$number [$shared]: clean for this branch; conflicts with origin/main alone in $(named "$already")"
    fi
  fi
done

[ "$found" -gt 0 ] || echo "overlap: no open pull request changes a file of $branch"
[ "$conflicts" -eq 0 ]
