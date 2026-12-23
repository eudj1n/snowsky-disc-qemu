# Remote connections, idle power and reconnect (V2.57)

Scope: the fingerprinted V2.57 stock player under qemu-user, local TCP 12100 and
our optional WebSocket adapter. This is not a measurement of physical Wi-Fi
suspend, iOS background behavior or wake-on-LAN. Screen-off, transport failure
and a stopped guest are different states.

## Screen sleep is not power-off

With idle power-off disabled (`POWER_SAVE=0`), a paused TCP connection survives
160 seconds without application requests (135 before 2026-12-23), including the
stock two-minute display timeout (`LIGTH_ON_TIME=3`). That timer runs on LVGL time,
which lags under qemu: V2.73 turned the screen off 128–137 s into the watch, and the
scenario also checks it does not go off before 110 s. Fresh settings and now-playing reads still work on
the same connection. Closing it and opening a new connection with a fresh `0599`
handshake preserves the paused track and HTTP current queue.

The same sequence works over WS. WS ping/pong is adapter-level liveness, not a
FiiO Link command or simulated user interaction. Neither connection/readback nor
remote Play turns the screen on: Play resumes audio with the display still off.
A local short Power gesture wakes the display. A clock lockscreen can remain;
backlight-on is not proof that the UI is unlocked.

This setting is a **disposable test fixture**, not a new emulator default and
not a remotely exposed setting helper. The normal interactive database is never
changed by this test. With idle power-off enabled, playing keeps the idle counter
at zero; pausing with the screen off allows it to grow.

## Static timer contract

Exact V2.57 addresses, selected only after full binary fingerprint validation:

| Field | Player address | Width / meaning |
| --- | --- | --- |
| Screen | `83a755` | byte, 1 on / 0 off |
| Work mode | `83a759` | byte, 8 local |
| Idle limit | `83a75c` | word, `POWER_SAVE`; 0 disables |
| UI inactivity marker | `83a760` | byte, received through local `0807` |
| Native USB detected | `83a768` | byte, 1 inhibits idle power-off |
| Sleep limit | `83a76c` | word, independent sleep timer |
| Connected | `898950` | word, stock TCP client accepted |
| Sleep / idle counters | `899140` / `899142` | unsigned 16-bit |
| Previous inactivity marker | `899147` | byte |

UI `472ed8` reads LVGL inactivity time. At 61 seconds it sends local `0807=1`;
after activity it sends `0807=0`. It separately sends local `0654=0` on display
timeout. Player table entry `838c60` maps `0807` to wrapper `415180`, callback
slot `83a620`, handler `4f19a8`, which stores that marker. Both `0807` and `0654`
are **absent from the TCP allowlist**; they are not remote wake/keepalive APIs.

Power thread `4f44d0` wakes once per second. In the reviewed local-mode path:

- Disabled idle limit, active scan, playing state and several separate hardware
  flags bypass/reset the idle counter. Connected flag `898950` is **not** a gate.
- Screen on **and** marker 0 reset both idle counter and previous marker.
- Otherwise a marker mismatch adds 60 and assigns previous marker **1** (not a
  copy of the new marker); then the loop adds 1. If idle counter is strictly
  greater than the configured limit, it calls shutdown `4e6f0c`.
- A separate sleep counter/limit can also invoke shutdown. It is zero in these
  fixtures and must not be confused with idle power-off.

Consequently, `POWER_SAVE=300` is not a guarantee of five minutes after the last
network operation. Read traffic is not LVGL input. A marker falling to 0 while
the display remains off can also keep the mismatch branch active. Do not derive
a UI countdown from elapsed connection time or treat every silent `0202` as a
network fault. The final-stop case is different again: [TRACK_END.md](../../docs/protocol/track-end.md).

