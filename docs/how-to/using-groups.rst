Using groups
^^^^^^^^^^^^^^^

The ``group`` field lets you keep related jobs together and have the
dependency solver treat them as a single block. This is useful for
jobs that require a setup/teardown, or a sequence of jobs that
must not be interleaved with others.

Groups are not units, therefore a group id cannot be used in the ``include`` section
of a test plan. They are fields inside job units, like ``depends``, ``after`` or
``before``, and also serve the purpose of controlling execution order.

Key behaviors of groups
--------------------------

- Jobs in the same group are always run as a contiguous block.
- Dependencies between jobs **inside** the group are resolved normally.
- If a job **inside** the group depends on a job **outside**, the **whole group**
  depends on that outside job.
- If a job **outside** the group depends on a job **inside**, it depends on the
  **whole group**.
- If these group-level dependencies create a cycle, Checkbox outputs a dependency
  warning and removes the involved jobs from the test plan. 

Nested groups
-------------

In YAML units, the ``group`` field can also be a list of group names that
describes a hierarchy, ordered from the largest group to the smallest one.
This lets you keep related jobs together inside a bigger group:

.. code-block:: yaml

    group:
      - monitor_tests
      - hdmi_tests

The job above belongs to the ``monitor_tests`` group and to the
``hdmi_tests`` subgroup inside it. The rules described above apply at every
level:

- All the jobs in ``monitor_tests`` run as a contiguous block, including the
  ones in its subgroups.
- Inside ``monitor_tests``, the jobs of each subgroup (for example
  ``hdmi_tests`` or ``dp_tests``) also run as a contiguous block.
- A job with only ``group: monitor_tests`` (or ``group: [monitor_tests]``)
  belongs directly to the ``monitor_tests`` group and is ordered together
  with its subgroups.
- Subgroups are identified by their full path, so ``[monitor_tests, common]``
  and ``[audio_tests, common]`` are two different groups.
- Dependencies between subgroups of the same parent are handled like
  dependencies between groups, and they can also create cycles.

Checkbox solves the hierarchy from the top down: it first orders the
top-level groups and the jobs outside any group, then orders the subgroups
inside each group, and so on until it reaches the smallest groups.

.. note::

  Nested groups are only supported in YAML units. In PXU units, the
  ``group`` field is always a single group name.

Viewing current groups
----------------------

Use ``list-bootstrapped --format json`` to see the groups available in the
current bootstrapped selection. For example, the following command lists the
jobs that define both an ``id`` and a ``group`` in the
``ordering_groups_template`` test plan:

.. code-block:: bash

    checkbox-cli list-bootstrapped --format json ordering_groups_template | jq '.[] | select(has("id") and has("group")) | {id, group}'

Expected output::

    {
      "id": "setup_order_1",
      "group": "group_1"
    }
    {
      "id": "teardown_order_1",
      "group": "group_1"
    }
    {
      "id": "setup_order_2",
      "group": "group_2"
    }
    {
      "id": "teardown_order_2",
      "group": "group_2"
    }

Examples
--------

Setup/teardown structure
~~~~~~~~~~~~~~~~~~~~~~~~

The group field could be used to create a setup → tests → teardown structure,
where the setup and teardown jobs are part of the same group as the tests.

.. code-block::

    id: wireless_setup
    flags: simple
    group: group_wireless
    command: echo 'Setting up wireless tests' 

    id: wireless_test_1
    flags: simple
    group: group_wireless
    after: wireless_setup
    before: wireless_teardown
    command: echo 'Running wireless test 1'

    id: wireless_test_2
    flags: simple
    group: group_wireless
    after: wireless_setup
    before: wireless_teardown
    command: echo 'Running wireless test 2'

    id: wireless_teardown
    flags: simple
    group: group_wireless
    after: wireless_setup
    command: echo 'Tearing down wireless tests'

    id: wireless_test_plan
    name: wireless_test_plan
    unit: test plan
    _summary: Setup/teardown group test
    include:
      wireless_.*

Execution order::

    wireless_setup
    wireless_test_1
    wireless_test_2
    wireless_teardown

Step-by-step execution
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If we want to ensure a strict step-by-step execution order between jobs, even
if there are dependencies on other jobs, we can use groups to enforce that.

.. code-block::

    id: gather_device_info
    flags: simple
    command: echo "device_info" >> "$PLAINBOX_SESSION_SHARE"/device_info.txt

    id: device_insert
    flags: simple
    group: group_device
    command: echo "Inserting device"

    id: device_test_write 
    flags: simple
    group: group_device
    depends: gather_device_info device_insert
    command: echo "Testing device write"

    id: device_test_read
    flags: simple
    group: group_device
    after: device_test_write
    command: echo "Testing device read"

    id: device_remove
    flags: simple
    group: group_device
    after: device_test_read
    command: echo "Removing device"

    id: device_test_plan
    name: device_test_plan
    unit: test plan
    _summary: Step by step device test
    include:
      device_.*
      gather_device_info

Execution order::

    gather_device_info
    device_insert
    device_test_write
    device_test_read
    device_remove

