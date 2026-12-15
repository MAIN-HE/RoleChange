#pragma once

#include <mutex>
#include <string>

// S3-Avatar's server-assigned private channel has no render_uid in the
// response. Bind each kind of media to a single non-local publisher, using
// the RTC track notification. Audio and video can arrive independently.
// Never auto-switch publishers or admit a local-camera frame as a result.
namespace {
class AvatarRoutes {
    std::mutex mutex_;
    const std::string local_;
    std::string video_uid_;
    std::string audio_uid_;
    AliEngineVideoTrack video_ = AliEngineVideoTrackNo;
    AliEngineAudioTrack audio_ = AliEngineAudioTrackNo;
    bool video_available_ = false;
    bool audio_available_ = false;
    bool video_pending_ = false;
    bool audio_pending_ = false;

public:
    explicit AvatarRoutes(const char* local) : local_(local) {}

    bool announce(const char* uid, AliEngineAudioTrack audio, AliEngineVideoTrack video) {
        if (!uid || !*uid || local_ == uid) return true;
        std::lock_guard lock(mutex_);
        if (video != AliEngineVideoTrackNo) {
            if ((video != AliEngineVideoTrackCamera && video != AliEngineVideoTrackScreen) ||
                (!video_uid_.empty() && (video_uid_ != uid || video_ != video))) return false;
            video_uid_ = uid;
            video_ = video;
            if (!video_available_) video_pending_ = true;
            video_available_ = true;
        } else if (video_uid_ == uid) {
            video_available_ = video_pending_ = false;
        }
        if (audio != AliEngineAudioTrackNo) {
            if ((audio != AliEngineAudioTrackMic && audio != AliEngineAudioTrackDual) ||
                (!audio_uid_.empty() && (audio_uid_ != uid || audio_ != audio))) return false;
            audio_uid_ = uid;
            audio_ = audio;
            if (!audio_available_) audio_pending_ = true;
            audio_available_ = true;
        } else if (audio_uid_ == uid) {
            audio_available_ = audio_pending_ = false;
        }
        return true;
    }

    bool matches_video(const char* uid, AliEngineVideoSource source) {
        if (!uid || !*uid) return false;
        std::lock_guard lock(mutex_);
        return video_available_ && video_uid_ == uid &&
            ((video_ == AliEngineVideoTrackCamera && source == AliEngineVideoSourceCamera) ||
             (video_ == AliEngineVideoTrackScreen && source == AliEngineVideoSourceScreenShare));
    }

    bool bound(const char* uid) {
        if (!uid || !*uid) return false;
        std::lock_guard lock(mutex_);
        return video_uid_ == uid || audio_uid_ == uid;
    }

    template<typename Engine>
    int subscribe(Engine* engine) {
        AliEngineVideoTrack video = AliEngineVideoTrackNo;
        AliEngineAudioTrack audio = AliEngineAudioTrackNo;
        std::string video_uid;
        std::string audio_uid;
        {
            std::lock_guard lock(mutex_);
            if (video_pending_) {
                video_pending_ = false;
                video_uid = video_uid_;
                video = video_;
            }
            if (audio_pending_) {
                audio_pending_ = false;
                audio_uid = audio_uid_;
                audio = audio_;
            }
        }
        // The SDK may synchronously invoke listeners. Call outside the lock.
        if (video != AliEngineVideoTrackNo) {
            const int result = engine->SubscribeRemoteVideoStream(video_uid.c_str(), video, true);
            if (result) return result;
        }
        if (audio != AliEngineAudioTrackNo)
            return engine->SubscribeRemoteAudioStream(audio_uid.c_str(), audio, true);
        return 0;
    }
};
}
