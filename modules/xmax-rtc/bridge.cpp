#include <xmax/xmax.h>

#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>
#include <utility>

namespace {
constexpr int kMaxPixels = 1920 * 1080;
constexpr auto kStandardModel = "x2.2";
constexpr auto kFlashModel = "x2.2-flash";
constexpr auto kSdkVersion = "2.2.1";
static_assert(XMAX_ABI_VERSION == 2u, "Review the Xmax ABI before upgrading");
using StageCallback = void (__cdecl *)(int code, int percent);

enum Stage : int {
    Initializing = 1, OpeningCamera, RequestingUpload, Uploading,
    AwaitingApproval, StartingGeneration, ResultTrackReady
};

enum BridgeError : int {
    InvalidOptions = -11, UplinkFailed = -12, DownlinkFailed = -13, QualityReadbackFailed = -14
};

bool valid_options(int flash, int adaptive) {
    return (flash == 0 || flash == 1) && (adaptive == 0 || adaptive == 1);
}

bool valid_level(int level) {
    return level >= 1 && level <= 5;
}

// The SDK invokes storage callbacks synchronously on the calling thread.
// Never forward diagnostics, URLs, credentials or the transfer buffer.
struct UploadProgress {
    StageCallback stage;
    xmax_cancellation_fn cancelled;
    int last_percent = -1;
    std::chrono::steady_clock::time_point last_report{};

    static int32_t XMAX_CALL cancel(void* context) noexcept {
        return static_cast<UploadProgress*>(context)->cancelled(nullptr);
    }

    static void XMAX_CALL report(void* context, uint64_t completed, uint64_t total) noexcept {
        auto& progress = *static_cast<UploadProgress*>(context);
        if (!progress.stage || !total || progress.last_percent == 100) return;
        if (completed >= total) {
            // WinHTTP has written the request body. COS acknowledgement and
            // the image safety check can still fail. Ignore repeated 100%.
            progress.last_percent = 100;
            progress.stage(AwaitingApproval, -1);
            return;
        }
        const int percent = static_cast<int>((completed * 100) / total);
        const auto now = std::chrono::steady_clock::now();
        if (percent <= progress.last_percent || (progress.last_percent >= 0 &&
            now - progress.last_report < std::chrono::milliseconds(120))) return;
        progress.last_percent = percent;
        progress.last_report = now;
        progress.stage(Uploading, percent);
    }
};

template<typename T>
T sized() {
    T value{};
    value.struct_size = sizeof(T);
    return value;
}

using SessionId = std::array<char, sizeof(xmax_event::session_id)>;

// Session data is confined to the worker. A failed read or a conflicting
// identifier poisons this result for the entire generation attempt.
struct SessionIdentity {
    SessionId value{};
    bool invalid = false;

    bool observe(xmax_realtime realtime) {
        auto state = sized<xmax_event>();
        if (xmax_realtime_get_state(realtime, &state) != XMAX_OK) {
            invalid = true;
            return false;
        }
        const size_t length = strnlen_s(state.session_id, sizeof(state.session_id));
        // SDK copy_utf8 can truncate at capacity-1, backing up by as many as
        // three more bytes. There is no flag to distinguish a truncated ID.
        if (length >= value.size() - 4) invalid = true;
        if (invalid || !length) return false;
        if (value[0] && std::strcmp(value.data(), state.session_id) != 0) {
            invalid = true;
            return false;
        }
        std::memcpy(value.data(), state.session_id, length + 1);
        return true;
    }
};

struct Session {
    xmax_client client{};
    xmax_realtime realtime{};
    uint64_t result_track{};
    bool generation_requested{};
    SessionIdentity identity{};

