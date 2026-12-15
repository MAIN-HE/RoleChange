// The routing logic is tested without an RTC engine, audio endpoints or a camera.
#include <windows.h>
#include <cassert>
#include <cstdio>
#include <string>
#include "rtc/engine_media_engine.h"
using namespace AliRTCSdk;
#include "../avatar_routes.h"

struct Subscriptions {
    int audio{}, video{}, error{};
    std::string speaker, renderer;

    int SubscribeRemoteAudioStream(const char* uid, AliEngineAudioTrack track, bool enabled) {
        assert(enabled && track != AliEngineAudioTrackNo);
        ++audio;
        speaker = uid;
        return error;
    }

    int SubscribeRemoteVideoStream(const char* uid, AliEngineVideoTrack track, bool enabled) {
        assert(enabled && track != AliEngineVideoTrackNo);
        ++video;
        renderer = uid;
        return error;
    }
};

int main() {
    constexpr auto mic = AliEngineAudioTrackMic;
    constexpr auto camera = AliEngineVideoTrackCamera;
    constexpr auto no_audio = AliEngineAudioTrackNo;
    constexpr auto no_video = AliEngineVideoTrackNo;
    constexpr auto frame = AliEngineVideoSourceCamera;

    Subscriptions subscriptions;
    AvatarRoutes routes("self");
    assert(routes.announce("self", mic, camera));
    assert(routes.announce(nullptr, mic, camera));
    assert(routes.announce("idle", no_audio, no_video));
    assert(routes.subscribe(&subscriptions) == 0 && !subscriptions.audio && !subscriptions.video);
    assert(!routes.matches_video("self", frame));
    assert(!routes.bound("idle"));

    assert(routes.announce("render", no_audio, camera));
    assert(routes.subscribe(&subscriptions) == 0);
    assert(subscriptions.video == 1 && subscriptions.audio == 0);
    assert(routes.matches_video("render", frame));
    assert(!routes.matches_video("other", frame));
    assert(!routes.matches_video("render", AliEngineVideoSourceScreenShare));
    assert(routes.announce("voice", mic, no_video));
    assert(routes.announce("render", no_audio, camera));
    assert(routes.subscribe(&subscriptions) == 0);
    assert(subscriptions.video == 1 && subscriptions.audio == 1);
    assert(subscriptions.renderer == "render" && subscriptions.speaker == "voice");
    assert(routes.bound("voice") && routes.bound("render"));
    assert(!routes.announce("other", mic, no_video));
    assert(!routes.announce("other", no_audio, camera));
    assert(routes.announce("render", no_audio, no_video));
    assert(!routes.matches_video("render", frame));
    assert(!routes.announce("replacement", no_audio, camera));
    assert(routes.announce("render", no_audio, camera));
    assert(routes.subscribe(&subscriptions) == 0 && subscriptions.video == 2);

    AvatarRoutes together("self");
    Subscriptions both;
    assert(together.announce("avatar", mic, camera));
    assert(together.subscribe(&both) == 0 && both.audio == 1 && both.video == 1);
    assert(together.announce("avatar", mic, camera));
    assert(together.subscribe(&both) == 0 && both.audio == 1 && both.video == 1);
    assert(!together.announce("avatar", mic, AliEngineVideoTrackBoth));
    assert(!together.announce("avatar", AliEngineAudioTrackBoth, camera));

    AvatarRoutes failure("self");
    Subscriptions failed;
    failed.error = -55;
    assert(failure.announce("avatar", mic, camera));
    assert(failure.subscribe(&failed) == -55);
    std::puts("OK: local exclusion, single and split remote sources, track binding, no substitution, failure");
}
