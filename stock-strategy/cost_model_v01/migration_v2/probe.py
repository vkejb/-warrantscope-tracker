"""Run identical offline cost cases on the checkout being inspected."""
import json
from datetime import datetime, timedelta, timezone

from cash_short_intraday_research_v01.execution import cost
from dynamic_market_scanner_shadow_v01.scanner import affordable_quantity
from external_watchlist_decision_v02.backtest import simulate_0915_to_1030
from scripts.run_backtest import cost as order_cost
from signal_lab.lab import net_result
from v21.backtest import net_return
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from yuanta_intraday_shadow_v01.exploratory_backtest import _commission


def sample():
    start = datetime(2026, 11, 18, 1, 15, tzinfo=timezone.utc)
    books = [dict(received_at=(start + timedelta(seconds=t)).isoformat(),
                  buy_prices=[bid], sell_prices=[ask])
             for t,bid,ask in [(3,99.9,100),(4500,101,101.1)]]
    trade = simulate_0915_to_1030(side='LONG', checkpoint=start, books=books)
    return {
        'cash_short_net':cost('SHORT',100,90,1000,{})['net'],
        'scanner_entry_fee':affordable_quantity(100)[1],
        'external_net_bps':round(trade['net_return']*10000,6),
        'scripts_sell_cost':order_cost(100000,'SELL'),
        'signal_lab_net':net_result(100,101,'多'),
        'v21_net_bps':round(net_return(100,101,0)*10000,6),
        'direction_net':_projected_net_pnl('LONG',100,101,1000)[3],
        'exploratory_fee':_commission(100000),
    }


if __name__ == '__main__':
    print(json.dumps(sample(),indent=2))
