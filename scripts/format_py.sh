#!/usr/bin/env bash
# Format the repository's Python sources with ruff and the ruff.toml at the repo root.
#
#   scripts/format_py.sh           rewrite every tracked *.py in place
#   scripts/format_py.sh --check   change nothing; exit 1 if any file is not formatted
#
# Paths listed in .formatignore (one per line, '#' starts a comment) are skipped.
# Submodules are never touched because git ls-files does not list their contents.
# Set RUFF to use a specific binary (default: ruff on PATH).
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

RUFF="${RUFF:-ruff}"
mode=fix
[[ "${1:-}" == "--check" ]] && mode=check

excludes=()
if [[ -f .formatignore ]]; then
    while IFS= read -r path; do
        path="${path%%#*}"
        path="$(echo "$path" | xargs)"
        [[ -n "$path" ]] && excludes+=(":(exclude)$path")
    done < .formatignore
fi

files=()
while IFS= read -r -d '' file; do
    files+=("$file")
done < <(git ls-files -z -- '*.py' "${excludes[@]}")

if ((${#files[@]} == 0)); then
    echo "No Python sources to format."
    exit 0
fi

if [[ "$mode" == check ]]; then
    "$RUFF" format --check --config ruff.toml "${files[@]}"
    echo "All ${#files[@]} Python files are formatted."
else
    "$RUFF" format --config ruff.toml "${files[@]}"
    echo "Formatted ${#files[@]} Python files."
fi
