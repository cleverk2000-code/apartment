import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import patch

with tempfile.TemporaryDirectory() as storage, patch.dict(os.environ, {"APPDATA": storage}):
    import server as app


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app.root = app.Path(self.tmp.name)
        app.path = app.root / "state.json"
        app.db = app.initial()
        today = patch.object(app, "today", return_value=dt.date(2026, 12, 22))
        today.start()
        self.addCleanup(today.stop)
        external = patch.object(app.client, "call", side_effect=AssertionError("external calls forbidden in local tests"))
        self.external = external.start()
        self.addCleanup(external.stop)

    def act(self, action, **fields):
        app.act(dict(fields, action=action))
        self.external.assert_not_called()

    def test_month_record_zero_false_and_old_months(self):
        self.act("manual-report", month="2026-11", value={"parking": {"remaining": 40}})
        values = {"billing": {"paid": False, "due_amount": 0}, "energy": {"water": 16.5}}
        self.act("manual-report", month="2026-12", value=values)
        self.assertEqual(app.state()["manual_reports"]["2026-12"], values)
        self.assertIs(app.state()["manual_reports"]["2026-12"]["billing"]["paid"], False)
        self.assertEqual(json.loads(app.path.read_text())["manual_reports"]["2026-11"]["parking"]["remaining"], 40)

    def test_reporting_validation(self):
        cases = (
            {"value": {"energy": {"water": True}}},
            {"value": {"billing": {"due_date": "2026-12-32"}}},
            {"value": {"profile": {"password": "not allowed"}}},
            {"month": "2026-13"},
            {"value": {"energy": {"water": -1}}},
        )
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.act("manual-report", **(dict(month="2026-12", value={}) | changes))
        self.assertEqual(app.state()["manual_reports"], {})

    def test_local_cancellation_batch_is_atomic(self):
        for car in ("12가3456", "23나4567"):
            self.act("manual-visit", row=dict(car=car, date="2026-12-24", status="예약 확인"))
        first, second = list(app.db["manual_visits"])
        for keys in ([first, first], [first, "UNKNOWN"]):
            with self.assertRaises(ValueError):
                self.act("manual-cancel", keys=keys, confirmed=True)
            self.assertEqual(app.db["manual_visits"][first]["status"], "예약 확인")
        with self.assertRaises(ValueError):
            self.act("manual-cancel", keys=[first, second], confirmed=False)
        self.act("manual-cancel", keys=[first, second], confirmed=True)
        self.assertEqual({r["status"] for r in app.db["manual_visits"].values()}, {"취소 확인"})
        self.assertEqual(app.db["queue"], {})
        self.assertNotIn("visits", app.db)

    def test_entry_exit_order_and_visit_status(self):
        d = dict(car="34다5678", date="2026-12-24", arrival="2026-12-24T13:00")
        self.act("manual-visit", row=dict(d, status="입차"))
        for row in (dict(d, status="출차", exit="2026-12-24T12:00"),
                    dict(car=d["car"], date=d["date"], status="예약 확인")):
            with self.assertRaises(ValueError):
                self.act("manual-visit", row=row)
        self.act("manual-visit", row=dict(d, status="출차", exit="2026-12-24T14:00",
                                         parked=60, discount=60, charged=0))
        self.assertEqual(app.db["manual_visits"]["34다5678@2026-12-24"]["charged"], 0)


if __name__ == "__main__":
    unittest.main()
