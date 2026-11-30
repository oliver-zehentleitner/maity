# shellcheck shell=bash
# shellcheck disable=SC2034 # sets repo_host, repo_owner and repo_name for the script that sources it
# Origin's host, owner and repository for the shell tools (tools/pr.sh, overlap.sh, coverage.sh):
# one parser, so the same URL gets the same answer in every tool.
#
#   source "$(dirname -- "${BASH_SOURCE[0]}")/lib/origin.sh"
#   origin_read || die "$origin_error"
#
# origin_read reads `remote.origin.url` as configured (`git remote get-url` applies
# url.<base>.insteadOf, which can name a mirror whose path is not the repository's on GitHub) and
# hands it to origin_parse. origin_parse <url> sets repo_host (lower case), repo_owner and
# repo_name and returns 0, or sets origin_error and returns 1. The tools take owner, repository
# and host from origin, never gh's own choice (GH_HOST, GH_REPO, `gh repo set-default`, another
# logged-in host): another server or repository would answer for other changes, or for none.
#
# Only these forms are read, with exactly owner/repo after the host (".git" and one trailing "/"
# allowed): scp-style `[user@]host:owner/repo`, `ssh://`, `https://` or `http://`
# `[user@]host[:port]/owner/repo`, and a loopback proxy (`http://127.0.0.1:<port>/git/owner/repo`,
# which stands for github.com; cloud sessions fetch through one), on the loopback only with that
# `/git/` prefix. origin_error names the URL without its userinfo (a token in
# `https://user:token@host/...` is not printed). Any other URL (a local path,
# `file://`, another scheme), a query, a fragment, more or fewer path segments, or "." and ".." as
# a name, is refused. Loopback is the literal `localhost`, `[::1]` or 127.a.b.c: a name such as
# 127.example.com is a server of its own. A host of digits and dots is an IPv4 address with four
# parts of at most 255 each, or refused (127.999.999.999 is neither loopback nor a server). A
# port, after a host or a bracketed `[addr]`, is one to five digits from 1 to 65535, or refused
# (`host:`, `host:84a3`, `host:65536`): a typo in the port is no valid origin.

origin_read() {
  local url
  origin_error=""
  url=$(command git config --get remote.origin.url) || {
    origin_error="no remote origin"
    return 1
  }
  origin_parse "$url"
}

# Whether $1 is an IPv4 address: four parts of one to three digits, each at most 255.
_origin_ipv4() {
  local part
  [[ $1 =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
  for part in "${BASH_REMATCH[@]:1}"; do
    ((10#$part <= 255)) || return 1
  done
  return 0
}

# Whether $1 is a port: one to five digits, from 1 to 65535.
_origin_port() {
  [[ $1 =~ ^[0-9]{1,5}$ ]] && ((10#$1 >= 1 && 10#$1 <= 65535))
}

# $1 with the ASCII letters A-Z in lower case, in bash alone: ${1,,} needs bash 4, which macOS's
# own bash is not, and no other program (tr) can fail on the way.
origin_lower() {
  local upper=ABCDEFGHIJKLMNOPQRSTUVWXYZ lower=abcdefghijklmnopqrstuvwxyz out="" c rest i
  for ((i = 0; i < ${#1}; i++)); do
    c=${1:i:1}
    if [[ $c == [ABCDEFGHIJKLMNOPQRSTUVWXYZ] ]]; then
      rest=${upper%%"$c"*}
      c=${lower:${#rest}:1}
    fi
    out+=$c
  done
  printf '%s' "$out"
}

# $1 without its userinfo, for a message: `https://user:token@host/...` prints as
# `https://host/...`, and an scp-style `user@host:...` as `host:...`. Everything up to the last
# "@" before the first "/" after the scheme is userinfo, as git reads it.
_origin_shown() {
  if [[ $1 =~ ^([A-Za-z][A-Za-z0-9+.-]*://)[^/]*@(.*)$ ]]; then
    printf '%s' "${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
  elif [[ $1 != *://* && $1 =~ ^[^/]*@(.*)$ ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
  else
    printf '%s' "$1"
  fi
}

origin_parse() {
  local url=$1 authority path host owner name shown
  shown=$(_origin_shown "$url")
  local unreadable="cannot read an owner and a repository from origin's URL $shown (supported: [user@]host:owner/repo, ssh://, https:// or http://[user@]host[:port]/owner/repo)"
  origin_error="" repo_host="" repo_owner="" repo_name=""
  # No query, fragment, whitespace or backslash anywhere: git and this parser could read them apart.
  if [[ -z $url || $url == *[?#\\[:space:]]* ]]; then
    origin_error=$unreadable
    return 1
  fi
  if [[ $url =~ ^(https?|ssh)://([^/@]*@)?([^/@]+)/(.*)$ ]]; then
    authority=${BASH_REMATCH[3]}
    path=${BASH_REMATCH[4]}
  elif [[ $url =~ ^([^/@:]+@)?([^/@:]+):([^/].*)$ ]]; then # scp-style; no scheme, no port
    authority=${BASH_REMATCH[2]}
    path=${BASH_REMATCH[3]}
  else
    origin_error=$unreadable
    return 1
  fi
  local port="" has_port=""
  case $authority in
    \[*\]) host=$authority ;;
    \[*\]:*)
      host=${authority%%]*}]
      [[ ${authority#"$host"} == :* ]] || {
        origin_error=$unreadable
        return 1
      }
      port=${authority#"$host":} has_port=1
      ;;
    *:*:*)
      origin_error=$unreadable
      return 1
      ;;
    *:*) host=${authority%%:*} port=${authority#*:} has_port=1 ;;
    *) host=$authority ;;
  esac
  if [[ -n $has_port ]] && ! _origin_port "$port"; then
    origin_error="cannot read a port from origin's URL $shown"
    return 1
  fi
  host=$(origin_lower "$host")
  path=${path%/}
  path=${path%.git}
  if [[ $host =~ ^[0-9.]+$ ]] && ! _origin_ipv4 "$host"; then
    origin_error="cannot read a host from origin's URL $shown"
    return 1
  fi
  # A host on the loopback is a proxy in front of github.com, which serves the repository under
  # /git/, and only there: any other path on the loopback is no repository of github.com's.
  if [[ $host == localhost || $host == "[::1]" || $host == 127.* && $host =~ ^[0-9.]+$ ]]; then
    if [[ $path != git/* ]]; then
      origin_error=$unreadable
      return 1
    fi
    host=github.com
    path=${path#git/}
  fi
  if ! [[ $host =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
    origin_error="cannot read a host from origin's URL $shown"
    return 1
  fi
  if ! [[ $path =~ ^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$ ]]; then
    origin_error=$unreadable
    return 1
  fi
  owner=${BASH_REMATCH[1]}
  name=${BASH_REMATCH[2]}
  if [[ $owner == . || $owner == .. || $name == . || $name == .. ]]; then
    origin_error=$unreadable
    return 1
  fi
  repo_host=$host
  repo_owner=$owner
  repo_name=$name
  return 0
}