Shutdown `4e6f0c` releases the local player, tears down network components,
stops UI/watchdog and invokes BusyBox `poweroff -f`. The existing shim confines
the libc reboot call to `emu/power-request`. Without a running viewer the kernel
reboot is still blocked, but guest process existence does not establish a healthy
player. The viewer's `Device.service_requests()` consumes that request and stops
only processes chrooted into this guest. It never reboots the Docker VM/host.
In the TCP and WS acceptance runs, a settings read still replied after the intercepted
shutdown request but before supervisor cleanup. That reply did not mean the
released audio engine was usable. The test then required complete guest stop,
failure of the old connection and a fresh refused TCP connection before an
explicit local Power boot. After boot both transports read settings, the
three-track catalog and the retained two-track queue anew. TCP also returned
now-playing metadata; WS did not, and the reboot log reported `get list song idx
fail!`. The repeated TCP recovery also returned no metadata, with internal state
3 and the suppression flag 1, then successfully played and paused a newly
selected album. This is not a transport-dependent distinction.
The final WS run returned full metadata with wire state 2 while the independent
runtime snapshot was already stopped (state 3, suppression flag 1). Messages
and memory reads are not atomic; metadata presence is not evidence of resumed
audio. The explicit new play/pause check passed on both transports.

Stock resume helper `423ebc` (`comm_play_memory`) can return without selecting
anything when the stored music ID is not positive. A retained HTTP queue does
not guarantee a restored decoder or full `0202` response. As in the EOF path,
`4252ac` suppresses metadata while context offset `+0x50` is nonzero. Recovery
acceptance now checks that gate independently when `0202` times out, requires
fresh successful settings/mode reads, then performs a **new explicit** album
selection and play/pause cycle. It never counts a timeout alone as success or
automatically replays the pre-shutdown command. The controller should show
unavailable current-track state rather than inventing metadata from the queue.

With `POWER_SAVE=300`, Sleep off and display timeout 120, both runs reached idle
counter 301 and released playback about 310–312 seconds after the last explicit
local wake. The confined reboot request followed at about 315–317 seconds. Those
are qemu observations, not a hardware timing guarantee or a count from the last
network request: read-only settings polling continued every five seconds.

## USB power: physical observation and native emulation

Owner's physical DISC report (2026-09-16): Idle poweroff **5 min**, Sleep **off**,
Screen off time **2 min**; with USB power connected, idle power-off does not
occur. This is user-reported hardware evidence, not an emulator measurement.

The earlier viewer cable switch only wrote `emu/usb-connected` and battery sysfs
`status=Charging/Discharging`. Those files alone did **not** drive the native
USB detector. Static `adc_check` (`4f21e0`) first reads OTG role via `4e6820`
from `/dev/aw35615`; in sink role 1 it reads a 32-bit sample from ADC channel 1
(`/dev/jz_adc_aux_1`, opened/enabled by `4e22f4`). A sample >500 sets native
USB flag `83a768=1`; <100 clears it. The charger path additionally accesses
`/dev/sgm41513`. The power loop directly tests the native flag, not the cable
graphic or battery status string.

`emulator/scripts/15_controls.sh` now creates these guest-only nodes for V2.57 and enables
the narrowly scoped `fbshim` ABI with `emu/usb-power-supported=1`. Legacy V2.40
gets marker 0, not an unreviewed enablement. The shim supplies:

- One-byte AW35615 sink role 1, even unplugged, so ADC1 can detect removal.
  Only the sink-role ioctl `20004e26` succeeds; OTG source switching stays unsupported.
- Four-byte little-endian ADC1 samples: 600 plugged / 0 unplugged, derived from
  the existing cable byte. These are threshold fixtures, not calibrated voltage.
- ADC enable ioctl `2000410b` for channels 0–3, allowing sequential stock
  initialization to reach channel 1. Other ADC channel reads fail with ENODEV;
  no invented headphone/balanced-jack readings or uninitialized EOF samples.
- Charger enable ioctl `20004d27` only; unknown requests retain failure behavior.