    int close(SessionId* confirmed = nullptr) {
        int result = XMAX_OK;
        result_track = 0;
        if (confirmed) *confirmed = {};
        if (realtime) {
            const bool check = confirmed && generation_requested;
            const bool before = check && identity.observe(realtime);
            result = xmax_realtime_close(realtime);
            // The final lifecycle state can be the first to expose the ID.
            // Query the still-valid controller before destroying it.
            const bool after = check && identity.observe(realtime);
            if (result == XMAX_OK && (before || after) && !identity.invalid)
                *confirmed = identity.value;
            xmax_realtime_destroy(realtime);
            realtime = nullptr;
        }
        if (client) {
            xmax_client_destroy(client);
            client = nullptr;
        }
        identity = {};
        return result;
    }

    ~Session() { close(); }
};

// Reject overlapping starts and serialize shutdown with controller creation.
std::mutex operation;
Session session;
thread_local int http_status = 0;
thread_local const char* verified_model = "";
thread_local int verified_adaptive = 0;
thread_local SessionId session_id{};
thread_local SessionId closed_session_id{};
thread_local SessionId issued_session_id{};

// Each SDK call may clear its thread-local diagnostic, including during
// teardown. Snapshot just the numeric HTTP status on the failing thread.
int remember_http_status(int result) {
    if (result < 0) {
        auto detail = sized<xmax_error_info>();
        if (xmax_last_error_info(&detail) == XMAX_OK && detail.code == result &&
            detail.http_status >= 100 && detail.http_status <= 599)
            http_status = detail.http_status;
    }
    return result;
}

int create_client(xmax_client* client, const char* key, int global) {
    auto options = sized<xmax_client_options>();
    options.abi_version = XMAX_ABI_VERSION;
    options.api_key = key;
    options.environment = global ? XMAX_ENVIRONMENT_GLOBAL : XMAX_ENVIRONMENT_CHINA;
    options.logger_options = XMAX_LOG_NONE;
    options.http_timeout_ms = 15000;  // SDK default, separate from the COS transfer timeout.
    return xmax_client_create_with_options(&options, client);
}

// Both the offline probe and production use this exact controller configuration.
// The SDK accepts unknown model strings using legacy local capabilities. Resolve
// the selected model through its capability API and refuse any substitution.
int create_controller(Session& target, const char* key, int global, int flash, int adaptive) {
    verified_model = "";
    verified_adaptive = 0;
    if (!valid_options(flash, adaptive)) return XMAX_INVALID_ARGUMENT;
    const auto* version = xmax_version();
    if (!version || std::strcmp(version, kSdkVersion) != 0) return XMAX_UNSUPPORTED;
    const auto* requested = flash ? kFlashModel : kStandardModel;
    auto model = sized<xmax_model_info>();
    int result = xmax_model_get_info(requested, &model);
    if (result != XMAX_OK) return result;
    if (!model.identifier || std::strcmp(model.identifier, requested) != 0 || !model.format_count)
        return XMAX_UNSUPPORTED;

    result = create_client(&target.client, key, global);
    if (result != XMAX_OK) return result;
    int32_t available = 0;
    result = xmax_client_has_rtc(target.client, &available);
    if (result != XMAX_OK) return result;
    if (!available) return XMAX_UNSUPPORTED;

    auto options = sized<xmax_realtime_options>();
    options.model = model.identifier;
    options.adaptive_quality_enabled = adaptive;
    result = xmax_realtime_create_with_options(target.client, &options, &target.realtime);
    if (result != XMAX_OK) return result;
    result = xmax_realtime_set_remote_volume(target.realtime, 0.0f);
    if (result != XMAX_OK) return result;
    auto quality = sized<xmax_quality_status>();
    result = xmax_realtime_get_quality(target.realtime, &quality);
    if (result != XMAX_OK) return result;
    if (quality.adaptive_enabled != adaptive) return XMAX_UNSUPPORTED;

    // xmax_model_info strings point to static storage owned by the SDK.
    verified_model = model.identifier;
    verified_adaptive = quality.adaptive_enabled;
    return XMAX_OK;
}

// The SDK rejects directional quality changes until generation is active.
// Manual mode initially joins at L1. Apply both requested levels only after
// receiving the result track and never report readiness for a partial update.
int apply_quality(xmax_realtime realtime, int adaptive, int uplink, int downlink,
                  xmax_cancellation_fn cancelled, int* sdk_code) {
    if (cancelled(nullptr)) return -1;
    if (!adaptive) {
        *sdk_code = xmax_realtime_set_uplink_quality_level(realtime, uplink);
        if (*sdk_code != XMAX_OK) return UplinkFailed;
        if (cancelled(nullptr)) return -1;
        *sdk_code = xmax_realtime_set_downlink_quality_level(realtime, downlink);
        if (*sdk_code != XMAX_OK) return DownlinkFailed;
        if (cancelled(nullptr)) return -1;
    }
    auto status = sized<xmax_quality_status>();
    *sdk_code = xmax_realtime_get_quality(realtime, &status);
    if (*sdk_code != XMAX_OK) return QualityReadbackFailed;
    if (status.adaptive_enabled != adaptive || !valid_level(status.uplink_level) ||
        !valid_level(status.downlink_level) || (!adaptive &&
            (status.uplink_level != uplink || status.downlink_level != downlink))) {
        *sdk_code = XMAX_INVALID_STATE;
        return QualityReadbackFailed;
    }
    return XMAX_OK;
}

int select_camera(xmax_client client, const char* name, std::string& selected) {
    xmax_camera_list devices{};
    const auto result = xmax_client_list_cameras(client, &devices);
    if (result != XMAX_OK) return result;
    const std::unique_ptr<xmax_camera_list_impl, decltype(&xmax_camera_list_release)>
        list(devices, xmax_camera_list_release);
    for (size_t index = 0; index < xmax_camera_list_count(devices); ++index) {
        auto device = sized<xmax_camera_info>();
        if (xmax_camera_list_get(devices, index, &device) != XMAX_OK || !device.name || !device.id ||
            std::strcmp(device.name, name) != 0) continue;
        if (!selected.empty()) return XMAX_MEDIA_ERROR;
        selected = device.id;
    }
    return selected.empty() ? XMAX_MEDIA_ERROR : XMAX_OK;
}

int upload_reference(xmax_client client, const uint8_t* image, size_t size, UploadProgress& progress,
                     std::string& url) {
    xmax_storage storage{};
    auto result = xmax_storage_create(client, &storage);
    if (result != XMAX_OK) return result;
    const std::unique_ptr<xmax_storage_impl, decltype(&xmax_storage_destroy)> owner(storage, xmax_storage_destroy);
    xmax_uploaded_file file{};
    auto options = sized<xmax_upload_options>();
    options.check_image_safety = 1;
    result = xmax_storage_upload_media(storage, nullptr, image, size, &options, XMAX_STORAGE_MEDIA_IMAGE,
                                       &file, UploadProgress::report, UploadProgress::cancel, &progress);
    if (result != XMAX_OK) return remember_http_status(result);
    const std::unique_ptr<xmax_uploaded_file_impl, decltype(&xmax_uploaded_file_release)>
        upload(file, xmax_uploaded_file_release);
    auto info = sized<xmax_uploaded_file_info>();
    result = xmax_uploaded_file_get_info(file, &info);
    if (result == XMAX_OK && info.url && std::strncmp(info.url, "https://", 8) == 0) {
        url = info.url;
        return XMAX_OK;
    }
    return XMAX_UPLOAD_ERROR;
}

bool copy_plane(const xmax_video_frame& frame, unsigned plane, uint8_t*& output, size_t row, size_t rows) {
    if (!frame.planes[plane] || frame.strides[plane] < row || frame.plane_sizes[plane] < row ||
        (frame.plane_sizes[plane] - row) / frame.strides[plane] < rows - 1) return false;
    for (size_t y = 0; y < rows; ++y) {
        std::memcpy(output, frame.planes[plane] + y * frame.strides[plane], row);
        output += row;
    }
    return true;
}
}

