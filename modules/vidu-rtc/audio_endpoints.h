#pragma once

#include <mmdeviceapi.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/client.h>
#include <string>

// Query metadata only. Never activate an audio client, start test capture,
// send audio or modify system routing, mute state or volume.
namespace {
struct Endpoint {
    std::wstring id;
    std::wstring name;
};

class DefaultAudio final {
    template<typename T> using Ptr = Microsoft::WRL::ComPtr<T>;
    HRESULT apartment_ = E_FAIL;
    Ptr<IMMDeviceEnumerator> devices_;

    static std::wstring friendly_name(IMMDevice* device) {
        Ptr<IPropertyStore> properties;
        if (FAILED(device->OpenPropertyStore(STGM_READ, &properties))) return {};
        PROPVARIANT value{};
        std::wstring name;
        if (SUCCEEDED(properties->GetValue(PKEY_Device_FriendlyName, &value)) &&
            value.vt == VT_LPWSTR && value.pwszVal)
            name = value.pwszVal;
        PropVariantClear(&value);
        return name;
    }

    std::wstring unique_name(EDataFlow direction, IMMDevice* selected) const {
        const auto name = friendly_name(selected);
        Ptr<IMMDeviceCollection> list;
        UINT count = 0;
        if (name.empty() || FAILED(devices_->EnumAudioEndpoints(direction, DEVICE_STATE_ACTIVE, &list)) ||
            FAILED(list->GetCount(&count))) return {};
        unsigned matches = 0;
        for (UINT i = 0; i < count; ++i) {
            Ptr<IMMDevice> device;
            if (FAILED(list->Item(i, &device))) return {};
            if (friendly_name(device.Get()) == name) ++matches;
        }
        return matches == 1 ? name : std::wstring{};
    }

    bool endpoint(EDataFlow direction, Endpoint& output, bool read_name) const {
        Ptr<IMMDevice> device;
        DWORD state = 0;
        if (FAILED(devices_->GetDefaultAudioEndpoint(direction, eConsole, &device)) ||
            FAILED(device->GetState(&state)) || state != DEVICE_STATE_ACTIVE)
            return false;
        LPWSTR raw_id = nullptr;
        if (FAILED(device->GetId(&raw_id)) || !raw_id) return false;
        const std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> id(raw_id, CoTaskMemFree);
        output.id = raw_id;
        if (read_name) output.name = unique_name(direction, device.Get());
        return !output.id.empty();
    }

public:
    Endpoint microphone;
    Endpoint speaker;

    DefaultAudio() = default;
    DefaultAudio(const DefaultAudio&) = delete;
    DefaultAudio& operator=(const DefaultAudio&) = delete;

    int inspect(bool read_names) {
        apartment_ = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        if (FAILED(apartment_) && apartment_ != RPC_E_CHANGED_MODE) return AudioUnavailable;
        if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_INPROC_SERVER,
                                    IID_PPV_ARGS(devices_.GetAddressOf()))))
            return AudioUnavailable;
        if (!endpoint(eCapture, microphone, read_names)) return MicrophoneUnavailable;
        if (!endpoint(eRender, speaker, read_names)) return SpeakerUnavailable;
        return Ok;
    }

    int check() const {
        Endpoint current;
        if (!endpoint(eCapture, current, false) || current.id != microphone.id) return MicrophoneUnavailable;
        if (!endpoint(eRender, current, false) || current.id != speaker.id) return SpeakerUnavailable;
        return Ok;
    }

    ~DefaultAudio() {
        devices_.Reset();
        if (SUCCEEDED(apartment_)) CoUninitialize();
    }
};

// Bind the concrete SDK device, never its "default" or communication-device
// aliases. Exact endpoint ID wins. Some backends expose opaque device IDs;
// in that case require one unambiguous Windows friendly name match.
std::string sdk_endpoint(AliEngineDeviceInfoList* devices, const Endpoint& expected) {
    if (!devices) return {};
    const auto release = [](AliEngineDeviceInfoList* list) { list->Release(); };
    const std::unique_ptr<AliEngineDeviceInfoList, decltype(release)> owner(devices, release);
    unsigned matches = 0;
    std::string named;
    for (unsigned index = 0; index < devices->GetCount(); ++index) {
        const auto info = devices->GetDeviceInfo(index);
        const auto* id = info.deviceID.c_str();
        if (!id || !*id || !_stricmp(id, "default") || !_stricmp(id, "communications")) continue;
        if (!_wcsicmp(expected.id.c_str(), from_bytes(id, CP_UTF8).c_str())) return id;
        const auto* name = info.deviceName.c_str();
        if (!expected.name.empty() && (expected.name == from_bytes(name, CP_UTF8) ||
                                      expected.name == from_bytes(name, CP_ACP))) {
            named = id;
            ++matches;
        }
    }
    return matches == 1 ? named : std::string{};
}
}
