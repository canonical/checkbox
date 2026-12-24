# Copyright 2023 Canonical Ltd.
# Written by:
#   Hanhsuan Lee <hanhsuan.lee@canonical.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# There are some issue with assertLog for python version lower than 3.10,
# https://github.com/python/cpython/commit/6fdfcec5b11f44f27aae3d53ddeb004150ae1f61
# Therefore, please don't add new test cases of assertLog.

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch
from pathlib import Path
import json
import typing as t

sys.modules["gi"] = MagicMock()
sys.modules["gi.repository"] = MagicMock()

# must mock gi and gi.repository before importing
from checkbox_support.scripts.pipewire_utils import (  # noqa: E402
    PipewireTest,
    PipewireTestError,
)

TEST_DATA_DIR = Path(__file__).parent / "test_data"


class GetPwTypeTests(unittest.TestCase):
    def test_succ(self):
        pt = PipewireTest()

        # return Output
        self.assertEqual("Output", pt._get_pw_type("sinks"))
        self.assertEqual("Output", pt._get_pw_type("Sinks"))
        self.assertEqual("Output", pt._get_pw_type("Sink"))

        # return Input
        self.assertEqual("Input", pt._get_pw_type("sources"))
        self.assertEqual("Input", pt._get_pw_type("Sources"))
        self.assertEqual("Input", pt._get_pw_type("Source"))

        # return UNKNOWN CLASS
        self.assertEqual("UNKNOWN CLASS", pt._get_pw_type("xxxx"))


class GeneratePwMediaClassTests(unittest.TestCase):
    def test_succ(self):
        pt = PipewireTest()

        # return Audio/Sink
        self.assertEqual(
            "Audio/Sink", pt.generate_pw_media_class("audio", "sink")
        )
        self.assertEqual(
            "Audio/Sink", pt.generate_pw_media_class("audio", "Sink")
        )
        self.assertEqual(
            "Audio/Sink", pt.generate_pw_media_class("Audio", "sink")
        )
        self.assertEqual(
            "Audio/Sink", pt.generate_pw_media_class("Audio", "Sink")
        )
        self.assertEqual(
            "Audio/Sink", pt.generate_pw_media_class("Audio", "Sinks")
        )

        # return Audio/Source
        self.assertEqual(
            "Audio/Source", pt.generate_pw_media_class("audio", "source")
        )
        self.assertEqual(
            "Audio/Source", pt.generate_pw_media_class("audio", "Source")
        )
        self.assertEqual(
            "Audio/Source", pt.generate_pw_media_class("Audio", "source")
        )
        self.assertEqual(
            "Audio/Source", pt.generate_pw_media_class("Audio", "Source")
        )
        self.assertEqual(
            "Audio/Source", pt.generate_pw_media_class("Audio", "Sources")
        )

        # return Video/Sink
        self.assertEqual(
            "Video/Sink", pt.generate_pw_media_class("video", "sink")
        )
        self.assertEqual(
            "Video/Sink", pt.generate_pw_media_class("video", "Sink")
        )
        self.assertEqual(
            "Video/Sink", pt.generate_pw_media_class("Video", "sink")
        )
        self.assertEqual(
            "Video/Sink", pt.generate_pw_media_class("Video", "Sink")
        )
        self.assertEqual(
            "Video/Sink", pt.generate_pw_media_class("Video", "Sinks")
        )

        # return Video/Source
        self.assertEqual(
            "Video/Source", pt.generate_pw_media_class("video", "source")
        )
        self.assertEqual(
            "Video/Source", pt.generate_pw_media_class("video", "Source")
        )
        self.assertEqual(
            "Video/Source", pt.generate_pw_media_class("Video", "source")
        )
        self.assertEqual(
            "Video/Source", pt.generate_pw_media_class("Video", "Source")
        )
        self.assertEqual(
            "Video/Source", pt.generate_pw_media_class("Video", "Sources")
        )

    def test_fail(self):
        pt = PipewireTest()

        # return UNKNOWN TYPE
        wrong_type1 = "videog"
        wrong_type2 = "xxxx"
        self.assertEqual(
            "UNKNOWN TYPE", pt.generate_pw_media_class(wrong_type1, "source")
        )
        self.assertEqual(
            "UNKNOWN TYPE", pt.generate_pw_media_class(wrong_type2, "sources")
        )

        # example code for testing log output in python 3.10 and above
        # with self.assertLogs("root", level="INFO") as cm:
        #     wrong_type1 = "videog"
        #     wrong_type2 = "xxxx"
        #     self.assertEqual("UNKNOWN TYPE",
        #                      pt.generate_pw_media_class(wrong_type1,
        #                                                 "source"))
        #     self.assertEqual("UNKNOWN TYPE",
        #                      pt.generate_pw_media_class(wrong_type2,
        #                                                 "sources"))
        #     # check log output
        #     self.assertEqual(cm.output,
        #                      ["INFO:root:Media type:[{}] is unknown"
        #                       .format(wrong_type1),
        #                       "INFO:root:Media type:[{}] is unknown"
        #                       .format(wrong_type2)])

        # return UNKNOWN CLASS
        wrong_class1 = "sourceg"
        wrong_class2 = "sinkf"
        self.assertEqual(
            "UNKNOWN CLASS", pt.generate_pw_media_class("video", wrong_class1)
        )
        self.assertEqual(
            "UNKNOWN CLASS", pt.generate_pw_media_class("video", wrong_class2)
        )


