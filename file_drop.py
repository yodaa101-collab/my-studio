"""Drag and drop of files from Explorer (or a browser) onto a Tk window, using Windows' own WM_DROPFILES.

Added by Claude on 7 Dec 2026. Built-in ctypes only (no extra packages). The callback runs on the Tk thread
with (list of paths, x_root, y_root) so the app can tell which field the files were dropped on.
"""
import ctypes
import ctypes.wintypes as wt

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
GA_ROOT = 2
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
user32.GetAncestor.restype = wt.HWND
user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.SetWindowLongPtrW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_void_p)
user32.CallWindowProcW.restype = LRESULT
user32.CallWindowProcW.argtypes = (ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.ClientToScreen.argtypes = (wt.HWND, ctypes.POINTER(wt.POINT))
shell32.DragAcceptFiles.argtypes = (wt.HWND, wt.BOOL)
shell32.DragQueryFileW.restype = wt.UINT
shell32.DragQueryFileW.argtypes = (wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT)
shell32.DragQueryPoint.argtypes = (wt.HANDLE, ctypes.POINTER(wt.POINT))
shell32.DragFinish.argtypes = (wt.HANDLE,)

_KEEP = {}    # hwnd -> (new proc, old proc) for windows that are open
_ALIVE = []   # every callback ever installed (tiny), so a closing window never calls freed memory


def window_handle(toplevel):
    toplevel.update_idletasks()
    return user32.GetAncestor(toplevel.winfo_id(), GA_ROOT)


def enable(toplevel, callback):
    """Accept dropped files on this Tk toplevel. callback(paths, x_root, y_root) runs on the Tk thread."""
    hwnd = window_handle(toplevel)
    if hwnd in _KEEP:
        return hwnd
    pending = []

    def deliver():
        if hwnd not in _KEEP:
            return
        while pending:
            paths, x, y = pending.pop(0)
            try:
                callback(paths, x, y)
            except Exception:  # noqa: BLE001 - a bad drop must not stop later drops
                pass
        toplevel.after(100, deliver)

    def proc(h, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            hdrop = wparam
            try:
                count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                paths = []
                for index in range(count):
                    length = shell32.DragQueryFileW(hdrop, index, None, 0)
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    shell32.DragQueryFileW(hdrop, index, buffer, length + 1)
                    paths.append(buffer.value)
                point = wt.POINT()
                shell32.DragQueryPoint(hdrop, ctypes.byref(point))
                user32.ClientToScreen(h, ctypes.byref(point))
            finally:
                shell32.DragFinish(hdrop)
            # Never call Tk from inside a window procedure (Tkinter's thread state would be corrupted);
            # just queue the drop and let the Tk timer below deliver it.
            pending.append((paths, point.x, point.y))
            return 0
        return user32.CallWindowProcW(old_proc, h, msg, wparam, lparam)

    new_proc = WNDPROC(proc)
    old_proc = user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(new_proc, ctypes.c_void_p).value)
    _KEEP[hwnd] = (new_proc, old_proc)
    _ALIVE.append(new_proc)   # the window may still get messages while closing; never free the callback
    shell32.DragAcceptFiles(hwnd, True)
    toplevel.bind("<Destroy>", lambda event: event.widget is toplevel and _KEEP.pop(hwnd, None), add="+")
    toplevel.after(100, deliver)
    return hwnd


def simulate_drop(toplevel, paths, x_root, y_root):
    """Test helper: post a real WM_DROPFILES message (the same message Explorer sends) to the window."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalAlloc.argtypes = (wt.UINT, ctypes.c_size_t)
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = (wt.HGLOBAL,)
    kernel32.GlobalUnlock.argtypes = (wt.HGLOBAL,)
    user32.ScreenToClient.argtypes = (wt.HWND, ctypes.POINTER(wt.POINT))
    user32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class DROPFILES(ctypes.Structure):
        _fields_ = [("pFiles", wt.DWORD), ("pt", wt.POINT), ("fNC", wt.BOOL), ("fWide", wt.BOOL)]

    hwnd = window_handle(toplevel)
    point = wt.POINT(x_root, y_root)
    user32.ScreenToClient(hwnd, ctypes.byref(point))
    names = ("\0".join(str(p) for p in paths) + "\0\0").encode("utf-16-le")
    size = ctypes.sizeof(DROPFILES) + len(names)
    memory = kernel32.GlobalAlloc(0x0042, size)   # GMEM_MOVEABLE | GMEM_ZEROINIT
    pointer = kernel32.GlobalLock(memory)
    header = DROPFILES(ctypes.sizeof(DROPFILES), point, False, True)
    ctypes.memmove(pointer, ctypes.byref(header), ctypes.sizeof(DROPFILES))
    ctypes.memmove(pointer + ctypes.sizeof(DROPFILES), names, len(names))
    kernel32.GlobalUnlock(memory)
    user32.PostMessageW(hwnd, WM_DROPFILES, memory, 0)
