# Vendored: rtl8812eu driver

This directory is a **vendored local copy** of the RTL8812EU Linux driver,
included so this project can be rebuilt independently of upstream availability.

## Provenance

- **Upstream:** https://github.com/svpcom/rtl8812eu
- **Tag:** `v5.15.0.1`
- **Commit:** `48e6e449e089fa954e4e15079bd864039e2960da`
- **Vendored on:** 2026-06-13
- **Upstream `.git` removed** (we track it as plain files in this repo).

## License

GPL-2.0-only. The driver ships **no standalone LICENSE file**; the terms are
stated in the header of every source file (Realtek, "version 2 of the GNU
General Public License"). Those headers are preserved unmodified.

This is a **separate, independent program** (a Linux kernel module) from the
GPL-3.0 wfb-ng code in the rest of this repository. The two are not linked or
combined — they are a **mere aggregate** under GPL §5, kept in this isolated
subdirectory. The driver is **not relicensed** and remains GPL-2.0-only.

## Local modifications

The build platform was changed, to target 64-bit Raspberry Pi (arm64), which
both Pis in this project use, and one kernel-compatibility fix was added:

| File | Change |
|------|--------|
| `Makefile` line 192 | `CONFIG_PLATFORM_I386_PC = y` → `= n` |
| `Makefile` line 194 | `CONFIG_PLATFORM_ARM64_RPI = n` → `= y` |
| `Makefile`, after `-I$(src)/include` | **Added 2026-12-03.** Reads the kernel's `include/net/cfg80211.h` (via `$(srctree)`) and sets `-DRTW_SET_MONITOR_CHANNEL_HAS_NETDEV` when `set_monitor_channel` takes a `struct net_device *` argument. |
| `os_dep/linux/ioctl_cfg80211.c`, `cfg80211_rtw_set_monitor_channel()` | **Added 2026-12-03.** The new signature is used for `>= 6.13` **or** when that flag is set. Upstream checks the kernel version only; the Raspberry Pi OS 6.12.115 kernel already has the 6.13 signature, so the build failed (`-Werror=incompatible-pointer-types`) and DKMS left the RPi5 with no driver after `apt upgrade`. Upstream had no fix (checked 2026-12-03 at the v5.15.0.1 tag). Verified on the RPi5: builds and runs on 6.12.115, video link works. The Ubuntu kernel 6.8.0-1068-raspi (RPi4B) has the same backported signature; verified 2026-12-04: builds and runs there, video link works. |
| `.gitignore` | **Removed.** Upstream's C-dev template ignored `dkms.conf`, which silently dropped that (required) file from our commit. We build via dkms in `/usr/src`, never in-place here, so the ignore rules served no purpose and only caused breakage. |

Apart from that one function signature, no source (`.c`/`.h`) files were modified.

> Note: upstream tracks `dkms.conf` by force-adding it past its own `.gitignore`.
> When re-vendoring, make sure `dkms.conf` is committed (it's required by `dkms add`).

## Re-syncing with upstream (if ever needed)

```bash
git clone --depth 1 -b <tag> https://github.com/svpcom/rtl8812eu.git /tmp/rtl8812eu
cd /tmp/rtl8812eu
sed -i 's/^CONFIG_PLATFORM_I386_PC = y/CONFIG_PLATFORM_I386_PC = n/' Makefile
sed -i 's/^CONFIG_PLATFORM_ARM64_RPI = n/CONFIG_PLATFORM_ARM64_RPI = y/' Makefile
rm -rf .git
# then replace third_party/rtl8812eu/ with this, and update the commit/tag above
```

## Build

See [`../../INSTALL.md`](../../INSTALL.md) §2.1. In short, from this directory:
`sudo ./dkms-install.sh` (prerequisites: `dkms build-essential bc linux-headers-$(uname -r)`).