class DetectDeviceTests(unittest.TestCase):
    # Correct Node
    sink_audio_node = """
                       [{
                        "id": 29,
                        "type": "PipeWire:Interface:Node",
                        "version": 3,
                        "permissions": [ "r", "w", "x", "m" ],
                        "info": {
                          "max-input-ports": 0,
                          "max-output-ports": 0,
                          "change-mask": [ "input-ports",
                                           "output-ports",
                                           "state", "props",
                                           "params" ],
                          "n-input-ports": 0,
                          "n-output-ports": 0,
                          "state": "suspended",
                          "error": null,
                          "props": {
                            "media.class": "Audio/Sink",
                            "factory.name": "support.node.driver",
                            "node.name": "Freewheel-Driver",
                            "priority.driver": 19000,
                            "node.group": "pipewire.freewheel",
                            "node.freewheel": true,
                            "factory.id": 10,
                            "clock.quantum-limit": 8192,
                            "node.driver": true,
                            "object.id": 29,
                            "object.serial": 29
                          },
                          "params": {
                          }
                        }
                      }]"""

    source_audio_node = """
                         [{
                           "id": 30,
                           "type": "PipeWire:Interface:Node",
                           "version": 3,
                           "permissions": [ "r", "w", "x", "m" ],
                           "info": {
                             "max-input-ports": 0,
                             "max-output-ports": 0,
                             "change-mask": [ "input-ports",
                                              "output-ports",
                                              "state", "props",
                                              "params" ],
                             "n-input-ports": 0,
                             "n-output-ports": 0,
                             "state": "suspended",
                             "error": null,
                             "props": {
                               "media.class": "Audio/Source",
                               "factory.name": "support.node.driver",
                               "node.name": "Freewheel-Driver",
                               "priority.driver": 19000,
                               "node.group": "pipewire.freewheel",
                               "node.freewheel": true,
                               "factory.id": 10,
                               "clock.quantum-limit": 8192,
                               "node.driver": true,
                               "object.id": 29,
                               "object.serial": 29
                             },
                             "params": {
                             }
                           }
                         }]"""

    @patch("subprocess.check_output")
    def test_succ(self, mock_checkout):
        pt = PipewireTest()

        # detect audio sink succ
        mock_checkout.return_value = self.sink_audio_node
        self.assertEqual(
            PipewireTestError.NO_ERROR, pt.detect_device("audio", "sink")
        )

        # detect audio source succ
        mock_checkout.return_value = self.source_audio_node
        self.assertEqual(
            PipewireTestError.NO_ERROR, pt.detect_device("audio", "source")
        )

    @patch("subprocess.check_output")
    def test_fail(self, mock_checkout):
        pt = PipewireTest()

        # detect audio sink fail
        mock_checkout.return_value = self.source_audio_node
        self.assertEqual(
            PipewireTestError.NOT_DETECTED, pt.detect_device("audio", "sink")
        )

        # detect audio source fail
        mock_checkout.return_value = self.sink_audio_node
        self.assertEqual(
            PipewireTestError.NOT_DETECTED, pt.detect_device("audio", "source")
        )

        # wrong media class
        mock_checkout.return_value = self.sink_audio_node
        self.assertEqual(
            PipewireTestError.NOT_DETECTED, pt.detect_device("xxx", "ooo")
        )


class SelectDeviceTests(unittest.TestCase):
    # Correct Node
    sink_audio_node = """
                       [{
                        "id": 29,
                        "type": "PipeWire:Interface:Node",
                        "version": 3,
                        "permissions": [ "r", "w", "x", "m" ],
                        "info": {
                          "max-input-ports": 0,
                          "max-output-ports": 0,
                          "change-mask": [ "input-ports",
                                           "output-ports",
                                           "state", "props",
                                           "params" ],
                          "n-input-ports": 0,
                          "n-output-ports": 0,
                          "state": "suspended",
                          "error": null,
                          "props": {
                            "media.class": "Audio/Sink",
                            "factory.name": "support.node.driver",
                            "node.name": "demo-hdmi",
                            "node.description": "unit test",
                            "priority.driver": 19000,
                            "node.group": "pipewire.freewheel",
                            "node.freewheel": true,
                            "factory.id": 10,
                            "clock.quantum-limit": 8192,
                            "node.driver": true,
                            "object.id": 29,
                            "object.serial": 29
                          },
                          "params": {
                          }
                        }
                      }]"""

    @patch("subprocess.check_output")
    def test_wrong_pw_dump(self, mock_checkout):
        pt = PipewireTest()

        mock_checkout.return_value = "xxxx"
        self.assertEqual(
            PipewireTestError.NO_AVAILABLE_PORT,
            pt.select_device("video", "sink", "hdmi"),
        )

    @patch("subprocess.check_output")
    def test_no_available_node(self, mock_checkout):
        pt = PipewireTest()

        # parameters error
        self.assertEqual(
            PipewireTestError.NO_AVAILABLE_PORT,
            pt.select_device("xxx", "sink", "hdmi"),
        )
        self.assertEqual(
            PipewireTestError.NO_AVAILABLE_PORT,
            pt.select_device("video", "xxx", "hdmi"),
        )

        mock_checkout.return_value = self.sink_audio_node
        self.assertEqual(
            PipewireTestError.NO_AVAILABLE_PORT,
            pt.select_device("video", "sink", "hdmi"),
        )

    @patch("builtins.input")
    @patch("subprocess.check_output")
    def test_succ(self, mock_checkout, mock_input):
        mock_checkout.return_value = self.sink_audio_node
        mock_input.side_effect = ["t", 29]
        pt = PipewireTest()
        self.assertEqual(
            PipewireTestError.NO_ERROR,
            pt.select_device("audio", "sink", "hdmi"),
        )

    @patch("builtins.input")
    @patch("subprocess.check_output")
    def test_exit(self, mock_checkout, mock_input):
        mock_checkout.return_value = self.sink_audio_node
        mock_input.side_effect = ["t", "-1"]
        pt = PipewireTest()
        self.assertEqual(
            PipewireTestError.NO_ERROR,
            pt.select_device("audio", "sink", "hdmi"),
        )


