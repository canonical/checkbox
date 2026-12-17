from unittest import TestCase

from bmc_cli import QueryError, collect_inventory, items, render_inventory

ROOT = "/redfish/v1"


def ref(path):
    return {"@odata.id": ROOT + path}


class FixtureRedfish:
    target = "192.0.2.10"

    def __init__(self, resources):
        self.resources = resources
        self.requests = []

    def get(self, path, *, allow_query=False):
        self.requests.append((path, allow_query))
        return self.resources[path]


class InventoryItemsTests(TestCase):
    def test_paginated_members_hydrate_links_and_keep_inline_records(self):
        path = ROOT + "/Systems"
        client = FixtureRedfish(
            {
                path: {
                    "Members@odata.count": 3,
                    "Members": [ref("/Systems/1")],
                    "Members@odata.nextLink": "?$skip=1",
                },
                path
                + "?$skip=1": {
                    "Members": [
                        {"Id": "inline", "@odata.id": ROOT + "/Systems/2"},
                        ref("/Systems/3"),
                    ]
                },
                ROOT + "/Systems/1": {"Id": "1"},
                ROOT + "/Systems/3": {"Id": "3"},
            }
        )
        self.assertEqual(
            items(client, ref("/Systems")),
            [
                {"Id": "1"},
                {"Id": "inline", "@odata.id": ROOT + "/Systems/2"},
                {"Id": "3"},
            ],
        )
        self.assertEqual(
            client.requests,
            [
                (path, False),
                (ROOT + "/Systems/1", False),
                (path + "?$skip=1", True),
                (ROOT + "/Systems/3", False),
            ],
        )

    def test_inline_records_and_single_resource_are_accepted(self):
        client = FixtureRedfish(
            {
                ROOT + "/Systems/1": {"Id": "1", "Name": "Server"},
            }
        )
        self.assertEqual(
            items(client, [{"Id": "inline"}, ref("/Systems/1")]),
            [{"Id": "inline"}, {"Id": "1", "Name": "Server"}],
        )
        self.assertEqual(
            items(client, ref("/Systems/1")),
            [{"Id": "1", "Name": "Server"}],
        )

    def test_rejects_malformed_members_and_invalid_links(self):
        path = ROOT + "/Systems"
        for page in (
            {"Members": "not a list"},
            {"Members": [42]},
            {"Members": [{"@odata.id": "https://other.example/Systems/1"}]},
            {"Members": [ref("/Systems/1"), ref("/Systems/1")]},
            {"Members@odata.count": 2, "Members": [ref("/Systems/1")]},
            {"Members": [], "Members@odata.nextLink": "/redfish/v1/Managers"},
            {"Members": [], "Members@odata.nextLink": "?$skip=1"},
        ):
            with self.subTest(page=page):
                client = FixtureRedfish(
                    {
                        path: page,
                        ROOT + "/Systems/1": {"Id": "1"},
                        path
                        + "?$skip=1": {
                            "Members": [],
                            "Members@odata.nextLink": "?$skip=1",
                        },
                    }
                )
                with self.assertRaises(QueryError):
                    items(client, ref("/Systems"))

    def test_rejects_missing_link_and_non_record_inline_member(self):
        client = FixtureRedfish({})
        for value in (None, {}, [{"Id": "valid"}, "bad record"]):
            with self.subTest(value=value):
                with self.assertRaises(QueryError):
                    items(client, value)

    def test_rejects_oversized_inline_and_paged_collections(self):
        client = FixtureRedfish({})
        with self.assertRaisesRegex(QueryError, "exceeds 1024"):
            items(client, [{"Id": str(n)} for n in range(1025)])
        path = ROOT + "/Systems"
        client = FixtureRedfish(
            {path: {"Members": [{"Id": str(n)} for n in range(1025)]}}
        )
        with self.assertRaisesRegex(QueryError, "oversized"):
            items(client, ref("/Systems"))

    def test_rejects_excessive_number_of_pages(self):
        path = ROOT + "/Systems"
        pages = {}
        for number in range(32):
            page = path if number == 0 else path + "?page=" + str(number)
            pages[page] = {
                "Members": [],
                "Members@odata.nextLink": "?page=" + str(number + 1),
            }
        client = FixtureRedfish(pages)
        with self.assertRaisesRegex(QueryError, "next page"):
            items(client, ref("/Systems"))
        self.assertEqual(len(client.requests), 32)


