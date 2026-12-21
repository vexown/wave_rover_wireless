# wave_rover_wireless — Reproducible Install Guide

A clean, linear runbook to rebuild this digital video link from scratch on fresh
hardware. **Every step here has been verified working** unless tagged ⏳ (pending
verification). For the *why* behind these choices and the troubleshooting story,
see [`SETUP_LOG.md`](SETUP_LOG.md).

> **Link overview:** RTL8812EU radios in monitor mode inject raw 802.11 packets
> (no normal WiFi association). Camera on the robot → encode → wfb_tx → RF →
> wfb_rx → decode → screen on the ground station. The two ends just need the
> **same channel** + the **same key**.

---

## 0. Bill of materials

- 1× Raspberry Pi 4B — **air side** (on the robot), runs Ubuntu (for ROS2), kernel `6.8.0-1068-raspi` (arm64).
- 1× Raspberry Pi 5 — **ground station**, Raspberry Pi OS Bookworm 64-bit.
- 2× **BL-M8812EU2** USB modules (Realtek **RTL8812EU**, enumerate as `0bda:a81a`).
- 1× Raspberry Pi Camera Module 3 (on the air side).
- Per radio: a separate **5 V ≥3 A** supply, two 5.8 GHz antennas, heatsink + fan.

## 1. Build each radio (✅ verified)

The BL-M8812EU2 is a bare module — **power it from a separate 5 V supply, not the
Pi's USB port** (TX peaks ~2.5 A).

| Module pad | Connects to | Wire (from a cut USB-A cable) |
|---|---|---|
| `USB2.0+DP` (D+) | Pi USB **D+** | green — twisted pair, short |
| `USB2.0-DM` (D−) | Pi USB **D−** | white — twisted pair, short |
| `GND` | **Common ground**: Pi GND **and** PSU GND | black |
| `VDD5.0` | **+5 V from separate supply (≥3 A)** | thick (22–24 AWG) |

- Leave the USB cable's **red (Pi 5 V) disconnected** — module is externally powered.
- **Tie PSU ground to Pi ground** or USB won't enumerate. Pins 9–18 are GND (floatable).
- Add a **470–1000 µF bulk cap** across `VDD5.0`/`GND` at the module.
- ⚠️ **Antennas on J0/J1 BEFORE powering** (no-antenna TX can fry the PA). 🔥 Heatsink + fan.

**Verify:** `lsusb` shows `ID 0bda:a81a Realtek Semiconductor Corp. 802.11ac NIC`.

## 2. Air side — Raspberry Pi 4B (Ubuntu)

### 2.1 Install the RTL8812EU driver ✅ *(verified — RPi4B, kernels 6.8.0-1057-raspi and 6.8.0-1068-raspi)*

The driver is **vendored in this repo** at `third_party/rtl8812eu/` (tag
`v5.15.0.1`, already configured for arm64). No internet clone needed — build it
straight from the repo. See [`third_party/rtl8812eu/VENDOR.md`](third_party/rtl8812eu/VENDOR.md)
for provenance/license.

```bash
# Build prerequisites
sudo apt update
sudo apt install -y dkms build-essential bc linux-headers-$(uname -r)

# Build + install from the vendored copy (run from your checkout of this repo)
cd third_party/rtl8812eu
sudo ./dkms-install.sh

# Load it now (it also auto-loads on boot/plug afterwards via udev)
sudo modprobe 8812eu
```

**Verify:**

```bash
lsmod | grep 8812eu                                   # module loaded
ip -br link                                           # new wlxXXXXXXXXXXXX iface appears
IFACE=$(ls /sys/class/net | grep '^wlx')              # our card (Ubuntu MAC-based name)
sudo udevadm info /sys/class/net/$IFACE | grep ID_NET_DRIVER   # => rtl88x2eu
sudo ip link set $IFACE down && sudo iw dev $IFACE set type monitor && sudo ip link set $IFACE up
iw dev $IFACE info | grep type                        # => "type monitor"
```

Notes:
- On Ubuntu the card gets a **MAC-based name** (`wlxXXXXXXXXXXXX`), not `wlan1`.
  Don't hardcode it — wfb-ng autodetects the card by its driver (`rtl88x2eu`).
- The onboard `wlan0` (Broadcom, `brcmfmac`) is the SSH path on the RPi4B —
  leave it alone.
- A noisy dmesg backtrace during a scan (`phydm_*` / `rtw_acs_trigger`) is the
  driver reacting to NetworkManager surveying the card. Harmless; goes away once
  wfb-ng sets the card to monitor mode + NM-unmanaged.

### 2.2 Build + install wfb-ng (from this repo) ✅ *(verified — RPi4B, Ubuntu 24.04)*

Identical flow to the GS (§3.3); the build-dep package names are the same on
Ubuntu `noble` as on Pi OS `bookworm`. The build is **slower on the RPi4B**
(Cortex-A72) — just let it run.

```bash
sudo apt update
sudo apt install -y build-essential libpcap-dev libsodium-dev libevent-dev \
  libgstrtspserver-1.0-dev gstreamer1.0-plugins-base \
  python3-all python3-all-dev python3-pip python3-venv debhelper dh-python \
  fakeroot lsb-release python3-twisted python3-pyroute2 python3-msgpack \
  python3-jinja2 python3-yaml python3-serial python3-future

cd ~/wave_rover_wireless/third_party/wfb-ng    # vendored wfb-ng (see its VENDOR.md)
make deb
sudo apt install -y ./deb_dist/wfb-ng_*_arm64.deb     # package tagged 0~noble
```

### 2.3 Configure + start the drone (air) profile ✅ *(verified — RPi4B)*

The key pair was generated once on the GS (§3.4). Copy the **`drone.key`** half
here (relay through a machine that can SSH both Pis):

```bash
# on a host with SSH to both:
scp rpi5-gs:/etc/drone.key /tmp/drone.key && scp /tmp/drone.key rpi4b:/tmp/drone.key
# on the RPi4B:
sudo install -o root -g root -m 644 /tmp/drone.key /etc/drone.key && rm /tmp/drone.key
# verify it's the EXACT matched key (one bit off = silent link):
sudo sha256sum /etc/drone.key      # must equal the GS's /etc/drone.key hash
```

`/etc/wifibroadcast.cfg` (drone) — RF settings **must match the GS** (§3.4);
differences are the `drone_video` input and that FEC is authoritative here:

```ini
[common]
wifi_channel = 165     # MUST MATCH the GS.
wifi_region = 'BO'     # MUST MATCH the GS.
wifi_txpower = 1000    # 10 dBm, low for bench. THIS one drives the video downlink.

[base]
bandwidth = 20         # MUST MATCH the GS.

[video]
fec_k = 8              # authoritative here (FEC is a TX-side setting)
fec_n = 12

[drone_video]
peer = 'listen://0.0.0.0:5602'   # camera/encoder pushes H.264 in here
```

```bash
# Enable BOTH units (umbrella + worker), drone profile:
sudo systemctl enable wifibroadcast.service
sudo systemctl enable wifibroadcast@drone
sudo systemctl start wifibroadcast@drone
sudo systemctl status wifibroadcast@drone        # => active (running), runs wfb_tx -u 5602
iw dev "$(ls /sys/class/net | grep '^wlx')" info  # => type monitor, channel 165, 10 dBm
```

### 2.4 Make the SD card power-cut-proof (read-only `/boot/firmware`) ✅ *(verified — survived a real battery-dead power cut)*

