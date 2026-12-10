import os
import tempfile
import unittest
from unittest import mock

from gst_utils import (
    MetadataValidator,
    _identify_gst_bin_from_snap,
    generate_artifact_name,
    get_gst_env,
    stage_artifacts,
)


class TestIdentifyGstBinFromSnap(unittest.TestCase):
    def _which_result(self, returncode, stdout):
        result = mock.Mock()
        result.returncode = returncode
        result.stdout = stdout
        return result

    @mock.patch("gst_utils.subprocess.run")
    def test_snap_binary_detected(self, mock_run):
        mock_run.return_value = self._which_result(
            0, b"/snap/bin/gst-launch-1.0\n"
        )
        self.assertTrue(_identify_gst_bin_from_snap("gst-launch-1.0"))

    @mock.patch("gst_utils.subprocess.run")
    def test_deb_binary_not_snap(self, mock_run):
        mock_run.return_value = self._which_result(
            0, b"/usr/bin/gst-launch-1.0\n"
        )
        self.assertFalse(_identify_gst_bin_from_snap("gst-launch-1.0"))

    @mock.patch("gst_utils.subprocess.run")
    def test_missing_binary_exits(self, mock_run):
        mock_run.return_value = self._which_result(1, b"")
        with self.assertRaises(SystemExit):
            _identify_gst_bin_from_snap("gst-launch-1.0")


class TestGetGstEnv(unittest.TestCase):
    SNAP_DIR = (
        "/snap/checkbox24/current/usr/lib/aarch64-linux-gnu/gstreamer-1.0"
    )
    HOST_DIR = "/usr/lib/aarch64-linux-gnu/gstreamer-1.0"

    @mock.patch("gst_utils._identify_gst_bin_from_snap", return_value=True)
    def test_snap_binary_inherits_env(self, _):
        self.assertIsNone(get_gst_env("gst-launch-1.0"))

    @mock.patch("gst_utils._identify_gst_bin_from_snap", return_value=False)
    def test_host_binary_gets_user_defined_paths(self, _):
        environ = {
            "GST_PLUGIN_PATH": self.SNAP_DIR,
            "GST_PLUGIN_SYSTEM_PATH": self.SNAP_DIR,
            "GST_PLUGIN_SCANNER": self.SNAP_DIR + "/gst-plugin-scanner",
            "USER_DEFINED_GST_PLUGIN_PATH": self.HOST_DIR,
            "USER_DEFINED_GST_PLUGIN_SYSTEM_PATH": self.HOST_DIR,
        }
        with mock.patch.dict(os.environ, environ, clear=True):
            env = get_gst_env("/usr/bin/gst-launch-1.0")
        self.assertEqual(env["GST_PLUGIN_PATH"], self.HOST_DIR)
        self.assertEqual(env["GST_PLUGIN_SYSTEM_PATH"], self.HOST_DIR)
        # Not user defined: the runtime value stays
        self.assertEqual(
            env["GST_PLUGIN_SCANNER"], self.SNAP_DIR + "/gst-plugin-scanner"
        )
        self.assertNotIn("LD_LIBRARY_PATH", env)


class TestMetadataValidatorCodec(unittest.TestCase):
    @mock.patch(
        "gst_utils.execute_command",
        return_value="Topology:\n  container #0: WebM\n    video #1: VP9\n",
    )
    def test_vp9_encoder_codec_is_mapped(self, _):
        validator = MetadataValidator(file_path="out.webm")
        # Raises SystemExit when the codec is unmapped or missing.
        validator.validate("codec", "v4l2vp9enc").is_valid()


class TestStageArtifacts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        self.share = os.path.join(tmp.name, "share")
        os.makedirs(self.home)
        patcher = mock.patch.dict(os.environ, {"HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("gst_utils.PLAINBOX_SESSION_SHARE", self.share)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_artifact_is_written_under_home(self):
        artifact = generate_artifact_name(extension="mkv")
        self.assertTrue(artifact.startswith(self.home + os.sep))
        self.assertTrue(artifact.endswith(".mkv"))
        self.assertTrue(os.path.isdir(os.path.dirname(artifact)))

    def test_leftover_artifact_is_moved_even_on_failure(self):
        with self.assertRaises(SystemExit):
            with stage_artifacts():
                artifact = generate_artifact_name()
                open(artifact, "w").close()
                raise SystemExit("check failed")
        moved = os.path.join(self.share, os.path.basename(artifact))
        self.assertTrue(os.path.isfile(moved))
        self.assertFalse(os.path.exists(os.path.dirname(artifact)))

    def test_nothing_staged_is_a_no_op(self):
        with stage_artifacts():
            pass
        self.assertFalse(os.path.exists(self.share))


if __name__ == "__main__":
    unittest.main()
