# Checkbox DPU provider

Checkbox jobs that validate a Data Processing Unit (DPU) running Ubuntu.

- Namespace: `com.canonical.contrib.dpu`
- Inputs: jobs read `DPU_*` environment variables; a missing or invalid
  input fails the job.
- Generic jobs are vendor-neutral. Vendor-specific jobs use a vendor
  prefix (for example, `bluefield/`).

## Jobs

| Job | Input | Checks |
|---|---|---|
| `kernel/running-release` | `DPU_EXPECTED_KERNEL` | Running kernel equals the expected release |

## Run the tests

```
cd checkbox-provider-dpu
tox
```
