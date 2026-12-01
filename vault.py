"""Windows DPAPI vault for local Avito API credentials.

No third-party packages. Transparent migration from earlier unencrypted JSON.
Windows Credential Manager can be adopted in a later release.
"""
import ctypes
import json
import os
from pathlib import Path


def _dpapi(data, decrypt=False):
    if os.name!="nt":
        raise RuntimeError("DPAPI доступен только в Windows")
    import ctypes.wintypes
    class BLOB(ctypes.Structure):
        _fields_=[("cbData",ctypes.wintypes.DWORD),
                  ("pbData",ctypes.POINTER(ctypes.c_ubyte))]
    raw=ctypes.create_string_buffer(data)
    inblob=BLOB(len(data),ctypes.cast(raw,ctypes.POINTER(ctypes.c_ubyte)))
    outblob=BLOB()
    crypt=ctypes.windll.crypt32
    fn=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes=([ctypes.POINTER(BLOB),ctypes.POINTER(ctypes.c_wchar_p),ctypes.POINTER(BLOB),
                  ctypes.c_void_p,ctypes.c_void_p,ctypes.wintypes.DWORD,ctypes.POINTER(BLOB)]
                 if decrypt else
                 [ctypes.POINTER(BLOB),ctypes.c_wchar_p,ctypes.POINTER(BLOB),
                  ctypes.c_void_p,ctypes.c_void_p,ctypes.wintypes.DWORD,ctypes.POINTER(BLOB)])
    fn.restype=ctypes.wintypes.BOOL
    ok=fn(ctypes.byref(inblob),None,None,None,None,0x01,ctypes.byref(outblob))
    if not ok:
        raise OSError("Не удалось защитить ключи Windows DPAPI: "+str(ctypes.get_last_error()))
    try:
        return ctypes.string_at(outblob.pbData,outblob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(outblob.pbData,ctypes.c_void_p))


def filename(app_module):
    return app_module.CFG.with_suffix(".dpapi")


def store(app_module, credentials):
    client_id=str(credentials.get("client_id") or "").strip()
    client_secret=str(credentials.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Укажи Client ID и Client Secret")
    if os.name!="nt":
        # Development only; Windows build always protects with DPAPI.
        raise RuntimeError("Для защиты ключей требуется Windows")
    data=json.dumps({"client_id":client_id,"client_secret":client_secret},ensure_ascii=False).encode("utf-8")
    encrypted=_dpapi(data)
    target=filename(app_module)
    target.parent.mkdir(parents=True,exist_ok=True)
    temp=target.with_suffix(".tmp")
    temp.write_bytes(encrypted)
    os.replace(temp,target)
    # Remove legacy plaintext only *after* new encrypted file exists.
    try:
        app_module.CFG.unlink(missing_ok=True)
    except OSError:
        pass
    return True


def install(app_module):
    """Patch original API client's credential loader, preserving all other methods."""
    if os.name!="nt":
        return False
    legacy=app_module.credentials
    def load():
        encrypted=filename(app_module)
        if encrypted.exists():
            try:
                content=json.loads(_dpapi(encrypted.read_bytes(),decrypt=True).decode("utf-8"))
                return content if content.get("client_id") and content.get("client_secret") else None
            except (OSError,ValueError,UnicodeDecodeError):
                return None  # Do not silently downgrade to plaintext after failure.
        old=legacy()
        if old:
            try:
                store(app_module,old)  # transparent on-first-use migration
            except (OSError,ValueError,RuntimeError):
                return old  # leave old valid credentials available until migration succeeds
        return old
    app_module.credentials=load
    return True
