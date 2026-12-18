#!/usr/bin/env python3
#
# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
# Written by:
#   Zhongning Li <zhongning.li@canonical.com>
#
# Checkbox is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# Checkbox is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Checkbox.  If not, see <http://www.gnu.org/licenses/>.


from typing import Dict

from checkbox_support.helpers import display_info
from checkbox_support.parsers.xrandr import MonitorConfigX11


def get_monitor_resolutions() -> Dict[str, str]:
    """Get the current resolutions of all connected monitors.

    This will use the appropriate `MonitorConfig` based on the current
    XDG_SESSION_TYPE and XDG_CURRENT_DESKTOP environment variables,
    falling back to using xrandr via `MonitorConfigX11` if none matches.

    :returns: dict of connector name to resolution string
    """
    try:
        monitor_config = display_info.get_monitor_config()
    except ValueError:
        monitor_config = MonitorConfigX11()
    print(f"Using {type(monitor_config).__name__}")
    return monitor_config.get_current_resolutions()


def main():
    """
    Simply prints the resolution of each active monitor like this:

    eDP-1: 3072x1920
    HDMI-1: 1920x1080

    this is scaling-agnostic
    """
    resolutions = get_monitor_resolutions()
    for connector, resolution in sorted(resolutions.items()):
        print(f"{connector}: {resolution}")


if __name__ == "__main__":
    main()
