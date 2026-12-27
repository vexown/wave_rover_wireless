# 5 GHz radio rules for this link (Poland)

> **Check that these are still the latest versions before relying on this page.**
> The documents were read on 2026-12-27. The three Polish regulations below are all
> from 2026, and EU decisions and ETSI standards get amended. This is a lookup page
> for this project, not legal advice. For a binding answer, ask UKE, the Polish
> regulator.

Our setup: channel 165 (5825 MHz), 20 MHz wide, two antennas. References in
square brackets, like [EU-SRD], point to the [Sources](#sources) table.
Page numbers are the ones printed in the document.

Channel numbers are worked out from the frequency: centre = 5000 + 5 × channel MHz
([IEEE] 19.3.15.3, equation (19-88), p. 3469), counting only 20 MHz channels that
fit completely inside the band.

## Summary

| | License-free | Ham permit, category 1 |
|---|---|---|
| Limit on channel 165 | 25 mW (14 dBm) **EIRP** | 500 W **from the transmitter** |
| Antenna gain counted | yes | no |
| Call sign | no | yes, wfb-ng doesn't send it yet |

## License-free

| MHz | Channels | Max EIRP | Where | Usable with wfb-ng | No permit needed because of |
|---|---|---|---|---|---|
| 5150-5250 | 36-48 | 23 dBm (200 mW) | indoors, limited outdoors | not confirmed, see below | [PL-FREE] |
| 5250-5350 | 52-64 | 20 dBm (100 mW) | inside buildings only | no: radar detection | [PL-FREE] |
| 5470-5725 | 100-140 | 27 dBm (500 mW) | indoors and outdoors | no: radar detection | [PL-FREE] |
| **5725-5875** | **149-173** (we use 165) | **14 dBm (25 mW)** | no restriction listed | **yes** | **[PL-ACT]**, not in [PL-FREE] |

**Our band, 5725-5875 MHz: treated as a short-range device, so different rules apply
than for the other three bands in the table**

[PL-FREE] doesn't list this band, and that is expected: it only lists *extra*
devices, on top of those the law itself already exempts ([PL-ACT] Art. 145(4),
p. 127). Ours is one of those:

1. The law exempts all "class 1" devices from permits: [PL-ACT] Art. 145(2)(5),
   p. 126. Class 1 means no EU country restricts them: Art. 274(3), p. 206.
2. Short-range devices in this band are class 1, sub-class 43: [EN-SRD]
   Table B.1, row D, p. 50.
3. Their limit is 25 mW EIRP: [EU-SRD] Annex, band 61, p. 18, and [EN-SRD]
   Table 2, entry 5, p. 18. There is no limit on how much of the time they
   transmit: [EN-SRD] Table 4, p. 24.

A bare module with our own antennas has not been tested to [EN-SRD], so it may not
automatically qualify.

Don't use the higher **Wi-Fi** limit for 5725-5850 MHz, 20 dBm without TPC
([EN-WIFI] Table B.3, p. 101). It is a separate set of rules from the 25 mW one, and
only applies where a country has allowed it ([EN-WIFI] B.1, p. 99). We found no such
permission for Poland: any transmitter needs a permit unless exempted ([PL-ACT]
Art. 138(1), p. 119), and the Wi-Fi exemptions in [PL-FREE] Annex 2, p. 7, don't
include this band.

**The bands with license-free Wi-Fi rules in Poland: 5150-5250, 5250-5350 and 5470-5725 MHz**

Wi-Fi equipment can also use 5725-5875 MHz, as we do, but only as a short-range
device at 25 mW, not at Wi-Fi power.

- No permit needed: [PL-FREE] Annex 2 (Załącznik nr 2), items 4-6, p. 7.
- Power: [EN-WIFI] Table 2, p. 20, "without TPC" (automatic power control), which
  we don't have. With TPC, 52-64 and 100-140 get 3 dB more.
- Where: [EU-WIFI] Annex, Tables 1-3, p. L 305/65-67. "Limited outdoors" means not
  attached to a fixed outdoor antenna, fixed infrastructure or the outside of a
  road vehicle (Table 1, note 1).

**Radar detection (DFS)** is required on 52-64 and 100-140: [EN-WIFI] 4.2.6.1.2,
p. 25. The device must listen for radar for 60 s before using a channel (10 min
within 5600-5650 MHz), leave it within 10 s if radar appears, and stay away for
30 min: Table D.1, p. 119. wfb-ng doesn't do this.

**Listening before transmitting** is required on the other three bands, so also on
36-48: [EN-WIFI] 4.2.7, p. 30. The driver's setting for it is disabled
(`CONFIG_RTW_ADAPTIVITY_EN` in `third_party/rtl8812eu/Makefile`). Whether enabling
it would be enough has not been checked.

## With a ham permit

| | | Source |
|---|---|---|
| Band | 5650-5850 MHz (channels 132-165) | [PL-TABLE] items 431-433, p. 44 |
| Permit | category 1; category 3 doesn't include this band | [PL-HAM] § 2(1), points 1 and 2, p. 1 |
| Power | up to 500 W transmitter output | [PL-HAM] § 2(1), point 1, p. 1 |
| Use only the power needed | applies to all stations | [ITU] No. 15.2, p. 251 |
| Call sign | at short intervals during transmissions | [ITU] No. 25.9, p. 323 |
| Encryption | banned only between different countries | [ITU] No. 25.2A, p. 323 |
| Purpose | self-training, contacts, experiments; not for money | [ITU] No. 1.56, p. 12 |
| Priority | secondary: must not disturb primary users, such as government radar | [PL-TABLE] p. 44 and 147; [ITU] No. 5.29, p. 38 |

[PL-HAM] doesn't mention encryption.

## Our EIRP

    EIRP = total power from all antennas + gain of ONE antenna

[EN-WIFI] 5.4.4.2.1.1.3, equation (6), p. 52; [EN-SRD] 4.2.2.3.2, p. 18, also adds
the antenna gain once. [EN-WIFI] adds beamforming gain too, which we don't use. Two
antennas double the power (+3 dB); their gains are not added.

`wifi_txpower` is most likely the power of **each** antenna. The driver divides it
by the number of antennas it thinks a packet uses, and for one-stream packets like
ours it assumes one, unless `rtw_tx_npath_enable=1`. STBC sends them from both.
(`third_party/rtl8812eu`: `hal/hal_com_phycfg.c`, `phy_get_txpwr_user_target()`;
`hal/hal_dm.c`, `txpath_1ss`.) This comes from reading the code, not a measurement.

| `wifi_txpower` | Per antenna | Total | EIRP with 3 dBi antennas |
|---|---|---|---|
| 800 | 8 dBm | 11 dBm | **14 dBm, the license-free limit on 165** |
| 1000 | 10 dBm | 13 dBm | 16 dBm, over it by 2 dB |
| 2000 | 20 dBm | 23 dBm | 26 dBm, ham only |

The setting is not calibrated: the driver's README says it isn't real dBm and that
the output stops rising evenly above about 2000 ("Increasing TX Power in Monitor
Mode"). Only a measurement gives the true value. The module is rated for at most
29 dBm, typical (`docs/hardware/BL-M8812EU2/4.png`).

## Sources

| ID | Document | Version |
|---|---|---|
| [PL-FREE] | [Dz.U. 2026 poz. 1500](https://dziennikustaw.gov.pl/D2026000150001.pdf), devices usable without a permit | 12 Nov 2026 |
| [PL-HAM] | [Dz.U. 2026 poz. 406](https://dziennikustaw.gov.pl/D2026000040601.pdf), ham permits | 19 Mar 2026 |
| [PL-TABLE] | [Dz.U. 2026 poz. 1482](https://dziennikustaw.gov.pl/D2026000148201.pdf), national frequency table (KTPCz) | 5 Nov 2026 |
| [PL-ACT] | [Dz.U. 2024 poz. 1221](https://isap.sejm.gov.pl/isap.nsf/DocDetails.xsp?id=WDU20240001221), telecom law (PKE) | consolidated text of the Sejm, dated 15 Dec 2026 |
| [EU-SRD] | [Decision (EU) 2025/105](https://eur-lex.europa.eu/eli/dec_impl/2025/105/oj), short-range devices | 22 Jan 2025 |
| [EU-WIFI] | [Decision (EU) 2022/2307](https://eur-lex.europa.eu/eli/dec_impl/2022/2307/oj/eng), 5 GHz Wi-Fi; replaces the whole Annex of Decision 2022/179 | 23 Nov 2022 |
| [EN-SRD] | ETSI EN 300 440, short-range devices 1-40 GHz ([search](https://www.etsi.org/standards-search)) | V2.2.1 (2018-07) |
| [EN-WIFI] | ETSI EN 301 893, 5 GHz Wi-Fi ([search](https://www.etsi.org/standards-search)) | V2.2.1 (2024-11) |
| [IEEE] | [IEEE Std 802.11](https://standards.ieee.org/standard/802_11-2024.html), Wi-Fi | 2024 edition |
| [ITU] | [ITU Radio Regulations](https://www.itu.int/pub/R-REG-RR-2024), Volume 1 | 2024 edition |
