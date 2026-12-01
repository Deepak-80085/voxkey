"""Find an app's window and bring it to the front (measured 15/15 in the slice 1.0 spike)."""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from pathlib import Path

# app name (lower case) -> (exe name, title word). WhatsApp runs as a Chrome app window, so it is found by its exact title.
POLL_S = 0.05  # how often to look for the window...
SLOW_POLL_S = 0.25  # ...and after the first second
WINDOWS = {
    "slack": ("slack.exe", None),
    "t3 code": ("t3 code (nightly).exe", None),
    "claude": ("claude.exe", None),
    "chatgpt": ("chatgpt.exe", None),
    "whatsapp": (None, "WhatsApp"),
    "terminal": ("windowsterminal.exe", None),
    "chrome": ("chrome.exe", None),
}
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_powrprof = ctypes.windll.powrprof
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.IsWindowVisible.argtypes = (wintypes.HWND,)
_user32.IsIconic.argtypes = (wintypes.HWND,)
_user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
_user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
_user32.BringWindowToTop.argtypes = (wintypes.HWND,)
_user32.SwitchToThisWindow.argtypes = (wintypes.HWND, wintypes.BOOL)
_user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
_user32.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD

def title_matches(word: str, title: str) -> bool:
    """The window is the app itself: its title is just the word, maybe with an unread count ("(3) WhatsApp") or
    "Web" ("WhatsApp Web", the title of its Chrome app window, measured). A browser tab adds " - Google Chrome"
    and never matches. WhatsApp's window is a Chrome app window, so its exe
    cannot tell it from a Chrome tab."""
    return re.fullmatch(rf"(\(\d+\) )?{re.escape(word)}( Web)?", title) is not None


def workspace_of(title: str) -> str:
    """Slack's window title is "<channel> - <Workspace> - [<n> new items - ]Slack" (measured); "" if it is not."""
    parts = title.split(" - ")
    return parts[1] if len(parts) >= 3 and parts[-1] == "Slack" else ""


def window_title(hwnd: int) -> str:
    title = ctypes.create_unicode_buffer(300)
    _user32.GetWindowTextW(hwnd, title, 300)
    return title.value


SEARCH_FOR = "search for: "


def results_shown(names, query: str) -> bool | None:
    """Slack's search box lists matches, then a "Search for: <query>" row (measured, real Slack 2026-12).
    True = a match is listed; False = only that row, nothing found; None = the list is not for this query yet
    (right after typing it still shows the previous list)."""
    names = [n.casefold().strip() for n in names]
    mine = SEARCH_FOR + query.strip().casefold()
    return None if mine not in names else any(n != mine for n in names)


NO_CHATS = "No chats, contacts or messages found"  # WhatsApp's own text when a search finds nothing (measured 2026-12)


SECTIONS = ("Chats", "Contacts", "Messages", "Groups in common")  # heading rows between WhatsApp's search results


def chat_found(names, query: str) -> int | None:
    """WhatsApp search, from the result rows in order (headings included): 0 = nothing found; n = how many
    distinct chats/contacts hold every word of the query, when the first chat row does. Only rows under a "Chats" or
    "Contacts" heading count: "Messages" and "Groups in common" rows are not chats. None = the list is not this
    query's yet (right after typing it still shows the old list, which has no such heading)."""
    if NO_CHATS in names:
        return 0
    words, section, rows = query.casefold().split(), None, []
    for n in names:
        if n in SECTIONS:
            section = n
        elif section in ("Chats", "Contacts"):
            rows.append(n.casefold())
    if not rows or not all(w in rows[0] for w in words):
        return None
    return len({r for r in rows if all(w in r for w in words)})


_WHEN = re.compile(r"\s(?:\d{1,2}:\d{2}(?:\s?[ap]m)?|yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday"
                   r"|sunday|\d{1,2}/\d{1,2}/\d{2,4})(?:\s|$)", re.I)


def _flat(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())  # "Sudo Sapient" = "sudosapient"


