#!/bin/zsh
set -euo pipefail

module_dir="${0:A:h}"
stock_strategy_dir="${module_dir:h}"
repo_root="${stock_strategy_dir:h}"

cd "${stock_strategy_dir}"
read "watchlist_path?請拖入今天的外部10檔CSV後按Enter；若尚未發布直接按Enter："
watchlist_path="${watchlist_path//\\/}"
if [[ -n "${watchlist_path}" ]]; then
  PYTHONPATH=. python3 -m external_watchlist_dynamic_subscription_uat_v01.daily_import \
    --watchlist "${watchlist_path}" --repo-root "${repo_root}"
else
  PYTHONPATH=. python3 -m external_watchlist_dynamic_subscription_uat_v01.daily_import \
    --repo-root "${repo_root}"
fi
