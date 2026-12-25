#!/usr/bin/env python3

#
# ~/.config/ploopy/ploo.py
#

import asyncio
import logging
import math
import os
import signal
import time
from collections import deque
from datetime import datetime

from evdev import InputDevice, UInput, list_devices
from evdev import ecodes as e

logger = logging.getLogger(os.path.basename(__file__))

keys: tuple[int, ...] = (
    e.KEY_LEFTALT,
    e.KEY_RIGHTALT,
    e.KEY_LEFTCTRL,
    e.KEY_RIGHTCTRL,
)
keyboards: list[InputDevice] = []
scroll_lock: bool = True
update_task: asyncio.Task[None] | None = None
log_deque: deque[str] = deque(maxlen=20000)
log_task = None


def factor(points: list[float], step: int, speed: float):
    i = int(speed // step)
    if i >= len(points) - 1:
        return points[-1]

    t = (speed - i * step) / step
    return points[i] + t * (points[i + 1] - points[i])


def get_device(name: str) -> InputDevice:
    for d in list_devices():
        try:
            dev = InputDevice(d)
        except OSError:
            continue

        if dev.name == name:
            return dev

        dev.close()
    raise RuntimeError(f"Could not find input device: {name}")


def get_keyboards() -> None:
    found_keyboards: list[InputDevice] = []

    for path in list_devices():
        keyboard = None
        try:
            keyboard = InputDevice(path)
            caps = keyboard.capabilities().get(e.EV_KEY, [])
            if any(key in caps for key in keys):
                found_keyboards.append(keyboard)
                keyboard = None

        except (OSError, SystemError):
            pass

        finally:
            if keyboard is not None:
                keyboard.close()

    old = keyboards[:]
    keyboards[:] = found_keyboards

    for kb in old:
        kb.close()


def create_pid_file() -> None:
    pid_file = os.path.join(
        os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"), "ploopy.pid"
    )
    with open(pid_file, "w") as f:
        f.write(f"{os.getpid()}\n")


def key_down(_keys: tuple[int, ...], _keyboards: list[InputDevice]) -> bool:
    for keyboard in _keyboards[:]:
        try:
            active_keys = keyboard.active_keys()

        except (OSError, SystemError):
            _keyboards.remove(keyboard)
            keyboard.close()
            continue

        if any(key in _keys for key in active_keys):
            return True

    return False


async def handle_mouse_events(
    _keys: tuple[int, ...], _keyboards: list[InputDevice]
) -> None:
    ploopy_mouse = "Ploopy Corporation Ploopy Nano 2 Trackball Mouse"
    move_points = [0.1, 0.3, 0.6, 1.0, 1.5]
    scrl_points = [0.3, 0.6, 1.2, 2.4, 4.8]
    step = 5

    mouse = get_device(ploopy_mouse)

    create_pid_file()
    logger.debug(f"Created pid file; Starting '{ploopy_mouse}' handling")

    with (
        UInput.from_device(mouse, name="ploopy-accel") as ui,
        mouse.grab_context(),
    ):
        dx = dy = 0
        rx = ry = 0.0  # sub-pixel remainders
        last_t = None
        dropping = False

        ctrl_key = key_down(_keys, _keyboards)
        move_pointer = ctrl_key if scroll_lock else not ctrl_key

        async for ev in mouse.async_read_loop():
            now = time.time()
            now_str = datetime.fromtimestamp(now).strftime(
                "%Y%m%d %H:%M:%S.%f:"
            )
            tmono = time.monotonic_ns()
            t = ev.timestamp()
            age_ms = (now - t) * 1000
            log_deque.append(f"{now_str} In  ({age_ms=:.3f}): {ev!r}")
            if dropping:
                if ev.type == e.EV_SYN and ev.code == e.SYN_REPORT:
                    dropping = False
                    dx = dy = 0
                    rx = ry = 0.0
                    last_t = ev.timestamp()
                continue

            if ev.type == e.EV_REL and ev.code == e.REL_X:
                dx += ev.value

            elif ev.type == e.EV_REL and ev.code == e.REL_Y:
                dy += ev.value

            elif ev.type == e.EV_SYN and ev.code == e.SYN_DROPPED:
                dropping = True
                log_deque.append(
                    f"{now_str} Dropped at ({age_ms=:.3f}): {ev}"
                )

            elif ev.type == e.EV_SYN and ev.code == e.SYN_REPORT:
                if age_ms > 100:
                    logger.warning(
                        "Stale event spotted: age_ms=%s; ev=%s", age_ms, ev
                    )
                ctrl_key = key_down(_keys, _keyboards)
                move_pointer = ctrl_key if scroll_lock else not ctrl_key

                if (dx or dy) and last_t:
                    dt = (t - last_t) * 1000  # ms
                    if dt < 0.1 or dt > 1000:
                        dx = dy = 0
                        rx = ry = 0.0
                        last_t = t
                        f = 1
                    else:
                        f = factor(
                            move_points if move_pointer else scrl_points,
                            step,
                            math.hypot(dx, dy) / dt,
                        )

                    rx += dx * f
                    ry += dy * f
                    ox, oy = int(rx), int(ry)
                    rx -= ox
                    ry -= oy

                    out_ev = None
                    t_proc = time.monotonic_ns() - tmono
                    if ox:
                        if move_pointer:
                            out_ev = (e.EV_REL, e.REL_X, ox)
                        else:
                            out_ev = (e.EV_REL, e.REL_HWHEEL_HI_RES, ox)

                        ui.write(*out_ev)
                        log_deque.append(
                            f"{now_str} Out ({age_ms=:.3f} {t_proc=}):"
                            f" {out_ev!r}"
                        )

                    if oy:
                        if move_pointer:
                            out_ev = (e.EV_REL, e.REL_Y, oy)
                        else:
                            out_ev = (e.EV_REL, e.REL_WHEEL_HI_RES, oy)

                        ui.write(*out_ev)
                        log_deque.append(
                            f"{now_str} Out ({age_ms=:.3f} {t_proc=}):"
                            f" {out_ev!r}"
                        )

                last_t = t
                dx = dy = 0
                ui.syn()

            else:
                ui.write(ev.type, ev.code, ev.value)


async def handle_button_events() -> None:
    ploopy_button = "Ploopy Corporation Ploopy Nano 2 Trackball"
    button = get_device(ploopy_button)

    global scroll_lock

    logger.debug(f"Starting '{ploopy_button}' handling")
    with button.grab_context():
        async for ev in button.async_read_loop():
            if (
                ev.type == e.EV_KEY
                and ev.code == e.KEY_SCROLLLOCK
                and ev.value == 1
            ):
                scroll_lock = not scroll_lock


def schedule_update():
    global update_task
    logger.debug("Scheduling update")
    if update_task is not None:
        logger.debug("Task is already running")
        return

    update_task = asyncio.create_task(update_kb_dev())


async def update_kb_dev() -> None:
    global update_task

    logger.debug("Updating keyboards")
    try:
        await asyncio.sleep(0.2)
        get_keyboards()

    except Exception:
        logger.exception("Update keyboard devices failed")
    finally:
        update_task = None


def schedule_dumping():
    global log_task

    logger.debug("Scheduling log dumping")
    if log_task is not None:
        logger.debug("Already dumping")
        return

    snapshot = list(log_deque)
    log_deque.clear()

    log_task = asyncio.create_task(write_log(snapshot))


async def write_log(snapshot):
    global log_task

    try:
        await asyncio.to_thread(dump_log, snapshot)
    except Exception:
        logger.exception("Dumping to log failed")
    finally:
        log_task = None


def dump_log(snapshot):
    fname = "ploopy_scroll.log"
    logger.debug(f"Dumping log to: {fname}")

    with open(fname, "a") as f:
        f.writelines(s + "\n" for s in snapshot)


async def main() -> None:
    await update_kb_dev()

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, schedule_update)
    loop.add_signal_handler(signal.SIGUSR2, schedule_dumping)

    async with asyncio.TaskGroup() as tg:
        tg.create_task(handle_mouse_events(keys, keyboards))
        tg.create_task(handle_button_events())


if __name__ == "__main__":
    config_dir = os.environ.get(
        "XDG_CONFIG_HOME", os.path.join(os.path.expanduser("~"), ".config")
    )
    ploopy_log = os.path.join(config_dir, "ploopy/ploopy.log")
    logging.basicConfig(
        filename=ploopy_log,
        filemode="a",
        format="%(asctime)s %(name)s %(levelname)s: %(message)s",
        encoding="utf-8",
        level=logging.DEBUG,
    )

    asyncio.run(main())
