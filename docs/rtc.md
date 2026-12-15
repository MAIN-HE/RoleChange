# RTC 视频组件

适用于 Windows x64。两套引擎都需要有效的服务商密钥、对应服务区域、可用的账户额度和网络连接。1.5.3 的 Vidu 两种模式共用 ARTC Web SDK 7.1.9。

| 引擎与模式 | 媒体组件 | 采集与订阅 |
| --- | --- | --- |
| Vidu S3 实时编辑 | 独立 Electron 媒体进程，ARTC Web SDK 7.1.9 | 仅发布所选摄像头的视频，接收指定结果 UID 的视频 |
| Vidu S3 Avatar 实时互动 | 独立 Electron 媒体进程，ARTC Web SDK 7.1.9 | 经当次授权发布默认麦克风音频，接收数字人音视频 |
| Xmax X2.2 / Flash 实时编辑 | Python 工作进程与 XmaxSDK Windows 2.2.1 原生桥 | 仅发布所选摄像头的视频，接收生成结果轨 |

## 安装与重编

完整的本机构建已带运行组件。便携 ZIP 首次打开时请阅读[依赖说明](dependencies.md)，点击「下载并准备」，一次安装 pyvirtualcam、ARTC Web 脚本和两套原生 SDK。手动修复时先关闭程序，再运行包根目录的 `Install-Components.bat`。便携版缓存位于 `%LOCALAPPDATA%\RoleChange\components`，四项依赖均可离线预置。

开发环境的 `scripts/setup.ps1` 会准备 Web SDK。需要单独修复时，先关闭 RoleChange，在源码根目录打开 PowerShell，执行以下命令。脚本核对原厂文件的长度（968,769 字节）和 SHA-256，安装为 `modules/vidu-rtc/runtime/aliyun-rtc-sdk.js`。打包后的对应目录位于 `resources/core` 下。

```powershell
.\runtime\python.exe -B -X utf8 -m server.components --vidu-web-only --cache build/cache
```

已有自编桥接 DLL 时，获得组件使用授权后可分别运行以下命令补装原生 SDK，补装无需编译器。`-InstallSDKOnly` 仅处理对应的 Windows 原生库。

```powershell
powershell.exe -NoProfile -File .\modules\vidu-rtc\build.ps1 -InstallSDKOnly
powershell.exe -NoProfile -File .\modules\xmax-rtc\build.ps1 -InstallSDKOnly
```

脚本优先复用校验通过的原厂缓存，缺少时从固定的官方地址下载。原生 SDK 的 ZIP 需要 Windows 内置的 tar.exe 解压，Xmax 在线下载另需 curl.exe。受管电脑请按组织策略执行脚本。开发环境可预置下表中的文件，原生构建脚本也可用 `-BuildDirectory` 指定对应 ZIP 所在目录。

