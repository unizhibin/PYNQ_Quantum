# v3.9.6 上板说明

此包包含主程序、测量 notebook、全部 Python 源码、配套 BIT/HWH、六组 MRI 示例数据及本地验证记录。目标为 ZCU104 / Unified_NMR_v2.0 / PulseGen 4.1。已完成本地模拟验证，尚未进行本版实际 FPGA 测试。

## 部署与启动

1. 校验 ZIP 的 SHA-256（旁边的 `.zip.sha256` 文件），解压到板上的一个新目录。不要覆盖正在运行的旧目录。
2. 使用板上的 PYNQ Python 环境，进入解压后的 `Unified_NMR_v3_9`，执行 `python board_preflight.py --board`。该命令检查文件校验和、依赖、绘图组件和可用内存，不下载 bitstream、不写寄存器。需要 Python ≥3.10，以及 numpy、scipy、pandas、matplotlib、ipywidgets、plotly、IPython；Plotly 6 的 FigureWidget 还需要 anywidget。PYNQ 使用板上已有安装。
3. 在同一环境的 Jupyter 中打开 `LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb`，先重启 kernel，再运行启动 cell。它包含完整 main GUI 和下方找 FID、频率校准等 API 工具。只需 GUI 时用 `LAUNCH_V3_9_MainGUI.ipynb`。测量 notebook 按需运行实验块，不要 Run All。
4. 点击 GUI 的 Initialise FPGA。配套 `.bit` 和 `.hwh` 都位于 `src_v3_9`，不要混用旧 demo bitstream。仅允许一个 notebook/kernel 控制此板。

## 本次上板重点

- Auto-Shim 新增 `fid_converge_retry_number = 3`（总校准 pass 数，1–100）、`calibrate_by_avg = false`（开启后取 `averages` 次独立频率估计的中位数）、`continue = false` 和 `continue_from = 0`。continue_from 是通道列表的位置，第一轮跳过此前元素，后续轮恢复完整列表；不会绕过有效基线、SNR 或频率安全检查。
- 主 notebook 和 Magnet Measurement notebook 均已改为英文，测量工具使用说明见 `MAG_MEASUREMENT_README.md`。

- Hardware → Sampling 新增 **Time display points**：每通道默认 8000 点，范围 2–100000。修改后立即重绘现有时域图；采样长度、FFT、保存数据不受影响。
- Auto-Shim 的新 Run 保留当前 DAC。**Apply historical best DAC** 将最近一次 run、全部 rounds 中最佳有效测量对应的完整八通道向量写回，并同步滑块与最终 DAC 表；记录只保存在当前 kernel 中。该按钮不采集、不自动重新校准，旧验收结果会标为失效。
- FID 校准和 measurement toolbox 统一采用去中位数、矩形窗 FFT，SNR 为 `(峰高 − 噪声中位数) / 噪声标准差`。prompt 的 `snr_threshold` 默认 8，`noise_range_hz` 默认 `[150000.0, null]`，单位为实际 ADC Hz，null 表示 Nyquist；显式噪声区间不足时不会偷偷换区间。校准还保留独立的峰可靠性判断，因此超过 SNR 门限并不代表所有数据都可接受。
- Golden Section 低 SNR 时回到本通道最近一次通过 SNR 的值并锁定，后续 rounds 跳过它；Nelder–Mead / Bayesian 遇低 SNR 停止。Auto-Shim **Stop 保持当前 DAC**；**Reset all to 0** 对八路分别写零。
- 设置实际 `pll_multi` 并勾选频率校准。`TX = frequency_ch0 × pll_multi`，`LO = frequency_ch1 × pll_multi`，目标 `TX − LO = 100 kHz`。每个待评分候选点在采集前执行 Larmor 校准。
- Quick Config 新生成的 FID 已无编码梯度，可直接用于校准；也可以使用 **Load gradient-free FID**。随包旧 `Sequences/FID.txt` 保留原梯度配置，不要直接用于频率校准。更新软件后请重新生成 FID，旧内存中的序列不会自动改变。先确认初始 FID 可用，再开始优化；默认完整 DAC 搜索范围本身不是温和上电参数。
- 开启校准时，每个评分点遵循：写 DAC → settle → Larmor 校准及验证 → TR → 独立 FID 评分采集 → TR。校准帧不计入优化目标；额外的评分采集会增加运行时间。校准成功自动将 TX/RX 字段频率回填 Quick Config，已除以用户倍率；此回填本身不下载或触发序列。测量 notebook 的校准 cell 也会自动回填。
- 本版对 sequence 编程和完整 DMA 采集使用同一锁；disable 后保持低电平至少 100 µs，并增加实验寄存器及 enable 回读。运行期间修改 Sampling、触发、Mixer/PLL/IF Amp 会被拒绝。仍保留每个 section 的逐字 RAM 回读和采集结束后的序列尾部等待。当前 HDL 在强制 disable 后 BUSY 可能保持旧值，因此没有错误地增加“disable 后一直等 BUSY=0”的循环。
- **B0 Mapping 的 Run folder 默认仍是本地模拟**。主 GUI 尚未安装经过标定的复数接收回调，不能把其结果当成实测 B0，也不会据此自动求出 shim 校正 DAC。其 **Interrupt + zero all coils** 在 FPGA 已初始化时会向梯度六路及 shim 八路全部发送零命令。

## 内存与结果含义

每个 kernel 同时仅运行一个重任务；DMA 上限 32 MiB，任务估计增量上限 256 MiB，系统可用 RAM 保留 384 MiB。空闲时可用 **Release idle memory** 释放保留数据和空闲 DMA buffer，DAC 保持不变。软件限额及本地主机内存验证不能代替板上 CMA、驱动和长时间运行测试。

DAC 表表示最后成功的软件写入命令，没有硬件 DAC 回读；中断或写失败不会标成完整写入成功。完整测试与模拟结果见 `verification/v3_9_6_release_validation.json`。未证明或排除板上 HDL 时序约束、时钟、SPI 或模拟链路故障，BIT/HWH 没有更换。
