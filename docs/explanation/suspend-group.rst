.. _suspend-group:

The suspend group
=================

When a test plan contains a suspend job, Checkbox runs the jobs related to it
as one block, in a :doc:`group </how-to/using-groups>` called ``suspend``. This
page explains why, which jobs are in the block, and what is expected of them.

Why a suspend group?
--------------------

Some of the state that tests check after a suspend is kept in the kernel and is
lost on a reboot or a power off. For example, ``suspend/validate_suspend_status``
reads ``/sys/power/suspend_stats/success``, a counter that is reset to ``0`` on
every boot. If a job that reboots the machine runs between the suspend job and
the job that validates it, the validation fails even though the suspend itself
worked.

Ordering fields such as ``depends``, ``after`` and ``before`` express that a job
runs before or after another one, but not that nothing else may run in between.
Groups express that: the jobs of a group always run as one contiguous block.

Which jobs are in the suspend group?
------------------------------------

The suspend group is only created if the jobs to run include one of the suspend
jobs, ``suspend/suspend_advanced_auto`` or ``suspend/suspend_advanced``. It is
decided every time Checkbox orders the jobs, so it always reflects the current
selection.

The group starts with the jobs that declare it (``group: suspend``) and the
*suspend impacted* jobs. A job is suspend impacted if any of these is true:

* it is one of the suspend jobs;
* it lists a suspend job in its ``depends``, ``after`` or ``before`` field;
* it has the ``also-after-suspend`` or ``also-after-suspend-manual`` flag, or
  a sibling that depends on a suspend job. The generated ``after-suspend-``
  sibling is suspend impacted too, as it depends on the suspend job.

Then Checkbox completes the group:

* If a job of the group declares a group of its own, all the jobs of that
  group join the suspend group too, so the declared group is not split.
* If a job runs after a job of the group and before another one, it joins the
  group too. Otherwise the jobs could not be ordered.
* A job that reboots or powers off the machine (``noreturn`` flag) stays in the
  group only if it runs before every suspend job of the test plan, even if it
  declares the suspend group. Otherwise it is left out, together with all the
  jobs that run after it, as they can't rely on the suspend state anymore,
  and with the jobs of their declared groups, so these groups are not split.
  They run after the group.

There is no need to write ``group: suspend`` in a unit. Writing it is a way to
force a job into the block, but it doesn't bypass the rule on reboots above.

The declared groups of the jobs become subgroups of the suspend group. A job in
``group_A`` runs in ``[suspend, group_A]`` and its ``after-suspend`` sibling in
``[suspend, after-suspend-group_A]``. Jobs that were grouped together are still
kept together inside the suspend group.

.. note::

    The suspend group is decided when the jobs are ordered and is not written
    in the units, so it is not part of the ``group`` field printed by
    ``checkbox-cli list-bootstrapped --format json``. Use the order of the jobs
    to check it.

What is expected of a suspend impacted job?
-------------------------------------------

A suspend impacted job must not reboot or power off the machine after suspend,
as that defeats the purpose of the group. Such a job is not run in the suspend
group, and neither are the jobs that run after it.

What does it change in the execution order?
-------------------------------------------

The jobs of the suspend group run as one block, placed where its first job
would have run, with the jobs that run before suspend first and the ones that
run after suspend last::

    <jobs before suspend, such as the originals of the also-after-suspend jobs>
    suspend/suspend_advanced_auto
    <jobs after suspend, such as the after-suspend- siblings>

The rules of the groups apply:

* A job that is not in the suspend group but depends on a job of the group runs
  after the whole group.
* Jobs that are not in the group but would have run after the first job of the
  group, even if before suspend, run after the group.

If the suspend group makes the jobs impossible to order, Checkbox logs a
warning and orders the jobs without it. No job is removed from the test plan
because of the suspend group.

Verify the order of a test plan with ``checkbox-cli list-bootstrapped``, and
look for the dependency problems and warnings that Checkbox logs. The order it
prints includes the suspend group. Keep in mind that:

* it bootstraps the test plan on the machine running the command, so the
  jobs generated from templates depend on that machine;
* jobs that no dependency or group orders relative to each other can be
  listed in a different order from one run to the next. The jobs of the
  suspend group are always listed as one block.
