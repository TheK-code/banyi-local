# -*- coding: utf-8 -*-
"""伴译 —— 本地离线译词伴侣 (Banyi - local offline translation companion)

独立小工具，仅借鉴了青简的"上屏即译"思路。与微信输入法并存。
Copy/select Chinese -> topmost strip on the taskbar shows the English gloss
from an offline CC-CEDICT dictionary. Words are NOT auto-collected: only an
explicit 标记 click adds one to the local 收藏夹 (favorites) file.
No account, no network, no IME replacement.

Dictionary: CC-CEDICT, CC BY-SA 4.0, https://www.mdbg.net/chinese/dictionary?page=cedict
Hotkeys (three modifiers so they never steal common Ctrl+Shift+X shortcuts):
    Ctrl+Alt+Shift+T  translate current selection
    Ctrl+Alt+Shift+S  toggle clipboard monitor
    Ctrl+Alt+Shift+U  toggle live typing monitor (UIA)
    Ctrl+Alt+Shift+L  open 收藏夹 (favorites)
    Ctrl+Alt+Shift+V  show/hide the whole translation popup
    Ctrl+Alt+Shift+B  show/hide ONLY the action buttons (popup stays visible)
    Ctrl+Alt+Shift+Q  quit
    Mouse wheel over the popup: scroll the gloss blocks
"""
import ctypes
import difflib
import gzip
import json
import os
import queue
import re
import threading
import time
import traceback
from ctypes import wintypes

# ---------------------------------------------------------------- win32 glue
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
try:
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
except Exception:
    shell32 = None
try:
    uxtheme = ctypes.WinDLL("uxtheme", use_last_error=True)
    uxtheme.SetWindowTheme.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
except Exception:
    uxtheme = None


def dark_button(hwnd, light=False):
    if uxtheme:
        try:
            uxtheme.SetWindowTheme(hwnd, "Explorer" if light else "DarkMode_Explorer", None)
        except Exception:
            pass

WM_CREATE, WM_DESTROY, WM_CLOSE = 0x0001, 0x0002, 0x0010
WM_PAINT, WM_ERASEBKGND, WM_SETTEXT = 0x000F, 0x0014, 0x000C
WM_COMMAND, WM_TIMER, WM_DRAWITEM = 0x0111, 0x0113, 0x002B
WM_CTLCOLORSTATIC, WM_CTLCOLOREDIT, WM_CTLCOLORLISTBOX = 0x0138, 0x0133, 0x0134
WM_HOTKEY, WM_SETFONT = 0x0312, 0x0030
WM_MOUSEWHEEL = 0x020A
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_NCCALCSIZE, WM_NCPAINT = 0x0083, 0x0085
WM_SETCURSOR, WM_NCHITTEST = 0x0020, 0x0084
HTCLIENT = 1
IDC_ARROW = 32512           # MAKEINTRESOURCE(32512): standard arrow cursor
WM_APP_TYPED = 0x8001  # custom: worker thread -> UI thread, new committed text in self.typed_queue
WM_SIZE = 0x0005
WM_MOUSELEAVE = 0x02A3
TME_LEAVE = 0x00000002
WS_EX_TRANSPARENT = 0x00000020
SW_SHOWNOACTIVATE = 4
HTTRANSPARENT = -1


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD),
    ]


user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
user32.TrackMouseEvent.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL

# Low-level keyboard hook: modern IMEs (incl. WeChat) commit Chinese via
# SendInput(KEYEVENTF_UNICODE). The hook sees each injected Unicode char with
# scanCode == the code point. Works in every app regardless of its UI framework.
WH_KEYBOARD_LL, HC_ACTION = 13, 0
WH_MOUSE_LL = 14
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
CJK_LO, CJK_HI = 0x3400, 0x9FFF  # CJK unified ideographs range for scanCode
HOOK_COMMIT_GAP = 0.22           # seconds of silence => end of a committed word

WS_CHILD, WS_VISIBLE, WS_POPUP, WS_CLIPSIBLINGS = 0x40000000, 0x10000000, 0x80000000, 0x04000000
WS_VSCROLL, WS_OVERLAPPEDWINDOW = 0x00200000, 0x00CF0000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW = 0x00000008, 0x00000080
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x00080000, 0x08000000
SS_LEFT, SS_NOTIFY, SS_ENDELLIPSIS = 0x0000, 0x0100, 0x4000
SS_RIGHT, SS_ETCHEDVERT = 0x0002, 0x0041
ES_MULTILINE, ES_READONLY, ES_AUTOVSCROLL, ES_LEFT = 0x0004, 0x0800, 0x0040, 0x0000
BS_PUSHBUTTON, BS_FLAT = 0x0000, 0x00008000
SWP_NOSIZE, SWP_NOMOVE = 0x0001, 0x0002
SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
SWP_SHOWWINDOW, SWP_HIDEWINDOW = 0x0040, 0x0080
SW_HIDE, SW_SHOW = 0, 5
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
# Three modifiers: deliberately NOT Ctrl+Alt+Shift+X (browser/editor shortcuts).
HOTKEY_MODS = MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT
VK_CONTROL, VK_C, KEYEVENTF_KEYUP = 0x11, 0x43, 0x0002
SPI_GETWORKAREA = 0x0030
ABM_GETTASKBARPOS = 0x00000005       # shell32.SHAppBarMessage
ABE_LEFT, ABE_TOP, ABE_RIGHT, ABE_BOTTOM = 0, 1, 2, 3
LWA_ALPHA = 0x00000002
DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x0001, 0x0004, 0x0020
DT_RIGHT = 0x0002
DT_LEFT, DT_WORDBREAK, DT_END_ELLIPSIS, DT_NOPREFIX = 0x0000, 0x0008, 0x8000, 0x0800
DT_CALCRECT = 0x0400
ODS_SELECTED, ODS_HOTLIGHT = 0x0001, 0x0040
ODT_BUTTON = 4                 # DRAWITEMSTRUCT.CtlType for owner-drawn buttons
BS_OWNERDRAW = 0x0000000B      # Win32 value; 0x0C is NOT a valid button type
MSLLHOOKSTRUCT_MOUSEDATA = 8  # byte offset of mouseData in MSLLHOOKSTRUCT (x64)

# Self-drawn action buttons in window coords (x0,y0,x1,y1,label,command id).
# Child BUTTON controls are NOT used: on a WS_EX_NOACTIVATE layered popup they
# do not reliably forward clicks, and the system draws focus/highlight corners
# that visibly clash with the taskbar. Hit-testing is done in WM_LBUTTONUP.
# 2 rows x 3 cols. Row 2 holds ? / minimize / quit like a small title bar.
# label None means "draw a minimize glyph" (a short horizontal bar).
BTN_RECTS = (
    (1000, 3, 1058, 22, "标记", 101),
    (1060, 3, 1118, 22, "复制", 102),
    (1120, 3, 1178, 22, "收藏夹", 103),
    (1000, 24, 1058, 43, "?", 106),     # help / usage guide
    (1060, 24, 1118, 43, None, 105),   # minimize / hide the strip
    (1120, 24, 1178, 43, "×", 104),    # quit the program (same as hotkey Q)
)
# Same treatment in the favorites window (client coords).
VBTN_RECTS = (
    (16, 356, 116, 384, "关闭", 301),
    (128, 356, 238, 384, "清空收藏夹", 302),
)
EM_SETSEL = 0x00B1
MB_OK, MB_ICONINFORMATION = 0x0000, 0x0040
MB_YESNO, MB_ICONQUESTION, IDYES = 0x0004, 0x0020, 6
CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
HWND_TOPMOST = wintypes.HWND(-1)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC), ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32),
    ]


class DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [
        ("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT),
        ("itemID", wintypes.UINT), ("itemAction", wintypes.UINT),
        ("itemState", wintypes.UINT), ("hwndItem", wintypes.HWND),
        ("hDC", wintypes.HDC), ("rcItem", wintypes.RECT),
        ("itemData", ctypes.c_size_t),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class APPBARDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
        ("uCallbackMessage", wintypes.UINT), ("uEdge", wintypes.UINT),
        ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM),
    ]


if shell32 is not None:
    shell32.SHAppBarMessage.argtypes = [wintypes.UINT, ctypes.POINTER(APPBARDATA)]
    shell32.SHAppBarMessage.restype = ctypes.c_size_t

HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.INT, wintypes.WPARAM, wintypes.LPARAM)


user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.UINT
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetCursor.restype = wintypes.HANDLE
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wintypes.HDC
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDlgCtrlID.argtypes = [wintypes.HWND]
user32.GetDlgCtrlID.restype = ctypes.c_int
user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD,
                                      wintypes.BOOL, wintypes.DWORD]