def chat_choice(names, query: str):
    """chat_found plus which row to open. None / 0 as chat_found; else (n, row, top). A chat row reads
    "<name> <when> <preview>". One chat whose name equals the query (spaces, punctuation ignored) wins even when it is
    not the top row; else the one row holding every word; else row is None (several: leave the list).
    top = that row is the first chat row, so Enter opens it."""
    n = chat_found(names, query)
    if not n:
        return n
    section, rows = None, []
    for r in names:
        if r in SECTIONS:
            section = r
        elif section in ("Chats", "Contacts"):
            rows.append(r)
    name_of = lambda r: _flat(_WHEN.split(r + " ", 1)[0])
    exact = [r for r in rows if name_of(r) == _flat(query)]
    if len(exact) == 1:
        return 1, exact[0], exact[0] == rows[0]
    return (n, rows[0], True) if n == 1 else (n, None, False)

_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _thread_of(hwnd) -> int:
    return _user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0


def _exe_name(hwnd) -> str:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process = _kernel32.OpenProcess(0x1000, False, pid.value)
    if not process:
        return ""
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(path))
        if _kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
            return Path(path.value).name.casefold()
    finally:
        _kernel32.CloseHandle(process)
    return ""


def list_windows(exe: str | None, title_word: str | None = None, limit: int | None = None) -> list[int]:
    """Visible, titled top-level windows of that exe (or with that word in the title), up to `limit`."""
    found: list[int] = []

    def visit(hwnd, _):
        if not _user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(hwnd, title, 256)
        if not title.value:
            return True
        if (exe and _exe_name(hwnd) == exe) or (title_word and title_matches(title_word, title.value)):
            found.append(int(hwnd))
            return limit is None or len(found) < limit
        return True

    _user32.EnumWindows(_ENUM(visit), 0)
    return found


def _area(hwnd: int) -> int:
    rect = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (rect.right - rect.left) * (rect.bottom - rect.top)


def find_window(exe: str | None, title_word: str | None = None, area=_area) -> int | None:
    """The app's largest window: its main window, not a side window such as a Slack huddle."""
    found = list_windows(exe, title_word)
    return max(found, key=area) if found else None


def has_window(name: str) -> bool:
    exe, word = WINDOWS.get(name.casefold(), (f"{name.casefold()}.exe", None))
    return find_window(exe, word) is not None


def close_app(name: str) -> int:
    """Ask each of the app's windows to close, as its X button does (WM_CLOSE). How many windows were asked."""
    exe, word = WINDOWS.get(name.casefold(), (f"{name.casefold()}.exe", None))
    windows = list_windows(exe, word)
    for hwnd in windows:
        _user32.PostMessageW(hwnd, 0x10, 0, 0)
    return len(windows)


def sleep_pc() -> bool:
    """Suspend (sleep) the PC now: SetSuspendState(bHibernate=False, bForce=False, bWakeupEventsDisabled=False)."""
    return bool(_powrprof.SetSuspendState(False, False, False))


def _poll(started: float, now: float) -> float:
    return POLL_S if now - started < 1.0 else SLOW_POLL_S


def bring_to_front(hwnd: int, timeout: float = 1.5) -> bool:
    """Attach to the foreground and target threads, raise the window, poll until it is in front."""
    deadline = time.monotonic() + timeout
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    me = _kernel32.GetCurrentThreadId()
    while True:
        threads = {_thread_of(_user32.GetForegroundWindow()), _thread_of(hwnd)} - {0, me}
        for thread in threads:
            _user32.AttachThreadInput(me, thread, True)
        try:
            _user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY
            _user32.SetForegroundWindow(hwnd)
            _user32.BringWindowToTop(hwnd)
            _user32.SwitchToThisWindow(hwnd, True)
        finally:
            for thread in threads:
                _user32.AttachThreadInput(me, thread, False)
        time.sleep(0.03)
        if (_user32.GetForegroundWindow() or 0) == hwnd:
            return True
        if time.monotonic() >= deadline:
            return False


def is_foreground(hwnd: int) -> bool:
    """True only when the window in front right now is exactly that window."""
    return bool(hwnd) and (_user32.GetForegroundWindow() or 0) == hwnd


