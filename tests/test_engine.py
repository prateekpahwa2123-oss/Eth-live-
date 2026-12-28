import asyncio
import unittest
from datetime import datetime, timezone

from monitor.engine import DeribitMonitor


class InstrumentSelectionTests(unittest.TestCase):
    def test_nearest_monthly_expiry_is_included_beyond_nearest_expiry_cap(self):
        dates = [datetime(2027, 1, day, 8, tzinfo=timezone.utc) for day in range(1, 10)]
        dates.append(datetime(2027, 1, 29, 8, tzinfo=timezone.utc))
        items = []
        for index, expiry in enumerate(dates):
            timestamp = int(expiry.timestamp() * 1000)
            items.append({
                "instrument_name": f"ETH-{index}-C",
                "expiration_timestamp": timestamp,
                "is_active": True,
            })
        monitor = object.__new__(DeribitMonitor)
        chosen = asyncio.run(monitor.choose_instruments(items))
        chosen_names = {item["instrument_name"] for item in chosen}
        self.assertIn("ETH-9-C", chosen_names)
        self.assertNotIn("ETH-8-C", chosen_names)


if __name__ == "__main__":
    unittest.main()
