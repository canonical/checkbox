# RZ Test Scenario and Test Setup

This directory contains the scenario definitions and test setup configurations for the RZ platform (e.g. RZ/G2L `rzv2l` target) running the OV5645 MIPI CSI camera.

## Contents

- `rzg_v_mipi_camera_test_scenario_ov5645.json`: This file defines the various resolutions, formats, and actions (e.g. `capture_image`, `record_video`) that Checkbox will iterate through during camera testing on the RZ platform.
- `rzg_v_mipi_camera_test_setup_ov5645.json`: This configuration file is used by `media-ctl` to correctly map the sensor pipeline nodes to the proper media nodes before testing.

## Camera Configuration Details

### OV5645

The OV5645 camera is configured to support the following resolutions/frame rates:
- **Formats:** YUV
- **Connections:** Interfaced through MIPI CSI
- **Testing Methods:** GStreamer
- **Supported resolutions:** 1280x960, 1920x1080

Please refer to https://renesas-wiki.atlassian.net/wiki/spaces/REN/pages/1016843/Camera for more details.
Also the data sheet about ov5645 is here: https://www.v-visiontech.com/web/userfiles/download/OV5645_CSP3_DS_1.1_KingHornInternationalLtd..pdf

These tests use the custom tooling paths provided by the `rz-camera-ov5645` snap via environment variables, ensuring compatibility between Checkbox and the underlying RZ platform drivers.

### AR0234

The AR0234 camera is configured to support the  following resolutions/frame rates:
- **Formats:** UYVY
- **Connections:** Interfaced through MIPI CSI-2
- **Testing Methods:** GStreamer
- **Supported resolutions:** 1280x720/120 fps, 1920x1080/65 fps, 1920x1200/60 fps

Please refer to https://www.e-consystems.com/renesas/ar0234-global-shutter-camera-for-renesas-rz-v2h.asp for more details.

The AR0234 scenarios cover the smallest and the largest supported mode:
1280x720 (capture, and record at 120 fps) and 1920x1200 (capture, and
record at 60 fps).

## Multiple cameras on RZ/V2H and RZ/V2N

Each CRU registers its own media device, so every camera has its own
`/dev/mediaX` (see `v4l2-ctl --list-devices`). A setup file with more
than one camera gives each camera its own `media_node_v4l2_name`; the
top-level `media_node_v4l2_name` is only the default for cameras that
do not set one. Each job only sets up the camera whose
`physical_interface` matches the job, so a camera that cannot be set up
does not fail the jobs of the other cameras.

The CSI-2 receiver, CRU and sensor names depend on the connector the
camera is plugged into, so there is one scenario and setup pair per
connector combination:

| Files | Board | Connectors | Cameras |
|---|---|---|---|
| `rzv2h_mipi_camera_test_*_ar0234_cn7_cn8.json` | RZ/V2H EVK | CN7 and CN8 | `csi20` (`ar0234 0-0042`), `csi21` (`ar0234 1-0042`) |
| `rzv2h_mipi_camera_test_*_ar0234_cn8_cn10.json` | RZ/V2H EVK | CN8 and CN10 | `csi20` (`ar0234 0-0042`), `csi23` (`ar0234 7-0042`) |
| `rzv2n_mipi_camera_test_*_ar0234_dual.json` | RZ/V2N EVK | dual camera | `csi20` (`ar0234 0-0042`), `csi21` (`ar0234 1-0042`) |

The entity names of a device can be listed with
`media-ctl -d /dev/mediaX -p`.
