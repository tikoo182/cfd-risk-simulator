"""Deterministic, long-only cash index CFD scenario model."""

import argparse
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path

D = Decimal
HUNDRED = D(100)


@dataclass(frozen=True)
class Broker:
    leverage: Decimal = D(20)
    contract_size: Decimal = D(1)
    pip_size: Decimal = D("0.1")
    lot_step: Decimal = D("0.1")
    min_lot: Decimal = D("0.1")
    stop_out: Decimal = D(50)
    daily_financing: Decimal = D("0.20")  # USD per lot per day


@dataclass(frozen=True)
class Scenario:
    price: Decimal = D(6000)
    balance: Decimal = D(10000)
    decline: Decimal = D(19)
    stress_decline: Decimal = D(25)
    orders: int = 5
    curvature: Decimal = D("2.7")
    multiplier: Decimal = D("1.2")
    min_margin_level: Decimal = D(200)
    days_between_fills: Decimal = D(1)
    stress_days: Decimal = D(10)


@dataclass(frozen=True)
class Stage:
    label: str
    price: Decimal
    lots: Decimal
    average: Decimal | None
    pnl: Decimal
    financing: Decimal
    equity: Decimal
    margin: Decimal

    @property
    def free_margin(self):
        return self.equity - self.margin

    @property
    def margin_level(self):
        return HUNDRED * self.equity / self.margin if self.margin else None


def convert_move(value, unit, reference, broker, lots=D(1)):
    """Convert a signed move between index points, pips, percent and USD."""
    if any(not x.is_finite() or x <= 0 for x in (reference, lots, broker.contract_size)):
        raise ValueError("Reference price, lots and contract size must be finite and positive")
    if not value.is_finite():
        raise ValueError("Move must be finite")
    usd_per_point = broker.contract_size * lots
    factors = {
        "points": D(1),
        "pips": broker.pip_size,
        "percent": reference / HUNDRED,
    }
    if any(not factor.is_finite() or factor <= 0 for factor in factors.values()):
        raise ValueError("Conversion factors must be finite and positive")
    if unit != "usd" and unit not in factors:
        raise ValueError(f"Unknown unit: {unit}")
    points = value / usd_per_point if unit == "usd" else value * factors[unit]
    return {**{name: points / factor for name, factor in factors.items()},
            "usd": points * usd_per_point}


def entry_prices(scenario):
    """Space buy limits over the modeled decline, with the last at the bottom."""
    drop = scenario.price * scenario.decline / HUNDRED
    return tuple(
        scenario.price - drop * (1 - (1 - D(i) / scenario.orders) ** scenario.curvature)
        for i in range(1, scenario.orders + 1)
    )


