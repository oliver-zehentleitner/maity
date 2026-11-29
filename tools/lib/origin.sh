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
# which stands for github.com; cloud sessions fetch through one). Any other URL (a local path,
# `file://`, another scheme), a query, a fragment, more or fewer path segments, or "." and ".." as
# a name, is refused. Loopback is the literal `localhost`, `[::1]` or 127.a.b.c: a name such as
# 127.example.com is a server of its own. A host of digits and dots is an IPv4 address with four
# parts of at most 255 each, or refused (127.999.999.999 is neither loopback nor a server).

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

origin_parse() {
  local url=$1 authority path host owner name
  local unreadable="cannot read an owner and a repository from origin's URL $url (supported: [user@]host:owner/repo, ssh://, https:// or http://[user@]host[:port]/owner/repo)"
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
  case $authority in
    \[*\]) host=$authority ;;
    \[*\]:*) host=${authority%%]*}] ;;
    *:*:*)
      origin_error=$unreadable
      return 1
      ;;
    *) host=${authority%%:*} ;;
  esac
  host=${host,,}
  path=${path%/}
  path=${path%.git}
  if [[ $host =~ ^[0-9.]+$ ]] && ! _origin_ipv4 "$host"; then
    origin_error="cannot read a host from origin's URL $url"
    return 1
  fi
  # A host on the loopback is a proxy in front of github.com, which serves the repository under /git/.
  if [[ $host == localhost || $host == "[::1]" || $host == 127.* && $host =~ ^[0-9.]+$ ]]; then
    host=github.com
    path=${path#git/}
  fi
  if ! [[ $host =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
    origin_error="cannot read a host from origin's URL $url"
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
