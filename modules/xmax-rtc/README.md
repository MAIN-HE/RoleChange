# RoleChange · Xmax X2.2 与 X2.2 Flash

Windows x64 工作进程独立加载 `runtime/rolechange_xmax_rtc.dll`、[XmaxSDK 2.2.1](https://github.com/Xmax-AI/XmaxSDK-Windows/releases/tag/2.2.1) 和 Agora 4.6.2。目标系统为 Windows 10 2004（19041）或更高版本和 Windows 11，需 Media Foundation 和 Visual C++ x64 运行库。

## 模型和画质

无设备探测和正式启动共用 `create_controller`。桥接先检查 SDK 版本、RTC 支持和[所选模型标识](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/include/xmax/RealtimeModel.hpp)。随后向 `xmax_realtime_create_with_options` 显式传入 `x2.2` 或 `x2.2-flash`，以及用户选择的 `adaptive_quality_enabled`，并通过 `xmax_realtime_get_quality` 读回自适应开关。检查不符即停止，不切换模型或服务商。

标准版默认相机目标为 1920×1080、30 fps，Flash 为 1280×704、30 fps。虚拟相机 720p / 1080p 画布由 Python 输出层独立控制，实际接收的分辨率和帧率仍取决于模型、设备、网络及服务。

- 选择自适应时，由 SDK 分别调整上行编码和下行画质。桥接不调用手动档位接口。
- 关闭自适应时，SDK 入会时按 L1 启动。[官方接口](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/include/xmax/xmax.h) 只允许在生成中改变档位。桥接在取得结果轨道后、报告阶段 7 之前依次设置上行和下行，再核对控制器回读值。任一项失败即中止，并由工作进程执行常规会话清理。L1 最高，L5 最低。档位为 SDK 的相对质量设置，部分输入下相邻档位可能解析到相同的尺寸。

SDK 可在系统 LocalAppData 下的 `XmaxSDK\Cache` 留存上行与下行画质级别和时间戳。缓存按模型分组，有效期一小时。路径由 [厂商偏好存储](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Foundation/Storage/PreferenceStore.cpp) 通过 Windows 已知文件夹接口确定，字段见 [QualityHistory](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Stream/Quality/QualityHistory.hpp)。

## 探测与会话

在项目根运行 `runtime\python.exe -B -m server.rtc_worker --probe xmax`。探测用空密钥创建并销毁本地控制器，不枚举或打开摄像头，不上传图片，不连接云端。需要直接验证原生接口时，在同一线程按下表顺序调用。探测结果仅代表本机组件和配置。

| C 导出 | 期望值 | 依据 |
| --- | --- | --- |
| `rcxmax_sdk_version()` | `"2.2.1"` | 实际加载的 SDK |
| `rcxmax_probe_options(flash, adaptive)` | `1` | 两个参数各为 0 或 1。就绪且本地控制器释放成功 |
| `rcxmax_model()` | `"x2.2"` 或 `"x2.2-flash"` | SDK 返回且已传给控制器的模型 ID |
| `rcxmax_adaptive_quality()` | `0` 或 `1` | 控制器实测的 `adaptive_enabled` |

`rcxmax_start_v3` 在 V2 参数末尾追加四个整数 `flash, adaptive, uplink, downlink`。开关各自为 0 或 1，两个档位分别为 1 至 5。桥接返回 -11 表示参数不合法，-12 为上行设置失败，-13 为下行设置失败，-14 为策略或档位回读失败。另一个输出参数 `sdk_code` 保留原生错误码。旧探测与旧启动入口继续使用标准版和自适应策略。

Xmax 只提供实时编辑。工作进程先核对选定的摄像头，原生桥按唯一的摄像头名称绑定 SDK 设备 ID。角色参考图仅用于生成条件。麦克风关闭，远端音量为零，SDK 内部仍可能订阅静音的远端音轨。通过官方存储接口提交参考图并校验安全性，确认上传成功后才调用可取消的生成接口。进度和错误只提供数字。收到结果轨道后仍须等待实际输出帧。

## 结束会话

同一工作线程可在生成请求返回后、关闭之前调用 `rcxmax_session_id()` 获取当前会话 ID。调用 `rcxmax_close()` 时，桥接分别在 SDK 关闭前和销毁前读取快照，核对非空 ID 是否一致。这样也能识别[直至关闭才出现的 ID](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Core/Realtime/XmaxRealtimeLifecycleManager.cpp#L515-L534)。随后销毁控制器和客户端。

关闭后立即在同一线程调用一次 `rcxmax_closed_session_id()`，由调用方复制返回值，仅供核对本次会话。重复读取、尚未进入生成、ID 缺失或冲突、疑似截断、读取异常和 SDK 关闭失败均返回空字符串。进入下一次启动时清空旧标识。不得将 ID 记录到日志。根据 [SDK 关闭实现](https://github.com/Xmax-AI/XmaxSDK-Windows/blob/2.2.1/Sources/XmaxSDK/Core/Realtime/XmaxRealtimeManager.cpp)，服务端清理错误可能仅记录在 SDK 内部。若无法取得可靠的云端终态，仍需到服务商控制台核对。

## 重编

在当前目录运行 `powershell.exe -NoProfile -File .\build.ps1`。已有对应的桥接 DLL 时，可加 `-InstallSDKOnly`。脚本校验原厂 ZIP 的 SHA-256、平台、ABI 和 Agora 支持。请保留 LICENSE、THIRD_PARTY 文件及 licenses 目录。详见 [视频组件说明](../../docs/rtc.md)。

在默认缓存目录完成重编后，源码开发环境可运行 `.\.build\verify.cmd`。原生单元测试用替身覆盖摄像头缺失、不同名、唯一匹配和重名四种情况，以及关闭前后 ID 校验、25 种手动档位组合、自动策略及设置失败情形。测试不调用真实设备或创建云端会话。验证脚本及其产物不进入发行包。