class Simulator:
    def __init__(self, broker, scenario):
        b, s = broker, scenario
        for parameters in (b, s):
            if any(not D(value).is_finite() for value in vars(parameters).values()):
                raise ValueError("Inputs must be finite")
        if min(b.leverage, b.contract_size, b.pip_size, b.lot_step, b.min_lot) <= 0:
            raise ValueError("Broker size, increment and leverage must be positive")
        if min(s.price, s.balance, s.curvature) <= 0 or s.multiplier < 1:
            raise ValueError("Price, balance and curvature must be positive, multiplier >= 1")
        if type(s.orders) is not int or not 1 <= s.orders <= 100:
            raise ValueError("Orders must be an integer from 1 to 100")
        if not 0 < s.decline <= s.stress_decline < 100:
            raise ValueError("Require 0 < decline <= stress decline < 100")
        if not 0 < b.stop_out <= s.min_margin_level:
            raise ValueError("Require 0 < stop-out <= minimum margin level")
        if min(b.daily_financing, s.days_between_fills, s.stress_days) < 0:
            raise ValueError("Financing cost and elapsed days must be nonnegative")

        self.broker, self.scenario = b, s
        self.prices = entry_prices(s)
        self.min_ticks = int((b.min_lot / b.lot_step).to_integral_value(rounding=ROUND_CEILING))
        self.weights = tuple(s.multiplier ** i for i in range(s.orders))

    def order_sizes(self, base_ticks):
        if type(base_ticks) is not int or base_ticks < self.min_ticks:
            raise ValueError("Base ticks must be an integer meeting the minimum lot")
        return tuple(int(base_ticks * weight) * self.broker.lot_step for weight in self.weights)

    def stages(self, base_ticks):
        b, s = self.broker, self.scenario
        lots = entry_value = financing = D(0)

        def snapshot(label, price):
            pnl = (price * lots - entry_value) * b.contract_size
            return Stage(
                label, price, lots, entry_value / lots if lots else None, pnl,
                financing, s.balance + pnl - financing,
                entry_value * b.contract_size / b.leverage,
            )

        stages = [snapshot("Start", s.price)]
        for i, (price, size) in enumerate(zip(self.prices, self.order_sizes(base_ticks)), 1):
            financing += lots * b.daily_financing * s.days_between_fills
            stages.append(snapshot(f"Before fill {i}", price))
            lots += size
            entry_value += price * size
            stages.append(snapshot(f"After fill {i}", price))
        financing += lots * b.daily_financing * s.stress_days
        stress_price = s.price * (1 - s.stress_decline / HUNDRED)
        stages.append(snapshot("Stress", stress_price))
        return stages

    def feasible(self, stages):
        b, s = self.broker, self.scenario
        return all(
            row.free_margin >= 0
            and row.equity * HUNDRED >= s.min_margin_level * row.margin
            and row.equity * HUNDRED > b.stop_out * row.margin
            for row in stages
        )

    def max_base_ticks(self):
        """Find the largest feasible integer first-order size, or zero."""
        low = self.min_ticks
        if not self.feasible(self.stages(low)):
            return 0
        # Above this bound the first fill alone consumes more than the balance.
        b, s = self.broker, self.scenario
        high = int(s.balance * b.leverage / (self.prices[0] * b.contract_size * b.lot_step)) + 1
        while high - low > 1:
            mid = (low + high) // 2
            if self.feasible(self.stages(mid)):
                low = mid
            else:
                high = mid
        return low

    def first_stop_out(self, stages):
        """Return the first modeled trigger price, including an extrapolation to zero."""
        threshold = self.broker.stop_out / HUNDRED

        def headroom(row):
            return row.equity - threshold * row.margin

        for before, after in zip(stages, stages[1:]):
            if after.margin and headroom(after) <= 0:
                # Both endpoints share a price for a margin jump or time-only loss.
                fraction = headroom(before) / (headroom(before) - headroom(after))
                return before.price + fraction * (after.price - before.price)
        last = stages[-1]
        if last.lots:
            price = last.price - headroom(last) / (last.lots * self.broker.contract_size)
            if price >= 0:
                return price
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrument", choices=["US500Cash", "US100Cash"], default="US500Cash")
    parser.add_argument("--config", type=Path, help="JSON with optional broker and scenario overrides")
    parser.add_argument("--base-lots", type=D, help="Evaluate this first-order size instead of maximizing")
    args = parser.parse_args()
    try:
        broker = Broker()
        scenario = Scenario(price=D(6000 if args.instrument == "US500Cash" else 22000))
        if args.config:
            config = json.loads(args.config.read_text(), parse_float=D)
            if not isinstance(config, dict) or config.keys() - {"broker", "scenario"}:
                raise ValueError("Expected a JSON object with broker and/or scenario keys")
            broker = replace(broker, **{k: D(v) for k, v in config.get("broker", {}).items()})
            scenario = replace(scenario, **{
                k: v if k == "orders" else D(v) for k, v in config.get("scenario", {}).items()
            })
        model = Simulator(broker, scenario)
        maximum = model.max_base_ticks()
        ticks = maximum
        if args.base_lots is not None:
            units = args.base_lots / broker.lot_step
            if not units.is_finite() or units != int(units) or units < model.min_ticks:
                raise ValueError("Base lots must meet the minimum and align with the increment")
            ticks = int(units)
        print(f"{args.instrument} | hypothetical USD account")
        print(f"Maximum first order: {maximum * broker.lot_step} lots")
        if not ticks:
            print("No complete ladder satisfies the constraints.")
            return
        rows = model.stages(ticks)
        print(f"{'Stage':<14} {'Price':>9} {'Lots':>7} {'Avg entry':>10} {'P/L':>10} "
              f"{'Finance':>9} {'Equity':>10} {'Margin':>9} {'Free':>10} {'Level %':>9}")
        for r in rows:
            avg = f"{r.average:.2f}" if r.average is not None else "-"
            level = f"{r.margin_level:.2f}" if r.margin_level is not None else "-"
            print(f"{r.label:<14} {r.price:9.2f} {r.lots:7.2f} {avg:>10} {r.pnl:10.2f} "
                  f"{r.financing:9.2f} {r.equity:10.2f} {r.margin:9.2f} "
                  f"{r.free_margin:10.2f} {level:>9}")
        print(f"Modeled constraints met: {'yes' if model.feasible(rows) else 'no'}")
        stop = model.first_stop_out(rows)
        print("Estimated first stop-out: " + (f"{stop:.2f}" if stop is not None else "no trigger at nonnegative prices"))
        print(f"Final lots: {rows[-1].lots} | Entry notional: USD {rows[-1].margin * broker.leverage:.2f}")
    except (ValueError, TypeError, ArithmeticError, AttributeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
