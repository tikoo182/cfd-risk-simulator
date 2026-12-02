# CFD Risk Simulator

Two reconstructions for long cash index CFD scenarios, inspired by a historical personal calculator used with XM's US500Cash and US100Cash instruments. Instrument inputs are hypothetical. Historical and current XM specifications are unverified.

## V1 – Reconstruction of the original Colab calculator

[Open the notebook in Google Colab](https://colab.research.google.com/github/tikoo182/cfd-risk-simulator/blob/main/original_calculator.ipynb) and run the cells from top to bottom. The [notebook](original_calculator.ipynb) covers percentage, pip and USD conversions, nonlinear buy limits, and a theoretical loss-budget limit with one fixed lot size per order. The worked example plots five buy limits over a 30% decline and applies a buffer equal to 25% of that decline, giving a 37.5% total stress decline. The lot limit uses modeled price losses and does not guarantee protection against liquidation.

## V2 – Extended CFD risk and margin simulator

The standard-library simulator models margin, equity, financing costs, progressive lot sizing and an estimated first stop-out at each stage of a hypothetical decline.

### Run the V2 examples

Requires Python 3.10 or newer.

```sh
python3 -m simulator
python3 -m simulator --instrument US100Cash
python3 -m simulator --config example.json --base-lots 1.0
python3 -m unittest -v
```

The default US500Cash scenario starts at 6,000 with a USD 10,000 balance. Five limits span a 19% decline, with curvature 2.7 and a 1.2× size multiplier. Stress extends the total decline to 25% from the starting price. The largest feasible ladder starts at 1.3 lots, totals 9.4 lots and reaches a 218.41% margin level at stress. Its estimated first stop-out is 4,077.81 under the extrapolation described below.

### Inputs

Pass a JSON file with optional `broker` and `scenario` objects. Omitted fields keep their defaults. `orders` takes an integer. Other fields accept JSON numbers or decimal strings. The presets differ only in starting price, with US100Cash using 22,000.

| Object | Field | Default and units |
| --- | --- | --- |
| broker | `leverage` | 20, the notional divisor for 20:1 leverage |
| broker | `contract_size` | 1 USD per point per lot |
| broker | `pip_size` | 0.1 index point per pip |
| broker | `lot_step`, `min_lot` | 0.1 lot each, aligned on a zero-based lot grid |
| broker | `stop_out` | 50% margin level |
| broker | `daily_financing` | 0.20 USD per lot per day, charged as a cost |
| scenario | `price`, `balance` | 6,000 index points and USD 10,000 |
| scenario | `decline`, `stress_decline` | 19% and 25%, both measured from the starting price |
| scenario | `orders`, `curvature`, `multiplier` | 5, 2.7 and 1.2 |
| scenario | `min_margin_level` | 200% |
| scenario | `days_between_fills`, `stress_days` | 1 day per fill interval and 10 days after the final fill |

`convert_move(value, unit, reference, broker, lots)` converts signed moves from any of `points`, `pips`, `percent` or `usd` into all four. Pass Decimal values. Percent is relative to the reference price. USD P/L equals points × contract size × lots.

### Calculation

- With starting price P₀, drop D = P₀ × decline / 100, and order i of n, the limit price is P₀ − D × (1 − (1 − i/n)^curvature). The i-th order takes the first order's lot ticks × multiplier^(i−1), rounded down to whole ticks. The first order meets the minimum lot rounded up onto the grid.
- Open-position P/L is the sum of (mark − fill price) × lots × contract size. Weighted entry uses filled lots as weights. Margin is held at entry notional divided by leverage. Equity is balance plus P/L minus accrued financing. Free margin is equity minus used margin, and margin level is equity divided by used margin × 100.
- Checkpoints cover the start, immediately before and after each fill, and stress. Between checkpoints price and accrued financing move linearly. Fills occur at their limits and cause a discrete margin change. The simulator reports the first threshold crossing, including one caused by a fill. Beyond stress it holds financing and positions fixed and extrapolates to zero price.
- Sizing requires nonnegative free margin, margin level at or above the user floor, and margin level strictly above stop-out at every checkpoint with exposure. Since larger first orders increase or preserve every rounded lot size and every per-lot cost on this path, they can only make the constraints harder to satisfy. Binary search returns the largest feasible first order, which also maximizes final lots under this sizing rule. If the minimum fails, the model reports no feasible complete ladder.

### Limitations

The simulator models a single monotonic price path in a USD account with full fills and fixed entry-based margin. It omits market data, order routing, spread, gaps, slippage, partial fills, tick-size rounding, commissions, dividends, FX and changing margin tiers. Financing uses a flat cost with no calendar or rate changes. Oversized ladders display hypothetical later checkpoints even if an earlier stop-out would have prevented them. The model reports the first trigger and does not simulate liquidation or the order a broker would close positions. Tested for educational scenario analysis only.

[MIT License](LICENSE)
