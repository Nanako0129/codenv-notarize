#!/bin/bash
# 印出上一次「sign 真的成功」（＝審核人核准過）的 commit；沒有就不印。
# 不看整個 run 的成功與否：重跑時 sign 會被略過，整個 run 仍可能顯示成功。
# 需要 GH_TOKEN（actions: read）、GITHUB_REPOSITORY、GITHUB_RUN_ID
set -euo pipefail
RUNS="$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/notarize.yml/runs?event=workflow_dispatch&branch=main&status=completed&per_page=100" \
    --jq '.workflow_runs[] | [.id, .display_title] | @tsv')"
while IFS=$'\t' read -r ID TITLE; do
    if [ -z "$ID" ] || [ "$ID" = "$GITHUB_RUN_ID" ]; then continue; fi
    [[ "$TITLE" =~ ^notarize\ v[0-9.]{8}\ ([0-9a-f]{40})$ ]] || continue
    SHA="${BASH_REMATCH[1]}"
    N="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$ID/jobs?filter=all&per_page=100" \
        --jq '[.jobs[] | select(.name == "sign" and .conclusion == "success")] | length')"
    if [ "$N" -gt 0 ]; then echo "$SHA"; exit 0; fi
done <<<"$RUNS"
