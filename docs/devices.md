# RoleChange Camera 与物理摄像头

## 安装和使用

1. 在 RoleChange 左侧的「引擎配置」里点「安装 RoleChange Camera」，核对 UAC 提示后同意。也可右键以管理员身份运行 `modules\virtual-camera\Install.bat`。桌面发行版的模块目录位于 `resources\core\modules\virtual-camera`。
2. 在同一窗口里刷新并选择 **RoleChange Camera**。虚拟摄像头供直播软件读取。角色替换的输入需要在主界面另选一台物理设备。
3. 启动 OBS 或直播伴侣，添加视频采集设备，选择 **RoleChange Camera**。已打开的应用可能需要退出重开才能刷新设备列表。建议把接收端分辨率设成与 RoleChange 一致，并选 25 fps。驱动默认协商竖屏 1080 × 1920，横屏可按需手动选 1280 × 720 或 1920 × 1080。比例不一致时会有黑边。
4. 在出现服务商提示后再决定是否开始。摄像头画面、参考图和提示词会提供给选中的服务商，产生的费用按该服务商规则计算。启动前的本机设备列表刷新和安装不需要云端会话。
5. 点击停止并等待结束。若收到会话状态不明的提示，请先到对应服务商控制台检查。需要卸载虚拟摄像头时，先关闭占用该输出的所有软件，再右键以管理员身份运行 `Uninstall.bat`。

如果下载的压缩包被系统标记为来自互联网，Windows 可能阻止执行未签名脚本。请先核对来源和校验值，遵守本机脚本策略，不要降低系统安全设置。

## 排查

| 现象 | 处理 |
| --- | --- |
| 看不到摄像头 | 检查设备管理器、USB 连接和 Windows 相机隐私权限。重名摄像头请只保留一台接入后刷新。 |
| 上次选择已断开 | 重新连接并手动选择。更换 USB 接口可能改变设备标识。 |
| 物理设备占用或检测超时 | 退出占用相机的程序。若 Windows 驱动支持共享访问，应用可能同时成功打开摄像头。预检仅确认当前能否收到画面。 |
| 虚拟设备未识别 | 进入虚拟摄像头模块目录运行下方只读检查。返回 Free 表示可安装，Owned 表示注册和文件核对成功。若提示冲突，保留现有设备，勿强制覆盖。 |
| 虚拟设备忙 | 先停止其他发送端。接收端有时会在发送端结束后继续持有事件句柄，重新打开直播软件可释放。 |
| 本机预览正常但直播软件无信号 | 在同一 Windows 登录会话中重新打开采集源，确认设备名和输出分辨率。检查直播软件是否支持 DirectShow。 |

```powershell
powershell.exe -NoProfile -File .\Manage-Camera.ps1 -Action Check
```

## 开发说明