user32.AdjustWindowRectEx.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HANDLE]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                             ctypes.POINTER(wintypes.RECT), wintypes.UINT]
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HANDLE
kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateSolidBrush.restype = wintypes.HANDLE
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 8 + [wintypes.DWORD] * 4 + [wintypes.DWORD, wintypes.LPCWSTR]
gdi32.CreateFontW.restype = wintypes.HANDLE
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
gdi32.CreateRoundRectRgn.restype = wintypes.HANDLE
gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
gdi32.CreateRectRgn.restype = wintypes.HANDLE
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.GetPixel.restype = wintypes.UINT
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
gdi32.SelectObject.restype = wintypes.HANDLE
gdi32.RoundRect.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBkColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetWindowsHookExW.argtypes = [wintypes.INT, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.CallNextHookEx.argtypes = [wintypes.HANDLE, wintypes.INT, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
user32.InvalidateRect.restype = wintypes.BOOL
user32.PtInRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.POINT]
user32.PtInRect.restype = wintypes.BOOL
gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
gdi32.CreatePen.restype = wintypes.HANDLE
gdi32.Rectangle.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.Rectangle.restype = wintypes.BOOL
gdi32.SetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
PS_SOLID = 0


def rgb(r, g, b):
    return r | (g << 8) | (b << 16)


BG = rgb(30, 30, 30)
FG = rgb(242, 242, 242)
FG_SUB = rgb(155, 155, 155)
FG_META = rgb(125, 125, 125)
NEW = rgb(255, 157, 61)
KNOWN = rgb(111, 208, 140)
BTN = rgb(56, 56, 56)
BTN_HOT = rgb(78, 78, 78)
BORDER = rgb(85, 85, 85)
BLOCK_BG = rgb(38, 38, 38)
BLOCK_BORDER = rgb(52, 52, 52)
TOP_LINE_1 = TOP_LINE_2 = None   # taskbar's 2px top highlight (sampled at startup)
HAN = re.compile(r"[\u3400-\u9fff]")


def _sample_taskbar_color():
    """Return the actual on-screen taskbar background RGB, or None.

    Win11 taskbars use acrylic tinted by the wallpaper, so the real color is a
    navy/grey rather than pure black/white. Sampling the live pixels gives an
    exact match for a seamless fusion. Uses several points and takes the median
    per channel to skip icons and text.
    """
    try:
        user32.SetProcessDPIAware()
        hdc = user32.GetDC(0)
        if not hdc:
            return None
        tray = user32.FindWindowW("Shell_TrayWnd", None)
        tb = wintypes.RECT()
        if not tray or not user32.GetWindowRect(tray, ctypes.byref(tb)):
            return None
        y = tb.top + max(4, (tb.bottom - tb.top) // 2)
        sw = user32.GetSystemMetrics(0)
        tbh = tb.bottom - tb.top
        # Sample several rows too: Win11 taskbars have a subtle vertical
        # acrylic gradient, so a single row can be off by a few levels.
        ys = (tb.top + max(3, tbh // 4), y, tb.bottom - max(3, tbh // 4))
        samples = []
        for sy in ys:
            for x in (int(sw * f) for f in (0.20, 0.35, 0.50, 0.65, 0.80)):
                c = gdi32.GetPixel(hdc, x, sy) & 0xFFFFFF
                # COLORREF low byte = red, then green, then blue -> true (r,g,b)
                samples.append((c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF))
        user32.ReleaseDC(0, hdc)
        chans = list(zip(*samples))
        med = tuple(sorted(ch)[len(ch) // 2] for ch in chans)
        # ignore near-white samples (taskbar text/icons)
        if max(med) > 235:
            return None
        return med
    except Exception:
        return None


def _sample_taskbar_topline():
    """Sample the 2px highlight line at the very top of the taskbar.

    Win11 draws a light edge there. A popup exactly overlapping the taskbar
    hides it, which reads as a hard top boundary. Repainting those two rows
    inside the popup keeps the line continuous across the whole taskbar.
    """
    try:
        user32.SetProcessDPIAware()
        hdc = user32.GetDC(0)
        if not hdc:
            return None
        tray = user32.FindWindowW("Shell_TrayWnd", None)
        tb = wintypes.RECT()
        if not tray or not user32.GetWindowRect(tray, ctypes.byref(tb)):
            user32.ReleaseDC(0, hdc)
            return None
        sw = user32.GetSystemMetrics(0)
        out = []
        for dy in (0, 1):
            y = tb.top + dy
            samples = []
            for x in (int(sw * f) for f in (0.20, 0.35, 0.50, 0.65, 0.80)):
                c = gdi32.GetPixel(hdc, x, y) & 0xFFFFFF
                samples.append((c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF))
            chans = list(zip(*samples))
            out.append(tuple(sorted(ch)[len(ch) // 2] for ch in chans))
        user32.ReleaseDC(0, hdc)
        return out
    except Exception:
        return None


def apply_taskbar_theme():
    """Match the strip palette to the Windows taskbar (system light/dark mode).

    Win11 taskbar uses the *system* theme (SystemUsesLightTheme), not the app
    theme. 0 = dark taskbar, 1 = light taskbar. Mutates the module palette that
    all the WM_CTLCOLOR / paint handlers read from. When possible, samples the
    live taskbar pixels for an exact acrylic match.
    """
    global BG, FG, FG_SUB, FG_META, NEW, KNOWN, BTN, BTN_HOT, BORDER, BLOCK_BG, BLOCK_BORDER
    global TOP_LINE_1, TOP_LINE_2
    light = False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            light = int(val) == 1
        finally:
            winreg.CloseKey(key)
    except Exception:
        light = False

    sampled = _sample_taskbar_color()   # (r,g,b) or None
    if sampled:
        bg_int = rgb(*sampled)          # convert RGB tuple -> BGR COLORREF int
        sr, sg, sb = sampled
    else:
        bg_int = rgb(243, 243, 243) if light else rgb(32, 32, 32)
        sr = sg = sb = 235 if light else 32

    def shade(d):
        return rgb(min(255, max(0, sr + d)),
                   min(255, max(0, sg + d)),
                   min(255, max(0, sb + d)))

    BG = bg_int
    if light:
        # Light taskbar: dark text, darker accents.
        FG = rgb(20, 20, 20)
        FG_SUB = rgb(90, 90, 90)
        FG_META = rgb(120, 120, 120)
        NEW = rgb(190, 78, 0)     # darker orange reads on light bg
        KNOWN = rgb(16, 118, 58)  # darker green
        # Low-contrast buttons: barely darker than the bar, no glaring box.
        BTN, BTN_HOT, BORDER = shade(-8), shade(-16), shade(-12)
        BLOCK_BG, BLOCK_BORDER = shade(-6), shade(-14)
    else:
        # Dark taskbar: light text, vivid accents, low-contrast buttons.
        FG = rgb(242, 242, 242)
        FG_SUB = rgb(175, 175, 175)
        FG_META = rgb(150, 150, 150)
        NEW = rgb(255, 157, 61)
        KNOWN = rgb(111, 208, 140)
        # Subtle buttons: only slightly brighter than the bar (not glaring).
        BTN, BTN_HOT, BORDER = shade(8), shade(16), shade(11)
        BLOCK_BG, BLOCK_BORDER = shade(7), shade(14)
    top = _sample_taskbar_topline()
    if top:
        TOP_LINE_1, TOP_LINE_2 = rgb(*top[0]), rgb(*top[1])
    else:
        TOP_LINE_1 = TOP_LINE_2 = shade(26)
    return light


# Global UI font-size step. +1 = "one size larger" everywhere (the 48px
# taskbar-height strip only has ~1px of vertical slack per line). Every font
# below is BASE + FONT_STEP, and the left column's three row heights are
# re-flowed from it so nothing gets clipped. Raise to 2 only if the gloss grid
# is changed to a single row (block height would then be ~42px).
FONT_STEP = 1


def mkfont(size, bold=False, face="Microsoft YaHei UI"):
    return gdi32.CreateFontW(
        -size, 0, 0, 0, 700 if bold else 400, 0, 0, 0,
        1, 0, 0, 0, 0, face,
    )


def mouse_xy(lparam):
    """Unpack the signed (x,y) client coords from an LPARAM."""
    v = int(lparam) & 0xFFFFFFFF
    x, y = v & 0xFFFF, (v >> 16) & 0xFFFF
    return (x - 0x10000 if x >= 0x8000 else x,
            y - 0x10000 if y >= 0x8000 else y)


# English IPA annotation helpers. The small tag inside each gloss block is the
# ENGLISH pronunciation of the gloss word (/ˈkɑː/, /dɪˈzaɪn/ ...), NOT Chinese pinyin.
IPA_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")
IPA_STOP = frozenset("""
to a an the of or and in on at by for with as is are was were be been being
it its this that these those not no nor if then than into onto over under
one two s t re ve ll d m cl abbr etc vs fig tw hk sb sth esp
""".split())

# CC-CEDICT stores grammar metadata in the SAME sense array as the English
# glosses. The most common one is the classifier list, e.g.
#   "CL 列[lie4],節|节[jie2],班[ban1],趟[tang4]"
# It is NOT an English translation. If it reaches the gloss grid it not only
# wastes a block, ipa_for_sense() also mistakes "lie"/"ban" for English words
# and prints unrelated IPA (/ˈlaɪ/ /ˈbæn/). Filter it out everywhere.
CEDICT_META_RE = re.compile(r"^\s*CL(?:\s|:|：|$)")


def is_meta_sense(sense):
    """True for CC-CEDICT classifier / metadata lines, not real glosses."""
    return bool(CEDICT_META_RE.match(sense or ""))


def set_text(hwnd, text):
    """SetWindowTextW with CRLF so a multiline EDIT actually breaks lines."""
    user32.SetWindowTextW(hwnd, (text or "").replace("\n", "\r\n"))


class Companion:
    WIN_W = 1180          # wide strip, centered on the taskbar
    STRIP_H = 48          # exactly the taskbar height: overlaps/覆盖了任务栏
    TASKBAR_H = 48        # physical px on this machine (1920x1200 @150%)
    PAD = 12

    def __init__(self):
        self.taskbar_light = apply_taskbar_theme()
        self.base = os.path.dirname(os.path.abspath(__file__))
        self.data_dir = os.path.join(self.base, "data")
        self.dict_path = os.path.join(self.data_dir, "cedict.json.gz")
        self.ipa_path = os.path.join(self.data_dir, "en_ipa.json.gz")
        self.vocab_path = os.path.join(self.data_dir, "vocab.json")
        self.log_path = os.path.join(self.data_dir, "app.log")
        self.dictionary, self.maxlen = self._load_dictionary()
        self.ipa = self._load_ipa()
        self.vocab = self._load_vocab()

        self.monitor_on = True          # clipboard monitor
        self.live_on = True             # UIA live typing monitor
        self.last_seq = user32.GetClipboardSequenceNumber()
        self.current_word = None
        self.current_en = ""
        self.current_py = ""
        # Left column is painted by the PARENT window (no child STATIC controls,
        # which used to repaint over the 2px taskbar highlight line). It shows
        # only the source word and, when applicable, the single word "已收藏".
        self.left_word = ""
        self.left_meta = ""
        self.meta_hint_until = 0.0   # expiry of a transient hint (e.g. 先查词)
        # Last genuinely looked-up word. show_notice() clears current_word
        # (e.g. after 复制), but 标记 should still be able to act on it.
        self.last_word = None
        self.last_en = ""
        self.last_py = ""
        self.en_color = FG
        self.visible = False
        self.shown_at = 0.0
        self.hwnd = None
        self.vocab_hwnd = None

        # translation gloss rendered as a grid of "blocks"
        # each block = (english_ipa_tag, sense_text); 2 columns x N rows
        self.blocks = []             # list of (English IPA tag, English sense)
        self.block_scroll = 0        # first visible ROW index
        self.block_cols = 2
        self.block_rows_visible = 2
        # 收藏夹: a CLEAR LIST - one word per row. Each row = a big card with
        # the source word on the left and several small sense-cards on the
        # right (one English gloss per small card), like the strip's blocks.
        self.vocab_cards = []        # list of (word, [(ipa_tag, sense), ...])
        self.vocab_scroll = 0        # first visible ROW index
        self.vocab_rows_visible = 4  # recomputed from client height on WM_SIZE
        self.buttons_visible = True  # Ctrl+Alt+Shift+B toggles ONLY the buttons
        self.hover_btn = None        # index into self.btn_rects
        self._btn_pressed = None
        self.vocab_hover_btn = None  # index into self.vbtn_rects
        self._vbtn_pressed = None

        # Hover detail popup: a topmost, no-activate, click-through window that
        # shows the FULL (untruncated) text in a much larger font.
        self.tip_hwnd = None
        self.tip_visible = False
        self.tip_key = None
        self.tip_screen_rect = None
        self.tip_owner_hwnd = None
        self.tip_title = ""
        self.tip_lines = []
        self.tip_pad = 14
        self.tip_gap = 6

        # live typing monitor state
        self.typed_queue = queue.Queue()
        self._live_stop = threading.Event()
        self._live_han_stream = ""   # UIA: Chinese chars seen in current field
        self._live_last_hwnd = None
        self._live_last_word = ""    # shared dedup state (both sources)
        self._live_last_ts = 0.0

        # keyboard hook state (callback + timer both run on the UI thread)
        self._hook_chars = []        # injected CJK chars accumulated so far
        self._hook_last_ts = 0.0
        self._hook_proc = None       # keep callback alive
        self._hook_handle = None
        self._mouse_proc = None      # keep mouse hook callback alive
        self._mouse_hook_handle = None

        # cached UIA input box for the current foreground window (Electron apps)
        self._input_elem = None
        self._input_rich = False
        self._input_hwnd = None

        uid = str(os.getpid())
        # A NULL class cursor makes Win32 fall back to its "working in
        # background" cursor (the spinning ring) whenever the pointer enters
        # the window. Load the standard arrow once and reuse it everywhere.
        self.hcur_arrow = user32.LoadCursorW(
            None, ctypes.cast(ctypes.c_void_p(IDC_ARROW), wintypes.LPCWSTR))
        self.class_main = "BYLocalMain" + uid
        self.class_vocab = "BYLocalVocab" + uid
        self.class_tip = "BYLocalTip" + uid
        self._register_class(self.class_main, self._main_wndproc)
        self._register_class(self.class_vocab, self._vocab_wndproc,
                             CS_HREDRAW | CS_VREDRAW)
        self._register_class(self.class_tip, self._tip_wndproc)

        self.hbr_bg = gdi32.CreateSolidBrush(BG)
        # All geometry is computed from the REAL window size in relayout().
        # These are only safe fallbacks until place() first runs at startup.
        self.L = {}
        self.btn_rects = BTN_RECTS
        self.vbtn_rects = VBTN_RECTS
        self.lbl_divider = None
        self._font_scale = 0.0
        self.relayout(self.WIN_W, self.STRIP_H)

        self._create_main()
        self._hotkeys = [
            (1, ord("T"), self._hotkey_translate),
            (2, ord("S"), self._hotkey_toggle_monitor),
            (3, ord("L"), self._hotkey_vocab),
            (4, ord("Q"), self._hotkey_quit),
            (5, ord("U"), self._hotkey_toggle_live),
            (6, ord("V"), self._hotkey_toggle_visible),
            (7, ord("B"), self._hotkey_toggle_buttons),
        ]
        for hid, key, _ in self._hotkeys:
            if not user32.RegisterHotKey(self.hwnd, hid, HOTKEY_MODS, key):
                self.log("RegisterHotKey failed id=%d err=%d" % (hid, ctypes.get_last_error()))

        threading.Thread(target=self._live_worker, daemon=True,
                         name="uia-live").start()

    # ------------------------------------------- live typing monitor (keyboard hook)
    def install_key_hook(self):
        """Install a global low-level keyboard hook on the UI thread (it needs a
        message loop). WeChat IME and most modern IMEs inject committed Chinese
        via SendInput(KEYEVENTF_UNICODE); the hook sees those chars' code points
        in scanCode, in every application regardless of its UI framework.
        """
        def proc(nCode, wParam, lParam):
            if nCode == HC_ACTION and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                sc = kb.scanCode
                # Hardware scan codes are < 0x100 (or 0xE0xx); a value in the
                # CJK range means this is an injected Unicode char (IME commit).
                if CJK_LO <= sc <= CJK_HI:
                    if self.live_on:
                        self._hook_chars.append(chr(sc))
                        self._hook_last_ts = time.time()
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._hook_proc = HOOKPROC(proc)  # keep alive
        self._hook_handle = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._hook_proc, None, 0)
        if not self._hook_handle:
            self.log("SetWindowsHookExW failed err=%d" % ctypes.get_last_error())
        else:
            self.log("keyboard hook installed")
        return bool(self._hook_handle)

    def uninstall_key_hook(self):
        if self._hook_handle:
            user32.UnhookWindowsHookEx(self._hook_handle)
            self._hook_handle = None
            self.log("keyboard hook removed")

    def install_mouse_hook(self):
        """Low-level mouse hook so the no-activate popup can react to the wheel.

        The taskbar popup never has keyboard focus, so WM_MOUSEWHEEL is delivered
        to whatever app is focused, not to us. This hook sees every wheel event;
        when the cursor is over our visible popup we scroll the gloss grid and
        swallow the event so the app underneath doesn't scroll too.
        """
        def proc(nCode, wParam, lParam):
            if nCode == HC_ACTION and wParam == WM_MOUSEWHEEL and self.visible and self.hwnd:
                ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                r = wintypes.RECT()
                if user32.GetWindowRect(self.hwnd, ctypes.byref(r)):
                    p = ms.pt
                    if r.left <= p.x <= r.right and r.top <= p.y <= r.bottom:
                        delta = ctypes.c_short((ms.mouseData >> 16) & 0xFFFF).value
                        step = -1 if delta > 0 else 1   # up=>earlier rows
                        n = len(self.blocks)
                        cols = self.block_cols
                        total_rows = (n + cols - 1) // cols
                        max_scroll = max(0, total_rows - self.block_rows_visible)
                        new = max(0, min(max_scroll, self.block_scroll + step))
                        if new != self.block_scroll:
                            self.block_scroll = new
                            user32.InvalidateRect(self.hwnd, None, 1)
                        return 1  # swallow: don't scroll the app underneath
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._mouse_proc = HOOKPROC(proc)  # keep alive
        self._mouse_hook_handle = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self._mouse_proc, None, 0)
        if not self._mouse_hook_handle:
            self.log("mouse hook failed err=%d" % ctypes.get_last_error())
        else:
            self.log("mouse hook installed")
        return bool(self._mouse_hook_handle)

    def uninstall_mouse_hook(self):
        if self._mouse_hook_handle:
            user32.UnhookWindowsHookEx(self._mouse_hook_handle)
            self._mouse_hook_handle = None

    def flush_hook_chars(self):
        """Called by the UI timer. After a short silence, the accumulated CJK
        chars form one committed word; hand it to the shared emit path."""
        if not self._hook_chars:
            return
        if time.time() - self._hook_last_ts < HOOK_COMMIT_GAP:
            return  # still receiving chars of the same word
        word = "".join(self._hook_chars)
        self._hook_chars = []
        self._emit_word(word)

    def _emit_word(self, word):
        """Single dedup + display path shared by the keyboard hook and UIA.

        Reduce whatever the diff found to EXACTLY ONE dictionary word. Feeding
        a whole inserted sentence into lookup() used to produce a long grid of
        unrelated glosses - that was the "断句有问题 / 很长一段文字" symptom.
        """
        word = (word or "").strip()[:24]
        if not word or HAN.search(word) is None:
            return
        toks = self.segment(word)
        if toks:
            word = toks[-1]                    # the word just committed
        else:
            runs = re.findall(r"[\u3400-\u9fff]+", word)
            word = runs[-1][-4:] if runs else ""   # unregistered short word
        word = word.strip()[:8]
        if not word or HAN.search(word) is None:
            return
        now = time.time()
        if word == self._live_last_word and now - self._live_last_ts < 1.2:
            return
        self._live_last_word = word
        self._live_last_ts = now
        self.typed_queue.put(word)
        user32.PostMessageW(self.hwnd, WM_APP_TYPED, 0, 0)

    # --------------------------------------------------- live typing monitor (UIA)
    def _live_worker(self):
        """Background thread: poll the focused edit control for freshly committed
        Chinese text. Never touches UI controls directly - posts text to the UI
        thread via WM_APP_TYPED so all GUI work stays on the message loop.
        """
        auto = None
        try:
            import uiautomation as auto_mod
            auto = auto_mod
            auto.SetGlobalSearchTimeout(0)
            # Keep the library's own log inside data/ instead of the app root.
            try:
                auto.Logger.FilePath = os.path.join(self.data_dir, "uiautomation.log")
            except Exception:
                pass
        except Exception as e:
            self.log("UIA import failed: %r" % (e,))
            return
        # COM must be initialized per-thread before using Controls/Patterns.
        try:
            auto.UIAutomationInitializerInThread()
        except Exception as e:
            self.log("UIA COM init failed: %r" % (e,))
            return

        self.log("live worker started")
        consecutive_fail = 0
        while not self._live_stop.is_set():
            if not self.live_on:
                self._live_stop.wait(0.2)
                continue
            try:
                text, hwnd = self._read_focused_text(auto)
                if text:
                    consecutive_fail = 0
                    self._process_live_text(text, hwnd)
                else:
                    consecutive_fail += 1
                    if consecutive_fail > 20:
                        self._live_han_stream = ""
                        self._live_last_hwnd = None
            except Exception:
                # Avoid flooding the log on transient UIA/COM errors.
                consecutive_fail += 1
                if consecutive_fail in (1, 25, 100):
                    self.log("live worker error x%d: %s" %
                             (consecutive_fail, traceback.format_exc().splitlines()[-1]))
            self._live_stop.wait(0.15)
        self.log("live worker stopped")

    @staticmethod
    def _value_of(elem, deep=False):
        """Read a control's editable/text value via UIA patterns.

        Feishu's composer is a contenteditable GroupControl with no ValuePattern;
        its text lives in descendant TextControl nodes. When deep=True we gather
        those into a single string so the same diff logic works for both apps.
        """
        if elem is None:
            return ""
        try:
            vp = elem.GetValuePattern()
            if vp and vp.Value:
                return vp.Value
        except Exception:
            pass
        try:
            tp = elem.GetTextPattern()
            if tp:
                t = tp.DocumentRange.GetText(-1) or ""
                if t:
                    return t
        except Exception:
            pass
        if deep:
            parts, queue, seen = [], [elem], 0
            while queue and seen < 400:
                c = queue.pop(0)
                seen += 1
                try:
                    is_text = c.ControlTypeName == "TextControl"
                except Exception:
                    is_text = False
                if is_text:
                    s = ""
                    try:
                        tp = c.GetTextPattern()
                        if tp:
                            s = tp.DocumentRange.GetText(-1) or ""
                    except Exception:
                        pass
                    if not s:
                        try:
                            s = c.Name or ""
                        except Exception:
                            s = ""
                    s = s.replace("\u200b", "").replace("\ufeff", "").strip()
                    if s:
                        parts.append(s)
                try:
                    queue.extend(c.GetChildren())
                except Exception:
                    pass
            return " ".join(parts)
        return ""

    @staticmethod
    def _is_url(s):
        return bool(re.match(r"^(file|https?|about|chrome|devtools|data):", s or "", re.I))

    def _log_live_hit(self, ctype, value):
        """Log a polled UIA value ONLY when it actually changed, and rate-limit
        rapid changes (fast typing) so the log cannot balloon.

        Pure observability: _read_focused_text still returns the full value to
        _process_live_text unchanged, so recognition / diff logic is untouched.
        The ctype is recorded for context but is deliberately NOT part of the
        de-dup key - UIA flips between DocumentControl / GroupControl / ... for
        the very same placeholder text.
        """
        if value == getattr(self, "_last_live_value", None):
            return                       # de-dup: unchanged text -> no line at all
        self._last_live_value = value
        now = time.time()
        if now - getattr(self, "_last_live_log", 0.0) < 2.0:
            return                       # throttle: at most one line per 2s
        self._last_live_log = now
        self.log("LIVE-HIT type=%s value=%r" % (ctype, value))

    def _find_input_box(self, auto, fg):
        """Locate the real, visible typing field inside a Chromium/Electron window.

        Two shapes are supported:
          * WorkBuddy-style: a visible EditControl with a ValuePattern.
          * Feishu-style: a contenteditable GroupControl whose ClassName contains
            'editor-kit-container'/'innerdocbody', with no ValuePattern but whose
            child TextControls hold the text.

        Returns (element, is_rich). Result is cached per foreground HWND.
        """
        root = auto.ControlFromHandle(fg)
        if root is None:
            return None, False
        best_edit, best_edit_area = None, 0
        best_rich, best_rich_score = None, -1
        stack, seen = [root], 0
        while stack and seen < 12000:
            cur = stack.pop()
            seen += 1
            try:
                ct = cur.ControlTypeName
                cls = cur.ClassName or ""
                off = cur.IsOffscreen
                r = cur.BoundingRectangle
                w, h = r.width(), r.height()
                if off or w < 60 or h < 15:
                    pass
                elif "editor-kit-container" in cls or "innerdocbody" in cls:
                    # Feishu rich composer: prefer the focused one, then widest.
                    try:
                        focused = bool(cur.HasKeyboardFocus)
                    except Exception:
                        focused = False
                    # exclude read-only message bodies (usually tall) by size cap
                    if h <= 200:
                        score = (1000000 if focused else 0) + w
                        if score > best_rich_score:
                            best_rich, best_rich_score = cur, score
                elif ct == "EditControl" and cur.IsKeyboardFocusable:
                    area = w * h
                    if w >= 80 and h >= 20 and area > best_edit_area:
                        if cur.GetValuePattern() is not None:
                            best_edit, best_edit_area = cur, area
            except Exception:
                pass
            try:
                stack.extend(cur.GetChildren())
            except Exception:
                pass
        if best_rich is not None:
            return best_rich, True
        return best_edit, False

    def _read_focused_text(self, auto):
        """Return (text, focus_key) for the control that receives typed text.

        Feishu / WorkBuddy are Chromium-Electron apps: the focus HWND is the
        render host and both ControlFromHandle() and GetFocusedControl() resolve
        to a Document whose Value is only a file:// URL. The actual typing field
        is a visible EditControl found by walking the tree, so we cache that.
        """
        fg = user32.GetForegroundWindow()
        if not fg or fg == self.hwnd or fg == self.vocab_hwnd:
            return "", None

        # (re)locate the input box when foreground window changes
        if fg != self._input_hwnd:
            self._input_hwnd = fg
            self._input_elem = None
            self._input_rich = False
            try:
                self._input_elem, self._input_rich = self._find_input_box(auto, fg)
            except Exception:
                self._input_elem = None
                self._input_rich = False

        value = ""
        # 1) focused element first (works for standard Win32 apps)
        elem = None
        try:
            elem = auto.GetFocusedControl()
        except Exception:
            pass
        v = self._value_of(elem)
        if v and not self._is_url(v):
            value = v

        # 2) cached Electron input box (focused element was Document/URL or a
        #    contenteditable GroupControl). Rich composers need deep text gather.
        if not value and self._input_elem is not None:
            try:
                v = self._value_of(self._input_elem, deep=self._input_rich)
                if v and not self._is_url(v):
                    value = v
            except Exception:
                self._input_elem = None  # stale element, will re-find next tick

        if not value:
            return "", None  # no readable field: don't seed a baseline

        if HAN.search(value):
            try:
                ctype = elem.ControlTypeName if elem else "Edit"
            except Exception:
                ctype = "?"
            self._log_live_hit(ctype, value[:60])

        # Keep enough context that a mid-field edit doesn't look like a total
        # rewrite. 400 chars is still cheap for SequenceMatcher at 0.15s ticks.
        return value[-400:], fg

    def _process_live_text(self, text, hwnd):
        """Detect a newly committed Chinese segment and queue it for display.

        Uses a REAL diff (difflib opcodes), not a longest-common-prefix tail.
        The old LCP approach could only see text appended at the very END of a
        field: inserting in the middle returned the whole tail after the
        insertion point, which then produced a long garbled paragraph. Now only
        the freshly inserted/replaced run is taken, and _emit_word() reduces
        it to a single dictionary word before it ever reaches the gloss grid.
        """
        if not hwnd:
            return  # no readable field this tick

        # Feishu's empty composer shows a placeholder like "发送给 <chat title>".
        # Switching conversations changes the title, which the diff would mistake
        # for a freshly typed word. Recognise it and only refresh the baseline.
        probe = text.lstrip("\ufeff\u200b \n\r")
        if probe.startswith("发送给"):
            self._live_last_hwnd = hwnd
            self._live_han_stream = "".join(re.findall(r"[\u3400-\u9fff]+", text))
            self._input_baseline = self._live_han_stream
            return

        now_stream = "".join(re.findall(r"[\u3400-\u9fff]+", text))[-400:]

        if hwnd != self._live_last_hwnd:
            # New field: seed baseline & stream with what's already there.
            self._live_last_hwnd = hwnd
            self._live_han_stream = now_stream
            self._input_baseline = now_stream
            self._live_last_word = ""
            return

        prev = self._live_han_stream
        self._live_han_stream = now_stream
        if now_stream == prev:
            return

        # Field was cleared / message sent -> back to baseline: resync only.
        baseline = getattr(self, "_input_baseline", "")
        if baseline and now_stream == baseline:
            return

        # Real diff: keep only characters that are NEW this tick. Deletions are
        # ignored; for insert/replace the last (most recent) chunk wins.
        # autojunk=False keeps short, repetitive Chinese strings accurate.
        added = ""
        try:
            for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(
                    None, prev, now_stream, autojunk=False).get_opcodes():
                if tag in ("insert", "replace") and j2 > j1:
                    added = now_stream[j1:j2]
        except Exception:
            return
        if not added or not HAN.search(added):
            return
        # Hard cap: even a full-field paste must never flood the strip.
        self._emit_word(added[-24:])

    # ------------------------------------------------------------- data layer
    def log(self, msg):
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except Exception:
            pass

    def _load_dictionary(self):
        with gzip.open(self.dict_path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
        return data["words"], data.get("maxlen", 8)

    def _load_ipa(self):
        """Offline English pronunciation table (word -> broad IPA, no slashes)."""
        try:
            with gzip.open(self.ipa_path, "rb") as f:
                return json.loads(f.read().decode("utf-8")).get("ipa", {})
        except Exception:
            return {}

    def _load_vocab(self):
        try:
            with open(self.vocab_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_vocab(self):
        items = sorted(self.vocab.items(), key=lambda kv: kv[1].get("last", 0), reverse=True)[:1000]
        with open(self.vocab_path, "w", encoding="utf-8") as f:
            json.dump(dict(items), f, ensure_ascii=False, indent=1)

    def segment(self, text):
        s = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]", "", text)
        out, i = [], 0
        while i < len(s):
            hit = None
            for n in range(min(self.maxlen, len(s) - i), 0, -1):
                cand = s[i:i + n]
                if cand in self.dictionary and HAN.search(cand):
                    hit = cand
                    break
            if hit:
                out.append(hit)
                i += len(hit)
            else:
                i += 1
        return out

    def lookup(self, text):
        text = text.strip()[:60]
        rec = self.dictionary.get(text)
        if rec:
            senses = [s.strip() for s in rec.get("d", [])
                      if s.strip() and not is_meta_sense(s)]
            return rec["p"], "\n".join(senses[:4]) or "未收录"
        tokens = self.segment(text)
        if tokens:
            lines = []
            for tok in tokens[:6]:
                r = self.dictionary.get(tok)
                if r:
                    s = next((x.strip() for x in r.get("d", [])
                              if x.strip() and not is_meta_sense(x)), "")
                    if s:
                        lines.append(tok + "  " + s)
            if lines:
                return "", "\n".join(lines)
        return "", "未收录"

    @staticmethod
    def format_display(en):
        lines = [ln.strip() for ln in en.split("\n") if ln.strip()]
        if len(lines) <= 1:
            return en
        return "\n".join("• " + ln for ln in lines[:5])

    @staticmethod
    def format_strip(en, per_line=90, max_lines=2):
        """Two balanced lines for the right column of the 48px taskbar strip.

        ~742px wide at font 13 fits ~90 chars/line; 2 lines ~180 chars total.
        """
        """Pack a multi-sense gloss into up to two lines for the taskbar strip.

        Wraps senses across lines instead of truncating hard, so far more
        characters stay visible compared to the single-row version.
        """
        senses = [ln.strip().lstrip("• ").strip() for ln in en.split("\n") if ln.strip()]
        if not senses:
            return ""
        sep = " · "
        flat = sep.join(senses)
        total_cap = per_line * max_lines

        if max_lines <= 1:
            return flat[:total_cap - 1] + "…" if len(flat) > total_cap else flat

        # Single short sense: keep it on one line (splitting a tiny word is ugly).
        if len(senses) == 1 and len(flat) <= per_line:
            return flat

        # Split senses into up to `max_lines` BALANCED rows (by sense boundary)
        # so both rows are used and the total visible text is maximised.
        # Target length per row = fair share; leave at least one sense for the
        # remaining rows.
        rows = []
        remaining = senses[:]
        slots = max_lines
        for slot in range(max_lines):
            if not remaining:
                break
            target = len(flat) / slots
            row, i = "", 0
            while i < len(remaining):
                reserve = slots - 1 - len(rows)  # rows that still need >=1 sense
                if i >= len(remaining) - reserve:
                    break  # must leave one sense for each later row
                piece = (sep if row else "") + remaining[i]
                if row and len(row) + len(piece) > per_line:
                    break
                new = row + piece
                if row and len(new) >= target:
                    row = new
                    i += 1
                    break
                row = new
                i += 1
            if row:
                rows.append(row)
                remaining = remaining[i:]
            else:
                break
        if remaining:  # any leftover senses -> append to last row if room
            extra = sep + sep.join(remaining)
            if rows and len(rows[-1]) + len(extra) <= total_cap:
                rows[-1] += extra
            elif len(rows) < max_lines:
                rows.append(sep.join(remaining))
        out = "\n".join(rows[:max_lines])
        if len(out) > total_cap:
            out = out[:total_cap - 1] + "…"
        return out

    # ------------------------------------------------------------ win32 setup
    def _register_class(self, name, callback, style=0):
        proc = WNDPROC(callback)
        setattr(self, "_proc_" + name, proc)
        wc = WNDCLASSW()
        # The popup is fixed-size and fully owner-drawn. CS_HREDRAW/CS_VREDRAW
        # force a full client-area erase on every InvalidateRect, which makes
        # mouse movement feel "busy". Only the resizable vocab window keeps them.
        wc.style = style
        wc.lpfnWndProc = proc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = 0
        wc.hCursor = self.hcur_arrow
        wc.lpszClassName = name
        if not user32.RegisterClassW(ctypes.byref(wc)):
            self.log("RegisterClass failed %s err=%d" % (name, ctypes.get_last_error()))

    def _control(self, cls, text, x, y, w, h, parent, cid, style, ex=0):
        return user32.CreateWindowExW(
            ex, cls, text, style, x, y, w, h,
            parent, wintypes.HMENU(cid), kernel32.GetModuleHandleW(None), None,
        )

    def _create_main(self):
        h = self.STRIP_H
        # No WS_EX_TOOLWINDOW: it adds a thin 3D frame that shows up as a dark
        # line along the top edge. A plain WS_POPUP has no non-client frame.
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_NOACTIVATE,
            self.class_main, "伴译", WS_POPUP | WS_CLIPSIBLINGS,
            0, 0, self.WIN_W, h, None, None, kernel32.GetModuleHandleW(None), None,
        )
        if not self.hwnd:
            raise RuntimeError("create main window failed")
        # NOTE: no fixed pixel layout here. relayout() computes the left
        # column, divider, gloss grid and 2x3 button rects from the ACTUAL
        # client size every time place() runs, so any taskbar height / DPI /
        # screen width works. Only this etched divider is a real child; all
        # text is parent-drawn so the 2px taskbar highlight stays continuous.
        self.lbl_divider = self._control("STATIC", "", 0, 0, 2, 2,
                                         self.hwnd, 15, WS_CHILD | WS_VISIBLE | SS_ETCHEDVERT)
        self._move_divider()
        # Hidden legacy EDIT placeholder (gloss is now drawn in WM_PAINT).
        self.txt_en = self._control("EDIT", "", 0, 0, 1, 1,
                                    self.hwnd, 14, WS_CHILD | ES_READONLY)
        # Plain topmost popup: no toolwindow frame, no rounded region, and no
        # layered/alpha compositing. The background is filled with the exact
        # sampled taskbar colour, so the top edge visually fuses into the bar.
        user32.ShowWindow(self.hwnd, SW_HIDE)

    def _ensure_vocab_window(self):
        # Resizable overlapped window; ALL content is painted from GetClientRect
        # so it adapts to whatever size the user (or another PC) gives it.
        area = wintypes.RECT()
        user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0)
        w = max(560, min(880, area.right - area.left - 80))
        h = max(360, min(640, area.bottom - area.top - 80))
        frame = wintypes.RECT(0, 0, w, h)
        user32.AdjustWindowRectEx(ctypes.byref(frame), WS_OVERLAPPEDWINDOW,
                                  False, WS_EX_TOPMOST)
        ww, wh = frame.right - frame.left, frame.bottom - frame.top
        self.vocab_hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST, self.class_vocab, "收藏夹 · 伴译",
            WS_OVERLAPPEDWINDOW, 0, 0, ww, wh,
            None, None, kernel32.GetModuleHandleW(None), None,
        )
        x = area.left + (area.right - area.left - ww) // 2
        y = area.top + (area.bottom - area.top - wh) // 2
        user32.SetWindowPos(self.vocab_hwnd, HWND_TOPMOST, x, y, ww, wh, SWP_NOACTIVATE)
        # No child controls at all: cards, note and buttons are parent-drawn.
        self._vocab_geometry(self.vocab_hwnd)
        self.refresh_vocab_list()

    def refresh_vocab_list(self):
        """One ROW per word; every row holds ALL of that word's senses.

        A row is a big card: source word on the left, then several small cards
        on the right - one English gloss per small card, exactly the same
        (English IPA + sense) blocks used by the taskbar strip.
        """
        rows = sorted(self.vocab.items(), key=lambda kv: kv[1].get("last", 0), reverse=True)
        cards = []
        for word, rec in rows:
            senses = self.build_blocks(word)
            if not senses or (len(senses) == 1 and
                              senses[0][1].startswith("未收录")):
                en = (rec.get("en", "") or "").replace("\n", "; ").strip()
                senses = [("", en)] if en else [("", "未收录")]
            cards.append((word, senses))
        if not cards:
            cards = [("（暂无收藏）", [("", "在浮窗点【标记】添加词条")])]
        self.vocab_cards = cards
        self.vocab_scroll = 0
        if self.vocab_hwnd:
            user32.InvalidateRect(self.vocab_hwnd, None, 1)

    # -------------------------------------------------------------- UI logic
    def relayout(self, w=None, h=None):
        """Recompute EVERY pixel from the actual client size.

        Taskbar height, DPI and screen width differ between PCs and between
        the 'small / large taskbar' settings, so no coordinate may be fixed.
        place() calls this right after SetWindowPos; all drawing and hit-testing
        reads self.L / self.btn_rects / self.vbtn_rects afterwards.
        """
        if w is None or h is None:
            r = wintypes.RECT()
            user32.GetClientRect(self.hwnd, ctypes.byref(r))
            w, h = r.right, r.bottom
        h, w = max(20, int(h)), max(320, int(w))
        s = max(0.62, min(2.2, h / 48.0))
        pad = max(2, int(round(3 * s)))
        # Source column is deliberately NARROWER than the old fixed 138px.
        left_x = max(6, int(round(11 * s)))
        # Capped so it stays narrow even on a very tall taskbar; any clipped
        # source text is available in full through the hover detail popup.
        left_w = max(66, min(116, int(round(94 * s))))
        div_x = left_x + left_w + max(3, int(round(6 * s)))
        div_w = max(1, int(round(2 * s)))
        gx = div_x + div_w + max(4, int(round(8 * s)))
        gy, gh = pad, max(12, h - 2 * pad)
        btn_w = max(126, int(round(180 * s)))
        gw = max(120, w - gx - btn_w - max(5, int(round(8 * s))) - 8)
        # 2 rows x 3 buttons, right aligned, clear of the system tray.
        bgap = max(2, int(round(2 * s)))
        bw = (btn_w - 2 * bgap) // 3
        bh = (h - 2 * pad - bgap) // 2
        bx0, by0 = w - btn_w, pad
        labels = ("标记", "复制", "收藏夹", "?", None, "×")
        cids = (101, 102, 103, 106, 105, 104)
        rects = []
        for row in range(2):
            for col in range(3):
                i = row * 3 + col
                x0, y0 = bx0 + col * (bw + bgap), by0 + row * (bh + bgap)
                rects.append((x0, y0, x0 + bw, y0 + bh, labels[i], cids[i]))
        self.btn_rects = tuple(rects)
        self.L = dict(w=w, h=h, s=s, pad=pad, left_x=left_x, left_w=left_w,
                      div_x=div_x, div_w=div_w, gx=gx, gy=gy, gw=gw, gh=gh,
                      btn_w=btn_w, bgap=bgap)
        self.block_cols = 2
        self.block_rows_visible = 2      # taller taskbar => taller blocks, not more rows
        if abs(s - self._font_scale) > 0.03 or not self._font_scale:
            self._make_fonts(s)
        self._move_divider()

    def _make_fonts(self, s):
        """Rebuild GDI fonts at the strip's scale (old handles freed)."""
        B = FONT_STEP
        old = [getattr(self, n, None) for n in (
            "font_title", "font_body", "font_ipa", "font_meta", "btn_font",
            "font_fav_word", "font_fav_en", "font_fav_ipa",
            "font_tip", "font_tip_title")]
        q = lambda base: max(8, int(round((base + B) * s)))
        self.font_title = mkfont(q(16), True)
        self.font_body = mkfont(q(11))
        self.font_ipa = mkfont(q(11), face="Segoe UI")
        self.font_meta = mkfont(q(9))
        self.btn_font = mkfont(q(9))
        # Favorites / tooltip are roomier and never shrink below readability.
        rs = max(1.0, s)
        self.font_fav_word = mkfont(max(14, int(round(17 * rs))), True)
        self.font_fav_en = mkfont(max(11, int(round(13 * rs))))
        # Same size as the English gloss, but a Latin face for IPA glyphs.
        self.font_fav_ipa = mkfont(max(11, int(round(13 * rs))), face="Segoe UI")
        self.font_tip = mkfont(max(17, int(round(18 * rs))))
        self.font_tip_title = mkfont(max(21, int(round(22 * rs))), True)
        for hnd in old:
            if hnd:
                try:
                    gdi32.DeleteObject(hnd)
                except Exception:
                    pass
        self._font_scale = s

    def _move_divider(self):
        if not self.lbl_divider or not self.L:
            return
        L = self.L
        self._move(self.lbl_divider, L["div_x"], L["pad"] + 2, L["div_w"],
                   max(2, L["h"] - 2 * L["pad"] - 4))

    def _grid_geometry(self):
        L = self.L
        cols, rows_vis = self.block_cols, self.block_rows_visible
        gap = max(2, int(round(3 * L["s"])))
        cw = (L["gw"] - gap * (cols - 1)) // cols
        ch = (L["gh"] - gap * (rows_vis - 1)) // rows_vis
        return (L["gx"], L["gy"], L["gw"], L["gh"], gap, cw, ch, cols, rows_vis)

    def _block_at(self, x, y):
        """(index, client_rect) of the gloss block under the cursor, or None."""
        gx, gy, gw, gh, gap, cw, ch, cols, rows_vis = self._grid_geometry()
        if not (gx <= x <= gx + gw and gy <= y <= gy + gh):
            return None
        c, r = (x - gx) // (cw + gap), (y - gy) // (ch + gap)
        if c < 0 or c >= cols or r < 0 or r >= rows_vis:
            return None
        idx = (self.block_scroll + r) * cols + c
        if idx >= len(self.blocks):
            return None
        bx, by = gx + c * (cw + gap), gy + r * (ch + gap)
        return idx, (bx, by, bx + cw, by + ch)

    def _client_rect_to_screen(self, hwnd, rect):
        p1, p2 = wintypes.POINT(rect[0], rect[1]), wintypes.POINT(rect[2], rect[3])
        user32.ClientToScreen(hwnd, ctypes.byref(p1))
        user32.ClientToScreen(hwnd, ctypes.byref(p2))
        return (p1.x, p1.y, p2.x, p2.y)

    def _track_mouse(self, hwnd):
        tme = TRACKMOUSEEVENT()
        tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
        tme.dwFlags = TME_LEAVE
        tme.hwndTrack = hwnd
        user32.TrackMouseEvent(ctypes.byref(tme))

    # ------------------------------------------------- hover detail popup
    def _ensure_tip_window(self):
        if self.tip_hwnd:
            return self.tip_hwnd
        self.tip_hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
            self.class_tip, "伴译 · 完整内容",
            WS_POPUP | WS_CLIPSIBLINGS, 0, 0, 10, 10,
            None, None, kernel32.GetModuleHandleW(None), None,
        )
        user32.ShowWindow(self.tip_hwnd, SW_HIDE)
        return self.tip_hwnd

    def _tip_layout(self, title, lines):
        """Measure wrapped text; keep a comfortable minimum width."""
        hdc = user32.GetDC(None)
        try:
            max_w = min(660, user32.GetSystemMetrics(0) - 40)
            pad = self.tip_pad = int(round(14 * max(1.0, self.L["s"])))
            gap = self.tip_gap = max(5, int(round(7 * self.L["s"])))

            def measure(text, font, width):
                old = gdi32.SelectObject(hdc, font)
                r = wintypes.RECT(0, 0, width, 0)
                user32.DrawTextW(hdc, text, -1, ctypes.byref(r),
                                 DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
                gdi32.SelectObject(hdc, old)
                return min(width, max(0, r.right)), max(1, r.bottom)

            wide = max_w - 2 * pad
            tw, _ = measure(title, self.font_tip_title, wide)
            parts = [(ln,) + measure(ln, self.font_tip, wide) for ln in lines]
            need = max([tw] + [p[1] for p in parts]) + 2 * pad
            total_w = max(240, min(max_w, need))
            inner = total_w - 2 * pad
            # Re-measure at the FINAL width so wrapping and height stay exact.
            _, th = measure(title, self.font_tip_title, inner)
            lh = 0
            for ln, _, _ in parts:
                _, ht = measure(ln, self.font_tip, inner)
                lh += ht + gap
            return total_w, th + gap + lh + 2 * pad
        finally:
            user32.ReleaseDC(None, hdc)

    def show_tip(self, anchor, title, lines, owner=None):
        """anchor = (left, top, right, bottom) in SCREEN coords."""
        lines = [str(x) for x in lines if x] or [""]
        key = (tuple(anchor), title, tuple(lines))
        if self.tip_visible and key == self.tip_key:
            return
        self.tip_key = key
        hwnd = self._ensure_tip_window()
        tw, th = self._tip_layout(title, lines)
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        x = max(8, min(anchor[0], sw - tw - 8))
        y = anchor[1] - th - 8                 # float above the taskbar strip
        if y < 8:
            y = anchor[3] + 8
        y = max(8, min(y, sh - th - 8))
        self.tip_title, self.tip_lines = title, lines
        self.tip_screen_rect = (x, y, x + tw, y + th)
        self.tip_owner_hwnd = owner or self.hwnd
        user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, tw, th,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.tip_visible = True
        user32.InvalidateRect(hwnd, None, 1)

    def hide_tip(self):
        if self.tip_hwnd and self.tip_visible:
            user32.ShowWindow(self.tip_hwnd, SW_HIDE)
        self.tip_visible = False
        self.tip_key = None
        self.tip_screen_rect = None
        self.tip_owner_hwnd = None

    def _tip_wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_ERASEBKGND:
                r = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(r))
                user32.FillRect(wintypes.HDC(wparam), ctypes.byref(r), self.hbr_bg)
                return 1
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                r = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(r))
                bg = gdi32.CreateSolidBrush(BLOCK_BG)
                pen = gdi32.CreatePen(PS_SOLID, 1, BORDER)
                try:
                    ob = gdi32.SelectObject(hdc, bg)
                    op = gdi32.SelectObject(hdc, pen)
                    gdi32.RoundRect(hdc, 0, 0, r.right, r.bottom, 10, 10)
                    gdi32.SetBkMode(hdc, 1)
                    pad, gap = self.tip_pad, self.tip_gap
                    x, y = pad, pad
                    right, bottom = r.right - pad, r.bottom - pad

                    def draw(text, font, color):
                        nonlocal y
                        old = gdi32.SelectObject(hdc, font)
                        gdi32.SetTextColor(hdc, color)
                        mr = wintypes.RECT(x, y, right, bottom)
                        user32.DrawTextW(hdc, text, -1, ctypes.byref(mr),
                                         DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
                        hh = mr.bottom - y
                        dr = wintypes.RECT(x, y, right, bottom)
                        user32.DrawTextW(hdc, text, -1, ctypes.byref(dr),
                                         DT_LEFT | DT_WORDBREAK | DT_NOPREFIX)
                        y += hh + gap
                        return old

                    old = draw(self.tip_title, self.font_tip_title, FG)
                    for ln in self.tip_lines:
                        draw(ln, self.font_tip, FG_SUB)
                    gdi32.SelectObject(hdc, old)
                    gdi32.SelectObject(hdc, ob)
                    gdi32.SelectObject(hdc, op)
                finally:
                    gdi32.DeleteObject(bg)
                    gdi32.DeleteObject(pen)
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_NCHITTEST:
                return HTTRANSPARENT
            if msg == WM_SETCURSOR:
                return 1
        except Exception:
            self.log(traceback.format_exc())
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    # ----------------------------------------------- favorites list geometry
    def _vocab_geometry(self, hwnd=None):
        """Derive every favorites coordinate from its current client rect."""
        r = wintypes.RECT()
        user32.GetClientRect(hwnd or self.vocab_hwnd or self.hwnd, ctypes.byref(r))
        cw, ch = max(200, r.right), max(160, r.bottom)
        pad = 14
        s = max(0.8, min(1.6, cw / 720.0))
        bottom = max(44, int(round(48 * s)))
        gx, gy = pad, pad
        sbw = 6
        gw = max(120, cw - 2 * pad - sbw - 4)
        gh = max(40, ch - 2 * pad - bottom)
        word_w = max(84, min(150, int(round(0.18 * gw))))
        row_h = max(64, int(round(84 * s)))
        gap = max(6, int(round(8 * s)))
        rows_vis = max(1, (gh + gap) // (row_h + gap))
        by = ch - bottom + 6
        bh = max(20, min(30, bottom - 12))
        b1w, b2w = int(round(100 * s)), int(round(130 * s))
        vbtn = ((pad, by, pad + b1w, by + bh, "关闭", 301),
                (pad + b1w + 12, by, pad + b1w + 12 + b2w, by + bh, "清空收藏夹", 302))
        note_r = (pad + b1w + 12 + b2w + 20, by, cw - pad, by + bh)
        G = dict(cw=cw, ch=ch, pad=pad, s=s, gx=gx, gy=gy, gw=gw, gh=gh,
                 sbw=sbw, word_w=word_w, row_h=row_h, gap=gap,
                 rows_vis=rows_vis, vbtn=vbtn, note=note_r)
        self.vbtn_rects = vbtn
        self.vocab_rows_visible = rows_vis
        return G

    def _vocab_item_at(self, x, y, G):
        """(kind, row, sense_index, client_rect) under the cursor, or None."""
        gx, gy, gw, gh = G["gx"], G["gy"], G["gw"], G["gh"]
        if not (gx <= x <= gx + gw and gy <= y <= gy + gh):
            return None
        row = (y - gy) // (G["row_h"] + G["gap"])
        if row >= G["rows_vis"]:
            return None
        idx = self.vocab_scroll + row
        if idx >= len(self.vocab_cards):
            return None
        by = gy + row * (G["row_h"] + G["gap"])
        if x < gx + G["word_w"]:
            return ("word", idx, -1, (gx, by, gx + G["word_w"], by + G["row_h"]))
        senses = self.vocab_cards[idx][1]
        g2x = gx + G["word_w"] + 10
        g2w = max(40, gx + gw - g2x - G["pad"])
        gap2 = 6
        cw2 = (g2w - gap2) // 2
        small_rows = 1 if len(senses[:4]) <= 2 else 2
        ch2 = max(20, (G["row_h"] - 16 - gap2 * (small_rows - 1)) // small_rows)
        for rr in range(small_rows):
            for cc in range(2):
                k = rr * 2 + cc
                bx = g2x + cc * (cw2 + gap2)
                by2 = by + 8 + rr * (ch2 + gap2)
                if bx <= x <= bx + cw2 and by2 <= y <= by2 + ch2 and k < len(senses):
                    return ("sense", idx, k, (bx, by2, bx + cw2, by2 + ch2))
        return ("row", idx, -1, (gx, by, gx + gw, by + G["row_h"]))

    def _move(self, child, x, y, w, h):
        user32.SetWindowPos(child, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE)

    def _taskbar_edge(self):
        """Return which screen edge the (primary) taskbar is docked on."""
        if shell32 is None:
            return ABE_BOTTOM
        try:
            abd = APPBARDATA()
            abd.cbSize = ctypes.sizeof(APPBARDATA)
            shell32.SHAppBarMessage(ABM_GETTASKBARPOS, ctypes.byref(abd))
            return abd.uEdge
        except Exception:
            return ABE_BOTTOM

    def place(self, h, w=None):
        """Overlap the taskbar exactly and ADAPT to its size on any PC.

        Height is always the REAL taskbar height (Shell_TrayWnd rect), width
        never exceeds the free band left of the system tray. After SetWindowPos,
        relayout() rebuilds the whole UI from that size - so small taskbars,
        large taskbars, 100% / 150% DPI and narrow screens all render correctly.
        """
        area = wintypes.RECT()
        user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0)
        edge = self._taskbar_edge()

        tray = None
        try:
            tray = user32.FindWindowW("Shell_TrayWnd", None)
        except Exception:
            tray = None
        tb = wintypes.RECT()
        if tray and user32.GetWindowRect(tray, ctypes.byref(tb)) and \
                (tb.right - tb.left) > 0:
            tb_top, tb_bottom = tb.top, tb.bottom
        else:
            screen_h = user32.GetSystemMetrics(1)
            tb_top, tb_bottom = (0, area.top) if area.top > 0 else (area.bottom, screen_h)

        tb_h = max(1, tb_bottom - tb_top)
        h = tb_h                       # exact taskbar height, full overlap
        screen_w = user32.GetSystemMetrics(0)

        # The tray (TrayNotifyWnd) sits at the right end of the taskbar.
        tray_left = None
        try:
            notify = user32.FindWindowExW(tray, None, "TrayNotifyWnd", None)
            if notify:
                nr = wintypes.RECT()
                if user32.GetWindowRect(notify, ctypes.byref(nr)):
                    tray_left = nr.left
        except Exception:
            tray_left = None

        if w is None:
            free = area.right - area.left - 24
            if tray_left is not None and edge == ABE_BOTTOM:
                free = min(free, tray_left - area.left - 16)
            w = min(self.WIN_W, max(520, int(free)))
        w = max(320, min(w, screen_w - 8))

        if edge == ABE_TOP:
            y = tb_top
        elif edge in (ABE_LEFT, ABE_RIGHT):
            y = area.top + (area.bottom - area.top - h) // 2
        else:  # ABE_BOTTOM (default)
            y = tb_bottom - h          # == tb_top -> exact overlap
        x = area.left + (area.right - area.left - w) // 2
        if tray_left is not None and edge == ABE_BOTTOM:
            x = min(x, tray_left - w - 6)   # 6px gap before tray
        x = max(0, min(x, screen_w - w))
        y = max(0, min(y, user32.GetSystemMetrics(1) - h))
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.relayout(w, h)

    def _ipa_lookup(self, word):
        """Look up one English word, with light inflected-form fallback."""
        w = word.lower().strip("'-")
        if not w:
            return ""
        val = self.ipa.get(w)
        if val:
            return val
        cands = []
        if w.endswith("'s"):
            cands.append(w[:-2])
        if w.endswith("es"):
            cands += [w[:-2], w[:-1]]
        elif w.endswith("s"):
            cands.append(w[:-1])
        if w.endswith("ed"):
            cands += [w[:-2], w[:-1]]
        if w.endswith("ing"):
            stem = w[:-3]
            cands += [stem, stem + "e"]
            if len(stem) > 2 and stem[-1] == stem[-2]:
                cands.append(stem[:-1])       # running -> run
        for c in cands:
            if c and c in self.ipa:
                return self.ipa[c]
        return ""

    def ipa_for_sense(self, sense):
        """English IPA tag for one gloss sense (never Chinese pinyin).

        A sense may hold several synonyms ("function; performance; behavior");
        annotate the first two content words so the tag stays inside half a
        block. Function words and CC-CEDICT markers (CL, abbr ...) are skipped.
        """
        if not self.ipa or not sense or is_meta_sense(sense):
            return ""
        found, seen = [], set()
        for raw in IPA_WORD_RE.findall(sense):
            w = raw.lower()
            if len(w) < 2 or w in IPA_STOP or w in seen:
                continue
            seen.add(w)
            val = self._ipa_lookup(w)
            if val:
                found.append("/" + val + "/")
                if len(found) >= 2:
                    break
        return "  ".join(found)

    def build_blocks(self, text):
        """Return list of (english_ipa_tag, sense) blocks for the gloss grid.

        Direct dictionary hit: one block per sense, tagged with the ENGLISH
        pronunciation of that sense's words. Segmented/multi-word: one block
        per token, tagged from that token's first sense. Fallback: untagged.
        """
        rec = self.dictionary.get(text)
        blocks = []
        if rec:
            for sense in rec.get("d", [])[:8]:
                s = sense.strip()
                if not s or is_meta_sense(s):   # skip classifier metadata
                    continue
                blocks.append((self.ipa_for_sense(s), s))
            if blocks:
                return blocks
        # segmented fallback
        tokens = self.segment(text)
        for tok in tokens[:8]:
            r = self.dictionary.get(tok)
            if r:
                s = next((x.strip() for x in r.get("d", [])
                          if x.strip() and not is_meta_sense(x)), "")
                if s:
                    blocks.append((self.ipa_for_sense(s), tok + "  " + s))
        if blocks:
            return blocks
        return [("", "未收录 / not found")]

    def _sync_left_meta(self, hint=None, seconds=0.0):
        """The left status line shows ONLY '已收藏'; otherwise it is blank.

        A short transient hint (e.g. 先查词) is allowed for an invalid action,
        and expires on the timer. No counters, no ★, no scroll hint, no
        '未收藏' text - extra feedback lives on the right-side scrollbar.
        """
        w = self.current_word or self.last_word
        base = "已收藏" if (w and w in self.vocab) else ""
        if hint:
            self.left_meta = hint
            self.meta_hint_until = time.time() + seconds
        else:
            self.left_meta = base
            self.meta_hint_until = 0.0

    def show_translation(self, text):
        """Show a gloss. Nothing is auto-recorded: 收藏夹 is manual only."""
        text = text.strip()[:60]
        if not text:
            return
        now = time.time()
        # The UIA live monitor can re-emit the SAME word every couple of
        # seconds. Rebuilding everything would reset the scroll position and
        # (worse) hide an open hover popup. Just keep the strip alive.
        if self.visible and text == self.current_word:
            self.shown_at = now
            return
        # NOTE: do NOT hide the hover popup here. A background live-typing /
        # clipboard refresh may arrive while the pointer rests on a block;
        # hiding it would make the popup flicker away. WM_MOUSELEAVE, hide(),
        # show_notice() and the next mouse move keep it in sync.
        pinyin, en = self.lookup(text)
        self.current_word = text
        self.current_en = en
        self.current_py = pinyin
        self.last_word, self.last_en, self.last_py = text, en, pinyin
        self.en_color = FG
        self.left_word = text[:8]
        self.blocks = self.build_blocks(text)
        self.block_scroll = 0
        self._sync_left_meta()
        user32.InvalidateRect(self.hwnd, None, 1)
        self.place(self.STRIP_H)
        self.visible = True
        self.shown_at = now

    def show_notice(self, text):
        self.hide_tip()
        self.current_word = None
        self.current_en = ""
        self.current_py = ""
        self.en_color = FG_SUB
        self.left_word = "伴译"
        self.left_meta = ""
        self.meta_hint_until = 0.0
        # one wide notice block, split into sentences by comma/period
        parts = [p.strip() for p in re.split(r"[。；;]", text) if p.strip()]
        self.blocks = [("", p) for p in parts[:8]] or [("", text)]
        self.block_scroll = 0
        user32.InvalidateRect(self.hwnd, None, 1)
        self.place(self.STRIP_H)
        self.visible = True
        self.shown_at = time.time()

    def monitor_state_text(self):
        return ("剪贴板: " + ("开" if self.monitor_on else "关") +
                " · 打字实时: " + ("开" if self.live_on else "关") +
                " · Ctrl+Alt+Shift+S/U 切换")

    def hide(self):
        self.visible = False
        self.hide_tip()
        self.hover_btn = None
        user32.ShowWindow(self.hwnd, SW_HIDE)

    # -------------------------------------------------------------- clipboard
    def get_clipboard_text(self):
        if not user32.OpenClipboard(None):
            return ""
        try:
            h = user32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return ""
            p = kernel32.GlobalLock(h)
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()

    def set_clipboard_text(self, text):
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            data = text.encode("utf-16-le") + b"\x00\x00"
            h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, data, len(data))
            kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(CF_UNICODETEXT, h):
                return False
            return True
        finally:
            user32.CloseClipboard()

    def copy_selection(self):
        old = self.get_clipboard_text()
        user32.keybd_event(VK_CONTROL, 0, 0, None)
        user32.keybd_event(VK_C, 0, 0, None)
        user32.keybd_event(VK_C, 0, KEYEVENTF_KEYUP, None)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, None)
        time.sleep(0.15)
        text = self.get_clipboard_text()
        if old and old != text:
            self.set_clipboard_text(old)
        self.last_seq = user32.GetClipboardSequenceNumber()
        return text

    # --------------------------------------------------------------- handlers
    def _hotkey_translate(self):
        text = self.copy_selection()
        if text and text.strip():
            self.show_translation(text)
        else:
            self.show_notice("没有取到选中文字。先选中中文词，再按 Ctrl+Alt+Shift+T。")

    def _hotkey_toggle_monitor(self):
        self.monitor_on = not self.monitor_on
        self.last_seq = user32.GetClipboardSequenceNumber()
        self.show_notice("剪贴板监听已切换。" + self.monitor_state_text())

    def _hotkey_toggle_live(self):
        self.live_on = not self.live_on
        self._live_han_stream = ""
        self._live_last_hwnd = None
        self._live_last_word = ""
        self._hook_chars = []
        self.show_notice("打字实时翻译已" + ("开启" if self.live_on else "关闭") +
                         "。 · Ctrl+Alt+Shift+U 切换")

    def _hotkey_vocab(self):
        if not self.vocab_hwnd:
            self._ensure_vocab_window()
        else:
            self.refresh_vocab_list()
        user32.ShowWindow(self.vocab_hwnd, 5)
        user32.SetForegroundWindow(self.vocab_hwnd)

    def _hotkey_toggle_visible(self):
        if self.visible:
            self.hide()
        elif self.current_word:
            user32.ShowWindow(self.hwnd, SW_SHOW)
            self.visible = True
            self.shown_at = time.time()
        else:
            self.show_notice("浮窗已显示。Ctrl+Alt+Shift+V 可隐藏/显示。")

    def _hotkey_toggle_buttons(self):
        """Toggle ONLY the action buttons; the popup/translation stays visible."""
        self.buttons_visible = not self.buttons_visible
        self.hover_btn = None
        self._btn_pressed = None
        user32.InvalidateRect(self.hwnd, None, 1)

    def _hotkey_quit(self):
        user32.PostQuitMessage(0)

    def on_timer(self):
        # Pure, DPI-independent fallback: if the window that OWNS the popup
        # got hidden (favorites closed, strip minimized), retire the popup.
        # We deliberately do NOT compare GetCursorPos with GetWindowRect here:
        # this process is not DPI-aware, so those two use different coordinate
        # spaces on a scaled display and made the popup vanish on a 1px nudge.
        # Pointer-exit is handled reliably by WM_MOUSELEAVE instead.
        if self.tip_visible and self.tip_owner_hwnd and \
                not user32.IsWindowVisible(self.tip_owner_hwnd):
            self.hide_tip()
        if self.visible and time.time() - self.shown_at > 25:
            self.hide()
        if self.meta_hint_until and time.time() >= self.meta_hint_until:
            self._sync_left_meta()
            user32.InvalidateRect(self.hwnd, None, 1)
        if self.live_on:
            self.flush_hook_chars()   # commit Chinese chars captured by the hook
        if not self.monitor_on:
            return
        seq = user32.GetClipboardSequenceNumber()
        if seq == self.last_seq:
            return
        self.last_seq = seq
        text = self.get_clipboard_text()
        if text and len(text.strip()) <= 60 and HAN.search(text):
            self.show_translation(text)

    def show_help(self):
        """Usage guide shown by the ? button."""
        guide = (
            "伴译 · 使用指南\n"
            "\n"
            "【译词怎么来】\n"
            "打字 / 复制 / 选中中文 → 任务栏浮窗自动显示英文译词。\n"
            "译文按 2 列「块」排列，块内是英语拼读音标(IPA) + 释义；\n"
            "内容多时用鼠标滚轮翻页，右侧细条是滚动位置提示。\n"
            "鼠标悬停任意译文块或原文 → 弹出大字体浮窗，显示完整内容。\n"
            "窗体随任务栏高度 / DPI 自动缩放，小任务栏也不会裁切。\n"
            "译词全部来自本机离线词典，不联网、不替换输入法。\n"
            "\n"
            "【按钮】\n"
            "标记   收藏 / 取消收藏当前词（左侧只显示「已收藏」）\n"
            "复制   复制「原文 — 英文释义」到剪贴板\n"
            "收藏夹 清单式：一行一词，左原文、右多个译文小卡片，可缩放窗口\n"
            "?      显示本指南\n"
            "─      收起浮窗（Ctrl+Alt+Shift+V 唤回）\n"
            "×      真正退出程序（等同热键 Q）\n"
            "\n"
            "【热键：Ctrl+Alt+Shift + …】\n"
            "T 翻译选中   S 剪贴板开关   U 实时打字开关\n"
            "L 收藏夹     V 显隐浮窗     B 显隐按钮   Q 退出\n"
            "\n"
            "【数据】CC-CEDICT (CC BY-SA 4.0) + 离线英语音标表，\n"
            "收藏记录仅保存在本机 data/vocab.json。"
        )
        user32.MessageBoxW(self.hwnd, guide, "伴译 · 使用指南",
                           MB_OK | MB_ICONINFORMATION)

    def toggle_favorite(self):
        """Add / remove the current word in 收藏夹. Manual bookmarks only.

        No auto-collecting and no familiarity counters: a word enters the list
        only when the user clicks 标记, and clicking again removes it.
        """
        word = self.current_word or self.last_word
        if not word:
            self._sync_left_meta("先查词", 2.0)
            user32.InvalidateRect(self.hwnd, None, 1)
            self.log("BTN 标记 no-word")
            return
        now = time.time()
        if word in self.vocab:
            del self.vocab[word]
            added = False
        else:
            self.vocab[word] = {"en": self.current_en or self.last_en,
                                "p": self.current_py or self.last_py,
                                "last": now}
            added = True
        self.save_vocab()
        # Only feedback: "已收藏" appears / disappears on the left column.
        self._sync_left_meta()
        user32.InvalidateRect(self.hwnd, None, 1)
        self.shown_at = now          # don't auto-hide right after the click
        if self.vocab_hwnd:
            self.refresh_vocab_list()
        self.log("BTN 标记 word=%s added=%s" % (word, added))

    def copy_translation(self):
        if not self.current_en:
            return
        text = self.current_en
        if self.current_word:
            text = self.current_word + " — " + self.current_en.replace("\n", "; ")
        self.set_clipboard_text(text)
        self.last_seq = user32.GetClipboardSequenceNumber()
        self.show_notice("译文已复制到剪贴板。")

    def draw_left(self, hdc):
        """Parent-drawn left column: source word + '已收藏' (no pinyin).

        Painted here instead of in child STATIC controls because children
        repaint AFTER their parent and used to erase the top 2px highlight
        line across the whole left half of the strip.
        """
        L = self.L
        if not L:
            return
        x, right = L["left_x"], L["left_x"] + L["left_w"]
        h, pad = L["h"], L["pad"]
        split = pad + int(round((h - 2 * pad) * 0.56))
        gdi32.SetBkMode(hdc, 1)
        old_font = gdi32.SelectObject(hdc, self.font_title)
        try:
            r1 = wintypes.RECT(x, pad + 1, right, split)
            gdi32.SetTextColor(hdc, FG)
            user32.DrawTextW(hdc, self.left_word or "", -1, ctypes.byref(r1),
                             DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                             DT_END_ELLIPSIS | DT_NOPREFIX)
            r2 = wintypes.RECT(x, split, right, h - pad)
            gdi32.SelectObject(hdc, self.font_meta)
            gdi32.SetTextColor(hdc, FG_SUB)
            user32.DrawTextW(hdc, self.left_meta or "", -1, ctypes.byref(r2),
                             DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
        finally:
            gdi32.SelectObject(hdc, old_font)

    def draw_blocks(self, hdc):
        """Paint the gloss as a 2-column x 2-row grid of rounded 'blocks'.

        Each block shows the ENGLISH IPA pronunciation as a small leading tag
        and the English gloss after it. Extra blocks are reachable by wheel.
        """
        n = len(self.blocks)
        if n == 0:
            return
        gx, gy, gw, gh, gap, cw, ch, cols, rows_vis = self._grid_geometry()

        brush = gdi32.CreateSolidBrush(BLOCK_BG)
        border_pen = gdi32.CreatePen(PS_SOLID, 1, BLOCK_BORDER)
        gdi32.SetBkMode(hdc, 1)
        try:
            old_brush = gdi32.SelectObject(hdc, brush)
            old_pen = gdi32.SelectObject(hdc, border_pen)
            total_rows = (n + cols - 1) // cols
            max_scroll = max(0, total_rows - rows_vis)
            self.block_scroll = min(self.block_scroll, max_scroll)
            old_font = gdi32.SelectObject(hdc, self.font_body)
            for r in range(rows_vis):
                for c in range(cols):
                    idx = (self.block_scroll + r) * cols + c
                    if idx >= n:
                        continue
                    tag, sense = self.blocks[idx]
                    bx = gx + c * (cw + gap)
                    by = gy + r * (ch + gap)
                    # block body
                    gdi32.RoundRect(hdc, bx, by, bx + cw, by + ch, 6, 6)
                    # A block is only ~19px tall (taskbar height / 2 rows), so
                    # two stacked text lines would be clipped. Put the English
                    # IPA tag and the gloss on ONE line: small tag, sense after.
                    pad = max(2, int(round(5 * self.L["s"])))
                    tx, ty = bx + pad, by + 1
                    tw, th = cw - 2 * pad, ch - 2
                    sx = tx
                    if tag:
                        gdi32.SelectObject(hdc, self.font_ipa)
                        gdi32.SetTextColor(hdc, FG_META)
                        meas = wintypes.RECT(tx, ty, tx + tw, ty + th)
                        user32.DrawTextW(hdc, tag[:48], -1, ctypes.byref(meas),
                                         DT_LEFT | DT_SINGLELINE | DT_NOPREFIX | DT_CALCRECT)
                        tag_w = min(max(0, meas.right - tx), tw // 2)
                        tr = wintypes.RECT(tx, ty, tx + tag_w, ty + th)
                        user32.DrawTextW(hdc, tag[:48], -1, ctypes.byref(tr),
                                         DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                                         DT_END_ELLIPSIS | DT_NOPREFIX)
                        sx = tx + tag_w + 5
                    # sense text (single line, ellipsis when too long)
                    gdi32.SelectObject(hdc, self.font_body)
                    gdi32.SetTextColor(hdc, self.en_color if self.current_word else FG_SUB)
                    sr = wintypes.RECT(sx, ty, bx + cw - pad, ty + th)
                    user32.DrawTextW(hdc, sense[:160], -1, ctypes.byref(sr),
                                     DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                                     DT_END_ELLIPSIS | DT_NOPREFIX)
            # Mini scroll indicator at the right edge of the gloss grid: a
            # track + proportional thumb advertises hidden rows / wheel scroll.
            if max_scroll > 0:
                sbx, sbw = gx + gw + 2, 5
                track = gdi32.CreateSolidBrush(BLOCK_BORDER)
                thumb = gdi32.CreateSolidBrush(FG_META)
                try:
                    trk = wintypes.RECT(sbx, gy, sbx + sbw, gy + gh)
                    user32.FillRect(hdc, ctypes.byref(trk), track)
                    thumb_h = max(10, gh * rows_vis // total_rows)
                    free = gh - thumb_h
                    ty = gy + (free * self.block_scroll // max_scroll)
                    sbr = wintypes.RECT(sbx, ty, sbx + sbw, ty + thumb_h)
                    user32.FillRect(hdc, ctypes.byref(sbr), thumb)
                finally:
                    gdi32.DeleteObject(track)
                    gdi32.DeleteObject(thumb)
            gdi32.SelectObject(hdc, old_font)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SelectObject(hdc, old_pen)
        finally:
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(border_pen)

    def draw_item(self, di):
        if di.CtlType != ODT_BUTTON:
            return
        hot = bool(di.itemState & (ODS_HOTLIGHT | ODS_SELECTED))
        brush = gdi32.CreateSolidBrush(BTN_HOT if hot else BTN)
        pen = gdi32.CreatePen(PS_SOLID, 1, BORDER)
        old_brush = gdi32.SelectObject(di.hDC, brush)
        old_pen = gdi32.SelectObject(di.hDC, pen)
        gdi32.RoundRect(di.hDC, di.rcItem.left, di.rcItem.top,
                        di.rcItem.right, di.rcItem.bottom, 4, 4)
        gdi32.SelectObject(di.hDC, old_brush)
        gdi32.SelectObject(di.hDC, old_pen)
        gdi32.DeleteObject(brush)
        gdi32.DeleteObject(pen)
        gdi32.SetBkMode(di.hDC, 1)
        gdi32.SetTextColor(di.hDC, FG_SUB if not hot else FG)
        old_font = gdi32.SelectObject(di.hDC, self.btn_font)
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(di.hwndItem, buf, 256)
        user32.DrawTextW(di.hDC, buf, -1, ctypes.byref(di.rcItem),
                        DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
        gdi32.SelectObject(di.hDC, old_font)

    # ----------------------------------------------------------- action buttons
    @staticmethod
    def hit_button(rects, x, y):
        for i, (x0, y0, x1, y1, _label, _cid) in enumerate(rects):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def _hit_button(self, x, y):
        if not self.buttons_visible:
            return None
        return self.hit_button(self.btn_rects, x, y)

    def _run_button(self, i):
        cid = self.btn_rects[i][5]
        self.log("BTN click idx=%d cid=%d" % (i, cid))
        if cid == 101:
            self.toggle_favorite()
        elif cid == 102:
            self.copy_translation()
        elif cid == 103:
            self._hotkey_vocab()
        elif cid == 104:
            self._hotkey_quit()      # × = quit the program
        elif cid == 105:
            self.hide()              # ─ = hide the strip, Ctrl+Alt+Shift+V restores it
        elif cid == 106:
            self.show_help()         # ? = usage guide

    def _run_vocab_button(self, i):
        cid = self.vbtn_rects[i][5]
        if cid == 301:
            self.hide_tip()
            user32.ShowWindow(self.vocab_hwnd, SW_HIDE)
        elif cid == 302:
            if user32.MessageBoxW(self.vocab_hwnd, "清空全部收藏？", "确认",
                                  MB_YESNO | MB_ICONQUESTION) == IDYES:
                self.vocab = {}
                self.save_vocab()
                self.refresh_vocab_list()

    def paint_buttons(self, hdc, rects, hover):
        """Shared low-contrast painter; clicks are hit-tested in the WndProcs."""
        brush = gdi32.CreateSolidBrush(BTN)
        hot_brush = gdi32.CreateSolidBrush(BTN_HOT)
        pen = gdi32.CreatePen(PS_SOLID, 1, BORDER)
        try:
            old_brush = gdi32.SelectObject(hdc, brush)
            old_pen = gdi32.SelectObject(hdc, pen)
            old_font = gdi32.SelectObject(hdc, self.btn_font)
            gdi32.SetBkMode(hdc, 1)
            for i, (x0, y0, x1, y1, label, _cid) in enumerate(rects):
                hot = (i == hover)
                prev_b = gdi32.SelectObject(hdc, hot_brush if hot else brush)
                gdi32.RoundRect(hdc, x0, y0, x1, y1, 4, 4)
                if label is None:
                    # Windows-style minimize glyph: a short horizontal bar.
                    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
                    bar = wintypes.RECT(cx - 6, cy - 1, cx + 6, cy + 1)
                    bar_brush = gdi32.CreateSolidBrush(FG if hot else FG_SUB)
                    user32.FillRect(hdc, ctypes.byref(bar), bar_brush)
                    gdi32.DeleteObject(bar_brush)
                else:
                    gdi32.SetTextColor(hdc, FG if hot else FG_SUB)
                    r = wintypes.RECT(x0, y0, x1, y1)
                    user32.DrawTextW(hdc, label, -1, ctypes.byref(r),
                                     DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
                gdi32.SelectObject(hdc, prev_b)
            gdi32.SelectObject(hdc, old_font)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SelectObject(hdc, old_pen)
        finally:
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(hot_brush)
            gdi32.DeleteObject(pen)

    def draw_buttons(self, hdc):
        if not self.buttons_visible:
            return
        # Button labels stay fixed. Favorite state is shown ONLY as the
        # "已收藏" text in the left column - no extra labels anywhere else.
        self.paint_buttons(hdc, self.btn_rects, self.hover_btn)

    def draw_vocab_cards(self, hdc):
        """收藏夹 as a CLEAR LIST: one word per row.

        A row is one big rounded card: the source word in a large bold face on
        the left, then up to four SMALL cards on the right - one English gloss
        per small card, tagged with its English IPA - exactly the same visual
        language as the taskbar strip. Every coordinate comes from
        _vocab_geometry(), so resizing the window re-flows everything.
        """
        G = self._vocab_geometry(self.vocab_hwnd)
        cards = self.vocab_cards
        if not cards:
            return
        gx, gy, gw, gh = G["gx"], G["gy"], G["gw"], G["gh"]
        row_h, gap, word_w = G["row_h"], G["gap"], G["word_w"]
        rows_vis = G["rows_vis"]
        total_rows = len(cards)
        max_scroll = max(0, total_rows - rows_vis)
        self.vocab_scroll = min(self.vocab_scroll, max_scroll)

        big = gdi32.CreateSolidBrush(BLOCK_BG)
        small = gdi32.CreateSolidBrush(BLOCK_BG)
        pen = gdi32.CreatePen(PS_SOLID, 1, BLOCK_BORDER)
        gdi32.SetBkMode(hdc, 1)
        try:
            ob = gdi32.SelectObject(hdc, big)
            op = gdi32.SelectObject(hdc, pen)
            for r in range(rows_vis):
                idx = self.vocab_scroll + r
                if idx >= total_rows:
                    break
                word, senses = cards[idx]
                by = gy + r * (row_h + gap)
                gdi32.SelectObject(hdc, big)
                gdi32.RoundRect(hdc, gx, by, gx + gw, by + row_h, 8, 8)
                # LEFT: source word, large + bold, vertically centred.
                gdi32.SelectObject(hdc, self.font_fav_word)
                gdi32.SetTextColor(hdc, FG)
                wr = wintypes.RECT(gx + 10, by + 6, gx + word_w - 4, by + row_h - 6)
                user32.DrawTextW(hdc, word, -1, ctypes.byref(wr),
                                 DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                                 DT_END_ELLIPSIS | DT_NOPREFIX)
                # RIGHT: 2x2 small cards, one English gloss per card.
                g2x = gx + word_w + 10
                g2w = max(40, gx + gw - g2x - G["pad"])
                gap2 = 6
                cw2 = (g2w - gap2) // 2
                shown = senses[:4]
                # 1-2 senses: one tall row fills the big card; 3-4: 2x2.
                small_rows = 1 if len(shown) <= 2 else 2
                ch2 = max(20, (row_h - 16 - gap2 * (small_rows - 1)) // small_rows)
                overflow = max(0, len(senses) - 4)
                for k, (tag, sense) in enumerate(shown):
                    if k == 3 and overflow:
                        tag, sense = "", "…另有 %d 个义项 · 悬停查看" % overflow
                    rr, cc = divmod(k, 2)
                    bx = g2x + cc * (cw2 + gap2)
                    by2 = by + 8 + rr * (ch2 + gap2)
                    gdi32.SelectObject(hdc, small)
                    gdi32.RoundRect(hdc, bx, by2, bx + cw2, by2 + ch2, 6, 6)
                    pad2 = max(4, int(round(6 * G["s"])))
                    tx, right = bx + pad2, bx + cw2 - pad2
                    sx = tx
                    if tag:
                        gdi32.SelectObject(hdc, self.font_fav_ipa)
                        gdi32.SetTextColor(hdc, FG_META)
                        mr = wintypes.RECT(tx, by2 + 1, right, by2 + ch2 - 1)
                        user32.DrawTextW(hdc, tag[:40], -1, ctypes.byref(mr),
                                         DT_LEFT | DT_SINGLELINE |
                                         DT_NOPREFIX | DT_CALCRECT)
                        tag_w = min(max(0, mr.right - tx), (right - tx) // 2)
                        tr = wintypes.RECT(tx, by2 + 1, tx + tag_w, by2 + ch2 - 1)
                        user32.DrawTextW(hdc, tag[:40], -1, ctypes.byref(tr),
                                         DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                                         DT_END_ELLIPSIS | DT_NOPREFIX)
                        sx = tx + tag_w + 5
                    gdi32.SelectObject(hdc, self.font_fav_en)
                    gdi32.SetTextColor(hdc, FG_SUB)
                    sr = wintypes.RECT(sx, by2 + 1, right, by2 + ch2 - 1)
                    user32.DrawTextW(hdc, sense[:200], -1, ctypes.byref(sr),
                                     DT_LEFT | DT_VCENTER | DT_SINGLELINE |
                                     DT_END_ELLIPSIS | DT_NOPREFIX)
            # scroll indicator on the right edge of the list
            if max_scroll > 0:
                sbx, sbw = gx + gw + 2, G["sbw"]
                track = gdi32.CreateSolidBrush(BLOCK_BORDER)
                thumb = gdi32.CreateSolidBrush(FG_META)
                try:
                    trk = wintypes.RECT(sbx, gy, sbx + sbw, gy + gh)
                    user32.FillRect(hdc, ctypes.byref(trk), track)
                    thumb_h = max(14, gh * rows_vis // total_rows)
                    free = gh - thumb_h
                    ty = gy + (free * self.vocab_scroll // max_scroll)
                    sbr = wintypes.RECT(sbx, ty, sbx + sbw, ty + thumb_h)
                    user32.FillRect(hdc, ctypes.byref(sbr), thumb)
                finally:
                    gdi32.DeleteObject(track)
                    gdi32.DeleteObject(thumb)
            # bottom note (self-drawn: no child STATIC to clip on resize)
            gdi32.SelectObject(hdc, self.font_meta)
            gdi32.SetTextColor(hdc, FG_META)
            nr = wintypes.RECT(*G["note"])
            user32.DrawTextW(hdc, "CC-CEDICT (CC BY-SA 4.0) · 数据仅保存在本机",
                             -1, ctypes.byref(nr),
                             DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
            gdi32.SelectObject(hdc, ob)
            gdi32.SelectObject(hdc, op)
        finally:
            gdi32.DeleteObject(big)
            gdi32.DeleteObject(small)
            gdi32.DeleteObject(pen)

    def draw_vocab_buttons(self, hdc):
        self.paint_buttons(hdc, self.vbtn_rects, self.vocab_hover_btn)

    # -------------------------------------------------------------- window procs
    def _main_wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_CTLCOLORSTATIC:
                # Only the vertical divider / hidden EDIT are child controls
                # now; the left column is painted by this parent window.
                color = FG_SUB
                gdi32.SetBkMode(wintypes.HDC(wparam), 1)
                gdi32.SetBkColor(wintypes.HDC(wparam), BG)
                gdi32.SetTextColor(wintypes.HDC(wparam), color)
                return int(ctypes.cast(self.hbr_bg, ctypes.c_void_p).value)
            if msg == WM_CTLCOLOREDIT:
                gdi32.SetBkMode(wintypes.HDC(wparam), 1)
                gdi32.SetBkColor(wintypes.HDC(wparam), BG)
                gdi32.SetTextColor(wintypes.HDC(wparam), self.en_color)
                return int(ctypes.cast(self.hbr_bg, ctypes.c_void_p).value)
            if msg == WM_ERASEBKGND:
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                user32.FillRect(wintypes.HDC(wparam), ctypes.byref(rect), self.hbr_bg)
                return 1
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                old = gdi32.SelectObject(hdc, self.hbr_bg)
                user32.FillRect(hdc, ctypes.byref(rect), self.hbr_bg)
                gdi32.SelectObject(hdc, old)
                # Win11 taskbar has a 2px highlight along its top edge; an
                # exactly-overlapping popup covers it and leaves a visible
                # break. Repaint those rows so the line stays continuous.
                b1 = gdi32.CreateSolidBrush(TOP_LINE_1 if TOP_LINE_1 is not None else BG)
                b2 = gdi32.CreateSolidBrush(TOP_LINE_2 if TOP_LINE_2 is not None else BG)
                r1 = wintypes.RECT(0, 0, rect.right, 1)
                r2 = wintypes.RECT(0, 1, rect.right, 2)
                user32.FillRect(hdc, ctypes.byref(r1), b1)
                user32.FillRect(hdc, ctypes.byref(r2), b2)
                gdi32.DeleteObject(b1)
                gdi32.DeleteObject(b2)
                # All text is parent-drawn AFTER the highlight rows, so the
                # 2px line now stays continuous from x=0 all the way right.
                self.draw_left(hdc)
                self.draw_blocks(hdc)
                self.draw_buttons(hdc)
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_NCCALCSIZE:
                return 0
            if msg == WM_NCPAINT:
                return 0
            if msg == WM_SETCURSOR:
                # Frameless WS_POPUP: explicitly force the arrow and return 1,
                # otherwise DefWindowProc substitutes the system "working /
                # spinning" cursor while the pointer is over the popup.
                user32.SetCursor(self.hcur_arrow)
                return 1
            if msg == WM_NCHITTEST:
                return HTCLIENT
            if msg == WM_MOUSEMOVE:
                x, y = mouse_xy(lparam)
                i = self._hit_button(x, y)
                if i != self.hover_btn:
                    self.hover_btn = i
                    user32.InvalidateRect(hwnd, None, 0)  # WM_PAINT fills bg itself
                # Hover a truncated block / the source column -> show the FULL
                # text in a larger floating window (no ellipsis anywhere).
                if i is None:
                    hit = self._block_at(x, y)
                    if hit:
                        idx, brect = hit
                        tag, sense = self.blocks[idx]
                        self.show_tip(
                            self._client_rect_to_screen(hwnd, brect),
                            self.current_word or self.left_word or "完整内容",
                            ([tag] if tag else []) + [sense])
                    else:
                        L = self.L
                        if (L and L["left_x"] <= x <= L["left_x"] + L["left_w"]
                                and (self.current_word or self.last_word)):
                            lr = (L["left_x"], 0,
                                  L["left_x"] + L["left_w"], L["h"])
                            full = self.current_en or self.last_en or ""
                            self.show_tip(self._client_rect_to_screen(hwnd, lr),
                                          self.current_word or self.last_word,
                                          [full.replace("\n", "; ")] if full else [""])
                        else:
                            # A tiny nudge can land in the gap BETWEEN blocks;
                            # don't drop an open popup for that. on_timer()
                            # hides it once the pointer really leaves.
                            gx, gy, gw, gh, *_ = self._grid_geometry()
                            in_grid = gx <= x <= gx + gw and gy <= y <= gy + gh
                            in_left = (L and L["left_x"] <= x <=
                                       L["left_x"] + L["left_w"])
                            if not (self.tip_visible and (in_grid or in_left)):
                                self.hide_tip()
                else:
                    self.hide_tip()
                self._track_mouse(hwnd)
                return 0
            if msg == WM_MOUSELEAVE:
                # Windows sends LEAVE only when the pointer truly exits the
                # window, so this is the reliable place to retire the popup.
                self.hide_tip()
                if self.hover_btn is not None:
                    self.hover_btn = None
                    user32.InvalidateRect(hwnd, None, 0)
                return 0
            if msg == WM_SIZE:
                v = int(lparam)
                self.relayout(v & 0xFFFF, (v >> 16) & 0xFFFF)
                user32.InvalidateRect(hwnd, None, 1)
                return 0
            if msg == WM_LBUTTONDOWN:
                x, y = mouse_xy(lparam)
                self._btn_pressed = self._hit_button(x, y)
                return 0
            if msg == WM_LBUTTONUP:
                x, y = mouse_xy(lparam)
                i = self._hit_button(x, y)
                self.log("BTN up x=%d y=%d idx=%s" % (x, y, i))
                # A WS_EX_NOACTIVATE popup sometimes receives only the UP
                # message on the first click; accept a bare UP as well, but
                # still reject a drag that started on a different button.
                if i is not None and (self._btn_pressed is None
                                      or i == self._btn_pressed):
                    self._run_button(i)
                self._btn_pressed = None
                return 0
            if msg == WM_DRAWITEM:
                self.draw_item(DRAWITEMSTRUCT.from_address(lparam))
                return 0
            if msg == WM_COMMAND:
                cid = int(wparam) & 0xFFFF
                if cid == 101:
                    self.toggle_favorite()
                elif cid == 102:
                    self.copy_translation()
                elif cid == 103:
                    self._hotkey_vocab()
                elif cid == 104:
                    self._hotkey_quit()
                elif cid == 105:
                    self.hide()
                elif cid == 106:
                    self.show_help()
                return 0
            if msg == WM_HOTKEY:
                hid = int(wparam)
                for h, _, fn in self._hotkeys:
                    if h == hid:
                        fn()
                        break
                return 0
            if msg == WM_APP_TYPED:
                while not self.typed_queue.empty():
                    word = self.typed_queue.get_nowait()
                    if word:
                        self.show_translation(word)
                return 0
            if msg == WM_TIMER:
                self.on_timer()
                return 0
            if msg == WM_DESTROY:
                self._live_stop.set()
                self.uninstall_key_hook()
                self.uninstall_mouse_hook()
                for hid, _, _ in self._hotkeys:
                    user32.UnregisterHotKey(hwnd, hid)
                user32.KillTimer(hwnd, 1)
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            self.log(traceback.format_exc())
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _vocab_wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_CTLCOLORSTATIC:
                gdi32.SetBkMode(wintypes.HDC(wparam), 1)
                gdi32.SetBkColor(wintypes.HDC(wparam), BG)
                gdi32.SetTextColor(wintypes.HDC(wparam), FG_SUB)
                return int(ctypes.cast(self.hbr_bg, ctypes.c_void_p).value)
            if msg == WM_ERASEBKGND:
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                user32.FillRect(wintypes.HDC(wparam), ctypes.byref(rect), self.hbr_bg)
                return 1
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                user32.FillRect(hdc, ctypes.byref(rect), self.hbr_bg)
                self.draw_vocab_cards(hdc)
                self.draw_vocab_buttons(hdc)
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_SIZE:
                # Re-flow the whole list whenever the user resizes the window.
                self._vocab_geometry(hwnd)
                user32.InvalidateRect(hwnd, None, 1)
                return 0
            if msg == WM_MOUSEWHEEL:
                # Unlike the no-activate strip, the favorites window is a
                # normal foreground window, so it receives WM_MOUSEWHEEL
                # directly - no low-level mouse hook needed here.
                delta = ctypes.c_short((int(wparam) >> 16) & 0xFFFF).value
                step = -1 if delta > 0 else 1
                G = self._vocab_geometry(hwnd)
                total_rows = len(self.vocab_cards)
                max_scroll = max(0, total_rows - G["rows_vis"])
                new = max(0, min(max_scroll, self.vocab_scroll + step))
                if new != self.vocab_scroll:
                    self.vocab_scroll = new
                    user32.InvalidateRect(hwnd, None, 1)
                return 0
            if msg == WM_SETCURSOR:
                # Keep the arrow inside the client area; let DefWindowProc
                # handle title bar / borders (resize, close) as usual.
                if (int(lparam) & 0xFFFF) == HTCLIENT:
                    user32.SetCursor(self.hcur_arrow)
                    return 1
                return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))
            if msg == WM_MOUSEMOVE:
                x, y = mouse_xy(lparam)
                # The tooltip is click-through but sits ON TOP of this window.
                # While the pointer is inside it, keep the current popup instead
                # of re-triggering it for whatever row happens to be beneath.
                p = wintypes.POINT(x, y)
                user32.ClientToScreen(hwnd, ctypes.byref(p))
                tr = self.tip_screen_rect
                if self.tip_visible and tr and tr[0] <= p.x <= tr[2] and \
                        tr[1] <= p.y <= tr[3]:
                    self._track_mouse(hwnd)
                    return 0
                i = self.hit_button(self.vbtn_rects, x, y)
                if i != self.vocab_hover_btn:
                    self.vocab_hover_btn = i
                    user32.InvalidateRect(hwnd, None, 0)
                if i is None:
                    G = self._vocab_geometry(hwnd)
                    hit = self._vocab_item_at(x, y, G)
                    if hit:
                        kind, row, k, rect = hit
                        word, senses = self.vocab_cards[row]
                        if kind == "sense":
                            tag, sense = senses[k]
                            lines = ([tag] if tag else []) + [sense]
                        else:
                            lines = [(tg + "  " if tg else "") + sn
                                     for tg, sn in senses] or [""]
                        self.show_tip(self._client_rect_to_screen(hwnd, rect),
                                      word, lines, owner=hwnd)
                    else:
                        # Pointer still inside the list but between cards:
                        # keep the popup, on_timer() will retire it on exit.
                        if not (self.tip_visible and
                                G["gx"] <= x <= G["gx"] + G["gw"] and
                                G["gy"] <= y <= G["gy"] + G["gh"]):
                            self.hide_tip()
                else:
                    self.hide_tip()
                self._track_mouse(hwnd)
                return 0
            if msg == WM_MOUSELEAVE:
                self.hide_tip()
                if self.vocab_hover_btn is not None:
                    self.vocab_hover_btn = None
                    user32.InvalidateRect(hwnd, None, 0)
                return 0
            if msg == WM_LBUTTONDOWN:
                x, y = mouse_xy(lparam)
                self._vbtn_pressed = self.hit_button(self.vbtn_rects, x, y)
                return 0
            if msg == WM_LBUTTONUP:
                x, y = mouse_xy(lparam)
                i = self.hit_button(self.vbtn_rects, x, y)
                if i is not None and i == self._vbtn_pressed:
                    self._run_vocab_button(i)
                self._vbtn_pressed = None
                return 0
            if msg == WM_DRAWITEM:
                self.draw_item(DRAWITEMSTRUCT.from_address(lparam))
                return 0
            if msg == WM_COMMAND:
                cid = int(wparam) & 0xFFFF
                if cid == 301:
                    self.hide_tip()
                    user32.ShowWindow(hwnd, SW_HIDE)
                elif cid == 302:
                    if user32.MessageBoxW(hwnd, "清空全部收藏？", "确认",
                                          MB_YESNO | MB_ICONQUESTION) == IDYES:
                        self.vocab = {}
                        self.save_vocab()
                        self.refresh_vocab_list()
                return 0
            if msg == WM_CLOSE:
                self.hide_tip()
                user32.ShowWindow(hwnd, SW_HIDE)
                return 0
        except Exception:
            self.log(traceback.format_exc())
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def run(self):
        self.install_key_hook()
        self.install_mouse_hook()
        user32.SetTimer(self.hwnd, 1, 100, None)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    app = Companion()
    app.show_notice("已启动。打字/复制/选中即显示译词，点【标记】才加入收藏夹。热键统一为 Ctrl+Alt+Shift+：B 显隐操作按钮，V 显隐整个浮窗，U 实时打字，L 收藏夹，T 翻译选中，Q 退出。─ 收起浮窗，× 退出程序。滚轮可翻看更多译义。")
    app.run()
