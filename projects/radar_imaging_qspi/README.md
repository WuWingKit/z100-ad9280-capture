# Z100 板载 QSPI 二维 FFT

- [转台联调、角度扫描与热力图](TURNTABLE.md)

雷达驱控板使用 2026-11-19 v0.7.0 实采 MCU 固件。Z100 通过原有 SPI 命令触发采集并读取上一帧。TRIGGER 命令的偏移固定为 0，波束编号从雷达帧头读取。

I/Q 数据读到 PS DDR 后，PS 校验帧头，对 23 个 chirp 和每个 chirp 的 512 点加 Hann 窗，并在慢时间补零到 32 点。PL 计算 512 × 32 定点二维 FFT。PS 执行二维 CA-CFAR，经 115200 8N1 串口输出检测点。检测点使用距离和多普勒 bin，换算实际距离、速度或空间坐标需要标定。

| 命令（加回车） | 功能 |
| --- | --- |
| s | 查询 MCU 的 SPI 状态 |
| p | 初次触发，建立上一帧采集流程 |
| c | 触发采集并读上一帧。如果 MCU 已有可读帧，先读该帧 |
| r | 导出最近一帧 47,136 字节原始数据 |
| h | 导出同一帧的 16,384 个功率值 |

hardware/BOOT.BIN 包含支持 QSPI 的 FSBL、成像位流及适配旧版 MCU 的 PS 程序。将 Z100 的 BOOT_CFG 设为 1=ON、2=OFF 后冷启动。用 scripts/test_qspi_imaging.py COM16 检查两帧，再用 scripts/check_board_imaging.py 对照原始 I/Q 检查所有 FFT 功率值及 CFAR 输出。

scripts/plot_imaging.py 可把功率图和检测点绘成带标记的距离–多普勒图。串口输出带有帧序号，原始数据、功率图和点集可相互核对。

## 本地测量界面

在项目目录运行 `python scripts/measurement_server.py --serial COM16`，打开 `http://127.0.0.1:8770/`。程序依赖 Python 3.10+ 和 pySerial，可使用工作区已有的 pySerial 或通过 `python -m pip install pyserial` 安装。若其他串口工具正在使用 COM16，先断开连接。

点击「开始测量」采一帧。开启「连续测量」后，页面收到整张功率图才请求下一帧。「停止」会等待当前帧完成。页面的坐标为距离和多普勒 bin。检测点可在图上高亮，功率色阶按当前帧显示。

## GitHub 交付

- [板载启动镜像与配套构建件](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.8.0-qspi-imaging-20261202)
- [2026-12-02 工作记录](../../docs/reports/2026-12-02-qspi-imaging.md)
- [实板 FFT/CFAR 逐点复算结果](evidence/offline_crosscheck.json)

重新构建 PS 程序时，从发布件中的 radar_imaging.hdf 使用 Xilinx SDK 2018.3 生成 ps7_cortexa9_0 standalone BSP，将生成的 include 和 lib 放入本项目 bsp/，创建 hardware/ 后运行 scripts/build_live.py。成像位流和与板卡匹配的 QSPI FSBL 随发布件提供。用 Bootgen 依次打包 [bootloader] FSBL、radar_imaging.bit 和 radar_imaging_ps.elf。

离线复算和 FFT 仿真向量依赖 NumPy，绘图另需 Matplotlib，可用 python -m pip install numpy matplotlib 安装。仿真脚本会使用仓库归档的 11 月 19 日十帧 I/Q 作为参考输入。
