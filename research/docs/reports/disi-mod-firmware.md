# DISI community firmware (Luxumwww) — source review

Date: 2026-12-17.

**Sources:**
- [Luxumwww/fiio-disc-mod-firmware](https://github.com/Luxumwww/fiio-disc-mod-firmware) at `d2dc7201` (2026-12-09);
- release asset `DISI-021-community-source.zip` (the same tree without the English docs; checksum matched the release `SHA256SUMS`).

**Method:**
- Only source and documentation were read. Nothing was executed. No firmware image, APK or TF package was downloaded.
- Facts about stock V2.73 were checked against our static rootfs.
- "Inferred" marks conclusions that were not read directly.

**Licensing:** code is GPL-3.0-only, documentation CC BY 4.0, the online-music module AGPL. The tree also contains decompiled vendor code. Cite facts and link; do not copy code into this MIT repository.

**Purpose:** reference only. The project's goal is adapting the emulator to V2.73; this review collects techniques we may reuse. Running or supporting the mod is not a goal.

## What it is

The mod changes userland on top of stock **V2.57**. It ships DSP effects, online-music clients, LHDC V5 reception, visualizations, a USB thermal camera, Wi-Fi Direct audio from a phone, ADB and a module manager.

Releases so far:
- DISI-02 (2026-10-26);
- DISI-021 (2026-12-06);
- a TF hot update 021→022 (2026-12-09).

The repository is a release mirror: 9 commits, 3 issues, no pull requests.

## How it gets into the stock system

- **Flashing.** USB Boot / Cloner (Windows) writes only the `rootfs` and `userdata` partitions. Kernel, u-boot and recovery are untouched. Their own README says the complete rebuilt image has not been verified by flashing.
- **Rootfs.** Stock V2.57 (their builder asserts the stock squashfs hash) gets two changes:
  - two lines prepended to `usr/project/fiio_init.sh`: a synchronous prepare script and a background runtime start;
  - a seed directory `usr/project/disc-system-v1`.

  The bulk of the mod lives in `userdata.ubifs`.
- **Injection.** `/usr/data/lib/librt.so.1` is the stock librt with one `DT_NULL` turned into `DT_NEEDED` → `/usr/data/disc-settings/module-ui.so` (`firmware_dev/features/settings-debug/elf_bridge.py`). Stock `fiio_init.sh` exports `LD_LIBRARY_PATH="/usr/lib:…:/usr/data/lib:…"`. Stock librt is in `/lib`, so the copy in `/usr/data/lib` wins, and the module loads into both `mq_ui` and `mq_player`.
- **Hooks.** The module checks whole-file FNV hashes and about 110 sixteen-byte code guards. It then:
  - overwrites GOT entries: UI `usleep`/`mq_send`/`popen`; player `pcm_write`/`pcm_read`/`ioctl`/`opendir` and decoder functions;
  - calls LVGL v8 functions in `mq_ui` by absolute address;
  - `dlopen`s pinned providers: DSP, display composition, visualizations.
- **Module framework** (`firmware-runtime/service`, API 6):
  - `runtime.sh`, a 1 s loop: ADB profiles, enabled services, TF import, backups;
  - `componentctl.sh`: install, rollback, enable;
  - `tf-load.sh`: imports `DISC_MODULES/<id>/<version>/` from the card;
  - `bundle-check.sh`: `ABI=mips32r2-o32-fp64-nan2008`, `BASE=257`, SHA-256 lists. Its own comment says these are not signatures.

## Coupling to V2.57

| Dependency | Where | On V2.73 |
|---|---|---|
| sha256 of `mq_ui` `f9b40d82…` and `mq_player` `a5a67404…` (our V2.57 profile) | bootstrap, `launch.sh`, `mode-policy.sh` | refuses (fails closed) |
| About 437 absolute addresses and 228 code guards: LVGL calls, UI globals such as work mode `0x8e16d4`, return-address checks, PLT/GOT cells, `mprotect` text patches | host and providers | must be re-derived |
| Player context `0x83dfc4` and field offsets (our `keys.player_context`) | DSP binding | context is `0x88b1d4` in V2.73; offsets unverified |
| Tinyalsa `pcm_write` GOT hook for DSP/DoP | player hooks | **breaks**: V2.73 writes through `WRITEI_FRAMES` ioctls (see [2.73 report](../../../firmware/docs/reports/2.73.md#bring-up--2026-12-17)) |
| Patched `bluetoothd` (`86daa803…`) | Bluetooth cover | `bluetoothd` changed in V2.73 (`6b624825…`): refuses |
| `bluealsa` wrapper (`773320d3…`), stock `adbd` hooks | LHDC, ADB | both binaries unchanged in V2.73 (verified) |
| `BASE=257` in module packages | `bundle-check.sh` | all packages rejected |
| `/usr/data/lib` in `LD_LIBRARY_PATH`; stock librt `4192eaea…` | injection | **unchanged in V2.73** (verified 2026-12-17): the mechanism survives the update |
| Work modes ≤ 5 | `ui-mode.c` | V2.73 adds work mode 13 (idle mask) |

The coupling is deliberately fail-closed: after an OTA to V2.73 the bridge stays inert and stock runs (inferred from the checks; not observed on a player).

## Build

- **Toolchain:** Clang/LLD under WSL, linked directly against stock V2.57 libraries.
- **ABI:**
  - hard-float FP64 nan2008 for most code;
  - MIPS32r5 + MSA for the DSP;
  - soft-float for the Go daemons.
- `-z noexecstack` is used everywhere. This is safe for libraries loaded into stock programs, which carry no `PT_GNU_STACK` (inferred). Their standalone `dwp2d` is a hard-float non-executable-stack program, which our [FPU guard](../../../emulator/docs/limits.md#fpu-guard) refuses. It likely works on a player only because it has no FPU branches (inferred).
- **Reproducibility:** the build is not reproducible from the repository. The build workbench, previous stages (only hashes are kept) and machine-specific paths are missing.

## Security observations

- **ADB:** root `adbd` with authentication disabled. Wireless ADB is limited only by an IP allowlist. It is off by default, and a card marker forces USB ADB.
- **TF modules:** unsigned code that runs as root.
- **Credentials:** music-service cookies are stored in plaintext under `/usr/data/disc-runtime/module-data`.
- **Backups:** Wi-Fi passwords and Bluetooth keys go unencrypted to the card.
- **Wi-Fi Direct audio:** the protocol has no authentication.

## Relevance to V2.73's official apps

The repository does not mention V2.73, `app.json`, `libdisc_hw` or `--app`; "1.3.273" is their host component version.

FiiO's [third-party app mechanism](third-party-apps.md) runs a program *instead of* the stock software. That fits the mod's standalone pieces: thermal camera, Wi-Fi Direct receiver, FM, Syncthing. It does not fit the in-process UI/DSP extensions.

Because an app runs as root with a writable `/usr/data`, and the `LD_LIBRARY_PATH` above is unchanged, an app could in principle install the librt bridge without flashing (inferred). This is both a possible delivery path and a trust problem: two unsigned root-code paths.

## What running it in the emulator would take

For reference; not planned.

In priority order. None of this is implemented.

1. **Hash-clean player.** Setup's on-disk key patch changes `mq_player`, and the mod's hash checks would refuse it. An unpatched or in-memory variant is needed. Their guards do not cover the patched address (inferred).
2. **Stock-init boot.** Direct boot does not set the stock `LD_LIBRARY_PATH`, so the bridge never loads; stock-init does. This also needs a `userdata.ubifs` import.
3. **`/proc/<pid>/mem` across guests.** Their mode policy and meters read UI memory there, and under qemu-user the guest base must be accounted for.
4. **MSA on the qemu CPU model, and composition.** MSA for the DSP. For display composition, `/dev/fb1` with DPU layer ioctls `0xc0044701`/`0xc0044702`, or a proven safe fallback.
5. **ABI check.** An FPU-branch opcode scan in `emulator/runtime/abi.py`, so programs like `dwp2d` are judged by content.
6. **Limits documentation.** Record that `mount --bind` of stock binaries is outside qemu-user's model.

## Hardware-only

- DSP CPU budget;
- display composition;
- USB gadget/DAC/DoP;
- the thermal camera;
- LHDC/LDAC;
- Wi-Fi P2P;
- NAND/UBIFS and Cloner flashing;
- V2.57 userland on a V2.73 kernel (a player flashed with DISI after the OTA);
- whether an app-installed bridge survives V2.73's return path.
