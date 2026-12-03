# HorneroOS Workstation Baseline Benchmark Report

- **Schema:** `hornero-workstation-benchmark/v1`
- **Mode / Executed:** `live` (`executed=True`)
- **Timestamp (UTC):** `2026-12-03T16:20:27Z`
- **Host:** `colibri` — `HorneroOS`
- **Kernel:** `7.3.6-arch1-2` (`sched_ext_supported=True`, `sched_ext_state=disabled`, `effective_scheduler=eevdf (native)`)
- **CPU:** `AMD Ryzen 9 5900X 12-Core Processor` (24 logical CPUs, ISA tiers: `x86-64-v2, x86-64-v3`)
- **Memory:** `15878 MiB` total / `2150 MiB` available (Swap: `7940 MiB` total)
- **GPU(s):** `card1 (NVIDIA)`
- **Scheduler exclusivity conflicts:** `none`

## Workstation Sysctl Baseline & Restore Commands

| Sysctl Key | Observed | Target | Default | Matches | Restore Command |
|---|---|---|---|---|---|
| `vm.swappiness` | `180` | `180` | `60` | `True` | `sudo sysctl -w vm.swappiness=60` |
| `vm.page-cluster` | `0` | `0` | `3` | `True` | `sudo sysctl -w vm.page-cluster=3` |
| `vm.watermark_boost_factor` | `0` | `0` | `15000` | `True` | `sudo sysctl -w vm.watermark_boost_factor=15000` |
| `vm.watermark_scale_factor` | `125` | `125` | `10` | `True` | `sudo sysctl -w vm.watermark_scale_factor=10` |
| `vm.max_map_count` | `1048576` | `1048576` | `65530` | `True` | `sudo sysctl -w vm.max_map_count=65530` |
| `fs.inotify.max_user_watches` | `524288` | `524288` | `65536` | `True` | `sudo sysctl -w fs.inotify.max_user_watches=65536` |
| `fs.inotify.max_user_instances` | `1024` | `1024` | `128` | `True` | `sudo sysctl -w fs.inotify.max_user_instances=128` |
| `net.core.default_qdisc` | `fq` | `fq` | `fq_codel` | `True` | `sudo sysctl -w net.core.default_qdisc=fq_codel` |
| `net.ipv4.tcp_congestion_control` | `bbr` | `bbr` | `cubic` | `True` | `sudo sysctl -w net.ipv4.tcp_congestion_control=cubic` |

## Mixed-Workload Wakeup Responsiveness (10 ms Timer Overshoot)

| Phase | n | Median (ms) | p95 (ms) | Min (ms) | Max (ms) | Stddev (ms) |
|---|---|---|---|---|---|---|
| Idle (`eevdf (native)`) | 20 | 0.072 | 0.085 | 0.055 | 0.327 | 0.058 |
| Bounded Load (`CPUQuota=400%`, `CPUWeight=50`) | 20 | 0.058 | 0.073 | 0.056 | 0.076 | 0.007 |

## `horneroctl` Read-Only CLI Latency (`horneroctl`)

| Probe | Status | n | Median (ms) | p95 (ms) | Stddev (ms) |
|---|---|---|---|---|---|
| `version` | `measured` | 7 | 2.121 | 2.519 | 0.228 |
| `mode_status` | `measured` | 7 | 46.792 | 108.31 | 32.194 |
| `gaming_doctor` | `measured` | 7 | 3.539 | 53.866 | 26.84 |
| `perf_status` | `unsupported_by_installed_cli` | 0 | N/A | N/A | N/A |
| `security_status` | `unsupported_by_installed_cli` | 0 | N/A | N/A | N/A |

## Compositor & QuickShell IPC Probes

| Probe | Status | n | Median (ms) | p95 (ms) | Stddev (ms) |
|---|---|---|---|---|---|
| `hyprctl_version` | `measured` | 7 | 3.808 | 19.998 | 8.707 |
| `quickshell_debug_dump` | `measured` | 7 | 20.382 | 24.672 | 2.44 |

## Unbooted Kernel / Scheduler Gates (Zero Fabricated Numbers)

| Target | Provider | Measurement Status | Gate | Restore Command |
|---|---|---|---|---|
| `linux-cachyos` | `cachyos` | `not_measured_on_metal` | `GATE-HOST-BOOT` | `horneroctl kernel switch linux --yes` |
| `linux-cachyos-eac` | `cachyos` | `not_measured_on_metal` | `GATE-HOST-BOOT` | `horneroctl kernel switch linux --yes` |
| `scx_loader_profiles` | `sched-ext/scx` | `not_measured_on_metal` | `GATE-HOST-BOOT` | `horneroctl perf scheduler disable --yes` |
