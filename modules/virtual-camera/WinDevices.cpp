// RoleChange, Windows x64. DirectShow is restricted to a short-lived helper.
// --list reads property bags only. --check takes one device path on stdin,
// keeps no pixels and does not send anything outside this process.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <dshow.h>
#include <wrl/client.h>
#include <iostream>
#include <string>
#include <cwctype>
#ifdef ROLECHANGE_FILTER_TEST
bool test_pattern(IMediaSample*);
#endif

using Microsoft::WRL::ComPtr;

namespace {
enum Code { Ok = 0, EnumFailed = 1, Missing, Denied, Busy, NoFrame, GraphFailed };

// Qedit.h was retired from the Windows SDK. These are the system Sample Grabber ABI.
const CLSID grabberClass = {0xc1f400a0, 0x3f08, 0x11d3, {0x9f,0x0b,0x00,0x60,0x08,0x03,0x9e,0x37}};
const CLSID sinkClass = {0xc1f400a4, 0x3f08, 0x11d3, {0x9f,0x0b,0x00,0x60,0x08,0x03,0x9e,0x37}};
struct __declspec(uuid("0579154A-2B53-4994-B0D0-E773148EFF85")) SampleCallback : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE SampleCB(double, IMediaSample*) = 0;
    virtual HRESULT STDMETHODCALLTYPE BufferCB(double, BYTE*, long) = 0;
};
struct __declspec(uuid("6B652FFF-11FE-4FCE-92AD-0266B5D7C78F")) Grabber : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE SetOneShot(BOOL) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetMediaType(const AM_MEDIA_TYPE*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetConnectedMediaType(AM_MEDIA_TYPE*) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetBufferSamples(BOOL) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetCurrentBuffer(long*, long*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetCurrentSample(IMediaSample**) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetCallback(SampleCallback*, long) = 0;
};

// Lifetime is scoped to run_graph; it outlives graph shutdown and detach.
struct FirstFrame final : SampleCallback {
    HANDLE received = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    ~FirstFrame() { if (received) CloseHandle(received); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        if (iid != IID_IUnknown && iid != __uuidof(SampleCallback)) return E_NOINTERFACE;
        *object = static_cast<SampleCallback*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return 2; }
    ULONG STDMETHODCALLTYPE Release() override { return 1; }
    HRESULT STDMETHODCALLTYPE BufferCB(double, BYTE*, long) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE SampleCB(double, IMediaSample* sample) override {
        if (sample && sample->GetActualDataLength() > 0) {
#ifdef ROLECHANGE_FILTER_TEST
            if (!test_pattern(sample)) return S_OK;
#endif
            SetEvent(received);
        }
        return S_OK;
    }
};

int failure(HRESULT hr) {
    if (hr == E_ACCESSDENIED) return Denied;
    if (hr == HRESULT_FROM_WIN32(ERROR_SHARING_VIOLATION) ||
        hr == HRESULT_FROM_WIN32(ERROR_BUSY)) return Busy;
    if (hr == HRESULT_FROM_WIN32(ERROR_DEVICE_NOT_CONNECTED)) return Missing;
    return GraphFailed;
}

int run_graph(IBaseFilter* source) {
    FirstFrame callback;
    ComPtr<IGraphBuilder> graph;
    ComPtr<ICaptureGraphBuilder2> builder;
    ComPtr<IMediaControl> control;
    ComPtr<IBaseFilter> probe, sink;
    ComPtr<Grabber> capture;
    ComPtr<IMediaEvent> events;
    if (!callback.received ||
        FAILED(CoCreateInstance(CLSID_FilterGraph, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&graph))) ||
        FAILED(CoCreateInstance(CLSID_CaptureGraphBuilder2, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&builder))) ||
        FAILED(CoCreateInstance(grabberClass, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&probe))) ||
        FAILED(CoCreateInstance(sinkClass, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&sink))) ||
        FAILED(probe.As(&capture)) || FAILED(graph.As(&control)) || FAILED(graph.As(&events)) ||
        FAILED(builder->SetFiltergraph(graph.Get())) || FAILED(graph->AddFilter(source, L"Input")) ||
        FAILED(graph->AddFilter(probe.Get(), L"Sample")) || FAILED(graph->AddFilter(sink.Get(), L"Discard")) ||
        FAILED(capture->SetCallback(&callback, 0))) return GraphFailed;
    auto hr = builder->RenderStream(&PIN_CATEGORY_CAPTURE, &MEDIATYPE_Video, source, probe.Get(), sink.Get());