A robot gets its power **cut** (battery dies, kill switch) — not a clean
`poweroff`. The FAT **boot partition** (`/boot/firmware`, holds `config.txt`) has
**no journaling**, so a power cut mid-write scrambles its allocation table. This
bricked the RPi4B **twice** (corrupt/unreadable `config.txt` → solid green LED,
no boot; recovered each time by `fsck` on the card in a laptop).

The fix: mount `/boot/firmware` **read-only**. Nothing writes there at runtime
(`config.txt`, overlays and the kernel are static between deliberate updates), so
a power cut has nothing to tear. This *eliminates* that whole failure mode — it's
not "fewer writes," it's **zero** writes (no dirty bit, no FAT/FSINFO, no atime).

```bash
sudo cp /etc/fstab /etc/fstab.bak                              # backup
sudo sed -i '/\/boot\/firmware/ s/defaults/defaults,ro/' /etc/fstab
sudo findmnt --verify                                          # expect 0 errors
sudo systemctl daemon-reload
sudo mount -o remount,ro /boot/firmware                        # apply now
findmnt -no OPTIONS /boot/firmware | tr ',' '\n' | grep -x ro  # confirms: ro
```

**Helper script** for both Pis: [`tools/bootfs.sh`](tools/bootfs.sh). Install it once:

```bash
sudo install -m 755 ~/wave_rover_wireless/tools/bootfs.sh /usr/local/bin/bootfs
```

| Command | Does |
|---|---|
| `bootfs status` | read-only right now? read-only at boot (`fstab`)? |
| `bootfs unlock` / `bootfs lock` | writable / read-only again, until the next reboot (the two remount commands below) |
| `bootfs enable` / `bootfs disable` | the `fstab` change above (`ro` at every boot), or its reverse; also applied right away |

Tested on the RPi5 on 2026-12-05 (`status`, `unlock`, `lock`) and installed on
the RPi4B the same day (`status` reads its Ubuntu `fstab` line correctly). `enable` /
`disable` were tested only on copies of both Pis' `fstab`; the RPi5's `fstab`
was changed by hand with the commands above.

**To edit `config.txt` later** (camera/kernel tweaks) unlock it briefly
(`bootfs unlock` … `bootfs lock`, or by hand as below). A kernel update needs the
same unlock (see "Kernel update policy" in §3.2):

```bash
sudo mount -o remount,rw /boot/firmware
sudo nano /boot/firmware/config.txt
sudo mount -o remount,ro /boot/firmware
```

> Verified the hard way: the robot battery died mid-session (hard power cut) and
> the Pi **booted clean** — `/boot/firmware` still `ro`, `config.txt` intact, no
> fsck. The ext4 *root* is journaled so it self-recovers; for full power-cut
> immunity an **overlayroot** read-only root is the next-session upgrade. The GS
> has the same `ro` boot partition since 2026-12-05 (§3.5).

## 3. Ground station — Raspberry Pi 5 (Raspberry Pi OS Bookworm 64-bit)

### 3.1 Flash the OS ✅ *(verified — RPi5)*

Use **Raspberry Pi Imager**: Device = Raspberry Pi 5, OS = **Raspberry Pi OS
(64-bit) Desktop** (Bookworm). Before writing, open ⚙️ "Edit Settings" and set:
**hostname**, **enable SSH**, **username/password**, your **home WiFi** (so you
can SSH in headless over the *onboard* WiFi — the BL-M8812EU2 stays free for
wfb-ng), and **locale**.

> ⚠️ Must be **64-bit (`aarch64`)**, not 32-bit. The vendored driver's Makefile
> targets arm64 (`CONFIG_PLATFORM_ARM64_RPI = y`); a 32-bit (armhf) kernel is
> the wrong platform. Keeping both Pis on arm64 also means **one identical
> driver build** on both ends.

Boot it, then verify from your machine and on the Pi:

```bash
ping <hostname>.local && ssh <user>@<hostname>.local   # from your machine
uname -m                                               # on the Pi => aarch64
cat /etc/os-release | grep PRETTY                      # => Debian 12 (bookworm)
```

Then bring it up to date **before** building the driver, so DKMS builds it for
the kernel the Pi will actually run, and reboot:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo reboot
```

Once the GS works, hold the kernel packages (§3.2, "Kernel update policy").

### 3.2 Install the RTL8812EU driver ✅ *(verified — RPi5, kernel 6.12.75+rpt-rpi-2712; again on a fresh install 2026-12-04, 6.12.119+rpt-rpi-2712)*

Same vendored driver as the air side — **identical build on arm64**. The only
OS difference from Ubuntu (§2.1) is the **kernel-headers package name**: on
Raspberry Pi OS the headers come from the `linux-headers-rpi-2712` (Pi 5) and
`linux-headers-rpi-v8` metapackages, not `linux-headers-$(uname -r)`. On the
fresh install of 2026-12-04 they were already there after `apt full-upgrade`
(§3.1), matching the running kernel.

```bash
# Clone this repo (HTTPS — no GitHub SSH key needed on a fresh Pi)
cd ~ && git clone https://github.com/vexown/wave_rover_wireless.git
cd wave_rover_wireless

# Build prerequisites (the kernel headers are already on Pi OS, see above)
sudo apt update
sudo apt install -y git dkms build-essential bc

# Confirm the headers match the running kernel (bites people on Bookworm)
ls -d /lib/modules/$(uname -r)/build      # must exist and resolve
# Missing? -> sudo apt install -y linux-headers-rpi-2712
# (Do NOT use `raspberrypi-kernel-headers`, the old name earlier notes gave: on a
#  2026-12-04 fresh install it only brought headers for the old 6.1.21 kernels.)

