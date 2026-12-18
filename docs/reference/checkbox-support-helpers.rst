.. _checkbox-support-helpers:

Python helpers for test scripts
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``checkbox-support`` Python library ships with Checkbox and is available
to every Python script in the ``bin/`` directory of a provider. Besides
parsers and hardware-specific modules, it contains general-purpose helpers
that solve problems test authors run into again and again, such as retrying
a flaky operation or stopping a function that never returns.

Before writing your own version of one of these, check if the helpers below
already do what you need.

Retry a function: ``retry``
===========================

.. code-block:: python

    from checkbox_support.helpers.retry import retry

``@retry(max_attempts, delay)``
    Decorator that runs the decorated function and, if it raises an
    exception, runs it again, up to ``max_attempts`` times in total. If the
    last attempt also fails, the exception it raised is raised again, so the
    job fails as it would without the decorator. If an attempt succeeds, its
    return value is returned.

    ``max_attempts``
        Total number of attempts, including the first one. Must be at
        least 1.

    ``delay``
        Maximum base wait time between two attempts, in seconds. Must be at
        least 1. The wait time doubles after each failed attempt (2, 4, 8...
        seconds) until it reaches ``delay``. A random jitter of up to half of
        ``delay`` is added on top, so that many devices running the same
        test do not retry at the exact same moment.

Use it for operations that can fail for transient reasons outside the control
of the test, for example network access, a device that takes time to appear,
or a service that is still starting:

.. code-block:: python

    @retry(max_attempts=5, delay=60)
    def http_connect(url):
        subprocess.check_call(["wget", "-O", "/dev/null", url])

Each attempt and each failure is logged to standard error, so the job output
shows how many attempts were needed.

.. note::

    Any exception triggers a new attempt, including ``SystemExit``. A
    decorated function that calls ``raise SystemExit("...")`` on a real
    failure is retried before the job fails. Only decorate the part of the
    test that can fail transiently, not the whole check.

To retry a function without decorating it, use the
``run_with_retry(f, max_attempts, delay, *args, **kwargs)`` function from the
same module.

Limit the run time of a function: ``timeout``
=============================================

.. code-block:: python

    from checkbox_support.helpers.timeout import timeout

``@timeout(timeout_s)``
    Decorator that runs the decorated function in a separate process. If the
    function does not return within ``timeout_s`` seconds, the process and
    every process it started are killed, and ``TimeoutError`` is raised. If
    the function returns or raises an exception in time, the value or the
    exception is passed back to the caller unchanged.

    ``timeout_s``
        Maximum run time in seconds. Must be greater than 0.

Use it for operations that can get stuck forever, for example waiting for user
input or for an event from a device:

.. code-block:: python

    @timeout(120)
    def wait_for_card_insertion(reader):
        ...

Because the function runs in a separate process, keep in mind that:

- The return value and any exception raised by the function must be
  picklable. If they are not, ``SystemExit`` is raised instead, with an
  explanation.
- Changes the function makes to the memory of the script, such as modifying
  a global variable or an object passed as argument, are not visible to the
  caller. Return the result instead.

The ``job`` unit also has an ``estimated_duration`` field, but Checkbox does
not stop a job that runs longer than this value. Use ``@timeout`` when a test
must not get stuck.

To run a function with a time limit without decorating it, use the
``run_with_timeout(f, timeout_s, *args, **kwargs)`` function from the same
module.

Create identifiers from any string: ``slugify``
===============================================

.. code-block:: python

    from checkbox_support.helpers.slugify import slugify

``slugify(string)``
    Return a copy of ``string`` where every character that is not an ASCII
    letter, a digit or an underscore is replaced by an underscore. If
    ``string`` starts with a digit, an underscore is added at the
    beginning. The result can be used in file names and as a Python
    identifier. An empty string or ``None`` is returned unchanged.

    .. code-block:: python

        >>> slugify("Quectel EM05-G")
        'Quectel_EM05_G'
        >>> slugify("5G Modem")
        '_5G_Modem'

The main use is in resource jobs. Values such as vendor names, product names
or firmware versions can contain spaces and symbols, which are not valid in a
job ``id``. Print a slugified version of these values from the resource job,
next to the original one:

