#define NOMINMAX
#include <windows.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "rtc/engine_device_manager.h"
#include "rtc/engine_interface.h"
#include "rtc/engine_media_engine.h"

using namespace AliRTCSdk;

namespace {
constexpr int kMaxPixels = 1920 * 1080;
enum Result { Ok = 0, EngineError = -1, CameraMissing = -2, CameraError = -3,
              VideoSetupError = -4, JoinError = -5, SubscribeError = -6, Disconnected = -7,
              MicrophoneUnavailable = -11, SpeakerUnavailable = -12, AudioUnavailable = -13,
              ConsentRequired = -14, AmbiguousSource = -15 };

std::wstring from_bytes(const char* text, UINT code_page) {
    if (!text || !*text) return {};
    const DWORD flags = code_page == CP_UTF8 ? MB_ERR_INVALID_CHARS : 0;
    const int length = MultiByteToWideChar(code_page, flags, text, -1, nullptr, 0);
    if (length <= 1) return {};
    std::wstring wide(static_cast<size_t>(length), L'\0');
    MultiByteToWideChar(code_page, flags, text, -1, wide.data(), length);
    wide.pop_back();
    return wide;
}
}

#include "audio_endpoints.h"
#include "avatar_routes.h"

namespace {
class RtcBridge final : public AliEngineEventListener, public IVideoFrameObserver {
public:
    RtcBridge(const char* user, const char* render_uid, bool avatar) :
        render_uid_(render_uid), avatar_(avatar), routes_(user) {
        frame_.reserve(kMaxPixels * 3 / 2);
    }

    ~RtcBridge() override {
        if (!engine_) return;
        if (media_) media_->UnRegisterVideoSampleObserver(this);
        if (join_requested_) {
            if (avatar_) {
                engine_->PublishLocalAudioStream(false);
                engine_->StopAudioCapture();
            } else {
                engine_->PublishLocalVideoStream(false);
                engine_->EnableLocalVideo(false);
            }
            engine_->LeaveChannel();
        }
        engine_->SetEngineEventListener(nullptr);
        AliEngine::Destroy();
    }

    int start_edit(const char* camera, const char* channel, const char* user,
                   const char* token, int width, int height) {
        if (avatar_) return EngineError;
        const int ready = initialize();
        if (ready != Ok) return ready;
        const int selected = select_camera(camera);
        if (selected != Ok) return selected;
        AliEngineVideoEncoderConfiguration config;
        config.dimensions.width = width;
        config.dimensions.height = height;
        config.frameRate = AliEngineFrameRateFps25;
        config.bitrate = 0;
        if (engine_->SetVideoEncoderConfiguration(config) || engine_->EnableLocalVideo(true) ||
            engine_->PublishLocalVideoStream(true)) return VideoSetupError;
        return join(channel, user, token);
    }

    int start_avatar(const char* channel, const char* user, const char* token) {
        if (!avatar_) return ConsentRequired;
        int result = defaults_.inspect(true);
        if (result != Ok) return result;
        result = initialize();
        if (result != Ok) return result;
        // Both controls are mandatory. Muting camera alone still captures video.
        if (engine_->PublishLocalVideoStream(false) || engine_->EnableLocalVideo(false) ||
            engine_->IsLocalVideoStreamPublished()) return VideoSetupError;
        result = select_audio();
        if (result != Ok) return result;
        result = check_audio();
        if (result != Ok) return result;
        if (engine_->PublishLocalAudioStream(true)) return MicrophoneUnavailable;
        return join(channel, user, token);
    }

private:
    int initialize() {
        AliEngine::SetLogLevel(AliEngineLogLevelNone);
        AliEngine::EnableUploadLog(false);
        engine_ = AliEngine::Create("");
        if (!engine_) return EngineError;
        engine_->EnableStatsReport(false);
        engine_->SetEngineEventListener(this);
        // Configure both directions before joining. The SDK normally publishes audio by default.
        if (engine_->SetChannelProfile(AliEngineCommunication) ||
            engine_->PublishLocalAudioStream(false) ||
            engine_->SetDefaultSubscribeAllRemoteAudioStreams(false) ||
            engine_->SetDefaultSubscribeAllRemoteVideoStreams(false)) return VideoSetupError;
        return Ok;
    }

