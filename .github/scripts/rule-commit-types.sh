#!/usr/bin/env bash
# The rules are the product of this repository, and the commit type decides
# the version (AGENTS.md, "Rules of this repository"). A change to a rule that
# goes in as `docs` makes no release, so nobody hears of it. commitlint checks
# the form of a message, not the files it touches; this checks the files.
#
# Usage: rule-commit-types.sh <base> <head>
set -euo pipefail

rules='^(GUIDELINES|STYLE|API|CONTRIBUTING|SECURITY|CODE_OF_CONDUCT)\.md$'
rules+='|^templates/|^api/cases\.json$'
rules+='|^\.github/(ISSUE_TEMPLATE/|pull_request_template\.md$)'
rules+='|^\.github/workflows/(code-style|commit-messages)\.yml$'

commits=$(git rev-list --no-merges --reverse "$1..$2")
failed=0
for commit in $commits; do
  subject=$(git log -1 --format=%s "$commit")
  touched=$(git diff-tree --no-commit-id --name-only -r --root "$commit" | grep -E "$rules" || true)
  if [[ -n $touched && ! $subject =~ ^(feat|fix|style)(\(.+\))?!?:\  ]]; then
    echo "${commit:0:8} $subject"
    echo "$touched" | sed 's/^/    /'
    failed=1
  fi
done

if [[ $failed -ne 0 ]]; then
  echo
  echo "These commits change a rule other repositories follow. Use feat or fix,"
  echo "or style when only the formatting changes. See AGENTS.md."
fi
exit "$failed"
