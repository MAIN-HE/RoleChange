// Development-only, registration-free test of the copied DirectShow filters.
// Never enumerates or opens cameras. Refuses to test an in-use slot.
#define ROLECHANGE_FILTER_TEST
#include "WinDevices.cpp"
#include <thread>
#include <atomic>
#include <algorithm>

bool test_pattern(IMediaSample* sample) {
    BYTE* pixel = nullptr;
    if (sample->GetActualDataLength() != 1920*1080*3 || FAILED(sample->GetPointer(&pixel)) || !pixel)
        return false;
    // Default pin of the bundled filter is portrait 1080x1920. Verify
    // centering of landscape input and the resulting black bars.
    for (auto i : {1080 * 760 + 240, 1080 * 960 + 540, 1080 * 1160 + 840}) {
        if (pixel[3*i] != 31 || pixel[3*i+1] != 97 || pixel[3*i+2] != 192) return false;
    }
    for (auto i : {1080 * 540 + 540, 1080 * 1380 + 540}) {
        if (pixel[3*i] || pixel[3*i+1] || pixel[3*i+2]) return false;
    }
    return true;
}

namespace {
// Keep test streams far from both the default slot and RoleChange's production
// slot, even on a fresh system. UnityCapture uses '0' + slot as a single byte.
struct Slot {
    int number;
    std::wstring mutex, want, sent, data;

    explicit Slot(int index) : number(index) {
        const wchar_t suffix = static_cast<wchar_t>(L'0' + index);
        mutex = std::wstring(L"UnityCapture_Mutx") + suffix;
        want = std::wstring(L"UnityCapture_Want") + suffix;
        sent = std::wstring(L"UnityCapture_Sent") + suffix;
        data = std::wstring(L"UnityCapture_Data") + suffix;
    }

    CLSID clsid(bool x64) const {
        return {0x5c2cd55c, 0x92ad, 0x4999, {0x86,0x66,0x91,0x2b,0xd3,0xe7,0x00,
                static_cast<BYTE>((x64 ? 0x10 : 0x20) + 1 + number)}};
    }

    bool unregistered() const {
        const std::wstring category = L"CLSID\\{860BB310-5D01-11D0-BD3B-00A0C911CE86}\\Instance\\";
        for (bool x64 : {true, false}) {
            wchar_t guid[40]{};
            if (!StringFromGUID2(clsid(x64), guid, 40)) return false;
            for (const auto& key : {std::wstring(L"CLSID\\") + guid, category + guid}) {
                for (auto view : {KEY_WOW64_32KEY, KEY_WOW64_64KEY}) {
                    HKEY opened = nullptr;
                    const auto state = RegOpenKeyExW(HKEY_CLASSES_ROOT, key.c_str(), 0, KEY_READ | view, &opened);
                    if (state == ERROR_SUCCESS) RegCloseKey(opened);
                    if (state != ERROR_FILE_NOT_FOUND) return false;
                }
            }
        }
        return true;
    }

    static bool absent(HANDLE handle) {
        if (!handle) return GetLastError() == ERROR_FILE_NOT_FOUND;
        CloseHandle(handle);
        return false;
    }