    int join(const char* channel, const char* user, const char* token) {
        void* observer = nullptr;
        if (engine_->QueryInterface(AliEngineInterfaceMediaEngine, &observer) || !observer)
            return EngineError;
        media_ = static_cast<IAliEngineMediaEngine*>(observer);
        media_->RegisterVideoSampleObserver(this);

        // ARTC single-parameter token carries its own application and signing metadata.
        const int result = engine_->JoinChannel(token, channel, user, "RoleChange");
        if (result != 0) {
            fail(JoinError, result);
            return JoinError;
        }
        join_requested_ = true;
        return Ok;
    }

    int select_audio() {
        void* manager = nullptr;
        if (engine_->QueryInterface(AliEngineInterfaceAudioDeviceManger, &manager) || !manager)
            return AudioUnavailable;
        audio_ = static_cast<IAliEngineAudioDeviceManager*>(manager);
        microphone_id_ = sdk_endpoint(audio_->GetAudioCaptureList(), defaults_.microphone);
        speaker_id_ = sdk_endpoint(audio_->GetAudioPlayerList(), defaults_.speaker);
        if (microphone_id_.empty() || audio_->SetCurrentAudioCaptureID(microphone_id_.c_str()))
            return MicrophoneUnavailable;
        if (speaker_id_.empty() || audio_->SetCurrentAudioPlayerID(speaker_id_.c_str()))
            return SpeakerUnavailable;
        audio_bound_ = true;
        return Ok;
    }

    int check_audio() {
        const int current = defaults_.check();
        if (current != Ok) return current;
        const auto recording = audio_->GetCurrentAudioCaptureID();
        const auto playback = audio_->GetCurrentAudioPlayerID();
        if (!recording.c_str() || microphone_id_ != recording.c_str()) return MicrophoneUnavailable;
        if (!playback.c_str() || speaker_id_ != playback.c_str()) return SpeakerUnavailable;
        return Ok;
    }

public:
    int poll(int* sdk_code) {
        if (joined_.load() && fault_.load() == Ok) {
            const auto now = std::chrono::steady_clock::now();
            if (now >= device_check_) {
                device_check_ = now + std::chrono::milliseconds(500);
                if (avatar_) {
                    const int result = check_audio();
                    if (result != Ok) fail(result, 0);
                } else {
                    const auto current = devices_->GetCurrentCameraID();
                    const auto* current_id = current.c_str();
                    if (current_id && *current_id && camera_id_ != current_id) fail(CameraError, 0);
                }
            }
            const int pending_track = track_.exchange(-1);
            if (avatar_ && fault_.load() == Ok) {
                const int result = routes_.subscribe(engine_);
                if (result) fail(SubscribeError, result);
            } else if (!avatar_ && pending_track > AliEngineVideoTrackNo) {
                const auto track = static_cast<AliEngineVideoTrack>(pending_track);
                const int result = engine_->SubscribeRemoteMediaStream(render_uid_.c_str(), track, true, false);
                if (result != 0) fail(SubscribeError, result);
            }
        }
        const int result = fault_.load();
        *sdk_code = sdk_code_.load();
        return result;
    }

    bool copy_frame(uint8_t* destination, int capacity, int* width, int* height, int* rotation) {
        std::lock_guard lock(frame_lock_);
        if (!frame_pending_ || frame_.size() > static_cast<size_t>(capacity)) return false;
        std::memcpy(destination, frame_.data(), frame_.size());
        *width = width_;
        *height = height_;
        *rotation = rotation_;
        frame_pending_ = false;
        return true;
    }

    int sdk_code() const { return sdk_code_.load(); }

private:
    int select_camera(const char* name) {
        const auto requested = from_bytes(name, CP_UTF8);
        if (requested.empty()) return CameraMissing;
        void* manager = nullptr;
        if (engine_->QueryInterface(AliEngineInterfaceVideoDeviceManger, &manager) || !manager)
            return CameraError;
        devices_ = static_cast<IAliEngineVideoDeviceManager*>(manager);
        auto* list = devices_->GetCameraList();
        if (!list) return CameraMissing;
        std::string id;
        unsigned matches = 0;
        for (unsigned index = 0; index < list->GetCount(); ++index) {
            const auto info = list->GetDeviceInfo(index);
            const auto* label = info.deviceName.c_str();
            if (requested == from_bytes(label, CP_UTF8) || requested == from_bytes(label, CP_ACP)) {
                const char* id_bytes = info.deviceID.c_str();
                if (id_bytes && *id_bytes) {
                    ++matches;
                    id = id_bytes;
                }
            }
        }
        list->Release();
        if (matches != 1) return CameraMissing;
        if (devices_->SetCurrentCameraID(id.c_str()) != 0) return CameraError;
        camera_id_ = std::move(id);
        return Ok;
    }