# Build + install from the vendored copy, then load it
cd third_party/rtl8812eu
sudo ./dkms-install.sh
sudo modprobe 8812eu
```

**Verify:**

```bash
lsmod | grep 8812eu                                   # module loaded
ip -br link                                            # new wlan1 appears
sudo udevadm info /sys/class/net/wlan1 | grep ID_NET_DRIVER   # => rtl88x2eu
sudo ip link set wlan1 down && sudo iw dev wlan1 set type monitor && sudo ip link set wlan1 up
iw dev wlan1 info | grep type                         # => "type monitor"
```

Notes:
- On **Pi OS the card is named `wlan1`** (not `wlxXXXX` like Ubuntu in §2.1).
  Either way wfb-ng autodetects by driver (`rtl88x2eu`), so the name doesn't matter.
- The onboard `wlan0` (Broadcom) is the SSH path on the RPi5 — leave it alone.
- Bookworm now ships a **6.12** kernel. The vendored driver builds on it, but
  from 6.12.115 only with our `set_monitor_channel` fix (`third_party/rtl8812eu/VENDOR.md`).
- `dkms-install.sh` (upstream's script) also **disables IPv6**: it appends three
  `disable_ipv6` lines to `/etc/sysctl.conf` and applies them. Running it twice
  appends them twice (harmless).

> ⚠️ **Kernel updates and DKMS.** The driver is an out-of-tree module built for
> one exact kernel version. DKMS is supposed to rebuild it automatically when
> `apt` installs a new kernel — **but only if the matching kernel headers are
> present at that moment.** On Pi OS the kernel image and headers are separate
> packages and can drift, so after an `apt upgrade` you may boot a new kernel
> with **no driver** (symptom: `wlan1` gone, `modprobe 8812eu` →
> `Module ... not found in directory /lib/modules/<new-ver>`). Recovery:
>
> ```bash
> sudo apt install -y "linux-headers-$(uname -r)"   # headers for the RUNNING kernel
> sudo dkms autoinstall                              # rebuild the module for it
> sudo modprobe 8812eu
> ```
>
> `dkms status` should then list the module as `installed` for your current
> `uname -r`.
>
> If `dkms autoinstall` fails even with the headers present, the new kernel changed
> an API the driver uses: read `/var/lib/dkms/rtl88x2eu/5.15.0.1/build/make.log`
> for the first `error:`. A failed DKMS build also makes `apt upgrade` report errors
> for the kernel packages; once the module builds, `sudo dpkg --configure -a` finishes
> them. Seen 2026-12-03 on the RPi5 (kernel 6.12.115, `set_monitor_channel`) and on
> the RPi4B (Ubuntu 6.8.0-1068, same function), fixed in the vendored driver (`third_party/rtl8812eu/VENDOR.md`). A Pi installed before
> that fix still has the old source in `/usr/src/rtl88x2eu-5.15.0.1`: copy the fixed
> `Makefile` and `os_dep/linux/ioctl_cfg80211.c` there, then run the recovery above.

#### Kernel update policy: hold the kernel, update it on purpose

Even with the headers in place, a new kernel can change an API this out-of-tree
driver uses, and the build fails. Upstream fixes these from time to time (its
history has fixes for 6.12, 6.17 and 6.18), and Raspberry Pi kernels sometimes
get a newer API early, as 6.12.115 did. The failure only shows after the
reboot, as a missing radio and no video. On Pi OS the new kernel also replaces
the boot image when it's installed, so going back to the old one is awkward.

So the **kernel packages are held** and everything else updates normally with
`apt upgrade`. The kernel is updated on purpose, at the bench, when there is
time to test:

```bash
# RPi5 (Pi OS): the kernel metapackages that pull in new kernel versions
KPKGS="linux-image-rpi-2712 linux-image-rpi-v8 linux-headers-rpi-2712 linux-headers-rpi-v8"
sudo apt-mark hold $KPKGS            # normal state
apt-mark showhold                    # check what is held

# Deliberate kernel update:
bootfs unlock                        # /boot/firmware is read-only (§3.5); the kernel is copied there
sudo apt-mark unhold $KPKGS
sudo apt update && sudo apt upgrade
sudo dkms status                     # BEFORE rebooting: the newest kernel must show "installed"
# not installed -> do not go to the field; read make.log (above) and fix the driver first
bootfs lock
sudo reboot
# after the reboot: wlan1 in monitor mode, video on the GS (§7), then hold again:
sudo apt-mark hold $KPKGS
```

**RPi4B (Ubuntu)**: the kernel metapackages have other names
(`linux-raspi` is not installed there):

```bash
KPKGS="linux-image-raspi linux-headers-raspi"
```

The same steps apply, with two differences:

- **`unattended-upgrades` is enabled** on the RPi4B (Ubuntu default) and runs
  daily. It skips held packages, so the hold also stops kernels arriving that way.
- **`/boot/firmware` is read-only** (§2.4). Ubuntu's `flash-kernel` copies the new
  kernel, initrd and boot firmware there, and on a read-only partition it fails
  with `Read-only file system`: the kernel installs, but the Pi keeps booting the
  old one and `flash-kernel` is left half-configured. This happened on
  2026-11-11. Unlock the partition for the update, and keep a copy of the
  running kernel there first, because `flash-kernel` can run twice in one
  `apt` run and its second run overwrites `vmlinuz.bak` / `initrd.img.bak` with
  the new files:

```bash
# RPi4B deliberate kernel update, before "sudo apt upgrade":
sudo mount -o remount,rw /boot/firmware
sudo cp /boot/vmlinuz-$(uname -r)    /boot/firmware/vmlinuz.old-kernel
sudo cp /boot/initrd.img-$(uname -r) /boot/firmware/initrd.img.old-kernel
# ... unhold, upgrade, check dkms status as above ...
sudo mount -o remount,ro /boot/firmware           # before the reboot
```

If the new kernel does not boot: SD card in a PC, on the `system-boot` (FAT)
partition copy `vmlinuz.old-kernel` over `vmlinuz` and `initrd.img.old-kernel`
over `initrd.img`.

### 3.3 Build + install wfb-ng (from this repo) ✅ *(verified — RPi5)*

No `make install`; on Debian/Pi OS you build a `.deb` from this repo and
`apt install` it (keeps us self-contained — no external apt repo).

```bash
# Build dependencies
sudo apt update
sudo apt install -y build-essential libpcap-dev libsodium-dev libevent-dev \
  libgstrtspserver-1.0-dev gstreamer1.0-plugins-base \
  python3-all python3-all-dev python3-pip python3-venv debhelper dh-python \
  fakeroot lsb-release python3-twisted python3-pyroute2 python3-msgpack \
  python3-jinja2 python3-yaml python3-serial python3-future

# Build the .deb (compiles the C binaries, then packages via stdeb — needs internet)
cd ~/wave_rover_wireless/third_party/wfb-ng    # vendored wfb-ng (see its VENDOR.md)
make deb

# Install it via apt (pulls runtime deps like socat). Ignore the harmless
# "Download is performed unsandboxed ... Permission denied" apt note.
sudo apt install -y ./deb_dist/wfb-ng_*_arm64.deb
```

> Since the 2026-07-02 restructure the vendored tree has no `.git` of its own,
> so the package builds as version **`0.0.0`** (hermetic — independent of this
> repo's git state). Fresh install: no difference. **Re**installing over an
> older, higher-versioned build: apt sees a "downgrade" — add
> `--allow-downgrades`, or pick a version yourself: `VERSION=1.0 make deb`.

> `python3-all-dev` is required — the generated Debian package build-depends on
> it (`dpkg-checkbuilddeps: error: unmet build dependencies: python3-all-dev`)
> and the build aborts without it.

The package drops `/etc/default/wifibroadcast` (NIC autodetect) and the
`wifibroadcast@.service` systemd unit, but **not** `/etc/wifibroadcast.cfg` —
you create that next.

### 3.4 Configure + start the ground station ✅ *(verified — RPi5)*

> **Reinstalling an existing GS** (new or wiped SD card): do **not** run
> `wfb_keygen` — new keys no longer pair with the robot, which keeps the old
> `drone.key`. Restore these files from a backup of the old card instead, then do
> step 3 below:
> `/etc/gs.key`, `/etc/drone.key`, `/etc/wifibroadcast.cfg`,
> `/etc/modprobe.d/wfb.conf`, `~/play.sh`. Check that `sudo sha256sum /etc/gs.key`
> matches the old install's hash. Done this way on 2026-12-04 (hash matched, the
> robot's video came through with no change on the robot). `wifibroadcast@gs`
> fails to start while the radio is unplugged (no interface for `--wlans`); it
> starts by itself at the next boot with the radio in.

```bash
# 1. Generate the matched key pair ONCE (here on the GS).
#    Keep gs.key here; drone.key gets copied to the air side (§4).
cd /etc && sudo wfb_keygen        # writes /etc/gs.key + /etc/drone.key

# 2. Create /etc/wifibroadcast.cfg  (use `sudo nano` — heredoc paste over SSH
#    can hang on the shell's `>` continuation prompt).
```

`/etc/wifibroadcast.cfg` — we set the RF/FEC knobs **explicitly** (not relying on
master.cfg defaults) so they're visible and easy to tune later:

```ini
[common]
wifi_channel = 165     # 5825 MHz (5.8 GHz). Must MATCH the drone.
wifi_region = 'BO'     # CRDA region. Must MATCH the drone.
wifi_txpower = 1000    # 8812eu: dBm*100 -> 10 dBm (~10 mW). LOW for close-range
                       # bench testing; raise for range (e.g. 2000 = 20 dBm).
                       # NB: GS only TXes the uplink; the drone's txpower governs
                       # the video downlink. iw confirms this value (10 dBm).

