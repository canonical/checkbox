import unittest
from unittest import mock

from camera_utils import (
    CameraConfigurationError,
    CameraResources,
    MediaController,
    execute_command,
)


class TestCameraResourcesItems(unittest.TestCase):
    """Resource generation: composed name and camera_id override."""

    def _item(self, **overrides):
        item = {
            "camera": "imx219",
            "method": "gstreamer",
            "physical_interface": "cam0",
            "v4l2_device_name": "vi-output, imx219 9-0010",
            "formats": ["NV12"],
            "resolutions": [{"width": 1920, "height": 1080}],
        }
        item.update(overrides)
        return item

    def test_capture_image_default_identifier(self):
        resources = CameraResources()
        resources._current_scenario_name = "capture_image"
        resources.capture_image([self._item()])

        self.assertEqual(len(resources._resource_items), 1)
        record = resources._resource_items[0]
        self.assertEqual(
            record["name"], "imx219_cam0_gstreamer_1920x1080_NV12"
        )
        self.assertEqual(
            record["v4l2_device_name"], "vi-output, imx219 9-0010"
        )
        self.assertNotIn("mode", record)

    def test_record_video_camera_id_override_and_mode(self):
        resources = CameraResources()
        resources._current_scenario_name = "record_video"
        item = self._item(
            camera_id="0",
            resolutions=[
                {"width": 1920, "height": 1080, "fps": 30, "mode": 2}
            ],
        )
        del item["v4l2_device_name"]
        resources.record_video([item])

        self.assertEqual(len(resources._resource_items), 1)
        record = resources._resource_items[0]
        self.assertEqual(
            record["name"], "imx219_cam0_gstreamer_1920x1080@30fps_mode2_NV12"
        )
        # camera_id overrides the default identifier
        self.assertEqual(record["v4l2_device_name"], "0")
        self.assertEqual(record["mode"], 2)
        self.assertEqual(record["fps"], 30)

    def test_capture_image_optional_fps(self):
        resources = CameraResources()
        resources._current_scenario_name = "capture_image"
        item = self._item(
            camera_id="0",
            resolutions=[
                {"width": 3280, "height": 2464, "fps": 21, "mode": 0}
            ],
        )
        resources.capture_image([item])

        record = resources._resource_items[0]
        # capture fps pins slow sensor modes but stays out of the job name
        self.assertEqual(record["fps"], 21)
        self.assertEqual(
            record["name"], "imx219_cam0_gstreamer_3280x2464_mode0_NV12"
        )

    def test_missing_identifier_skips_item(self):
        resources = CameraResources()
        resources._current_scenario_name = "capture_image"
        item = self._item()
        del item["v4l2_device_name"]
        resources.capture_image([item])

        self.assertEqual(resources._resource_items, [])


class TestExecuteCommandGstEnv(unittest.TestCase):
    GST_BIN = "/usr/bin/gst-launch-1.0"

    @mock.patch("camera_utils.GST_LAUNCH_BIN", GST_BIN)
    @mock.patch("camera_utils.gst_utils.get_gst_env")
    @mock.patch("camera_utils.subprocess.run")
    def test_gst_pipeline_gets_gst_env(self, mock_run, mock_env):
        mock_env.return_value = {"GST_PLUGIN_PATH": "/usr/lib/gst"}
        mock_run.return_value.stdout = "done"
        cmd = "/usr/bin/env -u DISPLAY {} videotestsrc ! fakesink".format(
            self.GST_BIN
        )
        self.assertEqual(execute_command(cmd), "done")
        mock_env.assert_called_once_with(self.GST_BIN)
        self.assertEqual(
            mock_run.call_args.kwargs["env"],
            {"GST_PLUGIN_PATH": "/usr/lib/gst"},
        )

    @mock.patch("camera_utils.GST_LAUNCH_BIN", GST_BIN)
    @mock.patch("camera_utils.gst_utils.get_gst_env")
    @mock.patch("camera_utils.subprocess.run")
    def test_other_tools_inherit_env(self, mock_run, mock_env):
        execute_command("v4l2-ctl --list-devices")
        mock_env.assert_not_called()
        self.assertIsNone(mock_run.call_args.kwargs["env"])


