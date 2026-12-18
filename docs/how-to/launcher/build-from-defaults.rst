.. _build_launcher_from_defaults:

Building a launcher with ``config defaults`` and ``config check``
=================================================================

Checkbox has many configuration options, and it can be hard to remember which
sections and keys exist, what type each value has and what the default is. This
guide shows how to use two ``checkbox-cli`` subcommands to build a
:ref:`launcher <launcher>` or a config file, and to verify the result before
running any test:

* ``checkbox-cli config defaults`` prints every known option with its default
  value
* ``checkbox-cli config check`` shows which configuration Checkbox actually
  uses and where each value comes from

.. note::

   If you installed Checkbox as a snap, use ``checkbox.checkbox-cli`` instead of
   ``checkbox-cli``.

Print the default configuration
-------------------------------

Run:

.. code-block:: none

   $ checkbox-cli config defaults

The output is an INI document containing every section and option, with the
default value assigned, written in the same syntax that Checkbox reads from a
launcher. Each option is preceded by a comment with its description and its
type:

.. code-block:: ini

   # This is every possible section with the default value assigned
   [launcher]
   # Version of launcher to use
   # type: int
   launcher_version = 1
   (...)
   # List of stock reports to use
   # type: list
   stock_reports = text, certification, submission_files
   (...)
   [test selection]
   # Don't allow the user to alter test selection.
   # type: bool
   forced = False
   # Exclude test matching patterns from running.
   # type: list
   exclude =
   (...)
   [features]
   (...)
   # Run Checkbox jobs as a systemd unit escaping the snap sandbox
   # type: bool
   # systemd_based_job_runner =
   (...)

A few things to know about the output:

* List values are comma separated, without brackets or quotes. An empty list
  is an empty value (``exclude =``).
* Options that are not set by default, such as ``systemd_based_job_runner``,
  are printed commented out. When such an option is not set, Checkbox decides
  the value at run time (see :ref:`configuration-options`). Writing any value
  replaces that behavior.
* Sections that take a name (``[report:name]``, ``[transport:name]`` and
  ``[exporter:name]``) are printed commented out, because they only make sense
  once you pick a name for them.
* The ``[environment]`` and ``[manifest]`` sections accept any key, so only a
  commented example is printed.
* ``--no-help`` removes the description of each option and ``--no-type-hints``
  removes the type line.

For the meaning of each option, see :ref:`configuration-options`.

Create a launcher from the defaults
-----------------------------------

You can save the output to a file and edit the values you want to change.
However, it is usually better to copy only the options you want to change into
your launcher. For example, to run the smoke test plan without the wireless and
Bluetooth jobs, and to generate only the text summary and the submission files,
find the relevant options in the output of ``config defaults`` and create:

.. code-block:: ini
   :caption: my_launcher

   [test plan]
   unit = com.canonical.certification::smoke
   forced = yes

   [test selection]
   exclude = .*wireless.*, .*bluetooth.*

   [launcher]
   stock_reports = text, submission_files

Every option you leave out keeps its default value. Keeping the launcher small
makes it clear which values you chose on purpose, and lets you benefit from
changes to the defaults in newer Checkbox versions.

.. note::

   Booleans are read as true only when the value is ``yes`` or ``true``
   (case-insensitive); anything else is read as false.

Check the configuration
-----------------------

Before running the launcher, check what Checkbox will use:

.. code-block:: none

   $ checkbox-cli config check my_launcher

   Configuration files:
    - my_launcher
      [config]
        config_filename=checkbox.conf      (Default)
      [launcher]
        (...)
        stock_reports=text, submission_files From Launcher file: my_launcher
      [test plan]
        filter=*                           (Default)
        forced=True                        From Launcher file: my_launcher
        unit=com.canonical.certification::smoke From Launcher file: my_launcher
      [test selection]
        exclude=.*wireless.*, .*bluetooth.* From Launcher file: my_launcher
        forced=False                       (Default)
        match=                             (Default)
      (...)
   No problems with config(s) found!

The command lists:

* the launcher and the configuration files being read (here only the launcher,
  because no ``checkbox.conf`` exists)
* every option and its current value
* the origin of each value: either ``(Default)`` or the file it comes from
* a list of problems, if any

If a file contains a typo in a section or option name, or a value that cannot be
converted to the expected type, the command lists it under ``Problems:`` and
exits with status 1. A misspelled option is ignored, so the default value
stays in use. Without a launcher argument, the command shows
the configuration that Checkbox uses when it runs without a launcher.

``config check`` is the same check as the older ``check-config`` command. For
details about where Checkbox looks for config files and how values from several
files are combined, see :ref:`checkbox_configs`.

Putting it together
-------------------

1. Run ``checkbox-cli config defaults`` to find the options you need.
2. Write a launcher containing only the options you want to change.
3. Run ``checkbox-cli config check my_launcher`` and confirm that the values and
   their origins are the expected ones, and that there are no problems.
4. Run Checkbox with the launcher.