[base]
bandwidth = 20         # channel width 20 or 40 MHz. Must MATCH the drone.

[video]
fec_k = 8              # data packets per FEC block
fec_n = 12             # total per block -> recovers up to 4 lost packets/block.
                       # NB: FEC is a TX-side setting; the RX takes FEC from the
                       # drone's session packet, so the DRONE copy is authoritative.

[gs_mavlink]
peer = 'connect://127.0.0.1:14550'

[gs_video]
peer = 'connect://127.0.0.1:5600'   # local video sink on the RPi5
```

`/etc/modprobe.d/wfb.conf`:

```ini
options cfg80211 ieee80211_regdom=RU
options 8812eu rtw_tx_pwr_by_rate=0 rtw_tx_pwr_lmt_enable=0
```

```bash
# 3. Enable + start the gs service (NIC is autodetected by driver -> wlan1).
#    wfb-ng uses TWO units: an umbrella `wifibroadcast.service` (WantedBy
#    multi-user.target -> starts at boot) and the worker `wifibroadcast@gs`
#    (WantedBy the umbrella). You must enable BOTH or it won't start on boot.
sudo systemctl enable wifibroadcast.service   # umbrella (boot -> pulls in @gs)
sudo systemctl enable wifibroadcast@gs        # worker profile
sudo systemctl restart wifibroadcast@gs
sudo systemctl status wifibroadcast@gs        # => active (running)
```

**Verify the radio is tuned to 5.8 GHz in monitor mode:**

```bash
iw dev wlan1 info        # => type monitor, channel 165 (5825 MHz)
wfb-cli gs               # live link dashboard (q to quit); counters 0 until the air side TXes
```

`active (running)` + `channel 165 (5825 MHz)` = the receive half of the link is
done. Counters stay at 0 until the RPi4B air side is transmitting (§4/§5).

**Confirm it survives a reboot** (a GS gets power-cycled, so this matters):

```bash
sudo reboot
# reconnect, then with NO manual steps:
iw dev wlan1 info        # should ALREADY be type monitor, channel 165, 10 dBm
```

If after reboot the card is in `type managed` instead, the service lost a boot
race against USB enumeration of `wlan1`. `Restart=on-failure` (5s) usually
self-heals it within seconds; if not, bind the umbrella to the interface by
uncommenting/adapting the `Requires=`/`After=sys-subsystem-net-devices-<iface>.device`
lines in `/lib/systemd/system/wifibroadcast.service`.

### 3.5 Read-only boot partition ✅ *(verified — RPi5, 2026-12-05)*

Same as the RPi4B (§2.4): a handheld gets its power cut too, and a cut while the
FAT boot partition is being written can leave the Pi unbootable. Install
`bootfs` (§2.4) and make `/boot/firmware` read-only:

```bash
sudo install -m 755 ~/wave_rover_wireless/tools/bootfs.sh /usr/local/bin/bootfs
bootfs enable        # done by hand on 2026-12-05 with the §2.4 commands, same result
bootfs status        # now: read-only, at boot: read-only
```

Anything that writes there needs `bootfs unlock` first and `bootfs lock` after:
editing `config.txt`, a kernel update (§3.2), and an `apt upgrade` that updates
the boot firmware package (`raspi-firmware`). Without the unlock, expect `apt`
to fail for that package with `Read-only file system`, as `flash-kernel` did on
the RPi4B (§3.2). Not yet seen on the RPi5: Pi OS's kernel hook
(`z50-raspi-firmware`) copies the kernel and initramfs into `/boot/firmware`.

This protects only the boot partition. The main (ext4) partition stays
writable while the GS is still being developed; making it read-only too
(Pi OS: `raspi-config` → Performance → Overlay File System) is planned for when
the GS setup is stable. Until then, shut the GS down (Pi 5 power button) before
switching its battery off when possible.

### 3.6 Xbox 360 controller → robot (`controller-tx.service`) ✅ *(verified — RPi5 → RPi4B, 2026-12-05)*

The Xbox 360 Wireless Receiver (USB `045e:0719`) plugs into the GS. The
kernel's own `xpad` driver handles it and creates `/dev/input/js0`. Nothing to
install. The user needs the `input` group to read it
(`id -nG`; Pi OS's default user has it).

[`control/controller_tx.py`](control/controller_tx.py) reads the controller
and sends its state every 20 ms as one UDP packet over the wfb tunnel to the
robot (`10.5.0.2:5800`). On the robot, `pi_uart_bridge` (wave_rover_pi repo)
passes it on to the ESP32 and stops the robot when packets stop. Why 20 ms:
SETUP_LOG.md, 2026-12-05 tunnel test.

The script's axis/button numbers are those of `xpad` (measured 2026-12-05).
They are specific to `xpad`: with another driver, re-measure them.

```bash
cd ~/wave_rover_wireless && git pull
sudo install -m644 control/controller-tx.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now controller-tx
journalctl -u controller-tx -f    # "controller connected", "sending to the robot"
```

The service runs the script from the repo clone, so after a `git pull` only
`sudo systemctl restart controller-tx` is needed.

**Treasure hunt game** ([`control/game.py`](control/game.py)) ✅ *(screen,
buttons, station markers and hand signs verified on the robot, 2026-12-12/13;
poses and faces not yet)*.
The kids' game on the GS screen: the robot's video full screen with Polish
text telling them what to do next. 4 stations carry ArUco markers
(DICT_4X4_50, IDs 1-4, 5 cm); when the camera sees one, the screen shows its
challenge. Each station is won by showing its sign to the camera, read by
MediaPipe: a hand sign (stations 1 and 3), a pose (2) or a face (4); every
station can also be won by the operator:
hold BACK + press START ("pass"). Either way the robot draws that station's
digit of the padlock code with its RoArm-M3 arm; hold BACK + press GUIDE
("redraw") draws the last one again.
It reads the same controller as `controller_tx.py` (both can read `js0` at
once) and sends each request to the same robot address and port, repeated
for 1 s; how the request travels on, the screen texts and why is in the
script's header. BACK/START/GUIDE numbers measured 2026-12-12 under `xpad`.
It uses `play.sh`'s pipeline (§5.2 of ARCHITECTURE.md) and the same UDP port,
so stop `play.sh` first. Needs what `play.sh` needs, pygame and the Python
GStreamer bindings (both already on Pi OS), OpenCV with its ArUco module, and
MediaPipe with its three models:

```bash
sudo apt install -y python3-opencv
python3 -c "import cv2; print(cv2.__version__, hasattr(cv2, 'aruco'))"   # 4.6.0 True on bookworm