@mock.patch("camera_utils.MEDIA_CTL_CMD", "media-ctl")
@mock.patch("camera_utils.execute_command")
class TestMediaControllerDoSetup(unittest.TestCase):
    """Only the camera under test is set up, on its own media node."""

    # One media device for all cameras (e.g. Genio seninf)
    SHARED_DEVICES = (
        "mtk-camsys-3.0 (platform:15040000.seninf):\n"
        "\t/dev/media0\n\n"
        "mtk-camsv-isp30 (platform:15050000.camsv):\n"
        "\t/dev/video2\n\n"
    )
    # One media device per capture channel (e.g. Renesas RZ CRU)
    SPLIT_DEVICES = (
        "RZG2L_CRU (platform:16000000.video0):\n"
        "\t/dev/video0\n"
        "\t/dev/media0\n\n"
        "RZG2L_CRU (platform:16010000.video1):\n"
        "\t/dev/video1\n"
        "\t/dev/media1\n\n"
    )
    CRU0 = "RZG2L_CRU (platform:16000000.video0)"
    CRU1 = "RZG2L_CRU (platform:16010000.video1)"

    def _camera(self, interface, node, media_node_v4l2_name=None):
        camera = {
            "physical_interface": interface,
            "pads": [
                {
                    "action": "set_format",
                    "node": node,
                    "source": 0,
                    "fmt": "UYVY8_2X8",
                    "field": "none",
                }
            ],
            "links": [
                {
                    "source_entity": node,
                    "source_pad_number": 0,
                    "sink_entity": "sink",
                    "sink_pad_number": 0,
                    "flags": 1,
                }
            ],
        }
        if media_node_v4l2_name is not None:
            camera["media_node_v4l2_name"] = media_node_v4l2_name
        return camera

    def _devices_used(self, mock_exec):
        return [
            call.kwargs["cmd"].split()[2] for call in mock_exec.call_args_list
        ]

    def _setup(self, conf, devices, interface, width=1920, height=1200):
        MediaController(conf, devices).do_setup(width, height, interface)

    def test_shared_media_node_only_configures_camera_under_test(
        self, mock_exec
    ):
        conf = {
            "media_node_v4l2_name": "mtk-camsys-3.0",
            "cameras": [
                self._camera("csi0", "ap1302.2-003d"),
                self._camera("csi1", "ap1302.3-003d"),
            ],
        }
        self._setup(conf, self.SHARED_DEVICES, "csi1", 1280, 720)
        self.assertEqual(self._devices_used(mock_exec), ["/dev/media0"] * 2)
        mock_exec.assert_any_call(
            cmd="media-ctl -d /dev/media0 -V "
            "\"'ap1302.3-003d':0 [fmt:UYVY8_2X8/1280x720 field:none]\""
        )
        self.assertNotIn("ap1302.2-003d", str(mock_exec.call_args_list))

    def test_media_node_per_camera(self, mock_exec):
        conf = {
            "cameras": [
                self._camera("csi20", "ar0234 0-0042", self.CRU0),
                self._camera("csi21", "ar0234 1-0042", self.CRU1),
            ],
        }
        for interface, media_node in (
            ("csi20", "/dev/media0"),
            ("csi21", "/dev/media1"),
        ):
            with self.subTest(interface=interface):
                mock_exec.reset_mock()
                self._setup(conf, self.SPLIT_DEVICES, interface)
                self.assertEqual(
                    self._devices_used(mock_exec), [media_node] * 2
                )
        mock_exec.assert_any_call(
            cmd="media-ctl -d /dev/media1 -V "
            "\"'ar0234 1-0042':0 [fmt:UYVY8_2X8/1920x1200 field:none]\""
        )

    def test_camera_media_node_overrides_top_level(self, mock_exec):
        conf = {
            "media_node_v4l2_name": self.CRU0,
            "cameras": [
                self._camera("csi20", "ar0234 0-0042"),
                self._camera("csi21", "ar0234 1-0042", self.CRU1),
            ],
        }
        self._setup(conf, self.SPLIT_DEVICES, "csi20")
        self.assertEqual(self._devices_used(mock_exec), ["/dev/media0"] * 2)
        mock_exec.reset_mock()
        self._setup(conf, self.SPLIT_DEVICES, "csi21")
        self.assertEqual(self._devices_used(mock_exec), ["/dev/media1"] * 2)

    def test_broken_camera_does_not_fail_other_camera(self, mock_exec):
        conf = {
            "cameras": [
                self._camera(
                    "csi20",
                    "ar0234 0-0042",
                    "RZG2L_CRU (platform:16000000.vide0)",
                ),
                self._camera("csi21", "ar0234 1-0042", self.CRU1),
            ],
        }
        self._setup(conf, self.SPLIT_DEVICES, "csi21")
        self.assertEqual(self._devices_used(mock_exec), ["/dev/media1"] * 2)
        mock_exec.reset_mock()
        with self.assertRaises(CameraConfigurationError) as ctx:
            self._setup(conf, self.SPLIT_DEVICES, "csi20")
        self.assertIn("16000000.vide0)", str(ctx.exception))
        self.assertIn("available groups", str(ctx.exception))
        mock_exec.assert_not_called()

    def test_unknown_physical_interface(self, mock_exec):
        conf = {
            "cameras": [self._camera("csi20", "ar0234 0-0042", self.CRU0)],
        }
        with self.assertRaises(CameraConfigurationError) as ctx:
            self._setup(conf, self.SPLIT_DEVICES, "csi23")
        self.assertIn("csi23", str(ctx.exception))
        self.assertIn("csi20", str(ctx.exception))
        mock_exec.assert_not_called()

    def test_no_media_node_for_camera(self, mock_exec):
        conf = {"cameras": [self._camera("csi20", "ar0234 0-0042")]}
        with self.assertRaises(CameraConfigurationError):
            self._setup(conf, self.SPLIT_DEVICES, "csi20")
        mock_exec.assert_not_called()

    def test_empty_media_node_name(self, mock_exec):
        for conf in (
            {
                "media_node_v4l2_name": "",
                "cameras": [self._camera("csi20", "ar0234 0-0042")],
            },
            {"cameras": [self._camera("csi20", "ar0234 0-0042", " ")]},
        ):
            with self.subTest(conf=conf):
                with self.assertRaises(CameraConfigurationError):
                    self._setup(conf, self.SPLIT_DEVICES, "csi20")
        mock_exec.assert_not_called()

    def test_missing_cameras(self, mock_exec):
        conf = {"media_node_v4l2_name": self.CRU0}
        with self.assertRaises(CameraConfigurationError):
            self._setup(conf, self.SPLIT_DEVICES, "csi20")

    def test_no_v4l2_devices(self, mock_exec):
        conf = {
            "cameras": [self._camera("csi20", "ar0234 0-0042", self.CRU0)],
        }
        with self.assertRaises(CameraConfigurationError):
            self._setup(conf, "", "csi20")

    def test_camera_without_pads(self, mock_exec):
        camera = self._camera("csi20", "ar0234 0-0042", self.CRU0)
        camera["pads"] = []
        with self.assertRaises(CameraConfigurationError):
            self._setup({"cameras": [camera]}, self.SPLIT_DEVICES, "csi20")
        mock_exec.assert_not_called()


if __name__ == "__main__":
    unittest.main()
