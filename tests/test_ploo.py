import asyncio
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import ploo
from evdev import ecodes as e


class FakeMouse:
    def __init__(self, events):
        self.events = events

    async def async_read_loop(self):
        for event in self.events:
            yield event

    def grab_context(self):
        return nullcontext()


class FakeUI:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def write(self, *event):
        self.calls.append(("write", *event))

    def syn(self):
        self.calls.append(("syn",))


def event(event_type, code, value, timestamp):
    return SimpleNamespace(
        type=event_type,
        code=code,
        value=value,
        timestamp=lambda: timestamp,
    )


class HandleMouseEventsTests(unittest.TestCase):
    def run_events(self, events, factor_value=None):
        mouse = FakeMouse(events)
        ui = FakeUI()

        class FakeUInput:
            @staticmethod
            def from_device(_mouse, name):
                self.assertEqual(name, "ploopy-accel")
                return ui

        with (
            patch.object(ploo, "get_device", return_value=mouse),
            patch.object(ploo, "create_pid_file"),
            patch.object(ploo, "key_down", return_value=False),
            patch.object(ploo, "scroll_lock", False),
            patch.object(ploo.time, "time", return_value=10.0),
            patch.object(ploo, "UInput", FakeUInput),
            patch.object(ploo, "factor", return_value=factor_value) as factor,
        ):
            asyncio.run(ploo.handle_mouse_events((), []))

        return ui.calls, factor

    def test_invalid_dt_forwards_button_then_syncs(self):
        calls, _ = self.run_events(
            [
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.0),
                event(e.EV_KEY, e.BTN_LEFT, 1, 10.00005),
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.00005),
            ]
        )

        self.assertEqual(
            calls,
            [("syn",), ("write", e.EV_KEY, e.BTN_LEFT, 1), ("syn",)],
        )

    def test_invalid_dt_forwards_wheel_then_syncs(self):
        calls, _ = self.run_events(
            [
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.0),
                event(e.EV_REL, e.REL_WHEEL, 1, 10.00005),
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.00005),
            ]
        )

        self.assertEqual(
            calls,
            [("syn",), ("write", e.EV_REL, e.REL_WHEEL, 1), ("syn",)],
        )

    def test_invalid_dt_discards_accumulated_movement_and_syncs(self):
        calls, factor = self.run_events(
            [
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.0),
                event(e.EV_REL, e.REL_X, 8, 10.00005),
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.00005),
            ]
        )

        self.assertEqual(calls, [("syn",), ("syn",)])
        factor.assert_not_called()

    def test_valid_dt_processes_movement_and_syncs(self):
        calls, factor = self.run_events(
            [
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.0),
                event(e.EV_REL, e.REL_X, 8, 10.01),
                event(e.EV_SYN, e.SYN_REPORT, 0, 10.01),
            ],
            factor_value=0.5,
        )

        self.assertEqual(
            calls,
            [("syn",), ("write", e.EV_REL, e.REL_X, 4), ("syn",)],
        )
        factor.assert_called_once()


if __name__ == "__main__":
    unittest.main()