# MediaPipe in a venv (pip may not install into Pi OS's Python), seeing the system's packages
python3 -m venv --system-site-packages ~/game-venv
~/game-venv/bin/pip install --no-deps mediapipe==1.3.0
~/game-venv/bin/pip install "absl-py~=2.3" "flatbuffers~=25.9"
M=https://storage.googleapis.com/mediapipe-models
mkdir -p ~/models && cd ~/models
wget $M/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task
wget $M/pose_landmarker/pose_landmarker_full/float16/latest/pose_landmarker_full.task
wget $M/face_landmarker/face_landmarker/float16/latest/face_landmarker.task
cd -
```

- **`--no-deps`:** MediaPipe's package asks for `opencv-contrib-python`, a
  newer OpenCV from pip. In the venv it would hide the apt OpenCV 4.6, whose
  ArUco functions `game.py` calls (newer OpenCV renamed them). The two
  packages added by hand are what its vision part needs to import; the rest
  of its list (matplotlib, sounddevice, `certifi`, already on Pi OS) is for
  drawing helpers, audio and downloads. Checked 2026-12-13: cv2 4.6.0, numpy
  1.24.2 (both apt), mediapipe 1.3.0, all three models load.
- **1.3.0:** the MediaPipe 1.x releases have Linux aarch64 wheels (glibc 2.28
  or newer; bookworm has 2.36); 1.3.0 is the version tested.
- **The models**, read by `game.py` from `~/models/`: the Gesture Recognizer
  (hand signs, 8.4 MB; Google publishes it only as float16), the Pose
  Landmarker "full" (body points, 9.4 MB; the middle of three sizes, "heavy"
  is slower still) and the Face Landmarker (face points and expression
  scores, 3.8 MB).

The padlock code is never in the repo. It goes into a file on the GS, which
the game reads when it is started without a code (one line, e.g. 1538; readable
only by the user):

```bash
mkdir -p ~/.config/treasure-hunt
(umask 077 && echo 1538 > ~/.config/treasure-hunt/code)
```

**Desktop icon**, so the game starts with a tap on the touchscreen, without a
PC or a network (the game itself needs neither):

```bash
cat > ~/Desktop/treasure-hunt.desktop <<EOT
[Desktop Entry]
Type=Application
Name=Poszukiwanie skarbu
Exec=$HOME/wave_rover_wireless/control/game-start.sh
Icon=applications-games
Terminal=false
EOT
chmod +x ~/Desktop/treasure-hunt.desktop
```

[`control/game-start.sh`](control/game-start.sh) runs `game.py` with the
venv's Python and writes everything it prints to `~/game-logs/<date>_<time>.log`.
To end the game, hold a finger on the screen's top left corner for 3 s (or
press Esc or q on a keyboard). Starting it again starts a new game.

Or by hand over SSH, with the venv's Python; a code on the command line is
used instead of the file:

```bash
cd ~/wave_rover_wireless && git pull
~/game-venv/bin/python3 control/game.py         # code from the file; "controller connected", "video arriving", one line per station seen, sign held and press
~/game-venv/bin/python3 control/game.py 1538    # code given here
```

### 3.7 Robot's GPS position on the GS (`gpsd`) ✅ *(verified — RPi5 → RPi4B GNSS module, 2026-12-08)*

The robot reads its GNSS module and sends the NMEA sentences GGA, RMC, GSA and
GSV by UDP over the wfb tunnel to the GS, `10.5.0.1:5801` (wave_rover_pi
repo, `PI_SETUP.md` §4, `gps_parser_node`). On the GS, `gpsd` receives them
and serves the position to map programs (§3.8) on its standard port 2947.

```bash
sudo apt install -y gpsd gpsd-clients
sudo sed -i 's|^DEVICES=.*|DEVICES="udp://0.0.0.0:5801"|' /etc/default/gpsd
sudo mkdir -p /etc/systemd/system/gpsd.socket.d
printf '[Socket]\nFreeBind=true\n' | sudo tee /etc/systemd/system/gpsd.socket.d/freebind.conf
sudo systemctl daemon-reload && sudo systemctl restart gpsd.socket
```

- **`0.0.0.0`, not `10.5.0.1`:** the tunnel interface `gs-wfb` exists only
  once wfb-ng is up. Binding a UDP socket to `10.5.0.1` before that fails;
  `0.0.0.0` (every interface) does not. It also means anything that reaches
  the GS on another network (its WiFi) and sends to UDP 5801 shows up as the
  robot's position.
- **`gpsd` starts on demand:** Pi OS enables `gpsd.socket`, which listens on
  `127.0.0.1:2947` and `[::1]:2947` and starts `gpsd.service` when the first
  client connects.
- **`FreeBind=true`:** without it, `gpsd.socket` fails at boot with
  `Failed to create listening socket ([::1]:2947): Cannot assign requested
  address` (the IPv6 loopback address is not configured yet at that point),
  and no client ever gets a position. `man systemd.socket`: FreeBind lets a
  socket listen "on specific IP addresses before those IP addresses are
  successfully configured on a network interface".

Check (robot on, link up):

```bash
systemctl is-active gpsd.socket      # active, also after a reboot
gpspipe -w -n 12                     # DEVICE "udp://0.0.0.0:5801" with "driver":"NMEA0183",
                                     # then TPV (position) and SKY (satellites) reports
gpspipe -r -n 10                     # the raw sentences: $GNRMC, $GNGGA, $GNGSA, $GPGSV, ...
```

TPV `"mode":1` means no fix (indoors). `gpsd` sends SKY reports (satellite
count, DOPs) only when it gets GSV sentences; it takes the satellites in use
from GSA.

### 3.8 Offline map: FoxtrotGPS with our own tiles ✅ *(verified — RPi5, 2026-12-10)*

FoxtrotGPS shows map tiles (256-pixel pictures, one per square of a fixed
grid) and the position from `gpsd` (§3.7). It keeps the tiles of each map
source as `<cache dir>/<zoom>/<x>/<y>.png`; with "Auto download map tiles"
off it shows only the tiles already there. The tiles come from a PC (§9):
the OSM tile servers' usage policy does not allow bulk or offline
downloading (https://operations.osmfoundation.org/policies/tiles/), and in
the field there is no internet.

```bash
sudo apt install -y foxtrotgps
mkdir -p ~/Maps/Offline
# on the PC, after rendering (§9):
rsync -a ~/osm-tiles/offline/ <user>@<gs-host>:Maps/Offline/
```

In FoxtrotGPS: **Configuration** → page **[3/3]** → **Map Types** →
**New...**, all fields filled:

| Field | Value |
|---|---|
| Name | `Offline` |
| URI | `http://127.0.0.1:9/%d/%d/%d.png` — FoxtrotGPS needs a URI with three `%d`; this one points at a closed local port, so a download attempt fails at once and goes nowhere |
| Cache Dir | `/home/<user>/Maps/Offline` (full path) |
| xyz instead of zxy | unticked |

Then pick **Offline** under **Current Map** and untick **Auto download map
tiles**. Check: `gsettings get org.foxtrotgps repos` lists
`'Offline|http://127.0.0.1:9/%d/%d/%d.png|/home/<user>/Maps/Offline|0'`,
`gsettings get org.foxtrotgps auto-download` gives `false`.

Where no tile was rendered, FoxtrotGPS shows a white square. The tiles of §9
(all of Poland up to zoom 14, one 20 × 20 km area up to zoom 17) are 298,901
files, 3.2 GB on the card. FoxtrotGPS's GPS display (satellite count, HDOP)
with a fix: ⏳ not seen yet.

### 3.9 USB current limit with the UPS power supply ✅ *(verified — RPi5, 2026-12-12)*

The handheld runs on a Waveshare UPS Module 3S: its 5 V output (rated 5 A) goes
straight into the Pi's USB-C. The UPS does not announce itself over USB-PD, so
the Pi cannot tell it is a strong supply and keeps its USB ports at the low
current limit. The Raspberry Pi documentation (Raspberry Pi hardware page,
"Power supply" → "Typical power requirements") gives 600 mA in total for all
USB devices with such a supply, against 1.6 A with a 5 A supply. The screen's
power and touch cables and the Xbox receiver are on the Pi's USB (the radio's
USB is data only, §1), and together they trip the low limit.