#define EXPORT extern "C" __declspec(dllexport)

EXPORT int rcxmax_probe_options(int flash, int adaptive) {
    Session probe;
    // No credentials, device enumeration, camera stream, upload, join or generation.
    if (create_controller(probe, nullptr, 0, flash, adaptive) != XMAX_OK) return 0;
    return probe.close() == XMAX_OK;
}

EXPORT int rcxmax_probe() {
    return rcxmax_probe_options(0, 1);
}

EXPORT const char* rcxmax_sdk_version() {
    return xmax_version();
}

EXPORT const char* rcxmax_model() {
    return verified_model;
}

EXPORT int rcxmax_adaptive_quality() {
    return verified_adaptive;
}

EXPORT int rcxmax_http_status() {
    return http_status;
}

// Read only on the worker thread, after generation returns and before close.
EXPORT const char* rcxmax_session_id() {
    session_id = {};
    if (session.realtime && session.generation_requested && session.identity.observe(session.realtime))
        session_id = session.identity.value;
    return session_id.data();
}

// Copy on the same thread immediately after close. Each ID is issued once.
EXPORT const char* rcxmax_closed_session_id() {
    issued_session_id = std::exchange(closed_session_id, SessionId{});
    return issued_session_id.data();
}

EXPORT int rcxmax_start_v3(const char* camera_name, const char* key, int global, const char* prompt,
                           const uint8_t* image, size_t image_size, xmax_cancellation_fn cancelled,
                           int* sdk_code, StageCallback stage, int flash, int adaptive, int uplink, int downlink) {
    std::unique_lock<std::mutex> control(operation, std::try_to_lock);
    if (!control.owns_lock()) return -1;
    session_id = {};
    closed_session_id = {};
    issued_session_id = {};
    if (!session.client && !session.realtime) {
        session.generation_requested = false;
        session.result_track = 0;
    }
    http_status = 0;
    if (!sdk_code || !cancelled) return -1;
    if (!valid_options(flash, adaptive) || !valid_level(uplink) || !valid_level(downlink)) {
        *sdk_code = XMAX_INVALID_ARGUMENT;
        return InvalidOptions;
    }
    *sdk_code = XMAX_OK;
    try {
        if (session.client || cancelled(nullptr)) return -1;
        if (stage) stage(Initializing, -1);
        if (cancelled(nullptr)) return -1;
        *sdk_code = create_controller(session, key, global, flash, adaptive);
        if (*sdk_code != XMAX_OK) return -1;

        if (stage) stage(OpeningCamera, -1);
        if (cancelled(nullptr)) return -1;
        uint64_t local_track = 0;
        if (!camera_name || !*camera_name) return -2;
        std::string camera_id;
        *sdk_code = select_camera(session.client, camera_name, camera_id);
        if (*sdk_code != XMAX_OK) return -2;
        if (cancelled(nullptr)) return -1;
        auto camera = sized<xmax_local_camera_options>();
        camera.device_id = camera_id.c_str();
        camera.microphone = XMAX_MICROPHONE_DISABLED;
        if (cancelled(nullptr)) return -1;
        *sdk_code = xmax_realtime_create_local_camera_stream(session.realtime, &camera);
        if (*sdk_code != XMAX_OK) return -3;
        *sdk_code = xmax_realtime_get_local_stream_revision(session.realtime, &local_track);
        if (*sdk_code != XMAX_OK || !local_track) return -3;
        if (cancelled(nullptr)) return -1;

        std::string reference;
        UploadProgress progress{stage, cancelled};
        if (stage) stage(RequestingUpload, -1);
        if (cancelled(nullptr)) return -1;
        *sdk_code = upload_reference(session.client, image, image_size, progress, reference);
        if (*sdk_code != XMAX_OK) return -4;
        if (cancelled(nullptr)) return -1;

        auto generation = sized<xmax_generation_context>();
        generation.prompt = prompt;
        generation.reference_path = reference.c_str();
        if (stage) stage(StartingGeneration, -1);
        if (cancelled(nullptr)) return -1;
        uint64_t track = 0;
        // This call may allocate the remote session even on timeout or cancellation.
        session.generation_requested = true;
        *sdk_code = remember_http_status(xmax_realtime_start_generation_cancellable(
            session.realtime, local_track, &generation, -1, &track, 0, cancelled, nullptr));
        if (*sdk_code != XMAX_OK || !track) return -5;
        const int quality = apply_quality(session.realtime, adaptive, uplink, downlink, cancelled, sdk_code);
        if (quality != XMAX_OK) return quality;
        session.result_track = track;
        if (stage) stage(ResultTrackReady, -1);
        return 0;
    } catch (...) {
        *sdk_code = XMAX_INTERNAL_ERROR;
        return -1;
    }
}

