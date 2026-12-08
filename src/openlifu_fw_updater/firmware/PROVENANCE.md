# openlifu-console-legacy-updater.bin

The console's legacy RAM updater: written by the legacy bootloader's DFU into
the application slot, it replaces the legacy bootloader with the secure
bootloader (1.0.2) and resets into that bootloader's DFU. It is the only USB
route off the legacy bootloader (console application 1.2.3 - 1.2.5): that
application ignores the STM32 ROM DFU force switch, so the release's
production image cannot be written to it directly.

No firmware release publishes it. This is the copy openlifu-sdk bundled until
it stopped carrying firmware (openlifu-sdk 87cd427):

| | |
|---|---|
| Source | `OpenwaterHealth/openlifu-sdk`, release `2.0.17` (commit `81aaf08644ad7db17d6be3024bf51aac19b2de2d`), `src/openlifu_sdk/firmware/openlifu-console-legacy-updater.bin`; the same blob through `2.1.0-rc.7` |
| Last changed | `e3c626d580a2cddc4418814fd5d776b06540cc33` (2026-07-22) |
| Size | 65536 bytes |
| SHA-256 | `dd9b5c96e1599c26fb91afb57cf93b8d9d44142e86c582f09c918a5f3c2159c3` |

openlifu-test-app ships the same file (`firmware/openlifu-console-legacy-updater.bin`,
same SHA-256). `pre_secure.py` checks the SHA-256 before it writes anything.