    void fail(int error, int sdk_code) {
        std::lock_guard lock(fault_lock_);
        if (fault_.load() != Ok) return;
        sdk_code_ = sdk_code;
        fault_ = error;
    }

    void OnJoinChannelResult(int result, const char*, int) override {
        if (result == 0) joined_ = true;
        else fail(JoinError, result);
    }

    void OnJoinChannelResult(int result, const char*, const char*, int) override {
        if (result == 0) joined_ = true;
        else fail(JoinError, result);
    }

    void OnRemoteTrackAvailableNotify(const char* uid, AliEngineAudioTrack audio, AliEngineVideoTrack track) override {
        if (avatar_) {
            if (!routes_.announce(uid, audio, track)) fail(AmbiguousSource, 0);
        } else if (uid && render_uid_ == uid) {
            track_ = static_cast<int>(track);
        }
    }

    void OnRemoteUserOffLineNotify(const char* uid, AliEngineUserOfflineReason) override {
        if (avatar_ && routes_.bound(uid)) fail(Disconnected, 0);
    }

    void OnAudioDeviceStateChanged(const AliEngineDeviceInfo& device, AliEngineExternalDeviceType type,
                                   AliEngineExternalDeviceState state) override {
        if (!avatar_ || !audio_bound_.load() || state != AliEngineExternalDeviceRemove) return;
        const auto* id = device.deviceID.c_str();
        if (type == AliEngineExternalTypeAudioCapture && (!id || !*id || microphone_id_ == id))
            fail(MicrophoneUnavailable, 0);
        if (type == AliEngineExternalTypeAudioPlayout && (!id || !*id || speaker_id_ == id))
            fail(SpeakerUnavailable, 0);
    }

    void OnConnectionStatusChange(int status, int reason) override {
        if (status == AliEngineConnectionFailed) fail(Disconnected, reason);
    }

    void OnBye(int code) override { fail(Disconnected, code); }
    void OnAuthInfoExpired() override { fail(Disconnected, 0); }
    void OnOccurError(int error, const char*) override { fail(Disconnected, error); }

    void OnLocalDeviceException(AliEngineLocalDeviceType device, AliEngineLocalDeviceExceptionType error,
                                const char*) override {
        if (avatar_) {
            if (device == AliEngineLocalDeviceTypeMic) fail(MicrophoneUnavailable, static_cast<int>(error));
            if (device == AliEngineLocalDeviceTypeSpeaker) fail(SpeakerUnavailable, static_cast<int>(error));
            if (device == AliEngineLocalDeviceTypeAudioDevice) fail(AudioUnavailable, static_cast<int>(error));
        } else if (device == AliEngineLocalDeviceTypeCamera || device == AliEngineLocalDeviceTypeVideoDevice)
            fail(CameraError, static_cast<int>(error));
    }

    uint32_t GetObservedFramePosition() override { return AliEnginePositionPreRender; }
    bool OnCaptureVideoSample(AliEngineVideoSource, AliEngineVideoRawData&) override { return false; }
    bool OnPreEncodeVideoSample(AliEngineVideoSource, AliEngineVideoRawData&) override { return false; }

    bool OnRemoteVideoSample(const char* uid, AliEngineVideoSource source, AliEngineVideoRawData& raw) override {
        const int width = raw.width;
        const int height = raw.height;
        if (!uid || (avatar_ ? !routes_.matches_video(uid, source) : render_uid_ != uid) ||
            raw.format != AliEngineVideoFormatI420 ||
            width <= 0 || height <= 0 || width > 1920 || height > 1920 ||
            (width % 2) || (height % 2) || width * height > kMaxPixels ||
            !raw.dataYPtr || !raw.dataUPtr || !raw.dataVPtr ||
            raw.strideY < width || raw.strideU < width / 2 || raw.strideV < width / 2) return false;
        std::unique_lock lock(frame_lock_, std::try_to_lock);
        if (!lock.owns_lock()) return false;
        frame_.resize(static_cast<size_t>(width) * height * 3 / 2);
        auto* output = frame_.data();
        pack_plane(output, raw.dataYPtr, raw.strideY, width, height);
        pack_plane(output, raw.dataUPtr, raw.strideU, width / 2, height / 2);
        pack_plane(output, raw.dataVPtr, raw.strideV, width / 2, height / 2);
        width_ = width;
        height_ = height;
        rotation_ = raw.rotation;
        frame_pending_ = true;
        return false;
    }

