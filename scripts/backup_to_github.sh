#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=false
COMMIT_MESSAGE=""
REMOTE="origin"
BRANCH="main"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run|-n)
      DRY_RUN=true
      shift
      ;;
    --message|-m)
      COMMIT_MESSAGE="${2:-}"
      shift 2
      ;;
    --remote)
      REMOTE="${2:-origin}"
      shift 2
      ;;
    --branch)
      BRANCH="${2:-main}"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

is_forbidden_path() {
  local path="$1"
  if [[ "$path" =~ (^|/)\.env\.example$ ]]; then
    return 1
  fi
  if [[ "$path" =~ (^|/)\.env($|\.) ]] ||
     [[ "$path" =~ \.(db|sqlite|sqlite3)$ ]] ||
     [[ "$path" =~ ^(data|uploads)/ ]]; then
    return 0
  fi
  return 1
}

has_suspected_secret() {
  local path="$1"
  [[ -f "$path" ]] || return 1
  if [[ "$path" =~ ^(scripts|\.github|backend/tests)/ ]]; then
    return 1
  fi
  if grep -qE '(AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z]{20,}|GEMINI_API_KEY[[:space:]]*=[[:space:]]*["'\'']?[0-9A-Za-z_-]{12,})' "$path"; then
    return 0
  fi
  return 1
}

git rev-parse --is-inside-work-tree >/dev/null

while IFS= read -r tracked; do
  if is_forbidden_path "$tracked"; then
    echo "ERROR: Forbidden file is tracked by git: $tracked" >&2
    exit 1
  fi
done < <(git ls-files)

status_output="$(git status --porcelain)"
if [[ -z "$status_output" ]]; then
  echo "Working tree is clean. Nothing to commit."
  exit 0
fi

candidates=()
while IFS= read -r line; do
  [[ ${#line} -ge 4 ]] || continue
  path_part="${line:3}"
  if [[ "$path_part" == *" -> "* ]]; then
    path_part="${path_part##* -> }"
  fi
  path_part="${path_part%\"}"
  path_part="${path_part#\"}"

  if is_forbidden_path "$path_part"; then
    echo "ERROR: Refusing to stage/push forbidden file: $path_part" >&2
    exit 1
  fi
  if has_suspected_secret "$path_part"; then
    echo "ERROR: Refusing to stage/push suspected API key in file: $path_part" >&2
    exit 1
  fi
  candidates+=("$path_part")
done <<< "$status_output"

if [[ -z "$COMMIT_MESSAGE" ]]; then
  COMMIT_MESSAGE="backup: automated workbench snapshot ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
fi

if [[ "$DRY_RUN" == "true" ]]; then
  echo "[DRY RUN] Safety checks passed for ${#candidates[@]} file(s):"
  for f in "${candidates[@]}"; do
    echo "  - $f"
  done
  echo "[DRY RUN] Would run: git add -A && git commit -m \"$COMMIT_MESSAGE\" && git push $REMOTE $BRANCH"
  exit 0
fi

git add -A
git commit -m "$COMMIT_MESSAGE"
git push "$REMOTE" "$BRANCH"
echo "Backup successfully pushed to $REMOTE/$BRANCH."