`WinDevices.exe --list` 在独立进程内通过 [DirectShow 系统设备枚举器](https://learn.microsoft.com/en-us/windows/win32/directshow/using-the-system-device-enumerator) 读取 FriendlyName 和 DevicePath 属性，不激活摄像头。后端只允许可识别硬件总线、路径和名称唯一、未命中虚拟设备标记的输入。SQLite 保存名称与路径的 SHA-256 摘要。没有硬件路径的驱动、部分网络摄像头和重名设备可能被排除。

明确开始后，`server/devices.py` 才把用户选定的设备路径通过 stdin 交给 `WinDevices.exe --check`。DirectShow 仅对命中的设备建图，等待首个非空样本，丢弃内容，停止并退出。预检失败时不进入云端会话。工作进程在绑定 RTC 前重新核对身份。运行中任务管理器定时校验设备，设备消失时进入停止清理。

原安装脚本使用 UnityCapture 默认槽 0，并为消费端额外注册别名。RoleChange 安装脚本单独使用零基槽 8，双视图的服务 CLSID 末字节分别为 `0x19` 和 `0x29`。安装位置为 `%ProgramFiles%\RoleChange Camera`。安装器核对二进制哈希和归属，遇到占用拒绝覆盖。卸载只移除本应用所属条目。脚本不会调用影响所有槽的全局反注册入口，也不会注册共享属性页。因此部分程序中的驱动高级属性对话框可能不可用。其他软件运行 UnityCapture 原版全局卸载器后，若设备被移除，请重新检查安装状态。

输出使用 [pyvirtualcam 0.15.0](https://github.com/letmaik/pyvirtualcam/blob/v0.15.0/pyvirtualcam/native_windows_unity_capture/virtual_output.h) 的按名选择。允许本应用的独立设备及校验通过的独立安装版 Unity Video Capture，排除其他产品托管的输出。名称冲突、文件摘要不符或选定设备消失时拒绝写入。UnityCapture 没有全局发送端独占锁。预检可发现已握手的发送事件，无法可靠发现尚无读端的第三方发送进程。请避免让其他应用同时向同一设备写入。后端统计已提交的真实处理帧，消费端是否正在接收需在对应软件中检查。

模块携带的 UnityCapture DirectShow x64、x86 筛选器沿用原安装包的 MIT 通知，见 `THIRD_PARTY_NOTICES.txt` 及 [上游代码](https://github.com/schellingb/UnityCapture/blob/master/Source/UnityCaptureFilter.cpp)。本地副本的默认输出方向和二进制摘要与上游发布文件不同，安装器固定校验本地版本。另可检测 [上游独立版 x64](https://github.com/schellingb/UnityCapture/blob/3ed54c325e0ad71afcf4f246c07e5e17b3d7f2d2/Install/UnityCaptureFilter64.dll)。pyvirtualcam 采用 GPL-2.0，发行前应另核对依赖的分发许可。

## 离线验证

从项目根运行。编译需要 Visual Studio Build Tools 的 x64 / x86 C++ 工具链和 Windows SDK，最终用户无需编译工具。测试需要自带 Python 环境已装 pyvirtualcam。

```powershell
.\modules\virtual-camera\build.cmd
.\modules\virtual-camera\build.cmd test
.\modules\virtual-camera\build.cmd test32
.\runtime\python.exe -B -m unittest discover -v -s tests -p "test_devices*.py"
```

只复测合成视频收发时，编译 `test` 和 `test32` 目标后，执行以下命令。

```powershell
.\runtime\python.exe -B tests/test_devices_virtual.py VirtualOutputTests.test_filter_x64 VirtualOutputTests.test_filter_x86 -v
```

合成视频测试只尝试零基槽 73 至 64。独立读取进程先申请测试专用互斥量，再检查两个注册视图中的类和 DirectShow 设备条目，以及 UnityCapture 的互斥量、收发事件和共享内存。发送前再次检查。候选槽存在注册、被占用或状态不明时，测试不会向其写入。没有安全可用的高位槽时跳过并报告。应用正式设备所在的槽 8 始终不在候选范围。

2026-12-15 分阶段验证结果如下。

| 范围 | 结果 |
| --- | --- |
| 只读硬件扫描 | 识别一台物理摄像头，排除四个虚拟输入。没有打开物理摄像头。 |
| 模拟异常 | 同名、相同路径、断开、拒绝、占用、无样本、输出冲突和文件损坏均有测试覆盖。 |
| 安装流程 | 最初在未安装正式设备的环境中，使用项目测试目录中的私有注册表文件验证安装、卸载和外部占用冲突保护。当时真实系统仅执行 Check。 |
| 输出闭环 | 使用 [RegLoadAppKey](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regloadappkeyw) 创建私有 hive，再用 [RegOverridePredefKey](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regoverridepredefkey) 只映射发送进程的 HKCR，按标准 Unity Video Capture 名称选择已检查的空闲高位槽。真实 RoleMediaOutput 和 pyvirtualcam 0.15.0 发送 1920 × 1080 合成 RGB 帧，独立 x64 和 x86 进程分别通过本地 DLL 的 DirectShow 图接收 1080 × 1920 BGR 帧，中心颜色及上下黑边核对成功。 |
| 已安装正式设备时复测 | 串行执行时两个测试均使用槽 73。并行复测时自动分配槽 73 和 72，两个进程均通过，未使用正式设备槽。 |
| 合成测试未覆盖 | 真实 UAC 安装与卸载、OBS 和直播伴侣读取、实体相机占用与热插拔、长时输出和双引擎云端处理。 |