Symptom without this step: every few seconds the whole screen goes black and
the Xbox receiver drops off USB and comes back blinking (`dmesg`:
`usb 3-2: USB disconnect`), which ends `controller_tx.py`'s and `game.py`'s
connection to the controller each time.

Tell the Pi the supply can deliver the higher limit:

```bash
bootfs unlock
printf "\n# UPS Module 3S gives 5V 5A without USB-PD: allow the higher USB current limit (screen + receiver)\nusb_max_current_enable=1\n" | sudo tee -a /boot/firmware/config.txt
bootfs lock
sudo reboot
```

Check after the reboot:

```bash
od -An -tu4 --endian=big /proc/device-tree/chosen/power/usb_max_current_enable   # 1
od -An -tu4 --endian=big /proc/device-tree/chosen/power/usb_over_current_detected  # 0
vcgencmd get_throttled                         # throttled=0x0 (no under-voltage)
dmesg | grep -c "USB disconnect"               # 0 after minutes of use
```

Measured 2026-12-12: before, 13 receiver drops in 3 minutes of play and the
boot-time over-current flag set; after, no drops in 6 minutes of `play.sh`
plus a whole game, no under-voltage, 4.9-5.0 V at the Pi's input.

## 4. Pairing the link (keys + channel) ✅ *(verified)*

Already covered inline above, but the rules in one place:
- **Keys:** `wfb_keygen` **once** (we ran it on the GS, §3.4). `gs.key` stays on
  the GS, `drone.key` goes to the drone (§2.3). Both must be from the *same*
  generation — verify with matching `sha256sum`.
- **Channel/region/bandwidth:** `wifi_channel=165`, `wifi_region='BO'`,
  `bandwidth=20` must be **identical** on both ends or the radios can't talk.

**Verify the live link** — on the GS run `wfb-cli gs`: with the drone's service
up you should see the **gs tunnel** panel show an antenna line with a real
**RSSI** (e.g. −38 dBm) and packets moving + `dloss 0`. That confirms RF + key
pairing end to end (the `video` panel stays `[No data]` until §5 feeds it).

## 5. Video pipeline ✅ *(verified with a test pattern)*

End-to-end check using a GStreamer test pattern (no camera needed yet).

**Air side (RPi4B)** — push H.264/RTP into the drone's video input (port 5602):

```bash
gst-launch-1.0 videotestsrc ! video/x-raw,width=640,height=480,framerate=30/1 \
  ! x264enc tune=zerolatency bitrate=2000 key-int-max=30 \
  ! rtph264pay config-interval=1 pt=96 ! udpsink host=127.0.0.1 port=5602
```

**Ground station (RPi5)** — decode + display what arrives on port 5600. Run on
the Pi's local screen; over SSH prefix with `DISPLAY=:0` (XWayland). **Keep it
one physical line** — terminals insert real newlines at wrap points and break
the `!` separators:

```bash
DISPLAY=:0 gst-launch-1.0 udpsrc port=5600 caps=application/x-rtp,media=video,encoding-name=H264,payload=96 ! rtph264depay ! avdec_h264 ! videoconvert ! autovideosink sync=false
```

Needs GStreamer on the GS. A fresh Pi OS does not have `gst-launch-1.0`
(`play.sh` then fails with "gst-launch-1.0: command not found"):

```bash
sudo apt install -y gstreamer1.0-tools gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
```

(`tools` = `gst-launch-1.0`, `good` = RTP, `bad` = `h264parse`, `libav` = the
`avdec_h264` decoder.) Result: the test pattern (SMPTE color bars) appears on
the GS screen. While it runs, `wfb-cli gs`'s **video** panel shows `recv` pkt/s
climbing and `Flow: ~2000 kbit/s`.

- If GS shows `could not open display` (Wayland blocking an SSH-launched window),
  use `WAYLAND_DISPLAY=wayland-0` + `waylandsink` instead of `DISPLAY=:0` +
  `autovideosink`, or run the pipeline from a terminal on the Pi's desktop.
- `x264enc` is software encode (fine for a test). The real camera step swaps
  `videotestsrc`/`x264enc` for the Camera Module 3 capture + (HW) encode.

## 6. Real Camera Module 3 over the link (air side) ✅ *(verified — live feed on the GS, smooth 720p30, crisp)*

Replaces the §5 test pattern with the actual IMX708 (Camera Module 3) capture.

### 6.1 Connect the camera to the CORRECT port

