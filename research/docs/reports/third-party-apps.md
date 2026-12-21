# Third-party apps in firmware V2.73 — static analysis

Date: 2026-12-17. Source: the stock V2.73 image (`mq_ui` `4565f76f…`, `mq_player` `6e26f341…`,
`usr/project/fiio_init.sh`, `usr/lib/libdisc_hw.so.1`), read with MIPS binutils. **Nothing
here has been executed, in the emulator or on a player.** Everything is *inferred* from code
and strings; addresses are for these exact builds. No public FiiO documentation was known
at the time of analysis. Since 2026-12-19 the supervisor has run in the emulator
([below](#in-the-emulator--2026-12-19)), and an app hosting stock's player has run in the
emulator and on a player ([below](#running-stock-mq_player-from-an-app--emulator-and-player-2026-12-19));
the rest of this section is still static.

## Vendor announcement

On 2026-12-16 a FiiO representative on the Head-Fi DISC thread (post 19351522, read from the
owner's screenshot) wrote that "the open-source matter has finally seen some progress":
everyone can build and share apps "just like developing and installing Android apps". The
photos show the same UI as this build:
- Settings with *App management* after *Update media lib*;
- four Chinese demo apps (an idiom game, a fish tank, a vocabulary trainer, a wooden fish);
- an app icon in the home carousel;
- the uninstall prompt with "TF card files are kept.", which is also in `mq_ui`.

The post also says the new firmware "has not arrived yet". No SDK or source release was
linked.

FiiO published a guide and an example on 2026-12-19. Both agree with the inferences
below; see [V2.73](../../../firmware/docs/reports/2.73.md#vendor-release-and-guide--2026-12-19).

## What it is

V2.73 can install and run a native program from the microSD card. The program does not
run beside the stock software: it **replaces** it. The stock UI and player stop, the
program gets the whole device, and the stock software comes back when it exits. No
reflashing and no signature are involved: the signed OTA package is unchanged. The
program is an ordinary file on the card, and the user installs it from the stock UI.

## Life cycle

1. **Package.** A folder on the card holds `app.json`, the executable and an optional PNG icon.
2. **Install.** In *Browse files*, opening a folder that contains `app.json` asks *Install
   this app?* (`0x45bb08`). The validator `0x43515c` checks the manifest and the executable.
   On success it writes a record to `/usr/data/fiio/third_party_apps.json` (written atomically:
   `mkstemp`, `fsync`, `rename`; `0x434df8`) and shows *App installed / Open it from the
   home screen*. Failure shows *Install failed / Check app.json and the executable*.
3. **List.** The home carousel gains *Third-party app* (`set_menu/app.json`), and Settings
   gains *App management* (list, *Uninstall this app?*). *No apps installed* is the empty state.
4. **Launch.** The UI rechecks the record (*App unavailable* otherwise) and atomically
   publishes a launch request (`0x436124`: `mkstemp` + `link` →
   `/run/fiio-apps/launch`). The request is four lines: executable path,
   `self|managed`, `y|n` power management, `y|n` long-press exit.
5. **Handover.** The rewritten `fiio_init.sh` polls for the request every 100 ms
   (1 s at boot). It:
   - rejects any path outside `/tmp/sdcard/`, a non-canonical directory (`pwd -P`), a
     symlink, or a file that is not executable;
   - stops the stock software: `SIGTERM` to `mq_ui`/`mq_player` with a 0.5 s grace, then
     `SIGKILL`; this also kills `udhcpc`, `wpa_supplicant`, `curl`, `wget`, `bluetoothd`,
     `bluealsa` and `brcm_patchram_plus`;
   - runs `mq_player --app ./<exe> <audio> <power> <long-press>` from the app folder, feeding
     the hardware watchdog every second while it runs;
   - logs the exit status to `/usr/data/fiio/log/process_failed.txt` (app stderr goes there too);
   - restarts the stock software with `FIIO_UI_STARTUP_REASON=third_party_return`, which
     `mq_ui` reads at `0x495548`.
6. **Supervisor.** `mq_player --app` (`0x52d700`) does not start the music player or any
   network service. It forks the app into its own process group and sets
   `PR_SET_PDEATHSIG`, the environment variable `FIIO_APP_AUDIO_MODE` and `execl`. The
   app runs as **root**, with every device and a writable `/usr/data`. Meanwhile the
   supervisor:
   - watches the `x2000_key` input. With long-press exit `y`, a long Power press ends the app:
     `SIGTERM` to the group, then `SIGKILL`;
   - with power management `y`, keeps charging policy (`0x524390`/`0x524100`): reads
     `CHARGE_PROTECT` from `sysconfig.db` (80 % fallback), switches USB-C to sink and disables
     OTG through `/dev/aw35615` and `/dev/sgm41513`, and watches capacity and USB input
     through the ADC;
   - with audio `managed`, first prepares the output (`0x5275b0`): mixer `LO3_MUX` = `LI11`
     (DMA3 → I2S3), fourteen CS43131 ioctls on `/dev/cs43131` and `/dev/cs43131c`, and
     an open/prepare/close of `hw:0,3`. It keeps both DAC descriptors open until the app
     ends; the app then opens the PCM itself. With `self`, the app does all of this.
     `mq_player --prepare-third-party-audio` runs the same steps but then closes the DAC
     descriptors ([audio preparation](#audio-preparation--static-2026-12-19)).

Screen, backlight, sleep and input belong to the app in both modes. The supervisor does
not dim or suspend anything.

## `app.json` (validator `0x43515c`)

```json
{
  "schema_version": 1,
  "name": "Example",
  "executable": "example",
  "icon": "icon.png",
  "audio_mode": "managed",
  "power_manage": "y",
  "long_press_exit": "y"
}
```

| Field | Rule |
|---|---|
| (file) | Under `/tmp/sdcard/`; no CR/LF in the path; `realpath` equals the path (no symlinks); regular; 1–4096 bytes; no NUL; cJSON |
| `schema_version` | Required number, exactly `1` |
| `executable` | Required basename (< 128 chars, only `A–Z a–z 0–9 . _ -`) in the same folder; must be a regular executable file |
| `audio_mode` | `"self"` or `"managed"`; default `self` |
| `power_manage`, `long_press_exit` | `"y"` or `"n"`; default `y` |
| `name` | Optional, 1–127 chars, no CR/LF; defaults to the executable name |
| `icon` | Optional, ends in `.png`, same folder; decoded by the UI's PNG reader |

The registry stores `path`, `name`, `icon`, `self_audio`, `power_manage` and `long_press_exit`.
Code at `0x4356fc` also migrates a single-app file, `/usr/data/fiio/third_party_app` (a path
line and `self`), which is probably the format of an earlier beta.

## Binary requirements

- MIPS32r2 little-endian, o32, **nan2008**. Either dynamically linked against the image's
  glibc 2.29 (`/lib/ld-linux-mipsn8.so.1`) or static.
- **Soft-float**, or hard-float with an executable stack: the player's 4.4.94 kernel kills
  hard-float programs on a taken FPU branch otherwise ([emulator limits](../../../emulator/docs/limits.md#fpu-guard)).
- The card is mounted `-o iocharset=utf8` without `noexec`, so a file on FAT/exFAT is executable.

## `libdisc_hw.so.1` — hardware helper for apps

No stock program links it, and no header ships in the image. Its exports:

| Group | Functions | Backing |
|---|---|---|
| Audio | `disc_hw_audio_open/close/set_rate/set_filter/set_dre/set_attenuation/set_mute/set_power` | `/dev/cs43131`, `/dev/cs43131c`, tinyalsa mixer, lock `/run/disc-hw-audio.lock` |
| Keys | `disc_hw_keys_open/read`, `disc_hw_key_from_code` | `/dev/input/event*` found by `EVIOCGNAME` |
| Display | `disc_hw_screen_set`, `disc_hw_backlight_get/set`, `disc_hw_touch_set_awake` | `/dev/lcd_st77916` ioctls `ef01/ef02`, backlight sysfs, `/dev/cst816t` ioctls `ef03/ef07` |
| Battery | `disc_hw_battery_voltage_uv/current_raw/temperature_decic` | `cw221X-bat` sysfs |

The audio signatures are recovered [below](#libdisc_hwso1-audio); the others are not. The
library is the vendor's intended interface, so it is preferable to copying raw ioctl numbers.

## What this enables for this project

- **Custom firmware without flashing.** A diskOS-style player can ship as an app folder,
  with no rootfs repack, no squashfs size cap ([diskOS report](diskos.md)) and no
  signature barrier. Stock comes back on exit, so a failed app cannot brick the player
  (a crash returns to stock; the watchdog is fed while the app runs).
- **On-device services.** An app can run its own daemons. However, the handover kills
  `wpa_supplicant`/`udhcpc`, so an app that needs Wi-Fi must bring the network up itself.
  On a player, stock did not restart them after the return either (2026-12-19,
  [below](#running-stock-mq_player-from-an-app--emulator-and-player-2026-12-19)).
  The stock FiiO Link/HTTP endpoints are gone while it runs.
- **Emulator.** Direct boot has no `fiio_init.sh` loop, so a launch request is ignored.
  The opt-in stock-init boot runs the real script and now runs apps with
  `power_manage` and `long_press_exit` either way ([below](#in-the-emulator--2026-12-19)).
  Known gaps:
  - `fbshim` passes `0x2000ef07` (touch) and the CS43131 control ioctls through;
  - a managed app does not start: the guest has no `/dev/snd/controlC0`, so the
    supervisor's audio preparation stops at the mixer with status 1
    ([run](#in-the-emulator), 2026-12-19);
  - a static app reads the input files through qemu: at their end it gets 0, never
    `EAGAIN` ([keys](../../../emulator/docs/keys.md#non-blocking-readers-2026-12-19));
  - charging is a recorded request, with no current or battery response
    ([charger control](../../../emulator/docs/idle-power.md#charger-control-v273)).

  An SDK-style build (cross-compiler flags, sysroot from the rootfs, `readelf -A` check),
  a sample app and an integration scenario would make app development reproducible
  without a player.

## Supervisor power path and Power key — static, 2026-12-19

`mq_player` `6e26f341…` only, read with MIPS binutils in the pinned image. Addresses
belong to this fingerprint, as the [diagnostics](../diagnostics.md) do; re-derive
them for another build. Run on 2026-12-19 afterwards ([below](#in-the-emulator--2026-12-19)).

`main` hands `--app` to `0x52d700`, which checks `self|managed` and `y|n`, installs
SIGTERM/SIGINT handlers, opens the Power key (long-press `y`), starts power management
(power `y`) and prepares audio (`managed`), then forks the app.

**Start of power management** (`0x524390`), before the fork. A failure ends the
supervisor with status 1 and the app never starts.
1. Opens `sysconfig.db` read-only for `SELECT CHARGE_PROTECT FROM SYSCONFIG WHERE ID = 1`.
   A non-zero integer turns the 80 % limit on and zero turns it off; any other result
   prints "cannot read charge protection setting, using 80%% limit" and turns it on.
2. Opens `/dev/sgm41513` and `/dev/aw35615` (`O_RDWR|O_CLOEXEC`), and ADC channel 1 with
   stock `adc_open` (`0x520c04`: `/dev/jz_adc_aux_1`, `O_RDWR`, ioctl `0x2000410b`).
   A failure prints "cannot open charging devices".
3. ioctl `0x20004e26` on `aw35615` (sink role), then `0x20004928` on `sgm41513` (charging
   off). Either failure prints "switch USB-C to sink and disable OTG" with `perror`.
4. `fcntl(F_SETFD, FD_CLOEXEC)` on the ADC ("set ADC close-on-exec"), then one tick.

**Tick** (`0x524100`), every 330 ms while the app runs:
1. Reads one byte from `aw35615`. An error or a value above 1: "cannot read USB input
   state". 0 means no USB input.
2. On 1, reads a 4-byte sample from ADC1. A short read or a negative value is an error.
   Up to 500 means no input; above 500, USB input (V2.57's `adc_check` uses 500 too).
3. USB input with the limit on: reads `/sys/class/power_supply/cw221X-bat/capacity`
   (`%d`). Unreadable, outside 0–100, or 80 and above means stop charging. Below 80, or
   with the limit off, means charge.
4. Stop: sends `0x20004928` only if it had switched charging on. Charge: sends
   `0x20004929` and repeats it on the next two ticks.
5. A failed charging request prints "set charge state", sends `0x20004928` ("disable
   charging after failure" if that fails too) and closes the three devices. Any tick
   failure closes them; the supervisor then retries the start every 5 s. The app keeps
   running.

**End** (`0x5245d0`), after the app's process group is gone: stock `adc_close`
(`0x520d70`: ioctl `0x20004116`, then `close`; a failed ioctl leaves the descriptor
open), then `close` on `aw35615` and `sgm41513`. Nothing is restored on the charger: the
restarted stock player's own charging loop takes over.

Request names: stock's own error text calls `0x20004928` `SGM41513_CHARGE_OFF` (perror
at `0x521d70`) and `0x2000492c` `SGM41513_OTG_ON` (`0x521d84`), which the supervisor
does not send. That `0x20004929` switches charging on is *inferred* from this flow and
from stock's charging loop (`0x521a0c`).

**Power key** (`0x52d8d0`). Globs `/dev/input/event*`, opens each with
`O_RDONLY|O_NONBLOCK|O_CLOEXEC` and keeps the first whose `EVIOCGNAME` is `x2000_key`;
none prints "cannot open power key input" (status 1). The loop (`0x52db04`):
- stops on a caught signal (status 128 + its number), or when `waitid(P_PID, app,
  WEXITED|WNOHANG|WNOWAIT)` reports the app's end (its exit status, or 128 + signal);
- `poll(key, POLLIN, 100 ms)`, then `read(key, 256)`. `EAGAIN` and `EINTR` continue.
  End of file, another error, a length that is not a multiple of 16, or
  `POLLERR|POLLHUP|POLLNVAL` print "power key listener failed" (status 1);
- an `EV_KEY` `0x108` with value 1 prints "power key held, returning to stock UI"
  (status 0);
- runs a power tick when 330 ms (5 s after a failure) have passed.

On any of these it sends SIGTERM to the app's process group, checks it ten times at
100 ms, sends SIGKILL if it remains, waits for the app, releases managed audio, ends
power management and closes the key. With long-press `n` no device is opened, and the
`poll` of descriptor -1 is a plain 100 ms wait.

## Audio preparation — static, 2026-12-19

Read with MIPS binutils from `mq_player` `6e26f341…`, `usr/lib/libdisc_hw.so.1` `5355c720…`,
`libtinyalsa.so.1.1.1` `5d94f6b0…` and the V2.73 kernel (`xImage` plaintext `74c021b7…`, the
OTA's own chunk name; vmlinux base `0x80010000`). Addresses belong to these builds. Plain
statements are read from the code; *inferred* marks a meaning the code does not show.
Only the mixer step has run ([below](#in-the-emulator)); nothing has run on a player.

### Managed: `0x5275b0` (`dac_control.c`)

The supervisor calls it after the key and power set-up, before `fork`. A failure ends the
supervisor with status 1, and the app never starts.

1. **Mixer.** tinyalsa `mixer_open(0)` (`/dev/snd/controlC0`, `O_RDWR`),
   `mixer_get_ctl_by_name("LO3_MUX")`, `mixer_ctl_set_enum_by_string(ctl, "LI11")`,
   `mixer_close`.
2. **DACs.** `open("/dev/cs43131", O_RDWR|O_CLOEXEC)` (L), then
   `open("/dev/cs43131c", O_RDWR|O_CLOEXEC)` (R); both opens run before either result is
   checked. The descriptors go to the stock player's DAC slots `0x887980` (L) and
   `0x88797c` (R).
3. **Fourteen ioctls**, in this order. `errno` is cleared before each; a negative return
   with `errno` still 0 counts as success. A `u8` argument is a pointer to one byte.

   | # | fd | Request | Argument | Meaning |
   |---|---|---|---|---|
   | 1 | L | `0x20004d30` | none (0) | power up |
   | 2 | L | `0x80014d38` | `u8` 3 | mode |
   | 3 | R | `0x80014d3c` | `u8` 3 | mode |
   | 4 | L | `0x80014d38` | `u8` 0 | mode: PCM |
   | 5 | R | `0x80014d3c` | `u8` 0 | mode: PCM |
   | 6 | L | `0x80014d34` | `u8` 2 | rate code (48 kHz) |
   | 7 | R | `0x80014d36` | `u8` 2 | rate code |
   | 8 | L | `0x80014d29` | `u8` 0 | width code (32-bit) |
   | 9 | R | `0x80014d32` | `u8` 0 | width code |
   | 10 | L | `0x80014d2d` | `u8` 72 | attenuation, volume A |
   | 11 | L | `0x80014d42` | `u8` 72 | attenuation, volume B |
   | 12 | R | `0x80014d2f` | `u8` 72 | attenuation, volume A |
   | 13 | R | `0x80014d44` | `u8` 72 | attenuation, volume B |
   | 14 | L | `0x20004d2e` | none (0) | unmute |

   The numbers are the MIPS encoding: `_IO('M', n)` is `0x20004d00 | n` and
   `_IOW('M', n, 1 byte)` is `0x80014d00 | n`. The meanings come from stock's own users
   of the same requests (`dac_power_up`, `cs43131_sample_write`, the volume routine
   `0x527c9c`), `libdisc_hw`'s function names and the kernel driver (below).
4. **PCM probe.** `pcm_open(0, 3, 0, &cfg)`, `pcm_is_ready`, `pcm_prepare`, `pcm_close`.
5. Returns 0 with L and R open.

On a failure it prints one line to stderr (the app log, `process_failed.txt`): *cannot open
x2000 mixer*, *cannot route DMA3 to I2S3* (no control, or a non-zero set), *cannot open
CS43131 devices*, *CS43131 ioctl %#lx: %s*, *cannot allocate PCM handle* or *hw:0,3: %s*
(`pcm_get_error`), each prefixed *Third-party audio:*. It then closes the PCM if open, L,
then R, and returns -1. No mute or power-down request is sent.

### PCM probe

This tinyalsa's `pcm_config` is eight words (32 bytes): channels 2, rate 48000,
period_size 1920, period_count 2, format 7, start/stop/silence thresholds 0. Its format
enum puts S16_LE at 0, S24_3LE at 5 and S32_LE at 7; 7 becomes `SNDRV_PCM_FORMAT_S32_LE`
(10), 32 bits. With flags 0 (playback, blocking, no mmap) the kernel sees:

1. `open("/dev/snd/pcmC0D3p", O_RDWR)`, then `SNDRV_PCM_IOCTL_INFO` (`0x41204101`).
2. `HW_PARAMS` (`0xc25c4111`): ACCESS RW_INTERLEAVED (3), FORMAT S32_LE (10), SUBFORMAT
   STD (0); exactly SAMPLE_BITS 32, FRAME_BITS 64, CHANNELS 2, PERIODS 2, RATE 48000;
   PERIOD_SIZE at least 1920. Other intervals are left open.
3. `SW_PARAMS` (`0xc0684113`): tstamp_mode 1, period_step 1, avail_min 1, xfer_align 960,
   start_threshold 1920 (tinyalsa's half-buffer default for 0), stop_threshold 3840,
   silence 0, boundary `0x78000000`.
4. tinyalsa maps the status and control pages (offsets `0x80000000`, `0x81000000`;
   `SYNC_PTR` if refused).
5. `PREPARE` (`0x20004140`), then unmap and `close`. No `DROP` or `DRAIN`.

Closing frees the stream, so only the check remains. Stock's own 48 kHz playback uses
the same 1920 × 2 ([audio](../../../emulator/docs/audio.md)).

### The mixer step without tinyalsa

tinyalsa lists the controls (`ELEM_LIST` `0xc0485510`, `ELEM_INFO` `0xc1105511` each),
finds `LO3_MUX` by name, reads its item names with `ELEM_INFO`, and on a match sends
`ELEM_WRITE` (`0xc2c85513`): a zeroed `snd_ctl_elem_value` with `id.numid` and
`value.enumerated.item[0]` = the index. It requires type ENUMERATED (3).

The index is in the kernel's `as-dsp.c` (Ingenic AudioSystem): sixteen enums at
`0x808f7bac` + `0x48`·k, each with 17 items, no value table, and texts `0x80703250` =
`UNUSED`, `LI0` … `LI15`. Their controls (iface MIXER, info `snd_soc_info_enum_double`,
`0x804e6388` by ksymtab) belong to the DAPM muxes `LO0_MUX` … `LO15_MUX`; a route joins
`LO3_MUX` to *BAIC3 playback*. **`LI11` is item 12.** That the ALSA name is the widget's is
*inferred* from ASoC's naming of mux controls; stock finds the control by that name.

With raw ioctls on `/dev/snd/controlC0` (`O_RDWR`), o32 offsets:
- `snd_ctl_elem_id` (64 bytes): numid 0, iface 4, device 8, subdevice 12, name 16 (44),
  index 60;
- `snd_ctl_elem_info` (272): type 64, count 72, enumerated items 80, item 84, name 88;
- `snd_ctl_elem_value` (712): `value.enumerated.item[0]` at 72.

`ELEM_INFO` with numid 0, iface 2 (MIXER) and name `LO3_MUX` should return the numid,
type 3 and 17 items (ALSA's lookup by name, *inferred* for this kernel; stock lists
instead); item 12 should read back `LI11`. Then `ELEM_WRITE` with that numid and item 12.
The route is kernel state and survives the close.

### Codes and values

- **Rate code** (stock `cs43131_sample_write` `0x527fe4`; library table `0x3338`):
  44100 → 1, 48000 → 2, 88200 → 3, 96000 → 4, 176400 → 5, 192000 → 6, 352800 → 7,
  384000 → 8. Stock sends 2 for any other rate (0 for 3200); the library refuses others.
  The driver writes the byte unchanged to codec register `0x01000B`.
- **Width code** (stock): 32-bit 0, 24-bit 5, 16-bit 10, 8-bit 15; driver register
  `0x01000C`. Managed sends 0, matching S32_LE.
- **Mode** (L `0x38`, R `0x3c`): stock sends its DSD flag, 0 for PCM. In both drivers, 3
  only marks the state "not PCM"; 0 then runs the PCM initialisation, which it skips when
  the state is already PCM. So 3 then 0 forces it (*inferred* purpose).
- **Attenuation**: a byte, 0–255 in the library, written to codec register `0x090002`
  (requests `0x2d`/`0x2f`) or `0x090001` (`0x42`/`0x44`) of each chip, PCM volume A and B
  in the datasheet. Managed and the library's default use 72. At the datasheet's 0.5 dB a
  step, that is −36 dB (*inferred*).
- **Mute** `0x20004d2d`, **unmute** `0x20004d2e`, **power** up `0x20004d30` / down
  `0x20004d2f`: no argument, sent on L only; the left driver applies each to both chips.
  The library maps `set_mute(1)` to `0x2d`, `set_mute(0)` to `0x2e` and `set_power(0)` to
  `0x2f`.
- Not used by managed: **filter** L `0x80014d3e`, R `0x80014d40`, index 0–5 → byte
  `00 80 c0 40 20 02` (the same table in stock and the library); **DRE** L `0x80014d46`, 0
  or 1.

### DAC descriptors in the kernel

- Opening `/dev/cs43131` (`0x804928fc`) switches the `dac_pwr_en` GPIO on, pulses
  `dac_rst`, switches `dac_amp1`/`dac_amp2` off, writes the codec's initial registers and
  marks the state PCM. Its `release` (`0x80492678`) runs the mute path on both chips,
  writes `0xF2` to their register `0x020000` and switches all four GPIOs off. Neither
  counts opens. **Closing the left descriptor cuts the DAC's power.**
- Opening `/dev/cs43131c` (`0x804939e0`) switches the two amp GPIOs on; its `release`
  (`0x804932ac`) only logs.
- The left mode 0 switches the amp GPIOs off and the right mode 0 switches them on, so
  the table's order matters, as does opening L before R.
- *Inferred* from this: while audio plays, keep one L descriptor open and do not open or
  close a second one; a second open resets the codec, and its close powers it down.

### Release at app exit

When the app's process group is gone (`SIGTERM`, up to ten checks at 100 ms, `SIGKILL`,
`waitpid`), `0x52754c` closes L, then R, with no ioctl. Power management then ends and the
key closes. The app's PCM is already closed by its exit. A failed `fork` runs the same
release.

### `--prepare-third-party-audio` and `FIIO_APP_AUDIO_MODE`

- `main` (`0x4089bc`) takes `--prepare-third-party-audio` only as the single argument:
  `0x527be0` calls `0x5275b0`, closes L and R, and exits 0, or 1 on failure. Nothing in the
  image runs it. As closing L powers the DAC down, only the mixer route outlasts it
  (*inferred*): an app in `self` mode must open and configure the DACs itself.
- Only the supervisor's child sets the variable, before `execl`, and only in `managed`:
  `setenv("FIIO_APP_AUDIO_MODE", "managed", 1)`. In `self` it is not set: `fiio_init.sh`
  does not export it, nothing else in the image names it, and `libdisc_hw` imports no
  `getenv`.
- The DAC descriptors are close-on-exec, so a managed app inherits none.

### `libdisc_hw.so.1` audio

Signatures, *inferred* from the code; every function except `close` returns 0 or a
negative errno:

```c
int  disc_hw_audio_open(struct disc_hw_audio **out, unsigned rate);
void disc_hw_audio_close(struct disc_hw_audio *h);          /* NULL is ignored */
int  disc_hw_audio_set_rate(struct disc_hw_audio *h, unsigned rate);
int  disc_hw_audio_set_filter(struct disc_hw_audio *h, unsigned index);   /* 0-5 */
int  disc_hw_audio_set_dre(struct disc_hw_audio *h, unsigned on);         /* 0, 1 */
int  disc_hw_audio_set_attenuation(struct disc_hw_audio *h, unsigned left, unsigned right);
int  disc_hw_audio_set_mute(struct disc_hw_audio *h, unsigned mute);      /* 0, 1 */
int  disc_hw_audio_set_power(struct disc_hw_audio *h, unsigned on);       /* 0, 1 */
```

`open` checks the rate, then opens `/run/disc-hw-audio.lock`
(`O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC`, 0600) and takes `flock(LOCK_EX|LOCK_NB)`; a held
lock gives `-EBUSY`. It then sets the mixer as stock does, opens L and R
(`O_RDWR|O_CLOEXEC`) and sends ioctls 1–14 above, with the rate's code in 6–7 and,
between 13 and 14, a filter or DRE value only if one was set (never at `open`). It has
no PCM step. Errors: `-EINVAL` (bad argument or rate), `-ENOMEM`, `-EBUSY`, `-ENODEV` (no
mixer or control), `-EIO` (route write failed without `errno`), and for a setter while
powered off `-EHOSTDOWN` (147 on MIPS).

`set_rate` and `set_filter` mute, send the pair, then restore the earlier mute state
(staying muted on failure); they do not resend the mode. `set_power(1)` repeats the
sequence and ends muted; `set_power(0)` sends `0x20004d2f`. `close` closes R, L, then the
lock, with no ioctl.

| | `mq_player` managed | `libdisc_hw` |
|---|---|---|
| Lock | none (no reference to the lock file) | `/run/disc-hw-audio.lock` |
| Order | mixer, L, R, ioctls, PCM probe | lock, mixer, L, R, ioctls |
| Rate | 48 kHz only (code 2) | the eight rates above |
| PCM | open/prepare/close probe | none |
| Close | L, then R | R, L, lock |
| Failure | message, status 1, no app | negative errno |

*Inferred*: in `managed` an app should not call `disc_hw_audio_open`. The supervisor holds
no lock, so it succeeds, but its open of L resets the codec and its close powers it down
under the supervisor. The library fits `self`.

### In the emulator

In a disposable V2.73 guest (shims preloaded, guest off), `mq_player
--prepare-third-party-audio` and `mq_player --app /bin/true managed n n` both stopped at
step 1: `openat("/dev/snd/controlC0", O_RDWR)` returned `ENOENT`, *cannot open x2000
mixer*, status 1, no `fork`. The emulator has no ALSA control device.

### Not established

- The codec registers' meaning beyond the datasheet names, mode values other than 0
  and 3, and why stock probes the PCM.
- A managed app playing at another rate: the DAC stays at code 2 (48 kHz) while the PCM
  could run at another rate. FiiO's guide accepts only 48 kHz.
- The ALSA lookup of `LO3_MUX` by name on this kernel.
- Anything on a player.

## In the emulator — 2026-12-19

A disposable V2.73 stock-init guest at commit `17834fc` (disc-doom's `guest.py`, its static
soft-float `fbtest` app), launched with `self y y`:

| Check | Before | `17834fc` |
| --- | --- | --- |
| `power_manage y` | The charging-off ioctl failed (`ENOSYS`); status 1, app never started | App starts; `emu/charging` `0` |
| `long_press_exit y` | `read` returned 0: "power key listener failed", status 1 | Listener runs; supervisor 0.4 % of a core |
| Keys and touch in the app | — | `key 0xfa`, `touch … at 60,60`; upright colour card |
| Play double (the app quits) | — | "Third-party app exited (0)", stock UI back |
| `EV_KEY` `0x108` value 1 appended to `event0` | — | "power key held, returning to stock UI", app got SIGTERM, status 0 |

With `CHARGE_PROTECT=1` and the viewer's USB cable byte at 1, the supervisor's requests
followed the capacity (`battery set`): 100 off, 50 on, 85 off, 79 on; unplugged, off.
`CHARGE_PROTECT` 0 is the database default.

The Power-key press was safe to append here: the stock UI and player were stopped, only
the supervisor and the app read `event0`, the restarted stock opens it at its end, and
`fbshim` blocks a kernel reboot. Stock came back with no power request and kept running.
After the Play-double return, the stock UI opened *Browse files* on a tap, and the stock
player logged `play_ctrl:2` for Play (an empty card has no queue to play).

## Running stock `mq_player` from an app — static, 2026-12-18

Whether an app can host the ordinary player (as a `ui` package does under
snowsky-disc-boot), read from the same builds:

- `main` (`0x4089bc`) jumps to the supervisor (`0x52d700`) when `argv[1]` is `--app`,
  before any zlog, flock, queue or network setup. The supervisor holds no lock or queue
  that a second, ordinary `mq_player` would need.
- It opens `x2000_key` with `open` and finds it by `EVIOCGNAME`, without `EVIOCGRAB`, so
  both processes see the keys. With `long_press_exit: "y"` both react to a long Power.
- It waits only for its direct child (`waitid` on the PID) and, when the app ends, signals
  the app's process group: a player the app started in that group ends with it, before
  `fiio_init.sh` restarts stock. `PR_SET_PDEATHSIG` covers only the app process itself.
- While the app runs, `fiio_init.sh` neither watches nor restarts anything: an app that
  starts the player must restart it itself. The handover has already killed
  `wpa_supplicant` and `udhcpc`; whether the ordinary player brings Wi-Fi back is untested.
- Settings that avoid double control: `power_manage: "n"` (the player runs its own
  charging policy), `audio_mode: "self"`, and a deliberate `long_press_exit`. The app must
  also take the stock UI's role on the `/ui` queue.
- The card: see [card unmount](../../../firmware/docs/reports/2.73.md#card-unmount--static-2026-12-18). V2.57's
  `rm -rf` after a failed unmount would have emptied the card the app runs from; V2.73's
  routine uses `rmdir`.

None of this had run on 2026-12-18. The [next section](#running-stock-mq_player-from-an-app--emulator-and-player-2026-12-19)
records the runs.

## Running stock `mq_player` from an app — emulator and player, 2026-12-19

A throwaway test app did what a boot-layer `ui` package does: it created and drained
`/ui`, started plain `mq_player` (no arguments, in the app's process group) and sent FiiO
Link frames on `/player`. The app was a shell script and a static soft-float helper of our
own. Its `app.json` was `self`, `power_manage` `n`, `long_press_exit` `y`. Media were
generated tones.

- **Emulator:** a disposable V2.73 stock-init guest at `18a3473`, launched through
  `/run/fiio-apps/launch`.
- **Player:** the owner's V2.73 player, which also runs snowsky-disc-boot (its card guard
  comes first in the app's `PATH`). It was reached over ADB
  ([factory test page](../../../firmware/docs/reports/2.73.md#factory-test-page-and-adb--static-and-player-2026-12-19)),
  and the owner ran every step. The tones were at −30 dBFS.

| Check | Emulator | Player |
| --- | --- | --- |
| The player starts and answers on `/ui` | `0105` → `a102`; a folder `0101` plays | Same |
| Output rate (`hw_params`; the emulator's capture) | 44.1 kHz/16-bit at 44100 and 192 kHz/24-bit at 192000, both bit-exact | 44.1 kHz at 44100, 96 kHz at 96000, **192 kHz at 96000** |
| Keys while the app runs | The player ignored them | The player handled them as stock does: `a714` volume 44, then 43; Play paused |
| The app's own `event0` reader | Saw the keys | Saw Volume, Play and `0x108`: nothing grabs the device |
| Power hold | Supervisor exit, status 0, stock back | Same; `mq_ui` back after 3 s, `mq_player` after 8 s |
| FiiO Link/HTTP during the session | `0.0.0.0:12100` and `12103` | Not listening |
| Wi-Fi | Wired `eth1`, not affected | See below |
| Watchdog | — | The app's player printed "WATCHDOG: start failed: Operation not permitted!"; `fiio_init.sh` kept feeding, no reset in 3 min |
| Card | Mounted throughout, a marker file intact, no `rm` or `umount` through `PATH` | Same, with the boot layer's guard in front |
| ADB | — | `adbd` and its `UDC` unchanged through the launch and the return |

Bit-exact means that the 16-bit and 24-bit samples arrived shifted into S32_LE at volume
120. The first 0.3 s of each track is irregular in the capture, with or without an app,
which is an emulator timing effect.

**Wi-Fi on the player.** The handover's `killall` ended `wpa_supplicant` and `udhcpc`, and
`wlan0` kept its address. Neither the app's player during 3 minutes nor stock after the
return started them again. `12100`/`12103` stayed closed under stock too, while
snowsky-disc-server's `7870`/`7871` stayed open. Turning Wi-Fi off and on in Settings
restored both daemons and both ports. This follows from any app launch, not only from
this test.

Other observations:
- Under the plain stock UI, with no app, the player also plays the 192 kHz tone at 96000
  Hz, with headphones in or out. The ceiling is stock's own, not the app's.
- `/ui` also carries the player's replies to a TCP client (`a599`, emulator). A UI must
  ignore them.
- On the player, the `/ui` message `a620` carries the device serial, NB and Wi-Fi MAC. An
  app that logs `/ui` must drop it.
- *Inferred:* the app's player started the Bluetooth firmware loader. Its "Done setting
  line discpline" follows the handover's `killall` in the app log.

**Detached daemon.** The test app also forked a daemon (double `fork`, `setsid`,
`chdir("/")`) that probed FiiO Link on `127.0.0.1:12100` every 5 s. It had `ppid` 1 and
no `PDEATHSIG`, and outlived both the app's exit and stock's restart, in the emulator
and on the player. In the emulator it got answers during the session and after the return,
with one refusal in between (~5 s). On the player it got answers only once Wi-Fi was back
on. So a service such as snowsky-disc-server can run beside stock without the boot layer,
started by an app that exits. It does not start at boot, and the launch stops stock's
playback and Wi-Fi.

**Own output above 96 kHz (player).** A second test app prepared the output itself, with
the [audio preparation](#audio-preparation--static-2026-12-19) sequence in our own code
and rate codes 2, 4, 6 and 8. It then played 3 s of 1 kHz at −18 dBFS through `hw:0,3` at
the same rate:

| Rate | `HW_PARAMS` | 3 s of frames took |
| --- | --- | --- |
| 48000 | 48000, period 1920 | 2.940 s |
| 96000 | 96000, period 3840 | 2.948 s |
| 192000 | 192000, period 7680 | 2.961 s |
| 384000 | 384000, period 15360 | 3.535 s, continuous underruns |

Each rate starts with half a buffer queued, hence slightly under 3 s. The owner heard the
first three at the same pitch. At 384 kHz the generator itself (a soft-float `sin` per
frame) could not keep up, so that rate is not settled. `tinypcminfo -D 0 -d 3` reports
8000–768000 Hz. The 96 kHz ceiling is therefore stock's choice, not the PCM's.

**Differences from the emulator.** These need a fix or an entry in
[limits](../../../emulator/docs/limits.md):
- the app's player listens on `12100`/`12103` without Wi-Fi;
- it ignores keys; the emulator's key patch in its V2.73 `mq_player` is a candidate cause,
  not checked;
- stock plays 192 kHz at 192000, not 96000.

**Consequence.** A music app can host stock's player from an app, and this path was chosen
for the project's music app on 2026-12-19. Its quality is stock's: native rates up to
96 kHz, with higher rates resampled to 96 kHz. The app has to bring Wi-Fi up itself.
Output above 96 kHz would need an output path of its own.

## Unofficial SDK

[linuxct/snowsky-disc-sdk](https://github.com/linuxct/snowsky-disc-sdk) (reviewed at
`8bee464`) is a third-party C SDK for these apps with inferred `libdisc_hw` signatures and a
static 2.73/2.57 comparison. It has no licence, so it is read for facts only. Its claims of
several FiiO Link clients agree with the probe above; its WebSocket `/link` and
`_fiio-link._tcp` claims describe code that the emulator found dormant
([discovery](../../../controller/docs/discovery.md)). Its examples are hard-float with a
non-executable stack, which the player's kernel can kill
([FPU guard](../../../emulator/docs/limits.md#fpu-guard)).

## Risks and open questions

- An installed app runs as root with write access to `/usr/data` (settings, databases,
  logs), so it can change persistent state. Installation is the only trust boundary.
- On a player, an app that hosts stock's player, its long-press exit and
  `third_party_return` worked on 2026-12-19. The return leaves Wi-Fi down
  ([above](#running-stock-mq_player-from-an-app--emulator-and-player-2026-12-19)). The
  interaction with Bluetooth and USB modes is untested, and so is an app restarting the
  stock services itself.
- `libdisc_hw` argument types and return conventions are unknown, except for the audio
  functions.