| 依赖 | 本地缓存路径 | SHA-256 |
| --- | --- | --- |
| [阿里云 ARTC Web 7.1.9](https://g.alicdn.com/apsara-media-box/imp-web-rtc/7.1.9/aliyun-rtc-sdk.js) | `build/cache/rtc/vidu/aliyun-rtc-sdk-7.1.9.js` | `8100338351CE622A1D25E26997247E55B09135F458B90E748995B357CE26E376` |
| [阿里云 ARTC Windows 7.6.0](https://alivc-demo-cms.alicdn.com/versionProduct/sdk/rtc/windows/AliVCSDK_ARTC-7.6.0.zip) | `build/cache/rtc/vidu/aliyun-artc-7.6.0.zip` | `5B2D2F5CA7055DE5DAB1486B6C635ABAAD02E7AB0137C68B95183523D3585266` |
| [XmaxSDK 2.2.1 Windows x64](https://github.com/Xmax-AI/XmaxSDK-Windows/releases/download/2.2.1/XmaxSDK-2.2.1-windows-x64.zip) | `build/cache/rtc/xmax/xmax-sdk-2.2.1.zip` | `368CA2CD02DC8BAA6EF20438D67EF926C6B952952292029453113B7424CD4F1A` |

完整重编需要安装 Visual Studio Build Tools 的 MSVC x64 工具链和 Windows SDK。脚本用 vswhere 查找工具链，编译 C++17 DLL，并部署 SDK 运行组件到各自的 `runtime` 子目录。ZIP、头文件、导入库和中间文件留在构建缓存。新机器若提示缺少 MSVCP140 或 VCRUNTIME140，可安装 [Microsoft Visual C++ x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。

```powershell
powershell.exe -NoProfile -File .\modules\vidu-rtc\build.ps1
powershell.exe -NoProfile -File .\modules\xmax-rtc\build.ps1
```

以下无设备探测命令退出码为零且输出 `ready`，表示本地视频依赖和原生接口检查通过。应用内的 Vidu 组件预检还会核对 Web SDK 文件和 Electron 可执行文件。探测不会打开摄像头、提交素材或请求付费会话。确认实际视频传输仍需单独验证入会、订阅及首帧输出。

```powershell
.\runtime\python.exe -B -m server.rtc_worker --probe vidu
.\runtime\python.exe -B -m server.rtc_worker --probe xmax
```

## Vidu S3 实时编辑

1. 后端发送一次[创建请求](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/editing-live-create)，启用严格审核、提示词增强和 ARTC 托管房间。通过 [WebSocket 请求头鉴权](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/editing-live-connect)建立控制通道。仅在同一会话内重试尚未就绪的初始化，收到匹配且成功的 `conn_init_ack` 后启动媒体传输。
2. 视频工作进程通过 `server/vidu_web.py` 为每个任务建立独立的 Windows 命名管道并启动 Electron 媒体子进程。命令行只提供连接所需的管道标识，不含凭据。工作进程核对客户端 PID 与该子进程一致后，通过管道发送临时 RTC 登录参数、本次结果用户 `render_uid`、相机名称和画面尺寸。API Key、控制通道凭据、参考图和提示词不进入该进程。主窗继续只访问本机后端。
3. 子进程从本机加载 [Vidu 快速开始](https://platform.vidu.cn/vidu-stream/doc/s3-editing/quick-start)指定的 Web SDK。Python 先核对相机硬件标识和名称，媒体页再匹配唯一的视频输入，强制使用指定的 `deviceId` 并核验实际轨道。找不到或重名时停止。麦克风、屏幕采集、音频发布和音频订阅均禁用。
4. 按 [Vidu RTC 说明](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/editing-live-rtc)使用 `rtc.user_id` 和本次令牌入会，发布所选相机视频。关闭默认订阅，仅接收 `render_uid` 的摄像头视频轨。本地相机预览与入会成功都不能触发运行状态。
5. 子进程解码结果视频，通过同一命名管道将 I420 帧交还 Python 工作进程。前一帧仍在写入时跳过新帧。工作进程校验每帧的尺寸和长度，转换为 RGB 后交给虚拟输出与本机预览。停止时关闭管道、释放采集设备和 RTC 资源，再按下文流程核实云端状态。

## 共用流程与其他模式

- `server.tasks` 在用户明确确认后完成设备、配置和图片校验。Python 主控通过匿名标准输入管道向 Python 视频工作进程传参，命令行仅有模式与引擎名。工作进程再次核对 Windows 设备标识与名称。设备重名、缺失或不可打开都会中止。退出与管道关闭均触发清理。
- **Vidu 实时互动（S3 Avatar）** 使用[独立控制信令和 ARTC 双向音频](avatar.md)。用户每次确认麦克风后，单独的只读预检进程核对默认录音与播放端点。互动媒体页 `desktop/vidu-avatar.html` 和 `desktop/vidu-avatar.js` 禁用摄像头，绑定默认麦克风和播放设备，仅发布麦克风音频。远端媒体源有歧义时停止，视频仍走同一输出流程。
- **Xmax X2.2 实时编辑** 在单独进程中使用 [Xmax 官方 SDK](https://github.com/Xmax-AI/XmaxSDK-Windows)，由私有管道接收密钥、区域、指令及规范化 PNG 或无损精简的 JPEG 字节。原生桥关闭麦克风，远端音量置零，使用带安全检查的上传和可取消生成接口，只获取生成结果轨道。支持 BGRA、NV12、I420。
- 参考图按上传时的 SHA-256 回验。规范化后的单张图片限制为 10 MiB。引擎默认提示词分开保留，Vidu 编辑模式对第一张图使用 `<Image1>`。自定义部分限 1800 字符，Vidu 编辑请求再校验完整提示词的 UTF-8 字节数。参阅 [Vidu 输入限制](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/editing-inputs)。
- `RoleMediaOutput` 按首帧确定横竖方向，等比缩放并居中补黑，输出固定为 25 fps 的 UnityCapture 设备。Vidu 请求分辨率和 Xmax 本地输出分别记忆，均支持 720p 与 1080p。只在虚拟摄像头成功接收第一张结果帧后更新运行状态。关闭时尽力写入黑帧，清理帧不计数。
- 本机预览复用输出数组，按需异步编码 JPEG。预览通过每个任务随机命名的 Windows 共享内存传递。缓冲只容纳一张最新图片，不写入用户图片目录。停止请求预览约一秒后不再编码，输出链路继续运行。

## Xmax X2.2 与自适应画质

RoleChange 使用 [Windows SDK 2.2.1](https://github.com/Xmax-AI/XmaxSDK-Windows/releases/tag/2.2.1)。隔离探测遍历 `x2.2` 和 `x2.2-flash` 以及两种自适应策略。生产任务通过 `rcxmax_start_v3` 指定用户选定的模型与策略，不自动改用旧模型或替代型号。

自适应默认开启。关闭后，从 L1 建立媒体，拿到生成结果轨后分别设置上行和下行档位，校验回读值后进入等待首帧。L1 最高，L5 最低。手动设置失败会停止并核对，不能保证失败前没有产生费用。虚拟摄像头按用户选择等比缩放至 720p 或 1080p，固定 25 fps。SDK 可能在系统 LocalAppData 下的 `XmaxSDK\Cache` 保存各方向的画质级别和时间戳，详见[画质记录实现](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Stream/Quality/QualityHistory.hpp)。

## Xmax 启动阶段

1.1.0 修复了 Windows 上本地启动停在阶段 0 的问题。工作进程在取消检查点使用 `PeekNamedPipe` 判断父进程是否关闭管道，避免长时间阻塞读取标准输入影响 OpenCV 和 NumPy 的原生模块加载。开发目录与解压副本均使用保持管道打开的真实工作进程验证这一路径。

旧版在参数写入工作进程后就计算 45 秒的首帧预算，可能在上传或审核中提前停止。新版由 C++ 桥按实际 SDK 事件上报阶段。只在 SDK 返回有效结果轨之后计首帧时间，收到并送出远端处理帧才显示运行中。阶段超时会停止并清理，不自动重试。

| 日志 stage | 工作内容 | 超时 |
| --- | --- | --- |
| 0 / 1 | 加载视频进程 / 初始化 SDK | 25 / 20 秒 |
| 2 | 选择相机并创建本地视频轨 | 35 秒 |
| 3 | 开始提交参考图，等待传输回调 | 80 秒 |
| 4 | 文件传输 | 70 秒无进展或总计 180 秒 |
| 5 | 已发送请求体，等待存储确认与安全校验 | 90 秒 |
| 6 | 请求生成、RTC 入会及等待生成轨 | 90 秒 |
| 7 | 返回有效生成轨，等待首次成功输出 | 45 秒 |

进度来自 SDK 字节回调，100% 仅表示请求体发出，不能证明审核通过或已开始生成。极小文件可直接跳到阶段 5。接口请求使用 SDK 的 15 秒默认超时，存储服务设置的单步上传超时为 60 秒。前端显示阶段和停留时间。日志只保留阶段、分段进度、数字错误码、HTTP 错误状态与清理结果，不保留凭据和参考图内容。

Xmax 对合规的单扫描 JPEG 去除应用段、注释和附加数据。仅当新内容更小，且解码为 RGB 后与规范化 PNG 的尺寸、每一个像素都一致时才使用。其余情况保留规范化 PNG。Vidu 仍使用 PNG。两套引擎的内容审核保持开启。

## 结束与计费

**Vidu** 先发送挂断请求，再退出 RTC、释放采集设备并关闭控制连接。若创建过程中收到停止信号，仅对已创建的会话短暂等待控制初始化，尝试发送挂断。随后按 [官方结束查询流程](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/live-query) 核对同一个会话 ID 及终态 `ended`。网络超时、凭证异常或仅返回 `ending` 时保留核对提示，避免自动重复创建。

仅 Avatar 的创建 POST 设为 5 秒连接超时和 60 秒读取超时。即使停止后才收到有效编号，仍按原会话尝试挂断与核对。两种模式均支持在同一进程内点击「重新查询」。每次只对原编号发起一次 GET，并核对区域、密钥指纹与原模式。`on_live` 显示仍在运行，准备中和结束中均保留限制。没有编号或已退出程序时，请在服务商控制台核实。

**Xmax** 停止时调用 `xmax_realtime_close`。[SDK 关闭代码](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Service/Realtime/RealtimeSessionService.cpp)请求删除本次会话。[控制器清理实现](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Core/Realtime/XmaxRealtimeManager.cpp)可能仅记录远端错误。RoleChange 在关闭前后读取状态，拒绝矛盾或疑似截断的会话编号。只允许通过私有管道交给本机任务管理器，不写日志、配置或数据库。

确认时使用原区域的[实时 API 地址](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Service/Network/Config.cpp)与原账号密钥，向 [Xmax 官方 BYOR 指南第 5.8 节](https://github.com/Xmax-AI/xmax-agora-byor-demo/blob/main/docs/guide-agora.md)记录的 `GET /session/{sessionUid}` 查询一次。不刷新心跳、不创建新任务、不遍历账号下的其他会话。要求 HTTP 200、业务 success 为 true、整数 code 为 200、会话编号完全匹配且 `data.status` 为 `CLOSED` 或 `TIMEOUT`。仅表示该会话已结束，最终金额以服务商账单为准。

`ACTIVE`、网络超时、身份不符、无可靠编号、接口不兼容或其他未知状态均保留本地限制。有编号时允许点击「重新查询」。重启后只保留待核对标记，需人工核实。本次只使用模拟响应检查终态处理，公开指南描述的是 BYOR 接入，尚未实测官方托管会话是否返回同样的查询结果。

## 依赖与分发边界

- ARTC Web 版使用固定摘要的本地脚本，便携 ZIP 不包含该文件。ARTC Windows 版只用于组件探测和默认音频端点只读预检。保留官方 SDK 自带的 AliRTCSdk、alivcffmpeg、alivcx265、PluginAAC 和 x264。仅 Vidu 实时互动启用音频。[阿里云官方集成说明](https://help.aliyun.com/en/live/artc-download-the-sdk) 提供 Windows 集成方式。本次固定版本 ZIP 内没有找到可直接证明面向公众再分发许可的独立许可文本。
- XmaxSDK 自身提供 MIT 许可。保留 `modules/xmax-rtc/runtime/LICENSE`、`THIRD_PARTY.md`、`THIRD_PARTY_NOTICES.txt` 和 `licenses/`。其中 nlohmann/json 3.11.3 为 MIT，Agora 4.6.2 由原厂 SDK 包供给，应另核对 [Agora 服务条款第 4 节](https://www.agora.io/en/terms-of-service/) 和 [第三方许可](https://www.agora.io/en/third-party-licenses/)。
- 结合 MSVC `dumpbin /dependents` 与 [声网插件裁剪说明](https://doc.shengwang.cn/doc/rtc/windows/best-practice/reduce-app-size)，保留主 SDK 直接导入的 SoundTouch、FDK-AAC、FFmpeg、视频解码和基础库，并保留视频编码、AV1、质量分析、ClearVision、GLFW 和内容检查依赖。去掉未使用的回声消除、降噪、美声、空间音频、唇形、人脸、分割、屏幕捕获等 10 个扩展 DLL，减少 26,926,000 字节。未打包样例、美颜独立进程、Qt 或演示素材。
- **公开发布前**请单独核实产品合同、各 SDK、扩展库与编解码组件的使用及再分发条件。未经确认，外部分发包仅携带本项目桥接 DLL、源码和构建脚本，由有权使用 SDK 的部署方从官方来源安装。不要将本机缓存或已补齐第三方 SDK 的本机包直接当作公开发行包。

## 验证边界

原生桥曾使用校验通过的原厂缓存重编，并执行离线补装和无设备加载。MSVC 对 ARTC 7.6.0 原厂头文件给出 C5208、C4091 警告，两桥均成功链接。该检查只覆盖原生依赖。

在源码根目录使用 `runtime\python.exe -B -m unittest tests.test_rtc_worker -v` 可再次执行无设备探测与隔离测试。测试中的画面由测试模块在独立子进程合成，虚拟相机替身校验宽高、设备和发送行为。覆盖横竖屏、三种像素格式、共享内存 JPEG、设备变更、断帧、退出清理、鉴权拒绝及不确定会话锁定。测试替身仅存在于测试目录。

独立浏览器的合成帧试验只验证该环境中的传输与解码。打包应用的真实摄像头选择、云端处理、首帧送达虚拟摄像头、长时间稳定性和结束状态均须在获得授权后分别验证。
