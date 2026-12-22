"""A single, visible primary-monitor snapshot. No input, clipboard or disk images."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack
import os
import time
import uuid

from life_state import LifeError, need

MAX_BYTES = 1300 * 1024


def _api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


def _interactive():
    """Reject disconnected sessions, the lock screen and secure desktops."""
    need(os.name == "nt", "windows_required")
    user = c.WinDLL("user32")
    wts = c.WinDLL("wtsapi32")
    result, size = c.c_void_p(), w.DWORD()
    # WTS_CURRENT_SESSION, WTSConnectState, WTSActive.
    need(wts.WTSQuerySessionInformationW(None, -1, 8, c.byref(result), c.byref(size))
         and result.value, "screen_locked")
    try:
        need(size.value == 4 and c.c_int.from_address(result.value).value == 0, "screen_locked")
    finally:
        wts.WTSFreeMemory(result)
    desktop = _api(user, "OpenInputDesktop", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)(0, False, 1)
    need(desktop, "screen_locked")
    try:
        name = c.create_unicode_buffer(256)
        need(user.GetUserObjectInformationW(w.HANDLE(desktop), 2, name, c.sizeof(name), c.byref(size))
             and name.value.casefold() == "default", "screen_locked")
    finally:
        user.CloseDesktop(w.HANDLE(desktop))


def _notice(check):
    """Show a cancellable notice. Fail closed if the window cannot be shown."""
    try:
        import tkinter as tk
        app = tk.Tk()
    except Exception as exc:
        raise LifeError("screen_notice_unavailable") from exc
    cancelled = False

    def cancel(*_):
        nonlocal cancelled
        cancelled = True

    try:
        app.title("电脑工具 · 主屏截图")
        app.resizable(False, False)
        app.attributes("-topmost", True)
        app.protocol("WM_DELETE_WINDOW", cancel)
        app.bind("<Escape>", cancel)
        label = tk.Label(app, font=("Microsoft YaHei UI", 12), padx=24, pady=12,
                         text=("即将截取主屏发回主 QQ 私聊\n下一轮本人私聊可将这张图交给模型，DSH 会保留附件"
                               if check() is True else "即将截取主屏，仅发回主 QQ 私聊"))
        label.pack()
        button = tk.Button(app, text="取消本次截图", command=cancel, width=24, pady=5)
        button.pack(pady=(0, 14))
        app.update_idletasks()
        app.geometry(f"+{max(0, (app.winfo_screenwidth()-app.winfo_reqwidth())//2)}+50")
        app.update()
        deadline = time.monotonic() + 3
        while True:
            app.update()
            need(not cancelled and app.winfo_viewable(), "screen_cancelled")
            check()
            left = deadline - time.monotonic()
            if left <= 0:
                break
            button.configure(text=f"取消本次截图   ·   {int(left)+1} 秒")
            time.sleep(min(.08, left))
    finally:
        app.destroy()
    c.WinDLL("dwmapi").DwmFlush()


class _EncoderParameter(c.Structure):
    _fields_ = [("guid", c.c_ubyte * 16), ("count", w.ULONG), ("type", w.ULONG),
                ("value", c.POINTER(w.ULONG))]


class _EncoderParameters(c.Structure):
    _fields_ = [("count", w.UINT), ("quality", _EncoderParameter)]


def _encode(gdi, shell, image, codec, quality):
    # EncoderQuality accepts one ULONG (EncoderParameterValueTypeLong).
    options = None
    if quality is not None:
        guid = uuid.UUID("1d5be4b5-fa4a-452d-9cdd-5db35105e7eb").bytes_le
        param = _EncoderParameter((c.c_ubyte * 16).from_buffer_copy(guid), 1, 4, c.pointer(w.ULONG(quality)))
        options = c.byref(_EncoderParameters(1, param))
    stream = c.c_void_p(_api(shell, "SHCreateMemStream", c.c_void_p, c.c_void_p, w.UINT)(None, 0))
    need(stream.value, "screen_encode_failed")
    try:
        need(gdi.GdipSaveImageToStream(image, stream, codec, options) == 0, "screen_encode_failed")
        count = c.c_uint64()
        need(shell.IStream_Size(stream, c.byref(count)) == 0 and count.value > 0, "screen_encode_failed")
        if count.value > MAX_BYTES:
            return None
        buf = c.create_string_buffer(count.value)
        need(shell.IStream_Reset(stream) == 0 and shell.IStream_Read(stream, buf, count.value) == 0,
             "screen_encode_failed")
        return buf.raw
    finally:
        shell.IUnknown_AtomicRelease(c.byref(stream))


def _jpeg(bitmap):
    """Encode the bounded GDI bitmap into an in-memory COM stream."""
    class Startup(c.Structure):
        _fields_ = [("version", w.UINT), ("debug", c.c_void_p),
                    ("background", w.BOOL), ("codecs", w.BOOL)]
    gdi = c.WinDLL("gdiplus")
    shell = c.WinDLL("shlwapi")
    codec = c.create_string_buffer(uuid.UUID("557cf401-1a04-11d3-9a73-0000f81ef32e").bytes_le)
    token, image = c.c_void_p(), c.c_void_p()
    with ExitStack() as stack:
        need(gdi.GdiplusStartup(c.byref(token), c.byref(Startup(1, None, False, True)), None) == 0,
             "screen_encoder_unavailable")
        stack.callback(gdi.GdiplusShutdown, token)
        need(gdi.GdipCreateBitmapFromHBITMAP(w.HBITMAP(bitmap), None, c.byref(image)) == 0, "screen_encode_failed")
        stack.callback(gdi.GdipDisposeImage, image)
        # An oversized frame is still the only frame authorized. Retry the
        # encoder on this exact bitmap, never the desktop or the QQ send.
        for quality in (None, 68, 50, 32):
            data = _encode(gdi, shell, image, codec, quality)
            if data is not None:
                return data
        raise LifeError("screen_too_large")


def _copy(source, width, height):
    """Only the primary origin. Reduce large screens before encoding."""
    need(0 < width <= 16384 and 0 < height <= 16384, "screen_unavailable")
    gdi = c.WinDLL("gdi32")
    ratio = min(1, 1920/max(width,height), (2_100_000/(width*height))**.5)
    x, y = max(1, int(width*ratio)), max(1, int(height*ratio))
    with ExitStack() as stack:
        dc = _api(gdi, "CreateCompatibleDC", w.HDC, w.HDC)(source)
        need(dc, "screen_unavailable")
        stack.callback(gdi.DeleteDC, w.HDC(dc))
        bitmap = _api(gdi, "CreateCompatibleBitmap", w.HBITMAP, w.HDC, c.c_int, c.c_int)(source, x, y)
        need(bitmap, "screen_unavailable")
        stack.callback(gdi.DeleteObject, w.HBITMAP(bitmap))
        select = _api(gdi, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
        old = select(dc, bitmap)
        need(old, "screen_unavailable")
        try:
            need(gdi.SetStretchBltMode(w.HDC(dc), 4) and gdi.SetBrushOrgEx(w.HDC(dc), 0, 0, None)
                 and gdi.StretchBlt(w.HDC(dc), 0, 0, x, y, w.HDC(source), 0, 0, width, height,
                                    w.DWORD(0x00CC0020 | 0x40000000)), "screen_unavailable")
        finally:
            select(dc, old)
        return _jpeg(bitmap)


def primary(check):
    _interactive()
    check()
    _notice(check)
    _interactive()
    check()
    user = c.WinDLL("user32")
    dpi = _api(user, "SetThreadDpiAwarenessContext", w.HANDLE, w.HANDLE)
    previous = dpi(-4)
    need(previous, "screen_unavailable")
    try:
        source = _api(user, "GetDC", w.HDC, w.HWND)(None)
        need(source, "screen_unavailable")
        try:
            frame = _copy(source, user.GetSystemMetrics(0), user.GetSystemMetrics(1))
        finally:
            user.ReleaseDC(None, w.HDC(source))
    finally:
        dpi(previous)
    _interactive()
    check()
    return frame