class InventoryCollectionTests(TestCase):
    def test_collects_system_manager_chassis_and_renders_inventory(self):
        client = FixtureRedfish(
            {
                ROOT
                + "/": {
                    "Systems": ref("/Systems"),
                    "Managers": ref("/Managers"),
                    "Chassis": ref("/Chassis"),
                },
                ROOT + "/Systems": {"Members": [ref("/Systems/server")]},
                ROOT
                + "/Systems/server": {
                    "Id": "server",
                    "Name": "Test server",
                    "Status": {"State": "Enabled"},
                    "Processors": ref("/Processors"),
                    "Memory": ref("/Memory"),
                    "PCIeDevices": ref("/Devices"),
                    "Storage": ref("/Storage"),
                },
                ROOT
                + "/Processors": {
                    "Members": [{"Id": "CPU1", "Model": "Xeon"}]
                },
                ROOT
                + "/Memory": {
                    "Members": [
                        {
                            "Id": "DIMM1",
                            "CapacityMiB": 32768,
                            "MemoryDeviceType": "DDR5",
                        }
                    ]
                },
                ROOT
                + "/Devices": {
                    "Members": [
                        {
                            "Id": "GPU",
                            "Name": "Accelerator",
                            "PCIeFunctions": ref("/Functions"),
                        }
                    ]
                },
                ROOT
                + "/Functions": {
                    "Members": [
                        {
                            "Id": "Function1",
                            "DeviceId": "1234",
                            "Links": {"PCIeDevice": {"Id": "GPU"}},
                        }
                    ]
                },
                ROOT
                + "/Storage": {
                    "Members": [
                        {
                            "Id": "Array1",
                            "Drives": [ref("/Drive1")],
                            "StorageControllers": [
                                {"MemberId": "Controller1", "Model": "SAS"}
                            ],
                        }
                    ]
                },
                ROOT + "/Drive1": {"Name": "Disk A", "SerialNumber": "SN1"},
                ROOT
                + "/Managers": {
                    "Members": [
                        {
                            "Id": "BMC",
                            "Name": "Management board",
                            "EthernetInterfaces": ref("/Ethernet"),
                        }
                    ]
                },
                ROOT
                + "/Ethernet": {
                    "Members": [
                        {
                            "Name": "Management NIC",
                            "MACAddress": "00:11:22:33:44:55",
                            "IPv4Addresses": [{"Address": "192.0.2.10"}],
                        }
                    ]
                },
                ROOT
                + "/Chassis": {
                    "Members": [
                        {
                            "Id": "rack",
                            "Power": ref("/LegacyPower"),
                            "Thermal": ref("/LegacyThermal"),
                        },
                        {
                            "Id": "blade",
                            "PowerSubsystem": ref("/PowerSubsystem"),
                            "ThermalSubsystem": ref("/ThermalSubsystem"),
                            "Sensors": ref("/Sensors"),
                        },
                    ]
                },
                ROOT
                + "/LegacyPower": {
                    "Voltages": [
                        {
                            "Name": "Legacy voltage",
                            "UpperCritical": 15,
                        }
                    ]
                },
                ROOT
                + "/LegacyThermal": {
                    "Fans": [{"Name": "Legacy fan", "ReadingRPM": 2100}],
                    "Temperatures": [
                        {"Name": "Legacy inlet", "ReadingCelsius": 25}
                    ],
                },
                ROOT
                + "/PowerSubsystem": {
                    "Members": [
                        {"Id": "Power1", "PowerSupplies": ref("/Supplies")}
                    ]
                },
                ROOT + "/Supplies": {"Members": [{"Name": "PSU A"}]},
                ROOT
                + "/ThermalSubsystem": {
                    "Members": [{"Id": "Cooling1", "Fans": ref("/Fans")}]
                },
                ROOT + "/Fans": {"Members": [{"Name": "Blade fan"}]},
                ROOT
                + "/Sensors": {
                    "Members": [
                        {
                            "Name": "Blade temp",
                            "ReadingType": "Temperature",
                            "ReadingUnits": "Cel",
                            "Reading": 36,
                            "Thresholds": {"UpperCritical": {"Reading": 80}},
                        },
                        {
                            "Name": "Blade speed",
                            "ReadingType": "Rotational",
                            "ReadingUnits": "RPM",
                            "Reading": 3000,
                        },
                        {
                            "Name": "Blade voltage",
                            "ReadingType": "Voltage",
                            "Reading": 12,
                        },
                    ]
                },
            }
        )
        result = collect_inventory(client)
        inventory = result["inventory"]
        self.assertEqual(result["target"], "192.0.2.10")
        self.assertEqual(result["source"], "Redfish")
        self.assertEqual(result["diagnostics"], {})
        self.assertEqual(result["unavailable"], [])
        self.assertEqual(inventory["Processor"][0]["system"], "server")
        self.assertEqual(inventory["PCIE Function"][0]["device"], "GPU")
        self.assertEqual(
            inventory["Storage"][0]["drives"][0]["Name"], "Disk A"
        )
        self.assertEqual(
            inventory["BaseBoard"][0]["network_interfaces"][0]["Name"],
            "Management NIC",
        )
        self.assertEqual(len(inventory["Power"]), 3)
        self.assertEqual(len(inventory["Thermal"]), 3)
        self.assertEqual(
            inventory["Power"][1]["PowerSupplies"][0]["Name"], "PSU A"
        )
        self.assertEqual(
            inventory["Thermal"][1]["Fans"][0]["Name"], "Blade fan"
        )

        output = render_inventory(inventory)
        for line in (
            "System Inventory",
            "[System]",
            "Test server",
            "Xeon",
            "32768",
            "DDR5",
            "Management board",
            "00:11:22:33:44:55",
            "192.0.2.10",
            "Legacy voltage",
            "Legacy fan",
            "Legacy inlet",
            "Accelerator",
            "1234",
            "Disk A",
            "SN1",
            "Controller1",
            "Blade temp",
            "Blade speed",
            "Blade voltage",
        ):
            with self.subTest(line=line):
                self.assertIn(line, output)
        self.assertIn("Reading(Celsius): 36", output)
        self.assertIn("Reading(RPM): 3000", output)
        self.assertRegex(output, r"(?m)^\s+UC:\s+80$")

    def test_failed_section_is_reported_without_discarding_other_sections(
        self,
    ):
        client = FixtureRedfish(
            {
                ROOT
                + "/": {
                    "Systems": ref("/Systems"),
                    "Managers": ref("/Managers"),
                    "Chassis": ref("/Chassis"),
                },
                ROOT
                + "/Systems": {
                    "Members": [{"Id": "server", "Processors": ref("/Bad")}]
                },
                ROOT + "/Bad": {"Members": "invalid"},
                ROOT + "/Managers": {"Members": []},
                ROOT + "/Chassis": {"Members": []},
            }
        )
        result = collect_inventory(client)
        self.assertEqual(result["inventory"]["System"][0]["Id"], "server")
        self.assertIsNone(result["inventory"]["Processor"])
        self.assertIn("Processor", result["unavailable"])
        self.assertIn("System server Processor", result["diagnostics"])
        self.assertIn(
            "Information Not Available", render_inventory(result["inventory"])
        )

    def test_chassis_pcie_fallback_when_system_has_no_devices(self):
        client = FixtureRedfish(
            {
                ROOT
                + "/": {
                    "Systems": [{"Id": "server"}],
                    "Managers": [],
                    "Chassis": [
                        {
                            "Id": "rack",
                            "PCIeDevices": [
                                {
                                    "Id": "NIC",
                                    "Name": "Chassis NIC",
                                    "PCIeFunctions": [{"Id": "Function0"}],
                                }
                            ],
                        }
                    ],
                }
            }
        )
        result = collect_inventory(client)
        self.assertEqual(
            result["inventory"]["PCIE Device"][0]["chassis"], "rack"
        )
        self.assertEqual(
            result["inventory"]["PCIE Function"][0]["device"], "NIC"
        )
        self.assertIn("Chassis NIC", render_inventory(result["inventory"]))

    def test_direct_pcie_functions_win_and_empty_sections_are_available(
        self,
    ):
        client = FixtureRedfish(
            {
                ROOT
                + "/": {
                    "Systems": [
                        {
                            "Id": "server",
                            "PCIeDevices": [
                                {
                                    "Id": "NIC",
                                    "PCIeFunctions": [{"Id": "nested"}],
                                }
                            ],
                            "PCIeFunctions": [
                                {"Id": "direct", "Name": "Direct function"}
                            ],
                        },
                        {
                            "Id": "empty-server",
                            "PCIeDevices": [],
                            "Storage": [],
                        },
                    ],
                    "Managers": [],
                    "Chassis": [],
                }
            }
        )
        result = collect_inventory(client)
        functions = result["inventory"]["PCIE Function"]
        self.assertEqual(
            functions[0]["items"],
            [{"Id": "direct", "Name": "Direct function"}],
        )
        self.assertEqual(functions[1], {"system": "empty-server", "items": []})
        self.assertEqual(
            result["inventory"]["Storage"],
            [{"system": "empty-server", "items": []}],
        )
        self.assertNotIn("PCIE Function", result["unavailable"])
        self.assertNotIn("Storage", result["unavailable"])
        output = render_inventory(result["inventory"])
        self.assertIn("Direct function", output)
        self.assertNotIn("nested", output)

    def test_bad_direct_pcie_and_modern_power_keep_legacy_sensor_fallbacks(
        self,
    ):
        client = FixtureRedfish(
            {
                ROOT
                + "/": {
                    "Systems": [
                        {
                            "Id": "server",
                            "PCIeDevices": [
                                {
                                    "Id": "NIC",
                                    "PCIeFunctions": [
                                        {"Id": "fallback", "Name": "NIC port"}
                                    ],
                                }
                            ],
                            "PCIeFunctions": ref("/BrokenFunctions"),
                        }
                    ],
                    "Managers": [],
                    "Chassis": [
                        {
                            "Id": "rack",
                            "Power": ref("/LegacyPower"),
                            "PowerSubsystem": ref("/BrokenPower"),
                            "Sensors": [
                                {
                                    "Name": "Inlet",
                                    "ReadingType": "Temperature",
                                    "ReadingUnits": "Cel",
                                    "Reading": 24,
                                }
                            ],
                        }
                    ],
                },
                ROOT + "/BrokenFunctions": {"Members": "not a list"},
                ROOT
                + "/LegacyPower": {"Voltages": [{"Name": "Supply voltage"}]},
                ROOT + "/BrokenPower": {"Members": "not a list"},
            }
        )
        result = collect_inventory(client)
        self.assertEqual(
            result["diagnostics"]["System server PCIE Function"],
            "Invalid or oversized Redfish collection",
        )
        self.assertEqual(
            result["diagnostics"]["Chassis rack PowerSubsystem"],
            "Invalid or oversized Redfish collection",
        )
        self.assertEqual(
            result["diagnostics"]["Chassis rack Thermal"],
            "No Redfish link exposed",
        )
        self.assertNotIn("PCIE Function", result["unavailable"])
        self.assertNotIn("Power", result["unavailable"])
        self.assertNotIn("Thermal", result["unavailable"])
        output = render_inventory(result["inventory"])
        self.assertIn("NIC port", output)
        self.assertIn("Supply voltage", output)
        self.assertIn("Inlet", output)
        self.assertIn("Reading(Celsius): 24", output)

    def test_render_prefers_legacy_readings_for_same_chassis(self):
        output = render_inventory(
            {
                "System": [{"Name": "Server\nwith control"}],
                "Power": [
                    {
                        "chassis": "rack",
                        "items": [{"Voltages": [{"Name": "Legacy voltage"}]}],
                    },
                    {
                        "chassis": "rack",
                        "sensors": [
                            {
                                "Name": "Redundant voltage",
                                "ReadingType": "Voltage",
                            }
                        ],
                    },
                ],
                "Thermal": [
                    {
                        "chassis": "rack",
                        "items": [
                            {
                                "Fans": [
                                    {"Name": "Rack fan", "ReadingRPM": 2000}
                                ],
                                "Temperatures": [
                                    {
                                        "Name": "Rack inlet",
                                        "ReadingCelsius": 22,
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "chassis": "rack",
                        "sensors": [
                            {
                                "Name": "Redundant inlet",
                                "ReadingType": "Temperature",
                                "ReadingUnits": "Cel",
                                "Reading": 23,
                            }
                        ],
                    },
                    {
                        "chassis": "blade",
                        "sensors": [
                            {
                                "Name": "Blade inlet",
                                "ReadingType": "Temperature",
                                "ReadingUnits": "Cel",
                                "Reading": 31,
                            }
                        ],
                    },
                ],
            }
        )
        self.assertIn("Server with control", output)
        self.assertIn("Legacy voltage", output)
        self.assertIn("Rack fan", output)
        self.assertIn("Rack inlet", output)
        self.assertIn("Blade inlet", output)
        self.assertNotIn("Redundant voltage", output)
        self.assertNotIn("Redundant inlet", output)
        self.assertIn("Information Not Available", output)