def focus_app(name: str, find=find_window, bring=bring_to_front, timeout: float = 10.0,
              sleep=time.sleep, clock=time.monotonic) -> int | None:
    """Wait up to `timeout` s for the app's window, then bring it to the front. Its handle only when it is."""
    exe, word = WINDOWS.get(name.casefold(), (f"{name.casefold()}.exe", None))
    started = clock()
    deadline = started + timeout
    while True:
        hwnd = find(exe, word)
        if hwnd:
            return hwnd if bring(hwnd) else None
        if clock() >= deadline:
            return None
        sleep(_poll(started, clock()))


def focus_new(name: str, start, find=list_windows, bring=bring_to_front, timeout: float = 10.0,
              sleep=time.sleep, clock=time.monotonic) -> int | None:
    """Run start(), then bring to the front the app window that was not there before. Its handle only when it is.
    For apps that run all windows in one process (Windows Terminal), so the new one is told apart by handle."""
    exe, word = WINDOWS.get(name.casefold(), (f"{name.casefold()}.exe", None))
    before = set(find(exe, word))
    start()
    started = clock()
    deadline = started + timeout
    while True:
        new = [h for h in find(exe, word) if h not in before]
        if new:
            return new[0] if bring(new[0]) else None
        if clock() >= deadline:
            return None
        sleep(_poll(started, clock()))


EDIT_TYPES = (50004, 50003)  # UIA Edit, ComboBox
_LIST_ITEM = 50007


def looks_like_search(control_type: int, name: str, help_text: str, description: str, aria: str) -> bool:
    """A one-line edit/combo box labelled "search". Measured 2026-11-24 (UI Automation, nothing typed):
    Slack = combo box "Query", description "Search across people, channels…"; T3 Code = combo box
    "Search commands, projects, and threads..."; WhatsApp = edit "Search or start a new chat".
    Their message boxes ("Message", "Type a message to …") are multi-line and never say "search".
    WhatsApp's Chrome window also has a read-only "Address and search bar"; read-only never matches."""
    return (control_type in EDIT_TYPES and "multiline=true" not in aria and "readonly=true" not in aria
            and "search" in f"{name} {help_text} {description}".casefold())


