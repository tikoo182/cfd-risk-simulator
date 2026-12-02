from dataclasses import replace
from decimal import Decimal as D
import subprocess
import sys
import unittest

from simulator import Broker, Scenario, Simulator, convert_move


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.broker = Broker()
        self.scenario = Scenario()
        self.model = Simulator(self.broker, self.scenario)

    def test_ladder_formula_and_rounding(self):
        prices = self.model.prices
        self.assertAlmostEqual(prices[0], D("5484.09"), places=2)
        self.assertEqual(prices[-1], D(4860))
        self.assertTrue(all(a > b for a, b in zip(prices, prices[1:])))
        self.assertEqual(self.model.order_sizes(13), tuple(map(D, ("1.3", "1.5", "1.8", "2.2", "2.6"))))

    def test_bidirectional_conversions(self):
        broker = replace(self.broker, contract_size=D(2))
        expected = {"points": D(-60), "pips": D(-600), "percent": D(-1), "usd": D(-360)}
        for unit, amount in expected.items():
            self.assertEqual(convert_move(amount, unit, D(6000), broker, D(3)), expected)
        with self.assertRaises(ValueError):
            convert_move(D(1), "usd", D(6000), broker, D(0))

    def test_balance_sheet_and_financing(self):
        broker = replace(self.broker, daily_financing=D(2))
        scenario = replace(self.scenario, price=D(100), balance=D(100), orders=1,
                           decline=D(10), stress_decline=D(20), stress_days=D(3))
        rows = Simulator(broker, scenario).stages(10)
        before, fill, stress = rows[1:]
        self.assertIsNone(before.margin_level)
        self.assertEqual(fill.average, D(90))
        self.assertEqual(fill.pnl, D(0))
        self.assertEqual(stress.financing, D(6))
        self.assertEqual(stress.equity, D(84))
        self.assertEqual(stress.margin, D("4.5"))
        self.assertEqual(stress.free_margin, D("79.5"))

    def test_maximum_matches_exhaustive_search(self):
        for scenario in (self.scenario, replace(self.scenario, price=D(22000)),
                         replace(self.scenario, stress_decline=D(19), stress_days=D(0))):
            with self.subTest(scenario=scenario):
                model = Simulator(self.broker, scenario)
                maximum = model.max_base_ticks()
                self.assertEqual(maximum, max(i for i in range(1, 400) if model.feasible(model.stages(i))))
                self.assertFalse(model.feasible(model.stages(maximum + 1)))

    def test_minimum_lot_above_capacity(self):
        broker = replace(self.broker, min_lot=D("0.25"))
        model = Simulator(broker, replace(self.scenario, balance=D(1)))
        self.assertEqual(model.min_ticks, 3)
        self.assertEqual(model.max_base_ticks(), 0)

    def test_stop_out_at_fill_between_checks_and_beyond_stress(self):
        scenario = Scenario(price=D(100), balance=D(10), orders=1, decline=D(10),
                            stress_decline=D(20), stress_days=D(0))
        model = Simulator(self.broker, scenario)
        self.assertEqual(model.first_stop_out(model.stages(100)), D(90))
        self.assertEqual(model.first_stop_out(model.stages(10)), D("82.25"))
        self.assertEqual(model.first_stop_out(model.stages(5)), D("72.25"))
        self.assertIsNone(model.first_stop_out(model.stages(1)))

    def test_financing_can_trigger_stop_out_at_constant_price(self):
        scenario = Scenario(price=D(100), balance=D(10), orders=1, decline=D(10),
                            stress_decline=D(10), stress_days=D(100))
        model = Simulator(self.broker, scenario)
        self.assertEqual(model.first_stop_out(model.stages(10)), D(90))

    def test_invalid_scenarios(self):
        for changes in ({"orders": 0}, {"orders": True}, {"decline": D(0)},
                        {"stress_decline": D(18)}, {"curvature": D("NaN")},
                        {"multiplier": D("0.9")}, {"stress_days": D(-1)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Simulator(self.broker, replace(self.scenario, **changes))

    def test_cli_instrument_and_lot_validation(self):
        command = [sys.executable, "-m", "simulator", "--instrument", "US100Cash"]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertIn("US100Cash | hypothetical USD account", result.stdout)
        self.assertIn("Modeled constraints met: yes", result.stdout)
        invalid = subprocess.run(command + ["--base-lots", "0.15"], capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("align with the increment", invalid.stderr)


if __name__ == "__main__":
    unittest.main()