.. code-block:: python

    print("product: {}".format(product))
    print("product_slug: {}".format(slugify(product)))

Then use the slugified value in the ``id`` of the :ref:`template
<templates>`, and the original one in human-readable fields:

.. code-block:: none

    unit: template
    template-resource: graphics_card
    plugin: shell
    id: graphics/{index}_driver_version_{product_slug}
    template-id: graphics/index_driver_version_product_slug
    _summary: Test X driver/version for {vendor} {product}
    [...]

Interact with snaps: ``Snapd``
==============================

.. code-block:: python

    from checkbox_support.snap_utils.snapd import Snapd

``Snapd(task_timeout=30, poll_interval=1, verbose=False)``
    Class that talks directly to the snapd REST API through its socket
    (``/run/snapd.socket``), so it does not depend on the ``snap`` command
    being available. Methods that start a change on the system (install,
    remove, connect...) wait until the change is complete before they
    return.

    ``task_timeout``
        Maximum time, in seconds, to wait for a change to complete. When it
        is reached, the change is aborted and ``AsyncException`` is raised.

    ``poll_interval``
        Time, in seconds, between two checks of the status of a change.

    ``verbose``
        If ``True``, print the progress of changes.

The most useful methods are:

``list(snap=None)``
    Return the information about all installed snaps, or about ``snap``
    only. Return ``None`` if ``snap`` is not installed.

``find(search, exact=False)``
    Search the Snap Store, either for ``search`` as a query or, if ``exact``
    is ``True``, for a snap with this exact name.

``info(snap)``
    Return the Snap Store information about ``snap``.

``install(snap, channel="stable", revision=None)``
    Install ``snap`` from ``channel``, or a specific ``revision``.

``refresh(snap, channel="stable", revision=None, reboot=False)``
    Refresh ``snap`` to ``channel`` or to a specific ``revision``. Set
    ``reboot`` to ``True`` if the refresh reboots the device (for example,
    for a kernel snap): the method then returns without waiting for the
    change to complete.

``revert(snap, channel="stable", revision=None, reboot=False)``
    Revert ``snap`` to its previous revision, or to a specific
    ``revision``. ``reboot`` works as for ``refresh``.

``remove(snap, revision=None)``
    Remove ``snap``, or only a specific ``revision`` of it.

``get_configuration(snap, key)`` and ``set_configuration(snap, key, value)``
    Read or change a configuration option of ``snap``, as ``snap get`` and
    ``snap set`` do.

``interfaces()``
    Return all the plugs and slots on the system, and their connections.

``connect(slot_snap, slot_slot, plug_snap, plug_plug)`` and ``disconnect(...)``
    Connect or disconnect an interface. Note that the slot comes first, then
    the plug.

``get_system_info()``
    Return information about snapd and the system, such as the series and
    the confinement support.

For example, to make sure a snap is installed before testing it:

.. code-block:: python

    snapd = Snapd(task_timeout=300, verbose=True)
    if not snapd.list("test-snapd-tools"):
        snapd.install("test-snapd-tools", channel="edge")

When snapd rejects a request, ``SnapdRequestError`` is raised. Its ``kind``
attribute contains the error type returned by snapd, for example
``snap-not-found``. When a change fails or does not complete within
``task_timeout``, ``AsyncException`` is raised. Both exceptions are defined
in the same module as ``Snapd``.

.. note::

    Methods that modify the system require root privileges. Set
    ``user: root`` in the job that runs the script.

Detect the system environment
=============================

The same test often has to behave differently on Ubuntu Core and on classic
Ubuntu, or depending on the release. The following functions give this
information without parsing system files in every script. They are the
Python counterpart of the :ref:`environment variables <envvar>` set by
Checkbox.

.. code-block:: python

    from checkbox_support.snap_utils.system import (
        add_hostfs_prefix,
        get_gadget_snap,
        get_kernel_snap,
        get_series,
        in_classic_snap,
        on_ubuntucore,
    )
    from checkbox_support.helpers.release_info import get_release_info

``on_ubuntucore()``
    Return ``True`` if the system runs Ubuntu Core.