On the Pi 4B the **DSI (display)** and **CSI (camera)** connectors are identical,
unlabeled FFC sockets — trivially easy to swap (we did, and the kernel saw
nothing for it). The **CAMERA / CSI** port is the one **between the HDMI ports
and the 3.5 mm jack** (NOT the one by the GPIO header — that's DSI). Power off
first; on the Pi end the **silver contacts face the HDMI** side; seat fully, lock
the tab. Check both ends of the ribbon.

Confirm the **kernel** sees the sensor:

```bash
dmesg | grep -i imx708          # => "imx708 10-001a: camera module ID 0x0301"
ls /dev/v4l-subdev*             # subdev nodes now exist
media-ctl -d /dev/media4 -p | grep -i imx708   # a "unicam" media device lists imx708
```

No `imx708` in dmesg + no `unicam` media device = **wrong port or loose ribbon**
(not a software problem — don't go rebuilding libcamera until the kernel sees it).

### 6.2 Enable the sensor overlay (Ubuntu) ✅

On Ubuntu, `camera_auto_detect=1` is unreliable — load the sensor **explicitly**.
The boot partition is read-only (§2.4), so unlock it to edit:

```bash
sudo mount -o remount,rw /boot/firmware
sudo nano /boot/firmware/config.txt
```

Set (replacing `camera_auto_detect=1`):

```ini
camera_auto_detect=0
dtoverlay=imx708
```

Re-lock and reboot:

```bash
sudo mount -o remount,ro /boot/firmware
sudo reboot
```

### 6.3 libcamera + rpicam-apps (source build — required for IMX708 on Ubuntu) ✅

Ubuntu's distro libcamera (`0.2.0`) does **not** drive the IMX708. Build the
Raspberry Pi fork of **libcamera + rpicam-apps** from source — recipe in this
repo: [`fpv/setup-camera-ubuntu-24.04.sh`](fpv/setup-camera-ubuntu-24.04.sh).
It installs libcamera `0.5.x` to `/usr` and `rpicam-vid`/`rpicam-hello` to
`/usr/local/bin` (the `libcamera-*` names are kept as compat symlinks).

> ⚠️ The script's first line runs `apt full-upgrade`. A big upgrade followed by a
> power cut is exactly what corrupted this SD card — run the **build** steps but
> consider **skipping the `full-upgrade`** unless you specifically want it.

> ⚠️ **Fragility to know about:** this source libcamera lives in `/usr`
> *alongside* the apt libcamera `0.2.0`. An apt upgrade can overwrite the source
> IPA module `ipa_rpi_vc4.so` (the Pi 4's ISP) with the `0.2.0` one — then
> libcamera reports **"No cameras available!"** even though the *kernel* sees the
> sensor. **Fix:** reinstall the source libcamera (fast, no recompile if the
> build dir survives):
> ```bash
> sudo ninja -C ~/libcamera_build/libcamera/build install && sudo ldconfig
> ```
> That restores the matching, correctly-signed `0.5.x` IPA. (This is also how we
> recovered after the SD corruption wiped the `/usr/local/bin/rpicam-*` binaries:
> `meson compile -C ~/libcamera_build/rpicam-apps/build` then
> `sudo meson install -C build`.)

Verify libcamera enumerates the camera:

```bash
rpicam-hello --list-cameras     # => "0 : imx708 [4608x2592 10-bit] ..."
```

### 6.4 Free the camera from ROS (only one owner at a time) ✅

libcamera allows a **single** process to hold the camera. The robot's ROS2 stack
auto-starts `ros2_camera_feed.service`, which grabs it — so our pipeline fails
with *"Pipeline handler in use by another process / failed to acquire camera."*
For the FPV link, release it:

```bash
sudo systemctl disable --now ros2_camera_feed.service   # restore later: enable --now
```

> ⏳ **Open design choice:** the ROS camera feed and the FPV link both want the
> one camera. Pick one of: a **mode toggle** (run whichever you need), a **single
> capture that fans out** to both, or one **consuming the other's** stream.
> Decide before you rely on both at once.

### 6.5 Air-side capture script `~/cam.sh` ✅

Camera → H.264 (HW encode) → RTP → wfb drone input (UDP 5602). The camera is
mounted upside-down, hence `--rotation 180`. Source of truth:
[`fpv/cam.sh`](fpv/cam.sh) in this repo (copied to `~/cam.sh` on the RPi4B,
`chmod +x`).

```bash
#!/bin/bash
# Air-side FPV camera capture -> H.264 -> RTP -> wfb-ng drone video (UDP 5602).
set -e
WIDTH=1280; HEIGHT=720; FPS=30; BITRATE=4000000   # 4 Mbps; tune for the RF link
LENS=1.0   # fixed focus, dioptres (1/m): sharpest at 1 m

rpicam-vid -t 0 --nopreview --rotation 180 \
  --autofocus-mode manual --lens-position "$LENS" \
  --width "$WIDTH" --height "$HEIGHT" --framerate "$FPS" \
  --codec h264 --inline --intra "$FPS" --bitrate "$BITRATE" \
  -o - \
| gst-launch-1.0 -q -e fdsrc fd=0 \
  ! h264parse \
  ! rtph264pay config-interval=1 pt=96 \
  ! udpsink host=127.0.0.1 port=5602 sync=false
```

(`--inline` + `--intra 30` + `config-interval=1` resend SPS/PPS + keyframes so the
GS can join/recover mid-stream within ~1 s. Fixed focus: continuous autofocus
re-scans whenever the view changes, so the picture is soft while driving.)

> ⚠️ **`udpsink sync=false` is load-bearing.** Without it, udpsink (default
> `sync=true`) paces packets against h264parse's idealized-30fps timestamps;
> the real sensor runs a hair slower, so the per-packet wait compounds and
> glass-to-glass latency creeps from ~0 to a ~1 s plateau over minutes
> (symptom: `rpicam-vid` blocked in `pipe_write`, all socket queues empty).
> Same reason `play.sh` sets `sync=false` on its display sink.

### 6.6 Auto-start the camera at boot (`fpv-cam.service`) ✅

The robot streams video on power-up — no SSH needed. Source of truth:
[`fpv/fpv-cam.service`](fpv/fpv-cam.service); it runs `~/cam.sh` as user
`blankmcu`, ordered after `wifibroadcast@drone`, and retries forever
(`Restart=always`, `StartLimitIntervalSec=0`) so an early-boot "camera not
ready yet" or a mid-drive pipeline death self-heals in ~2 s.

```bash
# on the RPi4B (air side):
scp fpv/fpv-cam.service rpi4b:/tmp/
ssh rpi4b
sudo install -m644 /tmp/fpv-cam.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fpv-cam.service
```

**Verified against a full power cycle** (hard cut, the way the robot is
actually used): video reappears on the GS by itself.

- The camera is **single-owner** (§6.4): this service and
  `ros2_camera_feed.service` must not both be enabled. Current decision:
  **FPV-only** — the ROS feed stays disabled; coexistence design deferred.
- To hand the camera back to ROS temporarily:
  `sudo systemctl disable --now fpv-cam && sudo systemctl enable --now ros2_camera_feed`
  (and the reverse to return).
- Pipeline tweaks stay in the repo script: edit `fpv/cam.sh`, `scp` to
  `rpi4b:~/cam.sh`, then `sudo systemctl restart fpv-cam`.

## 7. Daily use — fire up the link ✅

The whole air side is hands-free: power the robot and it streams
(`wifibroadcast@drone` + `fpv-cam.service`, §6.6). Only the GS viewer is manual.

1. **Power on both Pis.** wfb-ng starts at boot on both ends, and the robot's
   camera service starts streaming by itself (~15–30 s after power-on).
2. **Ground station — start the viewer** on the RPi5 (renders to its attached
   screen). Source: [`fpv/play.sh`](fpv/play.sh) (copied to `~/play.sh`):
   ```bash
   ~/play.sh
   ```

Live camera appears on the GS screen. Ctrl-C to stop the viewer. If the window
hasn't opened yet, the robot is still booting — `play.sh` prints a "listening
on UDP 5600" line so an empty screen isn't mistaken for a broken link.

The GS viewer pipeline (`~/play.sh`):

```bash
#!/bin/bash
export DISPLAY=:0
echo "play.sh: listening on UDP 5600 — window opens when video arrives (robot booted?)"
exec gst-launch-1.0 \
  udpsrc port=5600 caps="application/x-rtp,media=video,encoding-name=H264,payload=96" \
  ! rtpjitterbuffer latency=50 \
  ! rtph264depay ! h264parse ! avdec_h264 ! videoconvert \
  ! autovideosink sync=false
```

> **Launching from SSH:** start `play.sh` in your **own interactive terminal**
> (an `ssh` session you keep open). Trying to background a persistent GStreamer
> process *through* a one-shot `ssh '... &'` call tends to drop the SSH channel
> (exit 255) and the process dies with it. Interactive sessions hold it fine.
> (`cam.sh` no longer has this concern — it runs as a systemd service, §6.6.)

**Health check / tuning** (from anywhere with SSH to the GS):

```bash
ssh rpi5-waverover 'wfb-cli gs'    # live RSSI, pkt/s, FEC, loss
```

Tune bitrate/resolution/FPS in `~/cam.sh`; FEC / txpower / channel in
`/etc/wifibroadcast.cfg` (must stay **matched** across both ends — see §4).

**TX radio thermal check** (run on the air-side RPi4B). The RTL8812EU reports a
per-PA-path temperature; the driver's overheat warning is **60 °C**:

```bash
watch -n2 'sudo cat /proc/net/rtl88x2eu/$(ls /sys/class/net | grep ^wlx)/thermal_state'
# each line = one antenna path; read the `temperature:` field (°C)
```

- **< 55 °C** comfortable · **55–60 °C** warm (add airflow for sustained TX) ·
  **≥ 60 °C** overheat warning — PA may throttle/degrade; improve cooling or drop
  `wifi_txpower`.
- ⚠️ **Heat scales hard with `wifi_txpower`.** At the bench setting (1000 = 10 dBm)
  both paths sat at **47–49 °C under live video TX** — lots of margin. **Re-check
  at your operational power** (20–30 dBm for range) — that's the reading that
  actually validates cooling for flying. Log a temp at each power level during
  range testing.

> ⏳ **Optional next step:** autostart `play.sh` on the GS desktop too, so the
> ground station is also zero-touch. (The robot side is done — §6.6.)

## 8. Recovery — rescue + clone the SD card ✅

The robot's SD card gets power-cut by design and wears out (this one corrupted
its FAT boot partition twice, then started **stalling under load at boot** —
the radio came up but boot never completed; filesystems fsck'd clean, so it was
the card's controller failing, not the data). The fix is a two-phase clone: a
**read-only rescue image** of the dying card, then a **file-level copy** onto a
fresh card. File-level (not raw `dd`) means the target can be *smaller* than the
original (we cloned a 62 GB card onto a 32 GB one — only ~9 GB was in use).

**Phase 1 — image the dying card** (on a Linux host with a card reader). Insert
the card, find its device with `lsblk` (here `/dev/sdX` — **verify it's the
card, not a system disk**), unmount its partitions, then:

```bash
sudo ddrescue -n /dev/sdX rescue.img rescue.map    # pass 1: sequential, logs bad sectors
ddrescuelog -t rescue.map                          # check: rescued % / bad-sector count
# if any bad sectors: sudo ddrescue -d -r3 /dev/sdX rescue.img rescue.map  (retry passes)
```

Keep `rescue.img` as a backup even after cloning. `ddrescue` never gives up on
a weak card the way `dd` does, and the mapfile lets it resume.

**Phase 2 — clone onto a fresh card.** Ubuntu-on-Pi boots **by label**
(`cmdline.txt` has `root=LABEL=writable`; fstab uses `LABEL=writable` +
`LABEL=system-boot`), so a fresh card only needs matching **labels** to boot.
We also replicate the MBR disk-id and partition start sectors so the
**PARTUUIDs match too** — belt and suspenders. The steps (run against the image
via a loop device, `losetup -fP`):

1. `sfdisk` the new card: MBR `label-id: 0xfac95764`, p1 `start=2048,
   size=1048576, type=c, bootable`, p2 `start=1050624, type=83`.
2. `mkfs.vfat -F 32 -n system-boot -i D595E956` on p1;
   `mkfs.ext4 -L writable -U <orig-uuid>` on p2.
3. `rsync -rt --exclude 'FSCK*.REC'` the boot partition (drops FAT-corruption
   junk), `rsync -aHAXx --numeric-ids` the root.
4. Verify `blkid` (PARTUUIDs/labels match), key files exist, then `sync` +
   unmount.

> The exact scripted procedure used on 2026-07-02 (`inspect.sh` + `clone.sh`,
> with a typed-`ERASE` safety gate and a size check that refuses disks >64 GB)
> is in the SETUP_LOG journal for that date. **Long-term:** use a
> **high-endurance** card (SanDisk High Endurance / Samsung PRO Endurance) —
> built for the dashcam-style power-cut abuse a robot inflicts.


## 9. Render the offline map tiles (on a PC) ✅ *(verified — Ubuntu 24.04 PC, 24 cores, 31 GB RAM, 2026-12-10)*

The tiles for §3.8, drawn from OpenStreetMap data with the standard OSM map
style (openstreetmap-carto), the same look as openstreetmap.org. A one-time
setup, then [`map/render_tiles.py`](map/render_tiles.py) draws any area.
The OSM data is © OpenStreetMap contributors, under the ODbL.

**1. Packages** (Ubuntu 24.04):

```bash
sudo apt install postgresql postgis osm2pgsql openstreetmap-carto python3-mapnik python3-psycopg2
```

The style package asks two questions: database name → keep **`gis`**;
download the data files now → **No** (they are loaded into the database,
which does not exist yet; step 4 does it).

**2. Database:** a PostgreSQL user named like your login (so no password is
needed), the database `gis`, and the two extensions the style needs.

```bash
sudo -u postgres createuser "$USER"
sudo -u postgres createdb -E UTF8 -O "$USER" gis
sudo -u postgres psql -d gis -c 'CREATE EXTENSION postgis;' -c 'CREATE EXTENSION hstore;'
```

**3. OSM data and import.** The Poland extract from Geofabrik (2.1 GB,
updated daily), then `osm2pgsql` with the style's own settings files.
`--slim --drop` keeps the import's temporary data on disk instead of in
RAM and deletes it afterwards (to update the map, import a newer extract
the same way). `-C 12000`: 12 GB node cache (pragmatic, of 31 GB RAM).

```bash
mkdir -p ~/osm-tiles && cd ~/osm-tiles
wget https://download.geofabrik.de/europe/poland/poland-latest.osm.pbf \
     https://download.geofabrik.de/europe/poland/poland-latest.osm.pbf.md5
md5sum -c poland-latest.osm.pbf.md5
S=/usr/share/openstreetmap-carto-common
osm2pgsql -d gis --create --slim --drop -G --hstore \
    --style $S/openstreetmap-carto.style --tag-transform-script $S/openstreetmap-carto.lua \
    -C 12000 --number-processes 8 poland-latest.osm.pbf
psql -d gis -f $S/indexes.sql
```

Measured: 20 min import + 1 min indexes, database 14 GB.

**4. Coastline and water data** (≈1 GB download from osmdata.openstreetmap.de
and Natural Earth, loaded into `gis`; 3 min, database then 16 GB):

```bash
S=/usr/share/openstreetmap-carto-common
python3 $S/get-external-data.py -c $S/external-data.yml -D ~/osm-tiles/external-data -d gis
```

**5. Pattern images.** The style uses 13 SVG patterns (hatching and symbols
for cemeteries, orchards, military areas, ...) that the Ubuntu package does
not ship. They come from the upstream project at the same version, tag
`v5.7.0`, folder `patterns/`:

```bash
mkdir -p ~/osm-tiles/carto-patterns && cd ~/osm-tiles/carto-patterns
for f in allotments danger_red_hatch dog_park grave_yard_christian grave_yard_generic \
         grave_yard_jewish grave_yard_muslim grey_vertical_hatch intermittent_water \
         military_red_hatch orchard plant_nursery vineyard; do
  curl -fsSO https://raw.githubusercontent.com/gravitystorm/openstreetmap-carto/v5.7.0/patterns/$f.svg || echo "FAILED $f"
done
ls | wc -l    # 13
```

`render_tiles.py` also covers the package's other two gaps: the style's
font folder does not exist (it uses the installed system fonts instead) and
five fallback fonts for scripts Polish data does not use are not packaged
(it removes them from the style).

**6. Render.** Areas are given as west, south, east, north in degrees.
All of Poland up to zoom 14 (towns, villages, roads, forests), then full
detail (zoom 15–17: streets, houses, house numbers) only where the robot
drives; Poland at zoom 17 would be 17 million files, more than the GS card's
15.4 million inodes.

```bash
cd ~/wave_rover_wireless
map/render_tiles.py ~/osm-tiles/offline 14.07 49.0 24.15 54.9 0 14     # Poland: 277,504 tiles, 15 min
map/render_tiles.py ~/osm-tiles/offline W S E N 15 17                  # a detail area
```

A 20 × 20 km detail area is the centre ± 0.0898° latitude and
± 0.0898°/cos(latitude) longitude (≈ ± 0.146° in Poland): about 20,000
tiles, about a minute. The script uses all cores unless given `--procs N`,
skips tiles that already exist (an interrupted run continues when started
again), and prints its progress every 5 %. Then copy the tiles to the GS
(§3.8, `rsync`, which copies only new files).

Rendering the same area twice does not give byte-identical tiles: Mapnik
places some labels differently from run to run (a station named
"Warszawa Ochota" in one run, "Warszawa Ochota WKD" in the next).