    bool idle() const {
        return absent(OpenMutexW(SYNCHRONIZE, FALSE, mutex.c_str())) &&
               absent(OpenEventW(SYNCHRONIZE, FALSE, want.c_str())) &&
               absent(OpenEventW(SYNCHRONIZE, FALSE, sent.c_str())) &&
               absent(OpenFileMappingW(FILE_MAP_READ, FALSE, data.c_str()));
    }
};

// The upstream UnityCapture protocol uses an eight-DWORD header and packed RGBA.
// Generate a synthetic, fixed color and check its BGR bytes at the sink.
void sender(const Slot& slot, const std::atomic<bool>& done, HANDLE request) {
    const unsigned w = 1920, h = 1080, size = w * h * 4;
    while (!done) {
        Sleep(40);
        HANDLE lock = OpenMutexW(SYNCHRONIZE | MUTEX_MODIFY_STATE, FALSE, slot.mutex.c_str());
        if (!lock) continue;
        HANDLE ready = OpenEventW(EVENT_MODIFY_STATE, FALSE, slot.sent.c_str());
        HANDLE memory = OpenFileMappingW(FILE_MAP_WRITE, FALSE, slot.data.c_str());
        if (ready && memory && WaitForSingleObject(lock, 200) == WAIT_OBJECT_0) {
            DWORD* buf = static_cast<DWORD*>(MapViewOfFile(memory, FILE_MAP_WRITE, 0, 0, 32 + size));
            if (buf && buf[0] >= size) {
                buf[1] = w;
                buf[2] = h;
                buf[3] = w;
                buf[4] = 0;
                buf[5] = 1;
                buf[6] = 0;
                buf[7] = 1000;
                std::fill(buf + 8, buf + 8 + w*h, 0xff1f61c0UL);
                SetEvent(ready);
                WaitForSingleObject(request, 0);
            }
            if (buf) UnmapViewOfFile(buf);
            ReleaseMutex(lock);
        }
        if (ready) CloseHandle(ready);
        if (memory) CloseHandle(memory);
        CloseHandle(lock);
    }
}

int test(HMODULE module, HANDLE want, const Slot& slot) {
    const CLSID id = slot.clsid(sizeof(void*) == 8);
    using Factory = HRESULT (WINAPI*)(REFCLSID, REFIID, LPVOID*);
    auto create = reinterpret_cast<Factory>(GetProcAddress(module, "DllGetClassObject"));
    ComPtr<IClassFactory> factory;
    ComPtr<IBaseFilter> filter;
    if (!create || FAILED(create(id, IID_PPV_ARGS(&factory)))) return 10;
    if (FAILED(factory->CreateInstance(nullptr, IID_PPV_ARGS(&filter)))) return 11;
    if (!want) {
        if (!slot.unregistered() || !slot.idle()) return 13;
        std::cout << "Ready " << slot.number << std::endl;
        return run_graph(filter.Get());
    }
    std::atomic<bool> done = false;
    std::thread source([&] { sender(slot, done, want); });
    int status = run_graph(filter.Get());
    done = true;
    source.join();
    return status;
}
} // namespace

int main(int argc, char** argv) {
    const bool receive = argc == 2 && std::string(argv[1]) == "--receive-isolated";
    if (argc != 1 && !receive) return 19;
    HANDLE lease = nullptr;
    int index = 73;
    for (; index >= 64; --index) {
        // Reserve only a test-owned name. Never acquire or signal a driver's
        // existing lock, event or mapping. Inconclusive checks reject the slot.
        const auto label = L"Local\\RoleChange-FilterTest-" + std::to_wstring(index);
        lease = CreateMutexW(nullptr, FALSE, label.c_str());
        if (lease) {
            const bool created = GetLastError() != ERROR_ALREADY_EXISTS;
            Slot current(index);
            if (created && current.unregistered() && current.idle())
                break;
            CloseHandle(lease);
            lease = nullptr;
        }
    }
    if (!lease) return 12;
    const Slot slot(index);
    HANDLE want = nullptr;
    if (!receive) {
        want = CreateEventW(nullptr, FALSE, FALSE, slot.want.c_str());
        if (!want || GetLastError() == ERROR_ALREADY_EXISTS) return 14;
    }
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 15;
    wchar_t full[MAX_PATH];
    auto file = sizeof(void*) == 8 ? L"UnityCaptureFilter64.dll" : L"UnityCaptureFilter32.dll";
    auto count = GetFullPathNameW(file, MAX_PATH, full, nullptr);
    if (!count || count >= MAX_PATH) return 16;
    auto module = LoadLibraryExW(full, nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) return 17;
    const int status = test(module, want, slot);
    std::cout << "slot=" << index << " bits=" << (8 * sizeof(void*)) << " status=" << status
              << " synthetic_BgrMatched=" << (status == Ok) << '\n';
    FreeLibrary(module);
    CoUninitialize();
    if (want) CloseHandle(want);
    CloseHandle(lease);
    return status;
}