The firmware itself sets/clears its USB flag and applies the idle-power policy.
No database override, binary patch, direct flag write, real host USB, gadget,
storage/DAC mode or charging curve is added. The viewer updates the cable byte
in place to avoid a transient empty-file disconnect. Cable state persists across
guest/viewer restarts. Connecting and removing power were both observed to wake
the stock display and reset UI inactivity; the display may later time out
normally while the player stays powered.

To use the updated shim in an existing interactive setup, run `./emulator/run.sh boot`
and `./emulator/run.sh view`, then reload the page and click the USB connector at the
bottom of the skin. As with any normal boot/setup, use the intended `emulator/sdcard/`
contents. A page reload alone cannot update the shim in an already running
guest. Clicking USB while the guest is stopped records cable state for the next
explicit Power boot; it does not implement hardware power-on-by-cable.

`CI_SCENARIO=idle-usb` uses the stock idle limit 300, sleep off and display index
3, pauses playback, toggles off/on/off and verifies native flag/counter readback.
The plugged interval lasts 310 seconds with no idle shutdown, including a dark
display. Unplugging must restore idle counting. A short native flag check also
runs in ordinary `full` integration's peripheral stage. Long acceptance status
is recorded below; no hardware current/charging measurement is implied.

### Charger control (V2.73)

