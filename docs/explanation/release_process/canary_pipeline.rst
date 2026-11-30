.. _canary_pipeline:

Canary pipeline
^^^^^^^^^^^^^^^
The canary pipeline is implemented by the
`checkbox-edge-canary.yml <https://github.com/canonical/checkbox/blob/main/.github/workflows/checkbox-edge-canary.yml>`_
GitHub workflow. It runs these jobs:

1. **Wait for packages**: finds the current edge version and waits until all
   its snaps and Debian packages are published. The run is skipped if
   ``beta`` already has this version.
2. **Test on devices**: runs the :doc:`validation_job_example` on every
   device at the same time, with two devices per target. A failing device
   does not fail the run.
3. **Decide on retries**: a target needs a retry only if both of its devices
   failed. If any target needs a retry, the workflow waits 30 minutes.
4. **Retry failed targets**: runs the test again on both devices of each
   target that needs a retry.
5. **Check the result**: the canary passes if every target has at least one
   passing device, in the first run or the retry.
6. **Promote to beta**: if the canary passed, moves ``beta`` to the tested
   revision and starts the beta release workflow.
