# Windows 安装部署

## 本机使用

Windows 10 2004（内部版本 19041）或更高版本、Windows 11，均为 x64。直接双击完整包目录中的 **RoleChange.exe**。保留同目录的 resources、locales 和 DLL。桌面外壳、Python x64、前端及本机组件已准备好。首次使用请按[用户教程](user.md)配置虚拟摄像头和服务商。无需启动其他产品或安装开发工具。

## 换一台电脑

1. 拷贝 RoleChange-win-x64.zip 和同名 .sha256 文件，用 PowerShell 的 `Get-FileHash .\RoleChange-win-x64.zip` 对照校验值。将整个压缩包展开到属于当前用户的可写目录，例如「下载」下的独立应用文件夹。请勿直接从 ZIP 内启动。
2. 请阅读[第三方组件说明](dependencies.md)。该 ZIP 保留两套桥，省去外部 RTC SDK、pyvirtualcam 和单独提取的 MSVCP 库。请先确保系统已安装 [Microsoft Visual C++ x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。
3. 直接双击 RoleChange-Setup 文件夹中的 **RoleChange.exe**。首次启动会显示「准备视频组件」。确认有相应使用权限后，点「下载并准备」。应用会下载约 152 MiB 的官方组件、校验文件并自动打开工作台，以后通常直接进入工作台。可暂时跳过以便先查看工作台，下次启动会再次提示。网络受限时可按[离线缓存说明](dependencies.md)预置四个原厂文件。
4. ZIP 已包含 RoleChange Camera 安装文件。解压和「下载并准备」不会自动把设备注册到 Windows。首次进入工作台，选中 Vidu 或 Xmax，点击「引擎配置 → 安装 RoleChange Camera → 确认安装」，同意 Windows 管理员提示。刷新后选中该输出并保存。已安装且能检测到的电脑可跳过安装。如果运行库缺失，可在准备失败后点「微软运行库」，从微软安装 x64 版再重试。日常使用保持普通用户身份。两个引擎都需要对应服务商的可用 API Key 和网络连接。
5. 退出用关闭按钮或 **Stop-RoleChange.bat**。同一用户重复启动会激活已有窗口。请勿强杀 Python 或按进程名批量清理。

程序未代码签名。本次未在全新 Windows 虚拟机上测试。受管电脑请按组织策略核对来源、脚本签名和安装条件。Windows N 等缺少媒体组件的系统可能需由系统管理员补齐 Media Foundation。当前界面按最小可用区域 920 × 640 设计。

## 升级和移除

停止所有任务，确认远端会话已结束。退出旧版，将新版完整解压到新的可写目录。便携版发现组件标记过期、缺少 Web SDK 或文件摘要不一致时，会提示重新准备。点「下载并准备」后，程序会复用校验通过的缓存。

1.5.3 的 Vidu 实时编辑和实时互动共用 ARTC Web SDK 7.1.9。媒体进程使用随应用提供的 Electron，无需另装 Chrome。保留 ARTC Windows SDK 7.6.0 用于组件探测和默认音频端点只读预检。互动需要 Vidu S3 Avatar 权限、可用的系统默认麦克风和播放设备。Xmax 继续使用 XmaxSDK 2.2.1，只提供实时编辑。旧版 Xmax 互动工作区会回到编辑模式，不自动打开设备。升级后在左侧点「引擎配置」检查当前区域、模型和输出。

用户目录与程序目录分离。删除应用目录不会自动移除凭据、素材和虚拟设备。需要彻底卸载时，先在两套引擎配置中删除密钥，再按[设备说明](devices.md)卸载本软件的虚拟设备，关闭应用后备份并自行处理用户目录。

## 给用户打包

开发者双击源码根目录的 **打包给用户.bat**。打包完成后会在文件管理器定位 build/RoleChange-win-x64.zip。分发时保持压缩包原样，可另附同名 .sha256 校验文件。无需发送源码、完整本机目录、缓存或个人凭据。命令行等效操作为 `build.bat -PortableOnly`，追加 -Verify 可做离线验收。当前用户版允许在软件中直接准备组件。Install-Components.bat 仅用于关闭应用后的手动修复。

## 构建机器

源码根目录需可写。推荐 Node.js 24 x64、npm、uv、Windows PowerShell 5.1。初次重建依赖使用 npm 锁文件、requirements.txt 与固定摘要的 CPython 3.12.10 嵌入包。全量重编需要 Visual Studio C++ x64/x86 工具链、Windows SDK 和 vswhere。界面隔离测试默认使用已安装的 Chrome，也可通过 ROLECHANGE_TEST_BROWSER 指定 msedge。开发缓存和测试目录全部位于 build。

```powershell
.\start.bat
.\stop.bat
.\build.bat
.\build.bat -Native -Verify
```

- start.bat 构建前端后启动桌面和后端。stop.bat 通过单实例消息请求当前应用正常退出。
- build.bat 默认复用已生成的桥，生成完整本机目录、可补装的便携目录和 ZIP。若包目录已存在，构建器只替换带有自身标记的输出目录，请先关闭运行中的副本。
- -Native 会从校验过的原厂包重编两套 C++ 桥和本机设备工具。-Verify 会执行后端、浏览器、Electron、打包和隔离部署验证。合并使用时还会构建双位 DirectShow 测试接收器。
- 单独初始化环境可运行 `powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File scripts/setup.ps1 -Tests`。脚本默认通过 npmmirror 下载 Electron，核对锁定包附带的校验值。可将 ELECTRON_MIRROR 设为官方发布地址。脚本还会自动准备 Vidu 两个模式共用的 Web SDK，单独修复方法见 [RTC 组件说明](rtc.md)。更改 Python 依赖后要更新 requirements.txt。
