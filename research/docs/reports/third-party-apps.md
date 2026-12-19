# Third-party apps in firmware V2.73 — static analysis

Date: 2026-12-17. Source: the stock V2.73 image (`mq_ui` `4565f76f…`, `mq_player` `6e26f341…`,
`usr/project/fiio_init.sh`, `usr/lib/libdisc_hw.so.1`), read with MIPS binutils. **Nothing
here has been executed, in the emulator or on a player.** Everything is *inferred* from code
and strings; addresses are for these exact builds. No public FiiO documentation was known
at the time of analysis.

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
     (DMA3 → I2S3), about a dozen CS43131 ioctls on `/dev/cs43131` and `/dev/cs43131c`, and
     an open/prepare/close of `hw:0,3`. The app then opens the PCM itself. With `self`, the
     app does all of this. The same preparation is available as
     `mq_player --prepare-third-party-audio`.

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

Signatures are not recovered. The library is the vendor's intended interface, so it is
preferable to copying raw ioctl numbers.

## What this enables for this project

- **Custom firmware without flashing.** A diskOS-style player can ship as an app folder,
  with no rootfs repack, no squashfs size cap ([diskOS report](diskos.md)) and no
  signature barrier. Stock comes back on exit, so a failed app cannot brick the player
  (a crash returns to stock; the watchdog is fed while the app runs).
- **On-device services.** An app can run its own daemons. However, the handover kills
  `wpa_supplicant`/`udhcpc`, so an app that needs Wi-Fi must bring the network up itself.
  The stock FiiO Link/HTTP endpoints are gone while it runs.
- **Emulator.** Direct boot has no `fiio_init.sh` loop, so a launch request is ignored.
  The opt-in stock-init boot runs the real script and is the natural test bed.
  Known gaps before an app can run there:
  - `fbshim` passes `0x2000ef07` (touch) and the CS43131 control ioctls through;
  - `mq_player --app` needs `x2000_key`, which exists;
  - managed audio goes through the ioctl PCM path now modelled by `tinyshim`.

  An SDK-style build (cross-compiler flags, sysroot from the rootfs, `readelf -A` check),
  a sample app and an integration scenario would make app development reproducible
  without a player.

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

None of this has run. A stock-init scenario with a minimal soft-float app that starts the
player would settle it.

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
- How a running app, the long-press exit and `third_party_return` behave on a real player
  is untested. So are the interaction with Bluetooth/USB modes, and whether an app may
  restart the stock services itself.
- `libdisc_hw` argument types and return conventions are unknown.
