Validation pipeline execution
=============================

When validating various versions of Checkbox multiple workflows are in play. Everything starts with automated creation of an edge version.

Creating new edge version
-------------------------
Every day GitHub checks for new commits that landed in the Checkbox repository,
and if anything new landed a new version is created.


.. mermaid::
    
    graph TB

        A[GitHub workflow: detect new commits]
        C[Mark version as edge and build snaps]
        E{Did snap builds succeed?}
        F[Upload new edge version to store]
        G[End: build failed - no new edge version]

        A --> C
        C --> E
        E -->|Yes| F
        E -->|No| G


With new edge version of Checkbox in the store we can start validating it.

Validating the edge version
---------------------------

When the daily build succeeds, the ``checkbox-edge-canary.yml`` GitHub workflow
reads the new edge version of Checkbox from the store.

It checks that all of the necessary snaps and Debian packages were published
(for other series and architectures). Once confirmed, the canary test plan is
executed on two devices for each target (Ubuntu Core track and
architecture).

.. mermaid::

    graph TB

        A[Detect new edge version in store]
        B{Check if all necessary snaps are published}
        C{Run canary test plan on devices}
        D[No changes in the repository]
        E[Move `beta` HEAD to the point at the validated revision]

        A --> B
        B -->|No| D
        B -->|Yes| C
        C -->|Passes on every target| E
        C -->|Fails on both devices of a target, twice| D




Each device job in the canary workflow submits its own Testflinger job, so
the following happens once for every device, and again for the devices of a
retried target. The Testflinger agent runs the test commands in a Docker
container, which acts as the Checkbox controller. Checkbox is installed on the
device under test (DUT) after provisioning, from the edge channel of the
target's track.

.. mermaid::

    sequenceDiagram

        participant Workflow as Canary workflow (device job)
        participant TServer as Testflinger server
        participant TAgent as Testflinger agent
        participant Docker as Docker container (Checkbox controller)
        participant Device as Device under test (Checkbox agent)

        Workflow->>TServer: Submit the Testflinger job
        activate Workflow
        activate TServer
        loop Poll for jobs
            TAgent-->>TServer: Check for available jobs
        end
        TServer-->>TAgent: Assign the job
        activate TAgent
        TAgent->>Device: Provision the image from the provision data
        activate Device
        TAgent->>Docker: Run the test commands
        activate Docker
        Docker->>Device: Install the Checkbox snaps from edge
        Docker->>Device: Run the canary test plan (checkbox-cli control)
        Device-->>Docker: Return the test results
        deactivate Device
        Docker-->>TAgent: Return the exit code and artifacts
        deactivate Docker
        TAgent-->>TServer: Report the job status and artifacts
        deactivate TAgent
        loop Poll for the job status
            Workflow-->>TServer: Check if the job has finished
        end
        Workflow->>TServer: Download the artifacts
        deactivate TServer
        deactivate Workflow
