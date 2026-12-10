# Prepared peer traffic tests

The `ethernet/iperf3-peer-tcp-{forward,reverse}` jobs use the shared
`network.py` helper against an already running iperf3 server on a prepared
peer. They accept an explicit interface, so they also work with
caller-prepared VLANs or bonds. Existing Ethernet stress plans do not select
these jobs automatically.

## Inputs

| Environment input | Meaning |
|---|---|
| `TEST_INTERFACE_IPERF` | Prepared local test interface |
| `TEST_TARGET_IPERF` | Peer test IPv4 address in the interface's subnet |
| `IPERF_RUNTIME` | Positive integer test duration in seconds |
| `IPERF_TCP_FAIL_THRESHOLD` | Minimum percentage of reported maximum speed, integer 0–100 |

Missing or invalid inputs fail the job before the helper runs. The plan's
caller must treat missing tools and unexpected skips as incomplete tests.

## Execution

Prepare the test subnet and routes, and start the peer server on port 5201,
before running the jobs. Each job uses one worker. Forward mode sends from
this machine to the peer. Reverse mode sends from the peer to this machine,
while this machine still starts the connection. Run the jobs one after the
other against the same server.

Both jobs use `--dont-toggle-ifaces`. The shared helper can still bring the
selected interface up and save and restore routes. It does not create VLANs
or bonds, or check their configuration. The caller owns the server, keeps
the management link working, and prepares and restores the network.

The jobs use the helper's existing percentage-of-link-speed and CPU-limit
checks. They do not prove hardware offload, full-MTU delivery or bond
failover.

If the maximum link speed is unknown, the helper warns and passes. A
qualification run must make sure an expected maximum speed is available
before relying on the percentage result.