    static void pack_plane(uint8_t*& output, const void* plane, int stride, int width, int rows) {
        const auto* line = static_cast<const uint8_t*>(plane);
        for (int index = 0; index < rows; ++index) {
            std::memcpy(output, line + static_cast<size_t>(index) * stride, width);
            output += width;
        }
    }

    const std::string render_uid_;
    const bool avatar_;
    AvatarRoutes routes_;
    DefaultAudio defaults_;
    AliEngine* engine_ = nullptr;
    IAliEngineMediaEngine* media_ = nullptr;
    IAliEngineVideoDeviceManager* devices_ = nullptr;
    std::string camera_id_;
    IAliEngineAudioDeviceManager* audio_ = nullptr;
    std::string microphone_id_, speaker_id_;
    std::atomic<bool> audio_bound_ = false;
    std::chrono::steady_clock::time_point device_check_;
    bool join_requested_ = false;
    std::atomic<bool> joined_ = false;
    std::atomic<int> track_ = -1;
    std::mutex fault_lock_;
    std::atomic<int> fault_ = Ok;
    std::atomic<int> sdk_code_ = 0;
    std::mutex frame_lock_;
    std::vector<uint8_t> frame_;
    bool frame_pending_ = false;
    int width_ = 0;
    int height_ = 0;
    int rotation_ = 0;
};

std::unique_ptr<RtcBridge> bridge;
}

extern "C" __declspec(dllexport) const char* rcvidu_rtc_version() {
    return AliEngine::GetSDKVersion();
}

extern "C" __declspec(dllexport) int rcvidu_audio_probe() {
    try {
        DefaultAudio devices;
        return devices.inspect(false);
    } catch (...) {
        return AudioUnavailable;
    }
}

extern "C" __declspec(dllexport) int rcvidu_avatar_start(
    const char* channel, const char* user, const char* token, int microphone_consent, int* sdk_code) {
    // The avatar ABI deliberately has no camera input.
    if (microphone_consent != 1) return ConsentRequired;
    if (bridge || !channel || !*channel || !user || !*user || !token || !*token || !sdk_code)
        return EngineError;
    try {
        auto session = std::make_unique<RtcBridge>(user, "", true);
        const int result = session->start_avatar(channel, user, token);
        *sdk_code = session->sdk_code();
        if (result == Ok) bridge = std::move(session);
        return result;
    } catch (...) {
        return EngineError;
    }
}

extern "C" __declspec(dllexport) int rcvidu_rtc_start(
    const char* camera, const char* channel, const char* user, const char* token,
    const char* render_uid, int width, int height, int* sdk_code) {
    if (bridge || !camera || !*camera || !channel || !*channel || !user || !*user ||
        !token || !*token || !render_uid || !*render_uid || !std::strcmp(user, render_uid) || !sdk_code)
        return EngineError;
    try {
        auto session = std::make_unique<RtcBridge>(user, render_uid, false);
        const int result = session->start_edit(camera, channel, user, token, width, height);
        *sdk_code = session->sdk_code();
        if (result == Ok) bridge = std::move(session);
        return result;
    } catch (...) {
        return EngineError;
    }
}

extern "C" __declspec(dllexport) int rcvidu_rtc_poll(int* sdk_code) {
    try {
        return bridge && sdk_code ? bridge->poll(sdk_code) : EngineError;
    } catch (...) {
        return EngineError;
    }
}

extern "C" __declspec(dllexport) int rcvidu_rtc_frame(
    uint8_t* destination, int capacity, int* width, int* height, int* rotation) {
    return bridge && bridge->copy_frame(destination, capacity, width, height, rotation);
}

extern "C" __declspec(dllexport) void rcvidu_rtc_close() { bridge.reset(); }
