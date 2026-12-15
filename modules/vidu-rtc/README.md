# RoleChange · Vidu S3 Editing 与 Avatar

1.5.3 的实时编辑和实时互动都使用 ARTC Web 7.1.9，每次任务启动独立 Electron 媒体进程。原生 ARTC Windows 7.6.0 留作组件探测和默认音频端点只读预检。两种模式都关闭默认音视频订阅，结果帧由 Python 工作进程交给同一套虚拟摄像头和本机预览。虚拟摄像头只输出视频。

## Editing 实时编辑

使用 [Vidu 快速开始](https://platform.vidu.cn/vidu-stream/doc/s3-editing/quick-start)指定的 [Web SDK 7.1.9](https://g.alicdn.com/apsara-media-box/imp-web-rtc/7.1.9/aliyun-rtc-sdk.js)。`server/vidu_api.py` 完成单次会话创建和控制通道初始化后，`server/rtc_worker.py` 选择 `server/vidu_web.py`。实时编辑不调用原生 `rcvidu_rtc_start`，失败时不自动切换实现或重新创建会话。

- **进程与文件**　Python 主控与视频工作进程通过匿名管道通信。视频工作进程为每个任务单独建立 Windows 命名管道，以 `--media-pipe` 告知 `desktop/vidu-worker.cjs` 管道标识。核实客户端 PID 与刚启动的媒体子进程一致后，才通过管道发送临时 RTC 参数、结果 UID、相机名称和尺寸。服务商密钥、控制通道凭据、参考图与提示词留在后端。`desktop/vidu-sdk.cjs` 校验 `runtime/aliyun-rtc-sdk.js` 的位置、长度和 SHA-256。隔离的媒体页通过 `rolemedia://local/` 加载本机脚本，工作台的网络与设备权限保持不变。
- **采集与订阅**　Python 复核摄像头标识和名称，`desktop/vidu-media.js` 匹配唯一设备，允许 Chromium 附加的厂商和产品编号后缀。采集使用 `deviceId.exact`，核对实际视频轨后才允许发布。使用 `rtc.user_id` 入会，只订阅 [Vidu 指定的结果用户](https://platform.vidu.cn/vidu-stream/doc/s3-editing/realtime/steps/editing-live-rtc) `render_uid` 的视频。禁用麦克风、音频收发和屏幕采集。
- **结果帧**　媒体页将已解码的视频帧整理为连续的 I420 数据。子进程通过同一命名管道写入 12 字节的小端帧头和像素数据。帧头依次为有符号长度、无符号宽和高，各占 4 字节。负长度表示约定的错误码。前一帧尚未写完时跳过新帧，Python 端逐帧校验尺寸和长度，再转换为 RGB。首次将结果帧送到虚拟摄像头后才进入运行状态。

## Avatar 实时互动

用户每次明确授权麦克风后，`desktop/vidu-worker.cjs` 加载独立的 `desktop/vidu-avatar.html` 和 `desktop/vidu-avatar.js`。互动模式禁止摄像头，绑定默认麦克风和播放设备，只发布音频。远端视频通过相同的命名管道交给 Python 输出。

根据 [Vidu 创建响应](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/avatar-full-create) 和 [RTC 接入说明](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/avatar-full-rtc)，Avatar 使用 `call_mode=video` 接收数字人的视频，用户侧视频可省略。该模式不提供 Editing 的 `render_uid`。互动页以本次认证频道的远端流通知为准，排除本地 `rtc.user_id`，分别锁定一个音频和一个视频发布者，支持两者分离。拒绝同类多来源、未知轨道和运行中替换发布者。不使用平台内部的 `live_push_id` 猜测远端身份。

### 默认音频设备

`rcvidu_audio_probe` 仅通过 [Windows Core Audio 设备接口](https://learn.microsoft.com/en-us/windows/win32/api/mmdeviceapi/nf-mmdeviceapi-immdeviceenumerator-getdefaultaudioendpoint) 查询默认录音与播放端点的状态和标识，不创建 RTC 引擎或音频客户端。普通 SDK 加载检查不执行该探测。只读探测无法保证采集权限或验证可听性。

互动页按设备组或唯一名称将系统默认音频设备映射到实际设备，使用精确设备 ID 采集麦克风并校验音轨。设备变化时重新检查，无法匹配原端点则停止。

## 开发与验证

- 在源码根执行 `scripts/setup.ps1` 时会准备两种组件。仅修复 Web SDK 可运行 `.\runtime\python.exe -B -X utf8 -m server.components --vidu-web-only --cache build/cache`。在本模块目录执行 `powershell.exe -NoProfile -File .\build.ps1` 只重编原生桥并安装原生库。已有桥接 DLL 时可加 `-InstallSDKOnly` 单独安装原生库。版本校验、构建缓存和分发范围见 [视频组件说明](../../docs/rtc.md)。
- 在源码根运行 `node tests/vidu-media.cjs`，使用模拟媒体设备和 RTC 事件检查设备选择、禁用音频、结果订阅、I420 数据转换、写入阻塞和中途停止。另运行 `node tests/vidu-avatar.cjs` 检查互动页的音频授权和远端订阅。
- 在源码根运行 `runtime\python.exe -B -m unittest tests.test_avatar_media -v` 验证授权门槛、模式隔离、回传视频、错误处理及原生拒绝路径。完成原生构建后可运行 `modules\vidu-rtc\.build\verify.cmd` 检查原生轨道选择。

这些离线测试不评估真实相机、双向通话、云端成片效果或计费结果。
