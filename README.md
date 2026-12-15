# RoleChange

在 Windows 上用摄像头驱动参考角色，或直接用麦克风和数字人对话。RoleChange 把 **Vidu S3** 和 **Xmax X2.2 / Flash** 接到同一个工作台，处理后的画面可以通过 **RoleChange Camera** 送到 OBS、直播伴侣或会议软件。

**[下载 Windows x64 便携包](https://github.com/MAIN-HE/RoleChange/releases/download/v1.5.8/RoleChange-win-x64.zip)** · [发行说明与校验文件](https://github.com/MAIN-HE/RoleChange/releases/tag/v1.5.8) · [使用教程](docs/user.md) · [源码构建](#从源码构建)

![RoleChange 工作台，左侧选择引擎和角色，右侧查看实时画面](docs/screenshots/workspace.png)

## 选哪种模式

| 你想做什么 | 选择 | 需要准备 | 能力来源 |
| --- | --- | --- | --- |
| 在镜头前做动作，让参考角色跟着动 | Vidu S3 · 实时编辑 | 物理摄像头、单人参考图，可选替换要求 | [Vidu S3 Editing](https://platform.vidu.cn/vidu-stream/doc/s3-editing/quick-start) 生成编辑画面 |
| 对着麦克风说话，让数字人开口回答 | Vidu S3 · 实时互动 | 内置角色或自己的角色图、默认麦克风和扬声器，无需摄像头 | [Vidu S3 Avatar](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/introduction) 处理语音对话并返回音视频 |
| 实时换角色，按网络情况调整画质 | Xmax X2.2 或 Flash · 实时编辑 | 物理摄像头、参考图，支持自适应或分开调节上行和下行 | [Xmax 实时视频](https://platform.xmaxai.com/docs/capabilities/realtime-video) 和 [Xmax Windows SDK](https://github.com/Xmax-AI/XmaxSDK-Windows/releases/tag/2.2.1) |

**开源范围**　RoleChange 是独立开发的第三方桌面客户端。仓库提供桌面界面、角色与提示词预设、设备管理、会话控制、实时音视频接入、原生桥接代码、虚拟摄像头输出逻辑、测试和构建脚本。模型推理在对应服务商的云端完成。仓库不含模型权重、服务商密钥、账号或免费额度。服务开通、地域、内容规则与费用以对应平台为准。

**本地模型**　当前版本仅展示本地部署配置和作者联系方式。数字人直播、摄像头驱动口型、自动回应直播间评论属于本地部署版介绍，开源客户端没有内置这些推理和直播服务。Vidu 实时互动接收麦克风声音，不自动读取直播间评论。

## 第一次使用

1. 从发行页下载 **RoleChange-win-x64.zip**，完整解压到可写目录，打开 `RoleChange-Setup/RoleChange.exe`。源码压缩包用于开发。程序尚未签名，建议先[核对文件摘要](#校验下载文件)。
2. 在「准备视频组件」中查看依赖说明，点「下载并准备」。也可以先跳过，点工作台右上角的「使用教程」离线看图文说明。
3. 在左侧选择引擎，打开「引擎配置」。选择与账号匹配的服务区域，获取并填写自己的 [Vidu API Key](https://platform.vidu.cn/api-keys) 或 [Xmax API Key](https://platform.xmaxai.com/api-keys)。Vidu 的两个模式共用一份密钥。
4. 包内带有虚拟摄像头安装文件。首次使用若未检测到设备，点「安装 RoleChange Camera」并按 Windows 提示确认管理员权限。刷新后选择对应输出，点「保存配置」。已安装时可跳过这一步。
5. 实时编辑先选摄像头和角色图，可从「标准替换」开始。实时互动可以直接点一张角色卡，自动带入形象、音色、人设和开场白。确认开始后等右侧出图。
6. 在直播软件中添加视频采集设备，选择 **RoleChange Camera**。虚拟摄像头只传画面，真人口播另选麦克风，数字人回复需采集应用或系统播放声音。

| [选择数字人](docs/avatar.md) | [调节 Xmax 画质](docs/rtc.md) |
| --- | --- |
| ![内置数字人和音色](docs/screenshots/avatar-characters.png) | ![Xmax 模型和上下行画质选项](docs/screenshots/xmax-manual.png) |

[图文教程预览](docs/screenshots/guide-start.png) · [安装与升级](docs/installation.md) · [摄像头与 OBS](docs/devices.md) · [组件离线准备](docs/dependencies.md)

## 隐私和费用

- 只使用有权使用的形象和声音，征得出镜者同意，并按使用场景标注 AI 生成内容。
- 密钥保存在当前用户的 Windows 凭据管理器。确认启动后，所选服务商会接收完成任务所需的图片、提示词和实时媒体。编辑发送摄像头视频，互动需要当次确认麦克风授权。
- 确认开始后可能计费。用完点「停止替换」或「停止互动」，等待会话结束。关闭本机预览不会结束云端会话。若显示「待核对」，请先在服务商控制台核实会话和账单，避免重复启动。

## 从源码构建

目标为 Windows 10 2004 及以上或 Windows 11 x64。建议使用 Node.js 24、npm、uv、Windows PowerShell 5.1、Visual Studio C++ x64/x86 工具链和 Windows SDK。首次构建需联网并按组件许可使用相关依赖。脚本会在项目目录准备嵌入式 Python 和固定版本的依赖。

在源码根目录打开 PowerShell，生成可分发的便携包。

```powershell
.\build.bat -Native -PortableOnly
```

输出文件为 `build/RoleChange-win-x64.zip`。本机完整目录会包含单独下载的组件，请勿直接将其打包公开。开发时可运行 `.\start.bat`。如需执行完整验证，请准备 Chrome 或设置 `ROLECHANGE_TEST_BROWSER=msedge`，然后运行以下命令。第二步会补齐隔离安装测试需要的组件缓存。

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\setup.ps1 -Native -Tests
.\runtime\python.exe -B -X utf8 -m server.components --cache build/cache
.\build.bat -Native -Verify
```

详见 [架构与进程隔离](docs/architecture.md)、[Vidu 媒体桥](modules/vidu-rtc/README.md)、[Xmax 媒体桥](modules/xmax-rtc/README.md) 和 [会话与计费核对](docs/rtc.md)。

## 校验下载文件

在下载目录运行 `Get-FileHash .\RoleChange-win-x64.zip -Algorithm SHA256`。版本 **1.5.8** 的 ZIP 共 220,386,885 字节，SHA-256 如下。

```text
74F3C0DE65D1762C2CE663F02AA157E8FAA7759793E464A1E6C3C669749E5E34
```

## 许可与致谢

RoleChange 自有代码按 [MIT 许可证](LICENSE) 开源。第三方代码、组件、模型服务及商标各自适用原有许可或服务条款。作者联系二维码用于联系作者，不属于代码许可范围。

- Vidu 实时编辑和数字人互动通过独立媒体进程使用阿里云 ARTC，Xmax 实时编辑使用 Xmax Windows SDK。
- 虚拟摄像头输出使用 [pyvirtualcam](https://github.com/letmaik/pyvirtualcam) 和基于 [UnityCapture](https://github.com/schellingb/UnityCapture) 的 DirectShow 组件，保留[原版权及许可声明](modules/virtual-camera/THIRD_PARTY_NOTICES.txt)。
- 更多版本、来源、摘要与分发范围见[第三方依赖说明](docs/dependencies.md)。