#ifdef ROLECHANGE_FILTER_TEST
    AM_MEDIA_TYPE mt{};
    if (SUCCEEDED(capture->GetConnectedMediaType(&mt)) && mt.formattype == FORMAT_VideoInfo && mt.pbFormat) {
        auto bitmap = reinterpret_cast<VIDEOINFOHEADER*>(mt.pbFormat)->bmiHeader;
        std::cout << "width=" << bitmap.biWidth << " height=" << bitmap.biHeight << " bpp=" << bitmap.biBitCount << " ";
        CoTaskMemFree(mt.pbFormat);
    }
#endif
    if (SUCCEEDED(hr)) hr = control->Run();
    int status = FAILED(hr) ? failure(hr) : NoFrame;
    auto until = GetTickCount64() + 4000;
    while (status == NoFrame && GetTickCount64() < until) {
        if (WaitForSingleObject(callback.received, 50) == WAIT_OBJECT_0) {
            status = Ok;
            break;
        }
        long code;
        LONG_PTR param, detail;
        while (events->GetEvent(&code, &param, &detail, 0) == S_OK) {
            events->FreeEventParams(code, param, detail);
            if (code == EC_DEVICE_LOST) status = Missing;
            else if (code == EC_ERRORABORT) status = failure(static_cast<HRESULT>(param));
        }
    }
    control->Stop();
    capture->SetCallback(nullptr, 0);
    return status;
}

std::string property(IPropertyBag* bag, const wchar_t* key) {
    VARIANT value;
    VariantInit(&value);
    std::string text;
    if (SUCCEEDED(bag->Read(key, &value, nullptr)) && value.vt == VT_BSTR && value.bstrVal) {
        int count = static_cast<int>(SysStringLen(value.bstrVal));
        bool valid = count > 0 && count <= 4096;
        for (int i = 0; valid && i < count; ++i) valid = !iswcntrl(value.bstrVal[i]);
        if (valid) {
            text.resize(count * 4);
            int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.bstrVal, count,
                                           text.data(), static_cast<int>(text.size()), nullptr, nullptr);
            text.resize(size);
        }
    }
    VariantClear(&value);
    return text;
}

int scan(const std::string& wanted) {
    ComPtr<ICreateDevEnum> devices;
    ComPtr<IEnumMoniker> list;
    if (FAILED(CoCreateInstance(CLSID_SystemDeviceEnum, nullptr, CLSCTX_INPROC_SERVER,
                                IID_PPV_ARGS(&devices)))) return EnumFailed;
    HRESULT hr = devices->CreateClassEnumerator(CLSID_VideoInputDeviceCategory, &list, 0);
    if (hr == S_FALSE) return wanted.empty() ? Ok : Missing;
    if (FAILED(hr)) return EnumFailed;
    ComPtr<IMoniker> item, selected;
    while ((hr = list->Next(1, &item, nullptr)) == S_OK) {
        ComPtr<IPropertyBag> info;
        if (FAILED(item->BindToStorage(nullptr, nullptr, IID_PPV_ARGS(&info)))) continue;
        const auto name = property(info.Get(), L"FriendlyName");
        const auto path = property(info.Get(), L"DevicePath");
        if (name.empty()) continue;
        if (wanted.empty()) {
            std::cout << name << '\t' << path << '\n';
        } else if (wanted == path) {
            if (selected) return Missing;
            selected = item;
        }
    }
    if (FAILED(hr)) return EnumFailed;
    if (wanted.empty()) return Ok;
    if (!selected) return Missing;
    ComPtr<IBaseFilter> source;
    hr = selected->BindToObject(nullptr, nullptr, IID_PPV_ARGS(&source));
    if (FAILED(hr)) return failure(hr);
    return run_graph(source.Get());
}
} // namespace

#ifndef ROLECHANGE_FILTER_TEST
int main(int argc, char** argv) {
    if (argc != 2) return EnumFailed;
    std::string path;
    if (std::string(argv[1]) == "--check") {
        if (!std::getline(std::cin, path) || path.empty() || path.size() > 16384) return Missing;
    } else if (std::string(argv[1]) != "--list") return EnumFailed;
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return EnumFailed;
    int result = scan(path);
    CoUninitialize();
    return result;
}
#endif
