#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# SPDX-License-Identifier: GPL-3.0-only

from plainbox.provider_manager import N_, setup

setup(
    name="checkbox-provider-dpu",
    namespace="com.canonical.contrib.dpu",
    version="0.1.0",
    description=N_("Reusable DPU platform validation jobs"),
    gettext_domain="checkbox-provider-dpu",
)
