# firmware/

The stock MiniLab 3 firmware goes here, and nothing else ever does:

    python3 tools/extract_fw.py <minilab-3_Firmware_Update_1.2.0.mnl3>      ->  firmware/fw1_official.bin

Download the update package from Arturia's support page (Firmware 1.2.0):
https://www.arturia.com/support/downloads-manuals/product/minilab-3

`tools/extract_fw.py` checks the image's sha256: this repository only builds on fw1 2.0 build 1466.
The firmware is Arturia's copyrighted software. It is not part of this repository and everything in this
directory is ignored by git.

---

官方固件放在这里，其它东西永远不放：

    python3 tools/extract_fw.py <minilab-3_Firmware_Update_1.2.0.mnl3>      ->  firmware/fw1_official.bin

更新包从 Arturia 支持页面下载（Firmware 1.2.0）：
https://www.arturia.com/support/downloads-manuals/product/minilab-3

`tools/extract_fw.py` 校验镜像的 sha256：本仓库只在 fw1 2.0 build 1466 上构建。
固件是 Arturia 的版权软件，不属于本仓库；这个目录里的所有内容都被 git 忽略。