EXPORT int rcxmax_start_v2(const char* camera_name, const char* key, int global, const char* prompt,
                           const uint8_t* image, size_t image_size, xmax_cancellation_fn cancelled,
                           int* sdk_code, StageCallback stage) {
    return rcxmax_start_v3(camera_name, key, global, prompt, image, image_size, cancelled, sdk_code,
                           stage, 0, 1, 1, 1);
}

EXPORT int rcxmax_start(const char* camera_name, const char* key, int global, const char* prompt,
                        const uint8_t* image, size_t image_size, xmax_cancellation_fn cancelled, int* sdk_code) {
    return rcxmax_start_v2(camera_name, key, global, prompt, image, image_size, cancelled, sdk_code, nullptr);
}

EXPORT int rcxmax_frame(uint8_t* output, size_t capacity, int* width, int* height, int* pixel_format,
                        int* sdk_code) {
    auto event = sized<xmax_event>();
    while ((*sdk_code = xmax_realtime_poll_event(session.realtime, &event)) == XMAX_OK) {
        if (event.type == XMAX_EVENT_ERROR || (event.type == XMAX_EVENT_STATE &&
                (event.state == XMAX_IDLE || event.state == XMAX_READY) && event.code < 0)) {
            *sdk_code = event.code;
            return -6;
        }
    }
    if (*sdk_code != XMAX_NO_EVENT) return -6;

    uint64_t revision = 0; // Output-only. No frame cache is shared across result acquisitions.
    xmax_frame frame{};
    *sdk_code = xmax_realtime_acquire_result_video_frame(session.realtime, session.result_track, &revision, &frame);
    if (*sdk_code == XMAX_NO_EVENT) return 0;
    if (*sdk_code != XMAX_OK) return -6;
    const std::unique_ptr<xmax_frame_impl, decltype(&xmax_frame_release)> owner(frame, xmax_frame_release);
    auto view = sized<xmax_video_frame>();
    *sdk_code = xmax_frame_get_view(frame, &view);
    if (*sdk_code != XMAX_OK) return -6;
    const size_t w = view.width;
    const size_t h = view.height;
    if (!w || !h || w > 1920 || h > 1920 || w * h > kMaxPixels) return -7;
    bool copied = false;
    if (view.pixel_format == XMAX_BGRA && capacity >= w * h * 4) {
        copied = copy_plane(view, 0, output, w * 4, h);
    } else if (w % 2 == 0 && h % 2 == 0 && capacity >= w * h * 3 / 2) {
        if (view.pixel_format == XMAX_NV12) {
            copied = copy_plane(view, 0, output, w, h) && copy_plane(view, 1, output, w, h / 2);
        } else if (view.pixel_format == XMAX_I420) {
            copied = copy_plane(view, 0, output, w, h) && copy_plane(view, 1, output, w / 2, h / 2) &&
                     copy_plane(view, 2, output, w / 2, h / 2);
        }
    }
    if (!copied) return -7;
    *width = static_cast<int>(w);
    *height = static_cast<int>(h);
    *pixel_format = view.pixel_format;
    return 1;
}

EXPORT int rcxmax_close() {
    std::lock_guard<std::mutex> control(operation);
    session_id = {};
    issued_session_id = {};
    // 2.2.1 documents that server cleanup failures can be logged without
    // propagating to xmax_realtime_close(). Never treat local release as
    // a receipt that billing ended. 0 means allocation was never attempted.
    const int result = session.close(&closed_session_id);
    return result == XMAX_OK && session.generation_requested ? 1 : result;
}
