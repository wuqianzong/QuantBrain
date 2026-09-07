# OANDA Home-Currency Risk Sizing

## Scope

This contract applies to any future OANDA execution path. It does not enable
orders. The frozen H3 shadow collector remains orderless, while this module
ensures that a later practice executor can translate a stop-risk percentage
into broker-valid base units for an SGD account.

## Required live inputs

At decision time, read all inputs from the same OANDA practice account:

- account `NAV`, `marginAvailable`, and home currency;
- current pricing with `includeHomeConversions=true`;
- account-specific instrument `marginRate`, `tradeUnitsPrecision`,
  `minimumTradeSize`, and `maximumOrderUnits`;
- actual executable entry price and frozen protective-stop price.

For `BASE_QUOTE`, select the home-conversion record for `QUOTE`. Use
`accountLoss` for stop loss and `positionValue` for margin. Do not use
`accountGain` to size downside risk, and do not reuse an EUR/USD conversion for
USD/JPY.

OANDA documents these fields in its official
[pricing endpoint](https://developer.oanda.com/rest-live-v20/pricing-ep/) and
[pricing definitions](https://developer.oanda.com/rest-live-v20/pricing-df/).

## Formula

```text
requested home-currency risk = NAV × risk fraction
buffered stop distance = |entry − stop| + stop-fill slippage allowance
home loss per base unit = buffered stop distance × quote accountLoss
risk-limited units = requested risk ÷ home loss per base unit

home margin per base unit = entry × quote positionValue × marginRate
margin-limited units = marginAvailable ÷ home margin per base unit

raw units = min(risk-limited, margin-limited, maximumOrderUnits)
```

Always round `raw units` downward to `tradeUnitsPrecision`. Reject the order if
the result is below `minimumTradeSize`. After rounding, independently assert
that estimated stop loss does not exceed requested risk and estimated margin
does not exceed available margin.

The intended initial practice risk is 0.125% of NAV per instrument. A stop-fill
slippage allowance must be included; the historical 0.10-pip-per-side stress
is the minimum current reference, not a guarantee of fill quality.

## Current verification

On 2026-09-07, read-only calls against the configured OANDA practice account
confirmed:

- account home currency is SGD;
- EUR/USD and USD/JPY both provide `accountLoss`, `accountGain`, and
  `positionValue` for the required currencies;
- both instruments use whole units, a one-unit minimum, and expose maximum
  order and margin limits;
- an end-to-end 0.125% sizing calculation using current prices and H3 ATR was
  risk-limited for both instruments and stayed inside both stop-risk and margin
  caps;
- order submission remained disabled.

The implementation is in `quantbrain/risk.py`. These checks establish sizing
contract correctness, not permission to trade.
