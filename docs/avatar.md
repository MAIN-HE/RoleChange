# 实时互动 · Vidu S3 Avatar

## 使用方式

在「Vidu S3 → 实时互动」待机区点击角色卡，或点左侧「内置角色」。四个角色均采用为 RoleChange 生成的虚构单人肖像。

| 角色 | 音色 | 对话风格 |
| --- | --- | --- |
| 小满 | 苏瑶 Serena | 温柔倾听，从日常小事聊起 |
| 知微 | 四月 Maia | 理清工作目标，练习简短汇报 |
| 阿晨 | 晨煦 Ethan | 轻松主持，用趣味提问带动话题 |
| 闻舟 | 厚 Harvey | 从生活中的例子讲清知识点 |

选择时本机同时保存图片、音色、人设和开场白的配置。可以直接修改角色设定，点击语音对话旁的音色名称调整音色和开场白。点「撤销选角」可恢复选择前的互动草稿。关闭程序会保留当前设置，清空临时撤销历史。内置图片单独存放。要使用自己的形象，可以直接上传或拖入照片。

要保留图片、音色和开场白，只替换对话风格，可点「角色设定」下方的快捷示例，或点「人设示例」查看全部八条。应用后可继续改写。点「撤销人设」恢复之前的文字。选用角色和选用人设按先后顺序逐步撤销。

在左侧点击「引擎配置」，配置对应区域的 Vidu 密钥和输出并保存。使用内置角色，或自行选择一张单人形象图并填写人设，然后点击「开始互动」。留空时使用应用的中文对话助手人设。开场问候要求可不填。建议戴耳机，减少扬声器回声进入麦克风。使用前请确认有权向服务商提交所选图片及语音内容。

在「引擎配置 → 数字人音色」中输入中文名或英文名即可筛选音色。初次使用和从旧版升级时默认选中 **苏瑶 Serena**。点击「保存配置」会在本机记住选择。下次开始互动前，确认窗口会显示已选音色。

软件提供 [Vidu 音色列表](https://platform.vidu.cn/vidu-stream/doc/voice-list)中适用于实时互动默认语音模型 `qwen_omni` 的 56 款预设。创建会话时，应用将所选音色的原始标识（如 `Serena`）传入 `avatar.voice`。切换音色只影响数字人的回复声音。

确认开始后，Vidu 接收形象图、人设、音色标识、问候要求和麦克风音频，负责处理实时对话、生成回复语音并渲染数字人画面。该模式不需要物理摄像头。虚拟摄像头提供视频，接收端的声音设置需单独确认。对话可能持续计费，使用完毕请停止并等待会话结束。如应用提示待确认，请先在 Vidu 控制台核实本次会话与账单，避免重复创建。

RoleChange 接入 [S3-Avatar 实时版](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/introduction)。它不需要用户另配语音识别、对话模型或语音合成服务。[组件版](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/component/introduction)和[离线版](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/async/introduction)属于其他产品形态。

1.5.3 在每次明确授权后，先只读检查默认音频端点，再通过独立的 Electron 媒体进程绑定默认麦克风和播放设备。互动页 `desktop/vidu-avatar.html` 与 `desktop/vidu-avatar.js` 使用本机 ARTC Web SDK 7.1.9，禁止相机采集。若默认设备变更，请待本次会话结束后再启动。

## 控制与媒体

控制适配器位于 `server/vidu_avatar.py`。中国大陆使用 `api.vidu.cn`，海外使用 `api.vidu.com`。创建、查询和 WebSocket 握手均使用服务端 [Token 鉴权](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/auth)。凭据保留在后端，应用不将其附加到连接 URL。角色替换的 S3-Editing 接口独立处理。

| 步骤 | 输入及判定 |
| --- | --- |
| [创建会话](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/avatar-full-create) | 仅本模式的创建请求使用 5 秒连接超时、60 秒读取超时。单次 POST `/live/s_avatar/realtime`，明确指定 `model=vidu-s3`、`call_mode=video`、`rtc.provider=artc`。发送一张规范化的 PNG、`avatar.persona` 和可选的 `avatar.greeting_instruction`。使用平台默认语音配置，关闭录播和转写。 |
| 检查响应 | 要求 HTTP 200、同款模型、匹配的分辨率、`live.status=waiting`、有效的 `live.id`、顶层 `client_secret` 及未过期的 ARTC 凭证。客户端不使用浏览器凭证建立连接。结果不明时不重试创建。 |
| [控制握手](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/avatar-full-connect) | WSS `/live/ws/live/connect` 仅携带 `live_id` 和本次随机 `conn_id`。发送 type 1 初始化，严格检查匹配的 type 2 回执与布尔成功标志。仅在 `NOT_READY` 时于原连接内有限等待重试。 |
| [双向语音与视频](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/avatar-full-rtc) | 控制握手成功后，独立 RTC 工作进程使用临时凭证入会，发布麦克风音频并接收数字人音视频。通过远端媒体事件发现流，`rtc.user_id` 仅代表本地身份。实时版未定义编辑版的 `render_uid`，适配器将其留空。握手或入会成功不能充当视频首帧。 |
| [结束与账单](https://platform.vidu.cn/vidu-stream/doc/s3-avatar/realtime/steps/live-query) | 已就绪的连接发送一次 type 5 空载荷挂断，处理 type 6 强制结束、type 103 错误及断线。查询 GET `/live/v1/lives/{live_id}`，仅相同编号的 `live.status=ended` 可确认终态。停止时尚未完成初始化，且无法取得成功回执，则关闭连接并继续查询终态。 |

点击停止时若创建尚未返回，程序会等待该请求的结果。收到有效会话编号后，仍尝试在原会话上完成控制初始化、挂断并核实终态，不会再次创建。关闭应用时后端最多等待互动任务 90 秒，桌面外壳最多等待后端 100 秒。

有编号且程序未退出时，可点击「重新查询」。程序检查原模式、区域和凭据指纹，仅对该编号发出一次只读查询。`on_live` 表示仍在运行，`waiting`、`prepared` 和 `ending` 都不能确认结束。无编号或重启后请到控制台核实。实际消费以账单为准。

应用将形象图提交大小限制为 10 MiB，在本机统一解码、纠正方向并移除原图附加信息。服务商允许更大的 Base64 输入，解码后须小于 20 M。数字人协议还支持 2K，本应用采用当前视频链路的 720p、1080p。用户输入人设上限为 1800 字符，开场问候要求上限为 200 字符。问候要求用于引导开场内容，无法保证逐字播报。

## 验证范围

从项目根运行 `runtime\python.exe -B -X utf8 tests/test_vidu_avatar.py -v`。协议测试均使用内存合成图片、模拟 HTTP 响应和模拟 WebSocket，验证区域与鉴权、请求字段、RTC 凭证校验、握手重试、取消、挂断、错误脱敏及终态匹配。

这些测试没有使用真实密钥、打开设备、连接 Vidu 或产生云端账单。实际双向语音、远端口型与音画同步、外部软件收流，以及服务商最终账单，须在获得对应授权后另行实测。