class UiaSearchBox:
    """Reads the focused element of one window through Windows UI Automation (same approach as edit learning).
    Create it on the thread that uses it."""

    def __init__(self):
        import comtypes
        from edit_learning import _WindowsEditReader

        comtypes.CoInitialize()
        reader = _WindowsEditReader()
        self.u, self.automation = reader.u, reader.automation

    def _focused_input(self, hwnd: int):
        """The text box with keyboard focus inside exactly this window, or None."""
        u, a = self.u, self.automation
        root = a.ElementFromHandle(hwnd)
        element = root.FindFirst(u.TreeScope_Descendants,
                                 a.CreatePropertyCondition(u.UIA_HasKeyboardFocusPropertyId, True))
        if element and element.CurrentControlType == _LIST_ITEM:
            # T3 Code: focus shows on the highlighted result; the box is the edit in the same dialog.
            walker, dialog = a.RawViewWalker, element
            for _ in range(12):
                dialog = walker.GetParentElement(dialog)
                if not dialog or dialog.GetCurrentPropertyValue(u.UIA_AriaRolePropertyId) == "dialog":
                    break
            if not dialog:
                return None
            boxes = a.CreateOrCondition(
                a.CreatePropertyCondition(u.UIA_ControlTypePropertyId, EDIT_TYPES[0]),
                a.CreatePropertyCondition(u.UIA_ControlTypePropertyId, EDIT_TYPES[1]))
            element = dialog.FindFirst(u.TreeScope_Descendants, boxes)
        if not element or element.CurrentIsPassword or element.CurrentControlType not in EDIT_TYPES:
            return None
        return element

    def _in_whatsapp_side(self, element) -> bool:
        # WhatsApp hides its "Search…" label once the box has text; its box sits in the chat list pane "side".
        walker = self.automation.RawViewWalker
        for _ in range(12):
            element = walker.GetParentElement(element)
            if not element:
                return False
            if element.CurrentAutomationId == "side":
                return True
        return False

    def find(self, hwnd: int):
        """The focused box if it is the window's search box, else None. Never raises."""
        try:
            element = self._focused_input(hwnd)
            if not element:
                return None
            aria = element.GetCurrentPropertyValue(self.u.UIA_AriaPropertiesPropertyId) or ""
            if looks_like_search(element.CurrentControlType, element.CurrentName, element.CurrentHelpText,
                                 element.GetCurrentPropertyValue(self.u.UIA_FullDescriptionPropertyId) or "",
                                 aria):
                return element
            value = self.value_of(element)
            if (value or "").strip() and "multiline=true" not in aria and self._in_whatsapp_side(element):
                return element  # text left in it; the runner clears it and confirms the label again
        except Exception:
            pass
        return None

    def focus(self, hwnd: int) -> None:
        """Put keyboard focus in the window's search box (WhatsApp's Ctrl+Alt+/ no longer works inside its Chrome
        app window, measured 2026-12; UI Automation SetFocus does). Never raises."""
        try:
            u, a = self.u, self.automation
            boxes = a.ElementFromHandle(hwnd).FindAll(
                u.TreeScope_Descendants, a.CreatePropertyCondition(u.UIA_ControlTypePropertyId, EDIT_TYPES[0]))
            for i in range(boxes.Length):
                e = boxes.GetElement(i)
                aria = e.GetCurrentPropertyValue(u.UIA_AriaPropertiesPropertyId) or ""
                # WhatsApp drops the box's label while it holds text (left from the last search): find it by its pane
                if looks_like_search(e.CurrentControlType, e.CurrentName, e.CurrentHelpText, "", aria) or (
                        "multiline=true" not in aria and "readonly=true" not in aria and self._in_whatsapp_side(e)):
                    e.SetFocus()
                    return
        except Exception:
            pass

    def chats(self, hwnd: int) -> list[str]:
        """WhatsApp's search results: [NO_CHATS] when it found nothing, else the first rows in order, section headings
        ("Chats", "Messages" ...) included."""
        try:
            u, a = self.u, self.automation
            root = a.ElementFromHandle(hwnd)
            if root.FindFirst(u.TreeScope_Descendants, a.CreatePropertyCondition(u.UIA_NamePropertyId, NO_CHATS)):
                return [NO_CHATS]
            rows = a.CreateAndCondition(a.CreatePropertyCondition(u.UIA_ControlTypePropertyId, 50029),
                                        a.CreatePropertyCondition(u.UIA_AriaRolePropertyId, "row"))
            found = root.FindAll(u.TreeScope_Descendants, rows)
            return [found.GetElement(i).CurrentName for i in range(min(found.Length, 40))]
        except Exception:
            return []

    def focused_row(self, hwnd: int) -> str:
        """Name of the element with keyboard focus inside the window; a highlighted result row reads as its name. Never raises."""
        try:
            e = self.automation.GetFocusedElement()
            return e.CurrentName if self._in_window(hwnd, e) else ""
        except Exception:
            return ""

    def _in_window(self, hwnd: int, element) -> bool:
        return self.automation.CompareElements(element, self.automation.ElementFromHandle(hwnd)) or any(
            self.automation.CompareElements(p, self.automation.ElementFromHandle(hwnd)) for p in self._parents(element))

    def _parents(self, element):
        walker = self.automation.RawViewWalker
        for _ in range(40):
            element = walker.GetParentElement(element)
            if not element:
                return
            yield element

    def suggestions(self, hwnd: int) -> list[str]:
        """Names of the rows in Slack's search drop-down (UI Automation options of the autocomplete list)."""
        try:
            u, a = self.u, self.automation
            rows = a.ElementFromHandle(hwnd).FindAll(
                u.TreeScope_Descendants, a.CreatePropertyCondition(u.UIA_ControlTypePropertyId, _LIST_ITEM))
            found = (rows.GetElement(i) for i in range(rows.Length))
            return [e.CurrentName for e in found if e.CurrentAutomationId.startswith("c-search_autocomplete__suggestion")]
        except Exception:
            return []

    def value_of(self, element) -> str | None:
        try:
            pattern = element.GetCurrentPattern(self.u.UIA_ValuePatternId)
            return pattern.QueryInterface(self.u.IUIAutomationValuePattern).CurrentValue
        except Exception:
            return None

    def same(self, hwnd: int, element) -> bool:
        """The box still has keyboard focus inside that window."""
        try:
            current = self._focused_input(hwnd)
            return bool(current) and bool(self.automation.CompareElements(current, element))
        except Exception:
            return False