class GstPipeLineTests(unittest.TestCase):
    # Correct Device
    device = """
              [{
               "id": 29,
               "type": "PipeWire:Interface:Device",
               "version": 3,
               "permissions": [ "r", "w", "x", "m" ],
               "info": {
                 "max-input-ports": 0,
                 "max-output-ports": 0,
                 "change-mask": [ "input-ports",
                                  "output-ports",
                                  "state", "props",
                                  "params" ],
                 "n-input-ports": 0,
                 "n-output-ports": 0,
                 "state": "suspended",
                 "error": null,
                 "props": {
                   "media.class": "Audio/Device",
                   "factory.name": "support.node.driver",
                   "node.name": "Freewheel-Driver",
                   "node.description": "unit test",
                   "priority.driver": 19000,
                   "node.group": "pipewire.freewheel",
                   "node.freewheel": true,
                   "factory.id": 10,
                   "clock.quantum-limit": 8192,
                   "node.driver": true,
                   "object.id": 29,
                   "object.serial": 29
                 },
                 "params": {
                     "EnumRoute": [{
                         "name": "hdmi_demo_output",
                         "available": "yes",
                         "description": "hdmi demo output",
                         "direction": "Output"
                     }]
                 }
               }
              }]"""

    @patch("subprocess.check_output")
    def test_wrong_gst_pipeline_device(self, mock_checkout):
        pt = PipewireTest()

        mock_checkout.return_value = self.device
        self.assertEqual(
            PipewireTestError.NO_SPECIFIC_DEVICE,
            pt.gst_pipeline("pipe", 10, "qoo"),
        )

    @patch("time.sleep")
    @patch("subprocess.check_output")
    def test_gst_pipeline(self, mock_checkout, _):
        pt = PipewireTest()

        mock_checkout.return_value = self.device
        self.assertEqual(
            PipewireTestError.NO_ERROR,
            pt.gst_pipeline(
                "audiotestsrc wave=sine freq=512"
                " ! audioconvert ! audioresample"
                " ! autoaudiosink",
                2,
                "hdmi",
            ),
        )


class MonitorActivePortTests(unittest.TestCase):
    # Correct Device
    before_device = """
                     [{
                       "id": 29,
                       "type": "PipeWire:Interface:Device",
                       "version": 3,
                       "permissions": [ "r", "w", "x", "m" ],
                       "info": {
                         "max-input-ports": 0,
                         "max-output-ports": 0,
                         "change-mask": [ "input-ports",
                                          "output-ports",
                                          "state", "props",
                                          "params" ],
                         "n-input-ports": 0,
                         "n-output-ports": 0,
                         "state": "suspended",
                         "error": null,
                         "props": {
                           "media.class": "Audio/Device",
                           "factory.name": "support.node.driver",
                           "node.name": "Freewheel-Driver",
                           "node.description": "unit test",
                           "priority.driver": 19000,
                           "node.group": "pipewire.freewheel",
                           "node.freewheel": true,
                           "factory.id": 10,
                           "clock.quantum-limit": 8192,
                           "node.driver": true,
                           "object.id": 29,
                           "object.serial": 29
                         },
                         "params": {
                             "EnumRoute": [{
                                 "name": "hdmi_demo_output",
                                 "available": "yes",
                                 "direction": "Output",
                                 "description": "hdmi demo output"
                             }]
                         }
                       }
                      }]"""

    # Correct Device
    after_device = """
                    [{
                      "id": 29,
                      "type": "PipeWire:Interface:Device",
                      "version": 3,
                      "permissions": [ "r", "w", "x", "m" ],
                      "info": {
                        "max-input-ports": 0,
                        "max-output-ports": 0,
                        "change-mask": [ "input-ports",
                                         "output-ports",
                                         "state", "props",
                                         "params" ],
                        "n-input-ports": 0,
                        "n-output-ports": 0,
                        "state": "suspended",
                        "error": null,
                        "props": {
                          "media.class": "Audio/Device",
                          "factory.name": "support.node.driver",
                          "node.name": "Freewheel-Driver",
                          "node.description": "unit test",
                          "priority.driver": 19000,
                          "node.group": "pipewire.freewheel",
                          "node.freewheel": true,
                          "factory.id": 10,
                          "clock.quantum-limit": 8192,
                          "node.driver": true,
                          "object.id": 29,
                          "object.serial": 29
                        },
                        "params": {
                            "EnumRoute": [{
                                "name": "hdmi_after_output",
                                "available": "yes",
                                "direction": "Output",
                                "description": "hdmi after output"
                            }]
                        }
                      }
                     }]"""

    @patch("time.sleep")
    @patch("subprocess.check_output")
    def test_couldnt_detect_change(self, mock_checkout, _):
        pt = PipewireTest()

        mock_checkout.return_value = self.before_device
        self.assertEqual(
            PipewireTestError.NO_CHANGE_DETECTED,
            pt.monitor_active_port_change(2, "sinks"),
        )

    @patch("subprocess.check_output")
    def test_could_detect_change(self, mock_checkout):
        pt = PipewireTest()

        mock_checkout.side_effect = [self.before_device, self.after_device]
        self.assertEqual(
            PipewireTestError.NO_ERROR,
            pt.monitor_active_port_change(2, "sinks"),
        )


class GoThroughPortTests(unittest.TestCase):
    # Correct Device
    device = """[{
                 "id": 29,
                 "type": "PipeWire:Interface:Device",
                 "version": 3,
                 "permissions": [ "r", "w", "x", "m" ],
                 "info": {
                   "max-input-ports": 0,
                   "max-output-ports": 0,
                   "change-mask": [ "input-ports",
                                    "output-ports",
                                    "state", "props",
                                    "params" ],
                   "n-input-ports": 0,
                   "n-output-ports": 0,
                   "state": "suspended",
                   "error": null,
                   "props": {
                     "media.class": "Audio/Device",
                     "factory.name": "support.node.driver",
                     "node.name": "Freewheel-Driver",
                     "node.description": "unit test",
                     "priority.driver": 19000,
                     "node.group": "pipewire.freewheel",
                     "node.freewheel": true,
                     "factory.id": 10,
                     "clock.quantum-limit": 8192,
                     "node.driver": true,
                     "object.id": 29,
                     "object.serial": 29
                   },
                   "params": {
                       "EnumRoute": [{
                           "name": "hdmi_demo_output",
                           "available": "yes",
                           "direction": "Output",
                           "description": "hdmi demo output"
                       }]
                   }
                 }
                }]"""

    @patch("builtins.input")
    @patch("subprocess.check_output")
    def test_though(self, mock_checkout, mock_input):
        pt = PipewireTest()

        mock_checkout.return_value = self.device
        mock_input.side_effect = ["yes", "yes"]
        self.assertEqual(None, pt.go_through_ports("echo test", "sinks"))


