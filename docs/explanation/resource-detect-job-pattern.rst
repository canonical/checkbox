.. _resource-detect-job-pattern:

The resource/detect job pattern
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you use a :ref:`resource job <resource>` to dynamically instantiate
jobs using a :ref:`template job <templates>`, you might be missing testing
coverage if the resource job fails to run as you expect, or if no jobs are
instantiated because the resource expected by the resource job is not working.

A solution is to use the "resource/detect job" pattern.

What's the problem?
===================

Imagine you have a resource job, ``tpm2``, that lists the TPM2 chips available
on the system and outputs the following for a system with one TPM2 chip::

    name: tpm0
    path: /dev/tpm0

You then develop a template job to test encryption using each of the available
TPM2 chips on the system::

    unit: template
    template-resource: tpm2
    template-unit: job
    id: tpm2_encryption_{name}
    plugin: shell
    command: perform-tpm2-encryption-using --device {path}

It works on your machine, since the resource job identifies one TPM2 chip.
Now, you run the same test suite on another machine which is also supposed
to have support for TPM2. You don't see any error in the test results, so
you assume everything is fine. However, after closer inspection, you realize
that no ``tpm2_encryption_.*`` tests were actually generated nor run! This
can mean a lot of things (the TPM2 driver in the kernel has an error, there
is a hardware failure of the TPM2 chip on this device, etc.), but for sure
it means test coverage is impacted.

The pattern, explained
======================

With this pattern, the resource job runs, but another independent job is
in charge of making sure the expected thing (hardware, data) is detected
by the system to avoid silent failures potentially hiding real issues. A
manifest entry completes the mechanism to avoid false alarms on systems
that are really not supposed to have the thing that's being tested.

In practice
===========

The only job of a resource job
------------------------------

As noted in :ref:`resource`, a resource job should always return 0 and never
output error messages but only ``key: value`` statements.

The detect job
--------------

So how to raise awareness if something goes wrong? You create a ``tpm2/detect``
job which will make sure a TPM2 chip is detected. It can be a script that
checks the right module is loaded, or that sysfs exposes a TPM2 node, or
anything like this. This job is set to fail (return exit code ``1``) if no
TPM2 chips are detected. The job definition looks like this::

    id: tpm2/detect
    plugin: shell
    _summary: Check at least one TPM2 device is identified
    flags: simple
    command: tpm2_check.py

You add it to your test plan. You can also modify the template job to depend
on it as a safety measure.

Now you will see the issue on the hardware you are testing. The detect job
is failing, which allows you to catch the issue and start an investigation
into why this problem happens.

One last manifest
-----------------

All is good, until you run your test suite on a device that does not have
a TPM2 chip by design. The ``tpm2/detect`` job fails, so you get an error
in your test results.

To avoid this, you can create a ``has_tpm2_chip`` :ref:`manifest_entry`,
and add it as a requirement on the ``tpm2/detect`` job:

.. code-block::
    :emphasize-lines: 3-5

    id: tpm2/detect
    plugin: shell
    imports: from com.canonical.plainbox import manifest
    requires:
     manifest.has_tpm2_chip == 'True'
    _summary: Check at least one TPM2 device is identified
    flags: simple
    command: tpm2_check.py

You can also add this requirement to the templated jobs:


.. code-block::
    :emphasize-lines: 4-6

    unit: template
    template-resource: tpm2
    template-unit: job
    id: tpm2_encryption_{name}
    imports: from com.canonical.plainbox import manifest
    requires:
     manifest.has_tpm2_chip == 'True'
    plugin: shell
    command: perform-tpm2-encryption-using --device {path}

.. note::

    The resource job **does not** have a requirement on the manifest entry,
    since it is run early (normally during the bootstrapping process) to be
    available for the template job.

With this in place, you have everything needed. A proper resource job, a
detect job to make sure an error is raised if no TPM2 chips are detected on
the system, a manifest entry to avoid running the detect job if it is not
required, and the templated jobs to run your test on every chip available
on the system.
