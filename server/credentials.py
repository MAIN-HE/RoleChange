"""Only the three Windows credential operations needed for provider keys."""
import ctypes as c
from ctypes import wintypes as w


class _Credential(c.Structure):
    _fields_ = [
        ("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
        ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD),
        ("CredentialBlob", c.c_void_p), ("Persist", w.DWORD), ("AttributeCount", w.DWORD),
        ("Attributes", c.c_void_p), ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)
    ]


_ptr = c.POINTER(_Credential)
_api = c.WinDLL("advapi32", use_last_error=True)
_api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(_ptr)]
_api.CredWriteW.argtypes = [_ptr, w.DWORD]
_api.CredFree.argtypes = [c.c_void_p]
_api.CredFree.restype = None
_api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
_GENERIC, _LOCAL_MACHINE, _NOT_FOUND = 1, 2, 1168


class CredentialStore:
    """Current Windows user only. A locked vault is a hard error, never a file fallback."""
    def read(self, name):
        entry = _ptr()
        if not _api.CredReadW(name, _GENERIC, 0, c.byref(entry)):
            if c.get_last_error() == _NOT_FOUND:
                return None
            raise c.WinError(c.get_last_error())
        try:
            item = entry.contents
            return c.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-16-le")
        finally:
            _api.CredFree(entry)

    def write(self, name, value):
        data = value.encode("utf-16-le")
        blob = c.create_string_buffer(data)
        record = _Credential(Type=_GENERIC, TargetName=name, UserName="RoleChange",
                             Persist=_LOCAL_MACHINE, CredentialBlobSize=len(data),
                             CredentialBlob=c.addressof(blob))
        try:
            if not _api.CredWriteW(c.byref(record), 0):
                raise c.WinError(c.get_last_error())
        finally:
            c.memset(blob, 0, len(data))

    def delete(self, name):
        if not _api.CredDeleteW(name, _GENERIC, 0) and c.get_last_error() != _NOT_FOUND:
            raise c.WinError(c.get_last_error())