class IterAudioSinksTests(unittest.TestCase):
    def _fake_sp_check_output(self, *args, **_) -> str:
        if args[0] == "pw-dump Device":
            with (TEST_DATA_DIR / "pw_dump_device_happy_path.txt").open() as f:
                return f.read()
        elif args[0] == "pw-dump Node":
            with (TEST_DATA_DIR / "pw_dump_node_happy_path.txt").open() as f:
                return f.read()
        else:
            raise RuntimeError("Unexpected use of this mock")

    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_happy_path(
        self,
        mock_run: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output

        input_seq = ("0", "0", "1", "2", "1", "q")
        mock_input.side_effect = input_seq
        mock_check_call.return_value = 0  # only used by wpctl set-default

        # actual cmd here doesn't matter, it just needs to be called
        cmd = shlex.split("speaker-test -c 2 -l 1 -t wav")
        pt.iter_audio_sinks(cmd)
        mock_run.assert_has_calls(
            [
                call(cmd, timeout=60, check=True),
            ]
            * (len(input_seq) - 2)  # remove the q and invalid '2'
        )

    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_pressing_q_too_early(
        self,
        _: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output

        # the test data has 2 devices
        # quitting after just 1 should return non-zero
        input_seq = ("0", "q")
        mock_input.side_effect = input_seq
        mock_check_call.return_value = 0  # only used by wpctl set-default

        with self.assertRaises(SystemExit) as cm:
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        self.assertEqual(
            cm.exception.args[0],
            "[ ERR ] Only 1 audio sinks were tested, but expected 2",
        )

    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_no_device(
        self,
        _: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pw_dump_node_dummy = """
[
  {
    "id": 28,
    "type": "PipeWire:Interface:Node",
    "version": 3,
    "permissions": [ "r", "w", "x", "m" ],
    "info": {
      "max-input-ports": 0,
      "max-output-ports": 0,
      "change-mask": [ "input-ports", "output-ports", 
      "state", "props", "params" ],
      "n-input-ports": 0,
      "n-output-ports": 0,
      "state": "suspended",
      "error": null,
      "props": {
        "factory.name": "support.node.driver",
        "node.name": "Dummy-Driver",
        "node.group": "pipewire.dummy",
        "priority.driver": 20000,
        "factory.id": 10,
        "clock.quantum-limit": 8192,
        "node.driver": true,
        "object.id": 28,
        "object.serial": 28
      },
      "params": {
      }
    }
  },
  {
    "id": 29,
    "type": "PipeWire:Interface:Node",
    "version": 3,
    "permissions": [ "r", "w", "x", "m" ],
    "info": {
      "max-input-ports": 0,
      "max-output-ports": 0,
      "change-mask": [ "input-ports", "output-ports", 
      "state", "props", "params" ],
      "n-input-ports": 0,
      "n-output-ports": 0,
      "state": "suspended",
      "error": null,
      "props": {
        "factory.name": "support.node.driver",
        "node.name": "Freewheel-Driver",
        "priority.driver": 19000,
        "node.group": "pipewire.freewheel",
        "node.freewheel": true,
        "factory.id": 10,
        "clock.quantum-limit": 8192,
        "node.driver": true,
        "object.id": 29,
        "object.serial": 29
      },
      "params": {
      }
    }
  }
]
        """

        def fake_sp_check_output(*args, **_) -> str:
            if args[0] == "pw-dump Device":
                return ""
            elif args[0] == "pw-dump Node":
                return pw_dump_node_dummy
            else:
                raise RuntimeError("Unexpected use of this mock")

        pt = PipewireTest()
        mock_check_output.side_effect = fake_sp_check_output

        input_seq = ("0", "q")
        mock_input.side_effect = input_seq
        mock_check_call.return_value = 0
        with self.assertRaises(SystemExit) as cm:
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        self.assertEqual(
            cm.exception.args[0], "No audio sinks are available for this test"
        )

    @patch("checkbox_support.scripts.pipewire_utils.print")
    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_no_matching_device(
        self,
        _: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
        mock_print: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output

        # the test data has 2 devices
        # quitting after just 1 should return non-zero
        input_seq = ("0", "1", "q")
        mock_input.side_effect = input_seq
        mock_check_call.return_value = 0

        original = pt._get_pw_dump

        def fake_pw_dump_rv(p_type: 't.Literal["Device", "Node"]'):
            if p_type == "Device":
                return []
            else:
                return original(p_type)

        pt._get_pw_dump = fake_pw_dump_rv
        with self.assertRaises(SystemExit) as cm:
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        self.assertEqual(
            cm.exception.args[0], "No audio sinks are available for this test"
        )

        count = 0
        for mock_call in mock_print.call_args_list:
            # mock_call[0] is args
            # mock_call[1] is kwargs
            if (
                mock_call[0][0] == "Could not find device"
                and mock_call[1]["file"] == sys.stderr
            ):
                count += 1
        self.assertNotEqual(count, 0)

    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    def test_enum_route_not_a_list(
        self,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output
        mock_check_call.return_value = 0

        original = pt._get_pw_dump

        def fake_pw_dump_rv(p_type: 't.Literal["Device", "Node"]'):
            result = original(p_type)
            if p_type == "Device":
                for dev in result:
                    if dev["info"]["params"].get("EnumRoute") is not None:
                        dev["info"]["params"]["EnumRoute"] = None
                        break
            return result

        pt._get_pw_dump = fake_pw_dump_rv
        with self.assertRaises(TypeError):
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

    @patch("checkbox_support.scripts.pipewire_utils.print")
    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_non_output_route_is_skipped(
        self,
        _: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
        mock_print: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output
        mock_check_call.return_value = 0

        original = pt._get_pw_dump

        def fake_pw_dump_rv(p_type: 't.Literal["Device", "Node"]'):
            result = original(p_type)
            if p_type == "Device":
                for dev in result:
                    if dev["id"] == 44:
                        for route in dev["info"]["params"]["EnumRoute"]:
                            if route["devices"] == [1]:
                                route["direction"] = "Input"
                                break
                        break
            return result

        pt._get_pw_dump = fake_pw_dump_rv
        mock_input.side_effect = ("q",)
        with self.assertRaises(SystemExit):
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        skip_calls = [
            c
            for c in mock_print.call_args_list
            if len(c[0]) >= 2 and c[0][1] == "because it's not a sink"
        ]
        self.assertNotEqual(len(skip_calls), 0)

    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_empty_input_triggers_rediscovery(
        self,
        mock_run: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output
        mock_check_call.return_value = 0

        mock_input.side_effect = ("", "q")
        with self.assertRaises(SystemExit):
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        mock_run.assert_not_called()

    @patch("builtins.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_negative_index_is_rejected(
        self,
        mock_run: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output
        mock_check_call.return_value = 0

        mock_input.side_effect = ("-1", "q")
        with self.assertRaises(SystemExit):
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))

        mock_run.assert_not_called()

    @patch("checkbox_support.scripts.pipewire_utils.input")
    @patch("subprocess.check_call")
    @patch("subprocess.check_output")
    @patch("subprocess.run")
    def test_speaker_test_cmd_crash_handlers(
        self,
        mock_run: MagicMock,
        mock_check_output: MagicMock,
        mock_check_call: MagicMock,
        mock_input: MagicMock,
    ):
        pt = PipewireTest()

        mock_check_output.side_effect = self._fake_sp_check_output
        mock_check_call.return_value = 0

        mock_run.side_effect = subprocess.TimeoutExpired(
            ["slow-cmd"], 60, "", "too slow"
        )
        mock_input.side_effect = ("0", "1", "q")
        with self.assertRaises(SystemExit) as cm:
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))
        self.assertEqual(
            cm.exception.args[0],
            "[ ERR ] Some of the speakers failed the test",
        )

        mock_run.side_effect = subprocess.CalledProcessError(
            1, ["bad-cmd"], "", "crashed"
        )
        mock_input.side_effect = ("0", "1", "q")
        with self.assertRaises(SystemExit) as cm:
            pt.iter_audio_sinks(shlex.split("speaker-test -c 2 -l 1 -t wav"))
        self.assertEqual(
            cm.exception.args[0],
            "[ ERR ] Some of the speakers failed the test",
        )


class ShowDefaultDeviceTests(unittest.TestCase):
    def test_device_type_error(self):
        pt = PipewireTest()

        with self.assertRaises(ValueError):
            pt.show_default_device("XXX")

    @patch("subprocess.check_output")
    def test_video_sink_not_call(self, mock_check):
        pt = PipewireTest()

        mock_check.side_effect = [
            "node.description=xxx",
            "node.description=ooo",
        ]
        pt.show_default_device("VIDEO")
        mock_check.assert_called_with(
            ["wpctl", "inspect", "@DEFAULT_VIDEO_SOURCE@"],
            universal_newlines=True,
        )

    @patch("subprocess.check_output")
    def test_audio(self, mock_check):
        pt = PipewireTest()

        mock_check.side_effect = [
            "node.description=xxx",
            "node.description=ooo",
        ]
        pt.show_default_device("AUDIO")
        mock_check.assert_called_with(
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            universal_newlines=True,
        )


class SortWpctlStatusTests(unittest.TestCase):
    status = """
PipeWire 'pipewire-0' [0.3.79, u@u-Precision-5550, cookie:2611513056]
 └─ Clients:
      31. pipewire                        [0.3.79, u@u-Precision-5550, pid:135]
      33. WirePlumber                     [0.3.79, u@u-Precision-5550, pid:135]
      34. WirePlumber [export]            [0.3.79, u@u-Precision-5550, pid:135]
      48. GNOME Volume Control Media Keys [0.3.79, u@u-Precision-5550, pid:222]
      49. gnome-shell                     [0.3.79, u@u-Precision-5550, pid:197]
      50. GNOME Shell Volume Control      [0.3.79, u@u-Precision-5550, pid:197]
      51. xdg-desktop-portal              [0.3.79, u@u-Precision-5550, pid:215]
      52. Terminal                        [0.3.79, u@u-Precision-5550, pid:282]
      53. Mutter                          [0.3.79, u@u-Precision-5550, pid:197]
      67. wpctl                           [0.3.79, u@u-Precision-5550, pid:159]

Audio
 ├─ Devices:
 │      40. Built-in Audio                      [alsa]
 │      54. G435 Bluetooth Gaming Headset       [bluez5]
 │
 ├─ Sinks:
 │  *   59. G435 Bluetooth Gaming Headset       [vol: 0.62]
 │      62. Built-in Audio Analog Stereo        [vol: 0.50]
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │  *   47. Built-in Audio Analog Stereo        [vol: 0.10]
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Video
 ├─ Devices:
 │
 ├─ Sinks:
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Settings
 └─ Default Configured Node Names:
         0. Audio/Sink    Headphone_Jack_SA1023_2206153136-00.iec958-stereo
         1. Audio/Source  Headphone_Jack_SA1023_2206153136-00.mono-fallback.2
"""

    status_sorted = """
PipeWire 'pipewire-0' [0.3.79, u@u-Precision-5550, cookie:2611513056]
 └─ Clients:

     GNOME Shell Volume Control      [0.3.79, u@u-Precision-5550
     GNOME Volume Control Media Keys [0.3.79, u@u-Precision-5550
     Mutter                          [0.3.79, u@u-Precision-5550
     Terminal                        [0.3.79, u@u-Precision-5550
     WirePlumber                     [0.3.79, u@u-Precision-5550
     WirePlumber [export]            [0.3.79, u@u-Precision-5550
     gnome-shell                     [0.3.79, u@u-Precision-5550
     pipewire                        [0.3.79, u@u-Precision-5550
     wpctl                           [0.3.79, u@u-Precision-5550
     xdg-desktop-portal              [0.3.79, u@u-Precision-5550
Audio
 ├─ Devices:
 │
 │     Built-in Audio                      [alsa]
 │     G435 Bluetooth Gaming Headset       [bluez5]
 ├─ Sinks:
 │
 │     Built-in Audio Analog Stereo        [vol: 0.50]
 │  *  G435 Bluetooth Gaming Headset       [vol: 0.62]
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 │  *  Built-in Audio Analog Stereo        [vol: 0.10]
 ├─ Source endpoints:
 │
 └─ Streams:

Video
 ├─ Devices:
 │
 ├─ Sinks:
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Settings
 └─ Default Configured Node Names:
        Audio/Sink    Headphone_Jack_SA1023_2206153136-00.iec958-stereo
        Audio/Source  Headphone_Jack_SA1023_2206153136-00.mono-fallback.2
"""

    def test_sort(self):
        pt = PipewireTest()
        rv = pt._sort_wpctl_status(self.status.splitlines())
        self.assertEqual(rv, self.status_sorted.splitlines())


class CompareWpctlStatusTests(unittest.TestCase):
    status_sorted = """
PipeWire 'pipewire-0' [0.3.79, u@u-Precision-5550, cookie:2611513056]
 └─ Clients:

     GNOME Shell Volume Control      [0.3.79, u@u-Precision-5550]
     GNOME Volume Control Media Keys [0.3.79, u@u-Precision-5550]
     Mutter                          [0.3.79, u@u-Precision-5550]
     Terminal                        [0.3.79, u@u-Precision-5550]
     WirePlumber                     [0.3.79, u@u-Precision-5550]
     WirePlumber [export]            [0.3.79, u@u-Precision-5550]
     gnome-shell                     [0.3.79, u@u-Precision-5550]
     pipewire                        [0.3.79, u@u-Precision-5550]
     wpctl                           [0.3.79, u@u-Precision-5550]
     xdg-desktop-portal              [0.3.79, u@u-Precision-5550]
Audio
 ├─ Devices:
 │
 │     Built-in Audio                      [alsa]
 │     G435 Bluetooth Gaming Headset       [bluez5]
 ├─ Sinks:
 │
 │     Built-in Audio Analog Stereo        [vol: 0.50]
 │  *  G435 Bluetooth Gaming Headset       [vol: 0.62]
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 │  *  Built-in Audio Analog Stereo        [vol: 0.10]
 ├─ Source endpoints:
 │
 └─ Streams:

Video
 ├─ Devices:
 │
 ├─ Sinks:
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Settings
 └─ Default Configured Node Names:
        Audio/Sink    Headphone_Jack_SA1023_2206153136-00.iec958-stereo
        Audio/Source  Headphone_Jack_SA1023_2206153136-00.mono-fallback.2
"""

    status_sorted_not_match = """
PipeWire 'pipewire-0' [0.3.79, u@u-Precision-5550, cookie:2611513056]
 └─ Clients:

     GNOME Shell Volume Control      [0.3.79, u@u-Precision-5550]
     GNOME Volume Control Media Keys [0.3.79, u@u-Precision-5550]
     Mutter                          [0.3.79, u@u-Precision-5550]
     Terminal                        [0.3.79, u@u-Precision-5550]
     WirePlumber                     [0.3.79, u@u-Precision-5550]
     WirePlumber [export]            [0.3.79, u@u-Precision-5550]
     gnome-shell                     [0.3.79, u@u-Precision-5550]
     pipewire                        [0.3.79, u@u-Precision-5550]
     wpctl                           [0.3.79, u@u-Precision-5550]
     zdg-desktop-portal              [0.3.79, u@u-Precision-5550]
Audio
 ├─ Devices:
 │
 │     Built-in Audio                      [alsa]
 │     G435 Bluetooth Gaming Headset       [bluez5]
 ├─ Sinks:
 │
 │     Built-in Audio Analog Stereo        [vol: 0.50]
 │  *  G435 Bluetooth Gaming Headset       [vol: 0.62]
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 │  *  Built-in Audio Analog Stereo        [vol: 0.10]
 ├─ Source endpoints:
 │
 └─ Streams:

Video
 ├─ Devices:
 │
 ├─ Sinks:
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Settings
 └─ Default Configured Node Names:
        Audio/Sink    Headphone_Jack_SA1023_2206153136-00.iec958-stereo
        Audio/Source  Headphone_Jack_SA1023_2206153136-00.mono-fallback.2
"""

    status_sorted_list = status_sorted.splitlines()
    status_sorted_not_match_list = status_sorted_not_match.splitlines()

    @patch("builtins.open", read_data=[])
    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest._sort_wpctl_status"
    )
    def test_match(self, mock_wp_status, mock_open):
        pt = PipewireTest()
        mock_wp_status.side_effect = [
            self.status_sorted_list,
            self.status_sorted_list,
        ]
        rv = pt.compare_wpctl_status("s1", "s2")
        self.assertEqual(rv, None)

    @patch("builtins.open", read_data=[])
    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest._sort_wpctl_status"
    )
    def test_not_match(self, mock_wp_status, mock_open):
        pt = PipewireTest()
        mock_wp_status.side_effect = [
            self.status_sorted_list,
            self.status_sorted_not_match_list,
        ]
        with self.assertRaises(SystemExit):
            pt.compare_wpctl_status("s1", "s2")

    @patch("builtins.open", read_data=[])
    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest._sort_wpctl_status"
    )
    def test_missing_lines(self, mock_wp_status, mock_open):
        pt = PipewireTest()
        sorted_list_1 = [
            "│     HD-Audio Generic HDMI / DisplayPort 1 Output [vol: 1.00]",
            "│     HD-Audio Generic HDMI / DisplayPort 2 Output [vol: 0.74]",
            "│     HD-Audio Generic HDMI / DisplayPort 3 Output [vol: 1.00]",
        ]
        sorted_list_2 = [
            "│     HD-Audio Generic HDMI / DisplayPort 1 Output [vol: 1.00]",
            "│     HD-Audio Generic HDMI / DisplayPort 2 Output [vol: 0.74]",
        ]
        mock_wp_status.side_effect = [sorted_list_1, sorted_list_2]
        with self.assertRaises(SystemExit):
            pt.compare_wpctl_status("s1", "s2")


class CompareWpctlStatusVolatileStateTests(unittest.TestCase):
    """
    The audio_*_suspend jobs compare `wpctl status` taken before and after a
    suspend cycle. Only the audio configuration is meaningful for that
    comparison: the daemon cookie and the list of connected clients change
    whenever a desktop service starts or stops, which has nothing to do with
    the audio hardware.
    """

    status_template = """\
PipeWire 'pipewire-0' [1.0.5, ubuntu@localhost, cookie:{cookie}]
 └─ Clients:
{clients}

Audio
 ├─ Devices:
 │      49. sof-hda-dsp                         [alsa]
 │
 ├─ Sinks:
 │      57. sof-hda-dsp HDMI / DisplayPort 1 Output [vol: 1.00]
 │  *   60. sof-hda-dsp Speaker + Headphones     [vol: {sink_vol}]
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │  *   61. sof-hda-dsp Digital Microphone        [vol: 0.10]
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Video
 ├─ Devices:
 │
 ├─ Sinks:
 │
 ├─ Sink endpoints:
 │
 ├─ Sources:
 │
 ├─ Source endpoints:
 │
 └─ Streams:

Settings
 └─ Default Configured Node Names:
         0. Audio/Sink    alsa_output.pci-0000_00_1f.3-platform-sof_sdw
"""
    base_clients = (
        "        33. WirePlumber                         "
        "[1.0.5, ubuntu@localhost, pid:1203]\n"
        "        34. gnome-shell                         "
        "[1.0.5, ubuntu@localhost, pid:1544]"
    )

    def make_status(self, cookie=1461778604, clients=None, sink_vol="0.50"):
        return self.status_template.format(
            cookie=cookie,
            clients=self.base_clients if clients is None else clients,
            sink_vol=sink_vol,
        )

    def compare(self, status_1, status_2):
        with tempfile.TemporaryDirectory() as tmp:
            path_1 = os.path.join(tmp, "before")
            path_2 = os.path.join(tmp, "after")
            for path, content in ((path_1, status_1), (path_2, status_2)):
                with open(path, "w") as f:
                    f.write(content)
            return PipewireTest().compare_wpctl_status(path_1, path_2)

    def test_identical_status_matches(self):
        self.assertIsNone(self.compare(self.make_status(), self.make_status()))

    def test_cookie_change_is_ignored(self):
        self.assertIsNone(
            self.compare(
                self.make_status(cookie=1461778604),
                self.make_status(cookie=2629832340),
            )
        )

    def test_client_replaced_across_suspend_is_ignored(self):
        # reproduces the failure reported in
        # https://github.com/canonical/checkbox/issues/3159
        before = self.make_status(
            clients=self.base_clients
            + "\n        40. system-crash-notification           "
            "[1.0.5, ubuntu@localhost, pid:2201]"
        )
        after = self.make_status(
            cookie=2629832340,
            clients=self.base_clients
            + "\n        41. update-notifier                     "
            "[1.0.5, ubuntu@localhost, pid:2310]",
        )
        self.assertIsNone(self.compare(before, after))

    def test_client_added_is_ignored(self):
        extra_client = (
            "\n        41. update-notifier                     "
            "[1.0.5, ubuntu@localhost, pid:2310]"
        )
        self.assertIsNone(
            self.compare(
                self.make_status(),
                self.make_status(clients=self.base_clients + extra_client),
            )
        )

    def test_volume_change_is_still_detected(self):
        with self.assertRaises(SystemExit):
            self.compare(
                self.make_status(sink_vol="0.50"),
                self.make_status(sink_vol="0.75"),
            )

    def test_volume_change_is_detected_despite_client_changes(self):
        with self.assertRaises(SystemExit):
            self.compare(
                self.make_status(sink_vol="0.50"),
                self.make_status(
                    cookie=2629832340,
                    clients=self.base_clients.split("\n")[0],
                    sink_vol="0.75",
                ),
            )

    def test_missing_device_is_still_detected(self):
        after = self.make_status().replace(
            " │      49. sof-hda-dsp                         [alsa]\n", ""
        )
        with self.assertRaises(SystemExit):
            self.compare(self.make_status(), after)

    def test_changed_default_node_is_still_detected(self):
        after = self.make_status().replace(
            "alsa_output.pci-0000_00_1f.3-platform-sof_sdw", "auto_null"
        )
        with self.assertRaises(SystemExit):
            self.compare(self.make_status(), after)


class DefaultDeviceIsRealTests(unittest.TestCase):
    @patch("subprocess.check_output")
    def test_happy_path(self, mock_check_output: MagicMock):

        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_happy_path.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                with (TEST_DATA_DIR / "pw_dump_happy_path.txt").open() as f:
                    return f.read()
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        self.assertTrue(PipewireTest().default_device_is_real("audio-sink"))

    @patch("subprocess.check_output")
    def test_dummy_output(self, mock_check_output: MagicMock):

        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_dummy.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                with (TEST_DATA_DIR / "pw_dump_dummy.txt").open() as f:
                    return f.read()
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        self.assertFalse(PipewireTest().default_device_is_real("audio-sink"))

    @patch("subprocess.check_output")
    def test_empty_pw_dump(self, mock_check_output: MagicMock):
        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_dummy.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                return ""
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        with self.assertRaises(SystemExit):
            PipewireTest().default_device_is_real("audio-sink")

    @patch("subprocess.check_output")
    def test_multiple_object_in_pw_dump(self, mock_check_output: MagicMock):
        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_happy_path.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                with (TEST_DATA_DIR / "pw_dump_multiple.txt").open() as f:
                    return f.read()
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        self.assertTrue(PipewireTest().default_device_is_real("audio-sink"))

    @patch("subprocess.check_output")
    def test_broken_pw_dump(self, mock_check_output: MagicMock):
        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_happy_path.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                return ""
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        with self.assertRaises(SystemExit):
            PipewireTest().default_device_is_real("audio-sink")

    @patch("subprocess.check_output")
    def test_no_such_id(self, mock_check_output: MagicMock):
        def fake_sp_check_output(*args, **kwargs) -> str:
            if args[0][0] == "wpctl":
                with (TEST_DATA_DIR / "wpctl_happy_path.txt").open() as f:
                    return f.read()
            elif args[0][0] == "pw-dump":
                with (TEST_DATA_DIR / "pw_dump_happy_path.txt").open() as f:
                    original = json.load(f)
                    original[0]["id"] = 61
                    return json.dumps(original)
            raise RuntimeError(f"unexpected arg: {args}")

        mock_check_output.side_effect = fake_sp_check_output
        with self.assertRaises(SystemExit):
            PipewireTest().default_device_is_real("audio-sink")


class ArgsParsingTests(unittest.TestCase):
    def test_success(self):
        pt = PipewireTest()

        # no argument, load default
        args = ["detect"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.type, "Audio")
        self.assertEqual(rv.clazz, "Sink")

        args = ["select"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.type, "Audio")
        self.assertEqual(rv.clazz, "Sink")
        self.assertEqual(rv.device, "")

        # set argument
        args = ["detect", "-t", "unit", "-c", "test"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.type, "unit")
        self.assertEqual(rv.clazz, "test")

        args = ["select", "-t", "unit", "-c", "test", "-d", "device"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.type, "unit")
        self.assertEqual(rv.clazz, "test")
        self.assertEqual(rv.device, "device")

        args = ["gst", "-t", "30", "-d", "device", "PIPELINE"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.timeout, 30)
        self.assertEqual(rv.PIPELINE, "PIPELINE")
        self.assertEqual(rv.device, "device")

        args = ["monitor", "-t", "30", "-m", "sinks"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.timeout, 30)
        self.assertEqual(rv.mode, "sinks")

        args = ["through", "-c", "echo", "-m", "sources"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.command, "echo")
        self.assertEqual(rv.mode, "sources")

        args = ["show", "-t", "AUDIO"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.type, "AUDIO")

        args = ["compare_wpctl_status", "-s1", "s1", "-s2", "s2"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.status_1, "s1")
        self.assertEqual(rv.status_2, "s2")

        args = ["iter-audio-sinks", "-c", "speaker-test"]
        rv = pt._args_parsing(args)
        self.assertEqual(rv.command, "speaker-test")


class FunctionSelectTests(unittest.TestCase):
    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.detect_device",
        return_value=99,
    )
    def test_detect(self, mock_detect):
        pt = PipewireTest()
        args = ["detect", "-t", "unit", "-c", "test"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 99)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.select_device",
        return_value=88,
    )
    def test_select(self, mock_select):
        pt = PipewireTest()
        args = ["select", "-t", "unit", "-c", "test"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 88)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.gst_pipeline",
        return_value=77,
    )
    def test_gst(self, mock_gst):
        pt = PipewireTest()
        args = ["gst", "-t", "30", "-d", "device", "PIPELINE"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 77)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.monitor_active_port_change",
        return_value=66,
    )
    def test_monitor(self, mock_monitor):
        pt = PipewireTest()
        args = ["monitor", "-t", "30", "-m", "sinks"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 66)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.go_through_ports",
        return_value=55,
    )
    def test_through(self, mock_through):
        pt = PipewireTest()
        args = ["through", "-c", "echo", "-m", "sinks"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 55)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.show_default_device",
        return_value=44,
    )
    def test_show_default_device(self, mock_show):
        pt = PipewireTest()
        args = ["show", "-t", "AUDIO"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 44)

    @patch(
        "checkbox_support.scripts.pipewire_utils.PipewireTest.compare_wpctl_status",
        return_value=0,
    )
    def test_show_current_status(self, mock_status):
        pt = PipewireTest()
        args = ["compare_wpctl_status", "-s1", "s1", "-s2", "s2"]
        rv = pt.function_select(pt._args_parsing(args))
        self.assertEqual(rv, 0)

    def test_default_device_is_real(self):
        with patch(
            "checkbox_support.scripts.pipewire_utils.PipewireTest.default_device_is_real",
            return_value=True,
        ):
            pt = PipewireTest()
            args = ["default_device_is_real", "-d", "video-source"]
            rv = pt.function_select(pt._args_parsing(args))
            self.assertEqual(rv, PipewireTestError.NO_ERROR)
        with patch(
            "checkbox_support.scripts.pipewire_utils.PipewireTest.default_device_is_real",
            return_value=False,
        ):
            pt = PipewireTest()
            args = ["default_device_is_real", "-d", "video-source"]
            rv = pt.function_select(pt._args_parsing(args))
            self.assertEqual(rv, PipewireTestError.NOT_REAL_DEVICE)


if __name__ == "__main__":
    unittest.main()
