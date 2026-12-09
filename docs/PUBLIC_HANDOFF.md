# Final public handoff for the Z100 FPGA and radar front end

December 9, 2026 · SWU Class of 2024, Xuexing Class, Signal Processing Group 3, Part 3

This is the project's final planned public commit. Development continues with an internal hardware and software version. This GitHub repository will remain accessible and unarchived for reference. Regular public updates, new public releases, and ongoing support end with this handoff. Internal source code, reference packages, bitstreams, firmware, and measurement files will remain in the internal workspace and will not be uploaded to public cloud services.

## Start with the matching public version

| Public version | What to use it for | Source, downloads and evidence |
| --- | --- | --- |
| **v0.7.0 · External radar MCU and Z100 SPI transport** | Reproduce the tested four-wire SPI link. Use the matching radar MCU SPI-slave Flash image, Z100 SPI-master bitstream and Z100 PS ELF. | [FPGA / PS project and wiring](../projects/radar_spi_four_wire/) · [Radar MCU source and programming notes](../projects/radar_spi_four_wire/mcu_frontend/) · [Release assets](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.7.0-spi-four-wire-20261119) |
| **v0.8.0 · Z100 QSPI boot and 2D FFT** | Reproduce the public imaging baseline on Z100. Keep the v0.7.0 real-acquisition MCU firmware and use the v0.8.0 Z100 QSPI image. | [FPGA / PS imaging source at release tag](https://github.com/WuWingKit/z100-ad9280-capture/tree/v0.8.0-qspi-imaging-20261202/projects/radar_imaging_qspi) · [Z100 boot and build assets](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.8.0-qspi-imaging-20261202) · [Board-test report](https://github.com/WuWingKit/z100-ad9280-capture/blob/v0.8.0-qspi-imaging-20261202/docs/reports/2026-12-02-qspi-imaging.md) |
| **v0.5.0 and v0.3.0 · Earlier validation** | Review the FPGA-only synthetic SPI test or the earlier ADC/DAC loopback. | [Synthetic SPI project](../projects/radar_spi_debug/) · [v0.5.0 downloads](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.5.0-radar-debug-20261113) · [v0.3.0 downloads](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.3.0-20261029) |

The v0.7.0 release verifies the physical SPI and DDR-to-UART transport. The v0.8.0 baseline adds PL 512 × 32 range–Doppler FFT and PS CA-CFAR. Its output remains in range and Doppler bins pending calibration. The v0.8.0 Z100 boot image targets the public Z100 setup only.

## 公开版本收尾说明

本提交是第三组第三部分的最后一次计划公开更新。仓库保留为可访问、未归档状态，历史源码、测试记录和 Release 继续可查。后续工作转入内部版本，本 GitHub 仓库停止持续更新和公开发布。内部工程、参考包、位流、烧录镜像和测量文件留在内部工作区，不上传至 GitHub 或其他公开云端。旧版请按上表选择匹配的 MCU、FPGA 和 PS 版本。
