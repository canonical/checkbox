.. _base_tutorial_remote:

==============
Remote testing
==============

So far, you have used Checkbox in local mode. It is, however, possible to use
Checkbox to test a device from another device. It is the preferred method
of using Checkbox, especially if you plan on running tests that suspend,
reboot or turn off the device you're testing. In Checkbox language, the
device being tested is called an :term:`agent<Checkbox Agent>` and the device
controlling the execution of the tests is called the :term:`controller<Checkbox
Controller>`. This is the remote mode. In this section, you will use the
remote mode to execute a test plan.

Agent and controller
====================

Run the following command:

.. code-block:: none

    snap services checkbox

You should see something like this:

.. code-block:: none

    Service         Startup   Current   Notes
    checkbox.agent  disabled  inactive  -

When you install Checkbox on a device, a Systemd service is started to turn
the device into a Checkbox agent. We have instructed you to disable this
service in :ref:`installing_checkbox` but in case you didn't do so, run the
following:

.. code-block:: none

   snap stop --disable checkbox

.. warning::
   Remember that while the agent is running, the device is fully controllable
   via the network at a root level without any authentication! This is the
   purpose of Checkbox, but a bit too scary to keep this enabled on your
   personal device.

Now, open two terminal windows using ``Ctrl+Alt+T``. In the first one,
start the Checkbox agent:

.. code-block:: none

    sudo checkbox.checkbox-cli run-agent

In the second one, run Checkbox as a controller to connect to the agent:

.. code-block:: none

    checkbox.checkbox-cli control 127.0.0.1

.. note::

    127.0.0.1 is the IP address pointing to your own computer!

On the agent terminal, you should see something like  ``Using `$USER` user``
where ``$USER`` is your local user name.

On the controller terminal, you should get the list of test plans available. Go
ahead and select the "Checkbox Base Tutorial" test plan, keep all the tests
selected and start the test session by pressing ``T``. All the test cases
are being executed, then Checkbox generates the usual text summary as well
as the submission files. Notice how the output is slightly different:

.. code-block:: none

    1.17MB [00:00, 25.3MB/s, file=/home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.html]
    file:///home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.html
    32.0kB [00:00, 26.6MB/s, file=/home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.junit.xml]
    file:///home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.junit.xml
    256kB [00:00, 24.1MB/s, file=/home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.tar.xz]
    file:///home/pieq/.local/share/checkbox-ng/submission_2023-07-21T07.30.46.784342.tar.xz

This is because the submission files are generated on the agent, then
transferred over the network to the controller, so Checkbox displays the
size of each file as well as some estimated duration for the transfer. Since
in our case both the agent and the controller are on the same device, the
transfer is immediate.

Similar to the local mode, Checkbox also asks by default if you want to
upload the results to the Certification website. Just type ``n`` and press
``Enter`` to end the session.

On the agent terminal, you can see a message like:

.. code-block:: none

    Finalizing session that hasn't been submitted anywhere: remote-2023-07-21T07.26.58

This means the test session ``remote-2023-07-21T07.26.58`` has been completed
and it was not uploaded to the Certification website.

Stop the agent running in the terminal by pressing ``Ctrl+C`` in it, then
restart the Checkbox agent service with:

.. code-block:: none

    sudo systemctl start snap.checkbox.agent.service

If you have another device running Ubuntu, you can try to install Checkbox on
it, then connect to it using your own computer with the ``checkbox.checkbox-cli
control x.x.x.x`` command, replacing ``x.x.x.x`` by the IP address of the
other device.

Launchers in remote mode
========================

In remote mode, you can use launchers the same way you did in
local mode. If you still have the launcher file you created in the
:ref:`base_tutorial_launcher` section, run the following command:

.. code-block:: none

    checkbox.checkbox-cli control 127.0.0.1 mylauncher

This will start a remote test session with the configuration defined in
your launcher.

The interrupt screen
====================

When run in remote mode, Checkbox comes with some additional features. One
of them is the interrupt screen. Run Checkbox remote:

.. code-block:: none

    checkbox.checkbox-cli control 127.0.0.1

Select the "Checkbox Base Tutorial" test plan, leave all the jobs selected,
and press ``T`` to start the testing session.

Now, while the tests are being executed by the agent, press ``Ctrl+C``
on the controller. You should see a screen like this:

.. code-block:: none

     Interruption!
    ┌─────────────────────────────────────────────────────────────────────────────┐
    │                                                                             │
    │          What do you want to interrupt?                                     │
    │                                                                             │
    │     (X) Nothing, continue testing (ESC)                                     │
    │     ( ) Stop the test case in progress and move on to the next              │
    │     ( ) Pause the test session and disconnect from the agent (CTRL+C)       │
    │     ( ) Exit and stop the Checkbox service on the agent at 127.0.0.1        │
    │     ( ) End this test session preserving its data and launch a new one      │
    │                                                                             │
    └─────────────────────────────────────────────────────────────────────────────┘
     Press <Enter> or <ESC> to continue


The different choices are explained in the  :ref:`Checkbox remote
explanation <remote_session_control>`. Let's select the option "Exit and
stop the Checkbox service on the agent" by highlighting it with the arrows
and pressing ``Space``, then press ``Enter``. Checkbox exits, and the
Checkbox agent process is terminated.

However, the Checkbox snap configures the agent service to always restart, so
Systemd starts a new agent about a second later. You can check this by
looking at the service status:

.. code-block:: none

    systemctl status snap.checkbox.agent.service

The ``Active:`` line shows that the service is running again, and the time it
has been running for shows that it was restarted just now. The service log
shows the agent stopping and starting again:

.. code-block:: none

    journalctl -u snap.checkbox.agent.service -n 20

Since a new agent is already running, you can reconnect to it straight away
with ``checkbox.checkbox-cli control 127.0.0.1``.

.. note::

   If you start the agent yourself with ``sudo checkbox.checkbox-cli
   run-agent`` instead of using the Systemd service, this option stops the
   agent for good, and you have to start it again by hand.

Wrapping up
===========

In this section, you played with the remote mode of Checkbox which allows to
control an agent through the network. You stopped and started the Systemd
service that turns any device into a Checkbox agent, and you connected to
the Checkbox agent using a Checkbox controller in order to select the test
plan and the test cases to run, either by hand or using a launcher.
