.. _base_tutorial_remote:

==============
Remote testing
==============

So far, you have run the Checkbox :term:`controller<Checkbox Controller>` and
:term:`agent<Checkbox Agent>` on the same device. The default
``checkbox.checkbox-cli`` command connects to the local agent at
``127.0.0.1:18871``. The agent executes the tests, while the controller lets
you select tests and view their results.

To control an agent on another device, use ``checkbox.checkbox-cli control
HOST``, replacing ``HOST`` with that device's address. A separate controller
device is recommended for tests that suspend, reboot or turn off the device
under test. In this section, you will first make the existing local connection
explicit, then learn how to connect to another device.

Agent and controller
====================

The agent service should already be running from the previous exercises.
Check its state with:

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

    sudo snap stop --disable checkbox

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
as the submission files. As in the previous exercises, Checkbox displays the
progress of report transfers:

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

Checkbox also asks by default if you want to upload the results to the
Certification website. Just type ``n`` and press ``Enter`` to end the session.

On the agent terminal, you can see a message like:

.. code-block:: none

    Finalizing session that hasn't been submitted anywhere: remote-2023-07-21T07.26.58

This means the test session ``remote-2023-07-21T07.26.58`` has been completed
and it was not uploaded to the Certification website.

Stop the agent running in the terminal by pressing ``Ctrl+C`` in it, then
restart the Checkbox agent service with:

.. code-block:: none

    sudo snap start checkbox

If you have another device running Ubuntu, you can try to install Checkbox on
it, then connect to it using your own computer with the ``checkbox.checkbox-cli
control x.x.x.x`` command, replacing ``x.x.x.x`` by the IP address of the
other device.

Launchers in remote mode
========================

The ``control`` command accepts a launcher file just like the default local
launcher. If you still have the launcher file you created in the
:ref:`base_tutorial_launcher` section, run the following command:

.. code-block:: none

    checkbox.checkbox-cli control 127.0.0.1 mylauncher

This will start a test session on the local agent with the configuration
defined in your launcher. Replace ``127.0.0.1`` with another device's address
to use the same launcher with its agent.

The interrupt screen
====================

The interrupt screen is available both with the default local launcher and
with ``control HOST``. Connect to the local agent again:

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
and pressing ``Space``, then press ``Enter``. Checkbox exits, and you can
see the Checkbox agent Systemd service is not running anymore:

.. code-block:: none

    systemctl is-active snap.checkbox.agent.service
    inactive

If you try reconnecting to the agent, the controller will wait 5 minutes
for the agent to be reactivated, after what it will time out:

.. code-block:: none

    checkbox.checkbox-cli control 127.0.0.1
    .....
    Connection timed out.

Restart the agent by typing:

.. code-block:: none

    sudo snap start checkbox

Wrapping up
===========

In this section, you used an explicit controller connection to the local agent
and learned how to connect to an agent on another device. You stopped and
started the agent service and ran an agent in a terminal to observe its logs.
You also selected a test plan and test cases, both by hand and using a
launcher, and explored the interrupt screen.
