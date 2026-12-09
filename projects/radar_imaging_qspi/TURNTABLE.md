# 转台与 Z100 雷达步进扫描

电脑通过两个串口协调扫描。转台控制器负责执行角度命令，Z100 通过原有 SPI 协议读雷达 MCU，由 PL 计算二维 FFT，PS 执行 CFAR。雷达的底板接线、固件和 FPGA 位流沿用现有成像版本。本程序也兼容保留相同串口接口与上一帧发布行为的 SPI 恢复版。

- [同组转台工程 3263401045-wq/28generator_table](https://github.com/3263401045-wq/28generator_table)
- [本次对齐的转台固件提交 9d17f65](https://github.com/3263401045-wq/28generator_table/tree/9d17f658698accb2089f942dd5e7ff5c25890ae3)
- [Z100 板载成像发布件](https://github.com/WuWingKit/z100-ad9280-capture/releases/tag/v0.8.0-qspi-imaging-20261202)

## 安装与对线

将雷达支架固定到转台的运动平台，标记雷达正前方与转台零位。走一遍预定角度范围，确认雷达、接头和线束在两端都有空间，线束先固定在转台附近再留活动余量。用已装好负载的转台确认回零、旋转方向、限位和低速走角，再填软件允许角度。转台固件的 POS 是步进脉冲推算的角度，装好后要用刻度或独立角度测量验证机械零位和实际行程。

| 连接 | 用途 |
| --- | --- |
| 电脑 USB-TTL → 转台 STM32 USART3 | TTL TX 接 PB11，TTL RX 接 PB10，另接 GND，115200 8N1 |
| 电脑 USB → Z100 PS_UART | 雷达状态、启动采集、检测结果和功率图，115200 8N1 |
| Z100 J37 ↔ 雷达 MCU | 沿用四线 SPI 与 GND |

转台与 Z100 走两个不同的 COM 口。关闭占用这两个串口的串口助手或测量网页后运行扫描脚本。首次由转台串口发 G 完成回零并确认 DONE HOME POS，再退出串口助手。本脚本从已确认的零点和行程出发。

## 采集顺序

1. 用转台的 ? 和 Z100 的 s 检查两条串口链路。转台报告 READY，且两个限位输入均为 0 后，才允许在设定行程内运动。
2. 发 A 绝对角度命令，校验 OK A、DONE POS 和 ? 返回的 POS/TGT，再开始采集。角度以转台输出轴为单位。90 倍减速比由 STM32 换算。
3. 首个位置发 p 预采。若开始前留有已发布或已预采的旧帧，先在当前角度排空过渡帧。后续每转一步，第一条 c 在当前角度采新帧，同时返回并释放移动前的帧。程序丢弃这条 c 返回的旧帧。
4. 第二条 c 读出当前角度的帧，h 读取同帧的 512 × 32 功率图。核对帧号、分块 CRC、功率图长度和 CFAR 功率值，再确认转台仍停在当前角度。对应帧与角度写入磁盘后才进入下一位置。
5. 运动期间出现限位、超时或串口错误时，尝试发 S 并记录应答。采集中断则保留已保存位置，停止推进。

## 运行与出图

依赖 Python 3.10+。实机扫描需要 pySerial，离线出图需要 NumPy 和 Matplotlib。

~~~powershell
python -m pip install pyserial numpy matplotlib
cd projects/radar_imaging_qspi

python scripts/turntable_scan.py --start 0 --stop 5 --step 1 --min-angle 0 --max-angle 10

python scripts/turntable_scan.py --start 0 --stop 5 --step 1 --min-angle 0 --max-angle 10 --rpm 0.5 --settle 0.5 --table-port COM8 --radar-port COM16 --output .\scan_01 --execute

python scripts/plot_turntable_scan.py .\scan_01 .\scan_01\range_angle.png
~~~

第一条扫描命令只预览角度序列。实际运行时，将例子中的 COM 口和角度边界改成台架实测值。若转台回零与装载后的活动范围尚未核实，先用控制器确认。默认步距为 1°，步距可按 0.1° 递增。终点应能被步距整除。

输出 scan.json 记录已完成位置、帧序号和中止原因。每个位置还保存 pose_*.json、完整功率图和汇总 detections.csv。机械角与帧头的电子波束角分别保存。出图展示距离 bin 与转台机械角，可加 --doppler-bin 0 显示零多普勒切片。叠放每个位置的完整矩阵可获得距离 bin × 机械角 × 多普勒 bin 数据。空间 XYZ 还需要距离标定和俯仰角信息。

## 验证

~~~powershell
python -m unittest discover -s sim -p test_turntable_scan.py -v
~~~

本机串口模型覆盖初次预采、已有发布帧、PS 单端重启、65535 帧号回绕、跨角度丢弃旧帧、限位停机和功率校验失败。实物安装、负载下角度和两板联机扫描仍需台架验证。
