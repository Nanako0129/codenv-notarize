#!/bin/bash
# 確認 apple-notarize 的關卡設定還在：審核人剛好只有 Nanako0129、管理員不能略過、只准 main。
# 少了任何一項，核准就形同虛設，所以一開始就停下來。需要 GH_TOKEN（actions: read）、GITHUB_REPOSITORY
set -euo pipefail
gh api "repos/$GITHUB_REPOSITORY/environments/apple-notarize" | jq -e '
    ([.protection_rules[]? | select(.type == "required_reviewers") | .reviewers[]? | [.type, .reviewer.login]] == [["User", "Nanako0129"]])
    and .can_admins_bypass == false
    and .deployment_branch_policy.custom_branch_policies == true' >/dev/null \
    || { echo "拒絕：apple-notarize 的審核人只能是 Nanako0129、要關掉管理員略過、只准指定分支（見 docs/maintaining.md 的設定）" >&2; exit 1; }
POLICIES="$(gh api "repos/$GITHUB_REPOSITORY/environments/apple-notarize/deployment-branch-policies" --jq '[.branch_policies[] | .type + ":" + .name] | join(",")')"
[ "$POLICIES" = "branch:main" ] || { echo "拒絕：apple-notarize 只能允許 main 分支，現在是「${POLICIES}」" >&2; exit 1; }
echo "關卡設定正確"
