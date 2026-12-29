#!/usr/bin/env bash
# Prints passed=true when this commit merges a branch that already held everything on main, and CI passed on that branch.
# Its files are then exactly those that were checked. Whatever cannot be shown counts as false, so the checks run.
set -uo pipefail

branch="$(git rev-parse -q --verify 'HEAD^2^{commit}')" || { echo "Not a merge."; echo passed=false; exit 0; }
if [ "$(git rev-parse 'HEAD^{tree}')" != "$(git rev-parse "$branch^{tree}")" ]; then
  echo "main had moved on, so these files have not been checked together."; echo passed=false; exit 0
fi
runs="$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?head_sha=$branch&event=pull_request&status=success" --jq .total_count)" || runs=
if [[ "$runs" =~ ^[1-9][0-9]*$ ]]; then echo "The same files passed at $branch."; echo passed=true; else echo "No successful run was found for $branch."; echo passed=false; fi
