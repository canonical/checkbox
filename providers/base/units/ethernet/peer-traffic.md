# iperf3 peer TCP tests

These two jobs measure TCP throughput between one interface on this machine
and a peer you have set up yourself. Use them when the interface isn't
picked up by the normal Ethernet tests, for example a VLAN, a bond or a VF.

- `ethernet/iperf3-peer-tcp-forward`: this machine sends, the peer receives.
- `ethernet/iperf3-peer-tcp-reverse`: the peer sends, this machine receives.

They aren't part of any existing test plan, so you need to run them
directly.

## Settings

| Variable | What to set |
|---|---|
| `TEST_INTERFACE_IPERF` | Interface to test, e.g. `enp23s0f0v0` |
| `TEST_TARGET_IPERF` | Peer's IPv4 address, in the same subnet |
| `IPERF_RUNTIME` | How long to run, in seconds |
| `IPERF_TCP_FAIL_THRESHOLD` | Minimum throughput as % of link speed (0–100) |

If a value is missing or wrong, the job fails before any traffic is sent.

## Running

On the peer:

```
iperf3 -s
```

On this machine:

```
export TEST_INTERFACE_IPERF=<iface> TEST_TARGET_IPERF=<peer-ip> IPERF_RUNTIME=30 IPERF_TCP_FAIL_THRESHOLD=10
sudo -E env "PATH=$PATH" checkbox-cli run 'com.canonical.certification::ethernet/iperf3-peer-tcp-.*'
```

Each job uses one iperf3 stream and leaves your other interfaces up.
Set up the interface, address and routes before you start; the jobs
don't create or clean up VLANs or bonds.

## Link speed

If the link speed can't be read, the job passes with only a warning.
Check the speed is reported (`ethtool <iface>`) before trusting the result.
