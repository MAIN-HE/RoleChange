# 依赖与发布检查

本机构建用于当前机器验证。RoleChange-win-x64.zip 供换机部署，保留自编桥接 DLL，需要用户自行按许可补装视频组件。尚未取得针对所有组件的公开商业再分发确认。打包脚本不代替授权审核，也不会代为开通服务商账号。

| 组件 | 使用范围及许可资料 |
| --- | --- |
| Electron 44.12.2、Chromium | 桌面外壳与独立的 Vidu 编辑及互动媒体进程。保留目录内的 LICENSE、LICENSES.chromium.html 和运行库。构建阶段使用 @electron/asar、rcedit 与 resvg-js，版本固定于 desktop/package-lock.json。 |
| Vue 3、Pinia、Element Plus、Lucide 等 | 前端生产依赖和许可随 Vite 构建收集到 frontend/NOTICE.txt。发行版位于 resources/core/frontend。Vite、TypeScript、Playwright 仅开发测试使用。 |
| CPython 3.12.10 x64 | [官方嵌入发行版](https://www.python.org/downloads/release/python-31210/)，许可证见 runtime/LICENSE.txt。SQLite 随解释器提供。单独安装的 Python 不参与运行。 |
| FastAPI、Uvicorn、Pydantic、Starlette、python-multipart | 本地接口和输入校验。版本与传递依赖见 requirements.txt。保留 Python 包中的授权文本和元数据。 |
| NumPy 2.2.6、OpenCV headless 4.12.0.88、Pillow 12.2.0 | 视频转换及参考图处理。保留 NumPy 运行库、Pillow 和 OpenCV 许可证，包括 cv2/LICENSE-3RD-PARTY.txt。未携带不使用的 OpenCV VideoIO 外挂 FFmpeg。 |
| requests 2.33.1、websockets 15.0.1 | Vidu 控制链路。TLS 校验开启，禁止服务商请求使用系统代理自动跳转和调试报文日志。 |
| [pyvirtualcam 0.15.0](https://pypi.org/project/pyvirtualcam/0.15.0/) | [GPL v2 文本](https://github.com/letmaik/pyvirtualcam/blob/main/LICENSE)。完整本机目录包含 Windows x64 wheel 内容，外部部署 ZIP 不包含。若计划对外分发组合软件，需先核实 GPL 对组合及对应源码的要求。 |
| [UnityCapture](https://github.com/schellingb/UnityCapture) | 使用经哈希核对的 32/64 位 DirectShow 筛选器。MIT 通知保留在 modules/virtual-camera/THIRD_PARTY_NOTICES.txt，详见 devices.md。 |
| [ARTC Web SDK 7.1.9](https://g.alicdn.com/apsara-media-box/imp-web-rtc/7.1.9/aliyun-rtc-sdk.js) | 1.5.3 的 Vidu S3 实时编辑与互动共用 [Vidu 快速开始](https://platform.vidu.cn/vidu-stream/doc/s3-editing/quick-start)指定的版本。完整本机目录包含已校验的脚本，便携 ZIP 不含该脚本。对外提供前须核实使用和再分发授权。 |
| [ARTC Windows 7.6.0](https://www.alibabacloud.com/help/zh/ims/developer-reference/download-the-sdk)、[XmaxSDK 2.2.1](https://github.com/Xmax-AI/XmaxSDK-Windows/releases/tag/2.2.1) | ARTC Windows 仅用于组件探测和默认音频端点只读预检。XmaxSDK 负责 Xmax 实时编辑。仅本机完整目录带厂商 DLL。XmaxSDK 自身附 MIT 声明，依赖的 Agora 4.6.2 和其他 SDK、编码器仍需分别核查。详见 [RTC 说明](rtc.md) 与 [Agora 使用条款](https://www.agora.io/en/terms-of-service/)。 |
| Microsoft VC++ x64 | 本机目录就近使用已安装的 Visual Studio Redist 库。外部部署请使用微软[官方安装说明](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。各 wheel 与嵌入 Python 自带的私有 DLL 保持原样。 |

## 补装与核验

解压后双击 RoleChange.exe，在准备窗口点击「下载并准备」后，应用从阿里云、Xmax 官方 GitHub 和 PyPI 下载固定版本，逐一校验 SHA-256，按文件清单安装至本程序 `resources/core`，并在本机检查两个引擎的依赖。此过程不打开物理相机或麦克风，不上传图片或创建云端会话。关闭应用后也可以运行 Install-Components.bat 手动修复。

网络受限时，在 `%LOCALAPPDATA%\RoleChange\components` 预置以下四个文件，再打开应用点「下载并准备」。校验通过的本地缓存不会重复下载。请将原厂 Web SDK 文件按表中名称保存，保留原始字节。原厂版本变动时不要跳过摘要检查。

| 缓存相对路径 | SHA-256 |
| --- | --- |
| pyvirtualcam.zip，原文件为 pyvirtualcam-0.15.0-cp312-cp312-win_amd64.whl | 761F8D25E96D7987E0C383AC144BD5D314B9D4EDEE07E844F057DFB6C8DDB6DA |
| rtc/vidu/aliyun-rtc-sdk-7.1.9.js | 8100338351CE622A1D25E26997247E55B09135F458B90E748995B357CE26E376 |
| rtc/vidu/aliyun-artc-7.6.0.zip | 5B2D2F5CA7055DE5DAB1486B6C635ABAAD02E7AB0137C68B95183523D3585266 |
| rtc/xmax/xmax-sdk-2.2.1.zip | 368CA2CD02DC8BAA6EF20438D67EF926C6B952952292029453113B7424CD4F1A |

Web SDK 安装到 `resources/core/modules/vidu-rtc/runtime/aliyun-rtc-sdk.js`。Vidu 实时编辑和实时互动均从本机加载该文件。离线缓存仅用于准备组件，实际生成仍需连接所选服务商及其 RTC 网络。

两个引擎都需要合法开通的服务、有效区域和额度。正式发布前，还需核对应用自身、原有模块、驱动变体、第三方商标、RTC 和编码库的授权，处理代码签名、用户条款及隐私告知。
