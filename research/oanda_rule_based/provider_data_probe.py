"""Read-only OANDA availability probe. Saves market data, never account state.

Run with OANDA_ACCOUNT_ID/OANDA_API_TOKEN in the environment. No order methods.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
from quantbrain.brokers.oanda import OandaBroker
from research.oanda_profile5.pipeline import credentials


def main():
    broker=OandaBroker(credentials())
    out=Path('artifacts/p1p2_provider_data');out.mkdir(parents=True,exist_ok=True)
    report={'retrieved_at_utc':datetime.now(timezone.utc).isoformat()}
    calls={
        'pricing':lambda:broker.get_pricing_context(['EUR_USD']),
        'instruments':lambda:broker.get_account_instruments(['EUR_USD']),
        's5':lambda:broker._request('GET','/instruments/EUR_USD/candles',query={'granularity':'S5','price':'BA','count':12}),
    }
    for name,fn in calls.items():
        try:
            value=fn()
            # Retain market fields only: account-specific unit availability and
            # conversion details are unnecessary for this research artifact.
            if name=='pricing':
                value={'prices':[{k:p[k] for k in ('instrument','time','status','bids','asks','closeoutBid','closeoutAsk') if k in p}
                                 for p in value.get('prices',[])]}
            report[name]=value
            print(name,'available')
        except Exception as exc:
            report[name]={'error_type':type(exc).__name__}
            print(name,'unavailable',type(exc).__name__)
    (out/'oanda_probe.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__': main()