.. note::
  
  Although ``gather_device_info`` is placed after the ``device_*`` jobs, it will be
  executed by Checkbox before them because ``device_test_write`` depends on it and
  because it's part of the ``group_device`` group like all the other ``device_*`` jobs.

Templated groups
~~~~~~~~~~~~~~~~

The group field can also be used in templated jobs.

.. note::
  
  Templated jobs cannot be used as dependencies during provider validation.
  Jobs generated by :ref:`parametric template units <parametric-templates>` can be
  referenced by their concrete IDs.

.. code-block::

   id: group_template_resource
   plugin: resource
   command:
       echo 'id: A'
       echo ''
       echo 'id: B'

   unit: template
   template-unit: job
   template-resource: group_template_resource
   id: test_{id}_1
   group: group_{id}
   flags: simple
   command: echo "Running test {id}_1"

   unit: template
   template-unit: job
   template-resource: group_template_resource
   id: test_{id}_2
   group: group_{id}
   flags: simple
   command: echo "Running test {id}_2"

   id: ordering_groups_template
   name: ordering_groups_template
   unit: test plan
   _summary: Templated group order test
   include:
     test_id_1
     test_id_2
   bootstrap_include:
     group_template_resource

Execution order::

    test_A_1
    test_A_2
    test_B_1
    test_B_2


Nested groups
~~~~~~~~~~~~~

Nested groups can be used to keep the tests for each port together, while
sharing a setup and teardown for all the monitor tests. This example uses
YAML units, because nested groups are not supported in PXU units.

.. code-block:: yaml

    id: monitor_setup
    flags: simple
    group: [monitor_tests]
    before: [monitor_hdmi_1]
    command: echo "Setting up monitor tests"
    ---
    id: monitor_teardown
    flags: simple
    group: [monitor_tests]
    after: [monitor_dp_2]
    command: echo "Tearing down monitor tests"
    ---
    id: monitor_hdmi_1
    flags: simple
    group: [monitor_tests, hdmi_tests]
    command: echo "Running HDMI test 1"
    ---
    id: monitor_hdmi_2
    flags: simple
    group: [monitor_tests, hdmi_tests]
    command: echo "Running HDMI test 2"
    ---
    id: monitor_dp_1
    flags: simple
    group: [monitor_tests, dp_tests]
    command: echo "Running DisplayPort test 1"
    ---
    id: monitor_dp_2
    flags: simple
    group: [monitor_tests, dp_tests]
    command: echo "Running DisplayPort test 2"
    ---
    id: audio_over_hdmi
    flags: simple
    depends: [monitor_hdmi_1]
    command: echo "Running audio over HDMI test"
    ---
    id: monitor_test_plan
    name: monitor_test_plan
    unit: test plan
    _summary: Nested groups test
    include:
      - audio_over_hdmi
      - monitor_hdmi_1
      - monitor_dp_1
      - monitor_teardown
      - monitor_hdmi_2
      - monitor_dp_2
      - monitor_setup

Execution order::

    monitor_setup
    monitor_hdmi_1
    monitor_hdmi_2
    monitor_dp_1
    monitor_dp_2
    monitor_teardown
    audio_over_hdmi

Although the jobs are included in a mixed order, the HDMI and DisplayPort
tests run as contiguous blocks inside the ``monitor_tests`` group. Since
``audio_over_hdmi`` depends on a job inside ``monitor_tests``, it runs after
the whole group.


Groups in jobs with the "also-after-suspend" flag
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The dependency manager can handle jobs with the "also-after-suspend"
flag inside groups.

The ``after-suspend`` sibling of a job is placed in a group with the same
name prefixed by ``after-suspend-`` (or ``after-suspend-manual-``). For
nested groups, only the top-level group is prefixed, so a job in
``[group_A, subgroup_1]`` has its sibling in
``[after-suspend-group_A, subgroup_1]``.

When a suspend job is in the test plan, both groups also run in the
``suspend`` group, as ``[suspend, group_A, subgroup_1]`` and
``[suspend, after-suspend-group_A, subgroup_1]``. See :ref:`suspend-group`.

.. note::
  
  Since ``also-after-suspend`` jobs make use of the ``siblings`` feature, they can not be used
  as dependencies. See Instantiation in :ref:`Template unit<templates>`.


.. code-block::

    id: test_A_1
    group: group_A
    flags: simple also-after-suspend
    command: echo "Running test 1"
    
    id: test_A_2
    group: group_A
    flags: simple also-after-suspend
    command: echo "Running test 2"
    
    id: test_B_1
    group: group_B
    flags: simple also-after-suspend
    command: echo "Running test 3"
    
    id: test_B_2
    group: group_B
    flags: simple also-after-suspend
    command: echo "Running test 4"
    
    id: after_suspend_groups
    name: after_suspend_groups
    unit: test plan
    _summary: after_suspend_groups
    include:
      .*test_.*

Execution order::

    test_A_1
    test_A_2
    test_B_1
    test_B_2
    sleep
    rtc
    suspend/suspend_advanced_auto
    after-suspend-test_A_1
    after-suspend-test_A_2
    after-suspend-test_B_1
    after-suspend-test_B_2