Added 2026-12-19 for V2.73's third-party app supervisor (`mq_player --app … y …`),
which runs its own charging policy while the stock player is stopped
([static path and run](../../research/docs/reports/third-party-apps.md#supervisor-power-path-and-power-key--static-2026-12-19)).
It uses the sink-role, ADC enable and ADC1 stubs above, and three requests that
`fbshim` used to pass to the kernel. The first, charging off before the app starts,
failed with `ENOSYS`, and the supervisor exited without starting the app.

The `charger_control` capability (V2.73 only) writes `emu/charger-control=1`, and
`fbshim` then answers:

| Request | Device | Meaning | Evidence |
| --- | --- | --- | --- |
| `20004928` | `/dev/sgm41513` | Charging off | Stock's error text `SGM41513_CHARGE_OFF`; sent at the supervisor's start ("switch USB-C to sink and disable OTG"), without USB input and at the charge limit |
| `20004929` | `/dev/sgm41513` | Charging on | *Inferred* from the supervisor's flow: sent with USB input below the limit |
| `20004116` | `/dev/jz_adc_aux_0`…`3` | End of an ADC session | Stock `adc_close` (error text "adc disable failed"), at the supervisor's exit; when it failed, the descriptor was left open |

Each charging request returns 0, and its value is written to `emu/charging` (`0` off,
`1` on). The file is empty from power-on until the first request. Nothing else
follows from it: no charging current, battery response, temperature check, or change
of the gauge's capacity or `status`. The capacity is whatever `battery set` says.
`SGM41513_OTG_ON` (`2000492c`) and other requests still fail. Profiles without the capability
(V2.57, V2.40) keep failing these requests as before.

V2.73's stock player sends the same two requests from its charging loop (`0x521518`)
and its USB-host switch (`0x521c3c`). Read statically, their success and failure paths
rejoin, so stock no longer prints `Error fd_sgm41513 ioctl` and nothing else changes.
The one success path that clears a flag (OTG off, `0x521d1c`) runs only after
`SGM41513_OTG_ON` succeeded, which it still does not.

Observed on a V2.73 stock-init guest with `CHARGE_PROTECT=1` (2026-12-19): the supervisor
switched charging off at its start; with the cable byte at 1 it switched it on at 50 %,
off at 85 %, on at 79 %, and off when the cable was removed. A firmware-free test
(`emulator/tests/test_fbshim.py`) preloads the real shim into a probe that makes the
supervisor's calls.

### Charging screen (V2.73)

Added 2026-12-22 for V2.73's charging screen, read statically in the
[2.73 report](../../firmware/docs/reports/2.73.md#charging-screen--static-2026-12-22).
Stock's power-off always leaves `/usr/data/power_off_mark`; with the cable connected
it restarts (`reboot -f`) instead of powering off, and `S22chargeanim` runs
`charge_anim` before the system. The `charge_screen` capability (V2.73 only) writes
`emu/charge-screen=1`, and then:

- `fbshim`'s one-byte read of `/dev/aw35615` returns 0 with the byte, as a driver
  read does; `charge_anim` takes a charger only from such a read with the byte 1
  and ADC1 above 500, i.e. the cable byte above. Stock's own reader ignores the count.
- `fbshim` answers the power key's pin `pe31` (`/dev/gpio`, active low) from
  `emu/power-key`. Stock `mq_player` and `mq_ui` do not read it.
- A guest `reboot -f` publishes a restart (`emu/power-request=r`), which a
  [stock-init](stock-init.md#power-events) guest's PID 1 serves as a reboot. A
  direct boot stops, as for `poweroff -f`. As the kernel's, the call does not
  return while the guest is being stopped; before, `S22chargeanim` removed its
  mark after `charge_anim`'s `poweroff -f`.

Without the capability (V2.57, V2.40) the read returns 1, `pe31` is not answered,
and `charge_anim` does not exist. The `reboot -f` restart is not gated: it is the
kernel's behaviour on every profile.

On the screen the [viewer's](../../viewer/docs/usage.md#charging-screen-v273) Power
button presses `pe31`: a tap (150 ms) turns the screen off or on, the hold
(2.2 s) starts the system. Its status says `charging`, and the screen counts as on
while `charge_anim` keeps the backlight up. A power-on that stops at the screen
ends there (`20_boot.sh` reports it instead of waiting for the player). From a
shell: `python3 -m emulator.runtime.gpio hold power` holds the key and
`python3 -m emulator.runtime.gpio release power` lets it go; `BOOT_KEYS=power` holds it
from the power-on, which `charge_anim` counts from its start. `battery set` changes what
it shows; `emu/charging` records its requests (at most 80 % with mark 1, i.e. `CHARGE_PROTECT=1`).

![V2.73 charging screen in the emulator at 50 %](../../docs/images/v273-charging-screen.png)

Seen in a disposable V2.73 stock-init guest (2026-12-22): from the factory test
page's One-tap sleep with the cable connected, stock wrote the mark (`0`, the
default `CHARGE_PROTECT`) and restarted into the screen. A tap turned it off and on;
it charged at 50 % with mark 1 and stopped at 90 %; held 2 s, the system started
and the mark was gone; unplugged, it powered off after about 5 s and the mark
stayed. Without the cable the power-on went on after 1.5 s. Focused
`CI_SCENARIO=stock-init` repeats these steps from a shell, not through the factory page.
What it does not show: a power-on by connecting the cable, charging current or
temperature behaviour, and the screen's timing on a player.

### USB storage mode is not modelled

Entering stock's USB storage mode unmounts the card and configures a USB gadget
through configfs; leaving it syncs and runs the card remove/add helpers
([media library](media-library.md#usb-mass-storage-hypothesis)). There is no UDC
or gadget under qemu-user, and a guest must not mount the VM's configfs, so the
mode switch cannot be driven here. The card side alone can be approximated with
the viewer's SD removal and insertion, which give stock the same remove/add
events. On a player the card's return was observed to answer `0202` only with
`a60a/0010`; that sequence has not been reproduced in the emulator.

## Three independent transport timers

| Layer | Policy | What it establishes |
| --- | --- | --- |
| Stock TCP | Observed alive after 135 seconds of application silence with idle power-off disabled | No observed 120-second stock Link idle cutoff in that scenario |
| Local WS adapter | 20-second WS heartbeat; no Link-idle read deadline | WS liveness is not a firmware idle-power inhibitor |
| Opt-in host LAN bridge | 120 seconds without bytes **in either individual direction**, plus bounded total service lifetime | An adapter timeout, not stock shutdown; upstream notifications alone do not keep a silent phone's direction alive |

The LAN policy is unchanged. Firmware-free loopback tests shorten only the test
deadline, verify cleanup even with server notifications, then reconnect to the
released control slot. The test exposed a cancellation race in nested `wait_for`
tasks; directly awaited reads/drains inside `asyncio.timeout` now let cleanup
finish reliably. No LAN interface is opened by the automated idle tests.
Real phone background/reconnect behavior remains unvalidated. By owner decision
on 2026-09-16, revisit it only if a concrete error appears; it is not a pending
manual gate for this emulator checkpoint. New LAN exposure still requires fresh,
bounded approval.

## Controller rules

1. Keep one owner of the stock single-client connection. On disconnect, mark
   cached playback/queue state stale; do not reset the UI to an invented stopped
   state or increment/decrement a cached queue index.
2. Reconnect with bounded backoff, a new transport and fresh handshake, then read
   settings, current playback and HTTP queue. A successful socket alone is not
   a completed handshake. A read timeout alone does not prove power-off.
3. Never replay a previous toggle, track selection, seek, reset, file mutation
   or partially acknowledged operation after reconnect. Resolve fresh state and
   await a new user action when the old result is uncertain.
4. Do not use periodic fake touches, writes or playback toggles to defeat the
   user's idle policy. Read-only polling may maintain an adapter connection but
   is not a verified way to prevent firmware shutdown.
5. Once this emulator is stopped, a Link command cannot boot its absent process.
   Offer an **explicit local Power** action through the existing viewer lifecycle,
   then reconnect/read state anew. Do not silently restart a physical device or
   label this host-managed boot as stock remote wake.

## Reproduction and validation

```sh
CI_SCENARIO=idle FW_VERSION=2.57 bash ci/integration.sh "$OTA_257"
CI_SCENARIO=idle-usb FW_VERSION=2.57 bash ci/integration.sh "$OTA_257"
# Optional local evidence only; never upload logs as public CI artifacts:
CI_SCENARIO=idle CI_LOGS="$PWD/work/idle/logs" CI_SHOTS="$PWD/shots/idle" \
  FW_VERSION=2.57 bash ci/integration.sh "$OTA_257"
```

This opt-in scenario runs **instead of** the normal always-awake protocol suite.
It creates its own Compose stack/volume and generated three-track media, with no
published ports; validates the six firmware fingerprints; updates only reviewed
settings while the guest is stopped; scans via stock Link; and performs explicit
local lifecycle actions. It never edits live firmware memory, shortens stock
timers, modifies the interactive volume or requires image-only changes.

The long `idle` scenario is separate from `full`: the latter deliberately keeps
the display awake to isolate its other protocol assertions. Run the idle scenario
explicitly when changing connection/power behavior. Before allowing natural
shutdown, it checks BusyBox's dynamic reboot binding to the existing shim.
USB changes are encoded in the tracked setup/shim, not an ad-hoc image edit.
Existing Dockerfile dependencies suffice; normal Compose defaults, published
ports and security confinement are unchanged.

Local V2.57 validation (2026-09-16): focused `idle` with both phases passed TCP/WS
135-second quiet screen-off, reconnect, screen-off play/pause, natural shutdown,
guest-only stop, explicit local boot and new selection/play/pause. Separate
`idle-usb` passed the 310-second powered interval, off/on/off native detection,
guest-libc read ABI and resumed unplugged counting. Firmware-free checks passed
257 Python and 23 JavaScript tests plus four shim builds. Dedicated library-reset
acceptance and the final full ordinary V2.57 regression passed (exit 0), including
PCM, controls, protocol/settings/formats/EOF, scan/reset/SD and preference checks.
This is local validation, not a hosted release gate. Failure history is preserved in
[the research checkpoint](../../research/docs/reports/2026-09-19-protocol-checkpoints.md#idle-reconnect-and-usb-power-investigation-2026-09-16).
