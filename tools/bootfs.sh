#!/bin/bash
# bootfs: keep the Pi's FAT boot partition (/boot/firmware) read-only, so a power cut cannot corrupt it.
# Why and when: INSTALL.md §2.4. Works on both Pis (Ubuntu on the RPi4B, Pi OS on the RPi5).
# Install on a Pi:  sudo install -m 755 ~/wave_rover_wireless/tools/bootfs.sh /usr/local/bin/bootfs
#
#   bootfs status    read-only right now? read-only at boot (fstab)?
#   bootfs unlock    writable now, until 'bootfs lock' or the next reboot (edit config.txt, apt upgrade)
#   bootfs lock      read-only again now
#   bootfs enable    read-only at every boot (adds ro to its fstab line) and now
#   bootfs disable   writable at every boot (removes ro from its fstab line) and now
set -euo pipefail
MP=/boot/firmware

mounted_opts() { findmnt -no OPTIONS "$MP"; }
is_ro_now()    { mounted_opts | tr ',' '\n' | grep -qx ro; }
fstab_line()   { awk -v mp="$MP" '$1 !~ /^#/ && $2 == mp' /etc/fstab; }
is_ro_fstab()  { fstab_line | awk '{print $4}' | tr ',' '\n' | grep -qx ro; }

show() {
    echo "now:     $(is_ro_now && echo read-only || echo WRITABLE)   ($(mounted_opts))"
    echo "at boot: $(is_ro_fstab && echo read-only || echo WRITABLE)   (fstab: $(fstab_line))"
}

# Rewrite the mount options of the /boot/firmware line in fstab: drop ro/rw, then add ro if $1 = add.
# Other lines (and commented-out ones) stay byte-for-byte as they are; on the changed line the gaps between
# fields become single spaces, which fstab accepts. A copy of the old file is kept as /etc/fstab.bak-bootfs.
set_fstab() {
    local tmp
    tmp=$(mktemp)
    awk -v mp="$MP" -v act="$1" '
        $1 !~ /^#/ && $2 == mp {
            n = split($4, o, ","); s = ""
            for (i = 1; i <= n; i++) if (o[i] != "ro" && o[i] != "rw") s = s (s == "" ? "" : ",") o[i]
            if (act == "add") s = s (s == "" ? "" : ",") "ro"
            if (s == "") s = "defaults"
            $4 = s; found = 1
        }
        { print }
        END { if (!found) exit 3 }' /etc/fstab > "$tmp" || { rm -f "$tmp"; echo "no $MP line in /etc/fstab, nothing changed"; exit 1; }
    sudo cp /etc/fstab /etc/fstab.bak-bootfs
    sudo install -m 644 "$tmp" /etc/fstab
    rm -f "$tmp"
    sudo findmnt --verify
    sudo systemctl daemon-reload
}

lock() {
    sync
    sudo mount -o remount,ro "$MP" || { echo "could not lock: a program still has a file open there for writing"; exit 1; }
}

case "${1:-status}" in
    status)  show ;;
    unlock)  sudo mount -o remount,rw "$MP"; show ;;
    lock)    lock; show ;;
    enable)  is_ro_fstab || set_fstab add;    lock; show ;;
    disable) ! is_ro_fstab || set_fstab remove; sudo mount -o remount,rw "$MP"; show ;;
    *)       sed -n '2,10p' "$0"; exit 1 ;;
esac