``get_series()``
    Return the release version of the system, as a string. For example,
    ``"24.04"`` on Ubuntu 24.04, or ``"24"`` on Ubuntu Core 24.

``in_classic_snap()``
    Return ``True`` if the script runs from a snap with classic confinement,
    such as a classic Checkbox snap. Return ``False`` if it runs from a
    strict snap, or not from a snap.

``get_release_info()``
    Return a dictionary with information about the release of the host
    system, read from its ``os-release`` file:

    .. code-block:: python

        >>> get_release_info()
        {'distributor_id': 'Ubuntu', 'description': 'Ubuntu 24.04.1 LTS',
         'release': '24.04', 'codename': 'noble'}

    When Checkbox runs from a snap, the file of the host system is read, not
    the one of the snap. Ubuntu Core has no codename: ``codename`` then
    contains the same value as ``description``.

``get_kernel_snap()`` and ``get_gadget_snap()``
    Return the name of the kernel snap or of the gadget snap of the device,
    for example ``"pc-kernel"`` or ``"pc"``. The names are read from the
    model assertion of the device through snapd. Return ``None`` if the
    model does not define a kernel or gadget snap, which is usually the case
    on classic Ubuntu.

``add_hostfs_prefix(path)``
    On Ubuntu Core, Checkbox runs as a strict snap and sees the file system
    of the snap, not the one of the host. The host file system is available
    under ``/var/lib/snapd/hostfs``. This function adds this prefix to
    ``path`` on Ubuntu Core, and returns ``path`` unchanged on other
    systems:

    .. code-block:: python

        >>> add_hostfs_prefix("/etc/netplan")  # on Ubuntu Core
        '/var/lib/snapd/hostfs/etc/netplan'
        >>> add_hostfs_prefix("/etc/netplan")  # on classic Ubuntu
        '/etc/netplan'

For example, to check the kernel snap only where there is one:

.. code-block:: python

    if on_ubuntucore():
        kernel = get_kernel_snap()
        print("Kernel snap: {}".format(kernel))

Watch a directory for changes: ``FileWatcher``
==============================================

.. code-block:: python

    from checkbox_support.helpers.file_watcher import FileWatcher

``FileWatcher()``
    Class that waits for files to be created, modified or deleted in a
    directory, using the ``inotify`` feature of the Linux kernel. Use it
    instead of checking for a file in a loop with ``sleep``.

``watch_directory(path, event)``
    Start watching the directory ``path``. ``event`` is a string that
    contains one or more of ``c`` (file created), ``m`` (file modified) and
    ``d`` (file deleted), for example ``"cd"``. Return a watch descriptor,
    which is negative if the watch could not be added.

``read_events(size)``
    Wait until at least one event happens, then return a list of events.
    Each event has an ``event_type`` attribute (``"create"``, ``"modify"``,
    ``"delete"`` or ``"unknown"``) and a ``name`` attribute with the name of
    the file, relative to the watched directory. ``size`` is the maximum
    number of bytes of event data to read at once, for example ``1024``.

``stop_watch(wd)``
    Stop watching the directory of the watch descriptor ``wd``.

``read_events`` waits as long as no event happens, so combine it with
``@timeout`` to make sure the test does not get stuck if the file never
appears:

.. code-block:: python

    @timeout(60)
    def wait_for_file(directory, filename):
        watcher = FileWatcher()
        wd = watcher.watch_directory(directory, "c")
        if wd < 0:
            raise SystemExit("Unable to watch {}".format(directory))
        try:
            while True:
                for event in watcher.read_events(1024):
                    if event.event_type == "create" and event.name == filename:
                        return
        finally:
            watcher.stop_watch(wd)

Unit testing scripts that use these helpers
===========================================

Running ``@retry`` and ``@timeout`` in unit tests makes them slow and harder
to debug. Both modules provide a decorator that disables them, so that the
decorated function runs once, directly:

.. code-block:: python

    from checkbox_support.helpers.retry import mock_retry
    from checkbox_support.helpers.timeout import mock_timeout


    class TestMyScript(unittest.TestCase):
        @mock_retry()
        @mock_timeout()
        def test_wait_for_device(self):
            ...

``mock_retry()`` and ``mock_timeout()`` can also decorate a whole test class.
