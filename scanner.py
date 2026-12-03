"""Controls the Epson L3250 (or any WIA flatbed scanner) on Windows.

scan_page() connects, scans one page, saves it as a JPEG, and lets go of the scanner.
It connects fresh for every page and sets up COM in the calling thread, so it is safe
to call from the Streamlit UI (which runs code in worker threads).

If the scanner refuses the settings we ask for, scan_page() falls back step by step
(see ATTEMPTS) and remembers which step worked, so the next page goes straight to it.
Run  python scan_test.py  to see the scanner's own settings and limits.
"""
import os
import shutil

from PIL import Image, ImageOps

WIA_DEVICE_TYPE_SCANNER = 1
FORMAT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"   # every WIA driver must support BMP

# WIA item property IDs
PROP_INTENT = 6146          # colour mode
PROP_H_RES = 6147
PROP_V_RES = 6148
PROP_X_START = 6149
PROP_Y_START = 6150
PROP_X_EXTENT = 6151        # width in pixels
PROP_Y_EXTENT = 6152        # height in pixels
INTENT_COLOR = 1
INTENT_GRAYSCALE = 2
SUBTYPE_RANGE = 1
SUBTYPE_LIST = 2

BED_WIDTH_IN = 8.5          # L3250 glass is A4/Letter (216 x 297 mm)
BED_HEIGHT_IN = 11.69

# Tried in order until one works. "settings" = set colour mode + DPI,
# "extents" = also set the page size, "dialog" = let Windows' own scan code do the transfer.
ATTEMPTS = [
    ("chosen DPI/colour + A4 page size", dict(settings=True, extents=True, dialog=False)),
    ("chosen DPI/colour, scanner's own page size", dict(settings=True, extents=False, dialog=False)),
    ("scanner's default settings", dict(settings=False, extents=False, dialog=False)),
    ("scanner's default settings via Windows scan dialog", dict(settings=False, extents=False, dialog=True)),
]
_first_attempt = 0          # index of the last attempt that worked

WIA_ERRORS = {
    0x80004005: "Unspecified error from the scanner driver",
    0x80070057: "The scanner rejected a setting",
    0x80210001: "General scanner error",
    0x80210002: "Paper jam",
    0x80210005: "The scanner is offline. Check that it is on and the USB cable is plugged in",
    0x80210006: "The scanner is busy. Close Epson ScanSmart, Epson Scan 2 and Epson Event Manager",
    0x80210007: "The scanner is warming up. Wait a moment and try again",
    0x8021000A: "Lost contact with the scanner. Check the USB cable",
    0x8021000C: "The scanner does not accept these settings",
    0x8021000D: "The scanner is locked by another program. Close other scan apps",
    0x8021000E: "The scanner driver crashed. Turn the scanner off and on",
    0x80210015: "No scanner available. Is it on and plugged in?",
    0x80210016: "The scanner lid is open",
    0x80210017: "The scanner lamp is off",
}
# Errors where trying other settings will not help.
_GIVE_UP_CODES = {0x80210005, 0x80210006, 0x8021000A, 0x8021000D, 0x80210015, 0x80210016}

HELP = ("Things to try: close Epson ScanSmart / Epson Scan 2 / Epson Event Manager "
        "(also in the system tray), turn the scanner off and on, test it in Windows Fax and Scan, "
        "and run  python scan_test.py  to see which setting the scanner rejects.")


class ScanError(Exception):
    pass


# ---------------------------------------------------------------- error helpers

def error_code(e):
    """The real HRESULT inside a pywin32 COM error (as an unsigned int), or None."""
    args = getattr(e, "args", ())
    code = args[0] if args and isinstance(args[0], int) else None
    # (hresult, text, excepinfo, argerr): excepinfo[5] holds the driver's own code.
    if len(args) > 2 and isinstance(args[2], tuple) and len(args[2]) > 5 and args[2][5]:
        code = args[2][5]
    return code & 0xFFFFFFFF if isinstance(code, int) else None


def describe_error(e):
    code = error_code(e)
    if code is None:
        return str(e)
    return f"{WIA_ERRORS.get(code, 'Scanner error')} (0x{code:08X})"


# ---------------------------------------------------------------- WIA helpers

def _wia():
    """Import pywin32 and make sure COM is set up in this thread."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        raise ScanError("Scanning needs Windows and the pywin32 package (pip install pywin32).")
    try:
        pythoncom.CoInitialize()   # needed in every thread; harmless if already done
    except pythoncom.com_error:
        pass
    return win32com.client


def _prop(props, prop_id=None, name=None):
    for p in props:
        if (prop_id is not None and p.PropertyID == prop_id) or (name is not None and p.Name == name):
            return p
    return None


def _device_name(info):
    p = _prop(info.Properties, name="Name")
    return p.Value if p is not None else "Scanner"


def _scanners(wc):
    manager = wc.Dispatch("WIA.DeviceManager")
    return [info for info in manager.DeviceInfos if info.Type == WIA_DEVICE_TYPE_SCANNER]


def _pick(scanners, name_hint=""):
    """The first scanner whose name contains name_hint (any scanner if the hint is empty), or None.

    Windows can keep old scanners in its list (e.g. a network printer you used once),
    so we look for the right one by name instead of taking the first.
    """
    for info in scanners:
        if not name_hint or name_hint.lower() in _device_name(info).lower():
            return info
    return None


def find_scanner(name_hint=""):
    """Name of the scanner that would be used, or None if there is none."""
    try:
        info = _pick(_scanners(_wia()), name_hint)
        return _device_name(info) if info is not None else None
    except Exception:
        return None


def _connect(wc, name_hint=""):
    scanners = _scanners(wc)
    info = _pick(scanners, name_hint)
    if info is None:
        others = ", ".join(_device_name(i) for i in scanners) or "none"
        wanted = f"named '{name_hint}' " if name_hint else ""
        raise ScanError(f"No scanner {wanted}found (Windows sees: {others}). "
                        "Is the scanner on and plugged in by USB? " + HELP)
    name = _device_name(info)
    try:
        return info.Connect(), name
    except Exception as e:
        raise ScanError(f"Found '{name}' but could not connect: {describe_error(e)}. " + HELP)


def _flatbed_item(device):
    items = list(device.Items)
    if not items:
        raise ScanError("The scanner reported no scan area (no WIA items).")
    for it in items:   # WIA 2 drivers may list Flatbed and Feeder separately
        p = _prop(it.Properties, name="Item Name")
        if p is not None and "flatbed" in str(p.Value).lower():
            return it
    return items[0]


def _fit(prop, value):
    """Clamp or snap a value to what the property allows."""
    try:
        if prop.SubType == SUBTYPE_RANGE:
            return max(prop.SubTypeMin, min(prop.SubTypeMax, value))
        if prop.SubType == SUBTYPE_LIST:
            allowed = list(prop.SubTypeValues)
            if allowed and value not in allowed:
                return min(allowed, key=lambda v: abs(v - value))
    except Exception:
        pass
    return value


def _set(item, prop_id, value, label, notes):
    """Set one property; problems are written to notes instead of raising."""
    p = _prop(item.Properties, prop_id)   # look it up fresh: limits change with DPI
    if p is None:
        notes.append(f"{label}: not supported by this scanner")
        return None
    v = _fit(p, value)
    try:
        p.Value = v
    except Exception as e:
        notes.append(f"{label} = {v} refused ({describe_error(e)})")
        return None
    if v != value:
        notes.append(f"{label}: asked for {value}, scanner allows {v}")
    return v


def _apply_settings(item, dpi, grayscale, extents):
    """Set colour mode, then resolution, then page size (in that order)."""
    notes = []
    _set(item, PROP_INTENT, INTENT_GRAYSCALE if grayscale else INTENT_COLOR, "colour mode", notes)
    h = _set(item, PROP_H_RES, dpi, "horizontal DPI", notes) or dpi
    v = _set(item, PROP_V_RES, dpi, "vertical DPI", notes) or dpi
    if extents:
        _set(item, PROP_X_START, 0, "left edge", notes)
        _set(item, PROP_Y_START, 0, "top edge", notes)
        _set(item, PROP_X_EXTENT, int(BED_WIDTH_IN * h), "width", notes)
        _set(item, PROP_Y_EXTENT, int(BED_HEIGHT_IN * v), "height", notes)
    return notes


def _pick_format(item):
    try:
        formats = [str(f).upper() for f in item.Formats]
    except Exception:
        formats = []
    if not formats or FORMAT_BMP in formats:
        return FORMAT_BMP
    return formats[0]


# ---------------------------------------------------------------- saving images

def save_as_jpeg(src, dest_path, grayscale=True):
    """Save an image (path or file-like object) as a normal JPEG. Phone photos are turned upright."""
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        im.convert("L" if grayscale else "RGB").save(dest_path, "JPEG", quality=92)
    return dest_path


def _scan_once(wc, dest_path, dpi, grayscale, name_hint, settings, extents, dialog):
    device, name = _connect(wc, name_hint)
    item = _flatbed_item(device)
    notes = _apply_settings(item, dpi, grayscale, extents) if settings else []
    fmt = _pick_format(item)
    if dialog:
        image = wc.Dispatch("WIA.CommonDialog").ShowTransfer(item, fmt, False)
    else:
        image = item.Transfer(fmt)
    if image is None:
        raise ScanError("Scan was cancelled.")
    raw_path = dest_path + ".wia"
    if os.path.exists(raw_path):
        os.remove(raw_path)
    image.SaveFile(raw_path)
    try:
        save_as_jpeg(raw_path, dest_path, grayscale)
    finally:
        os.remove(raw_path)
    with Image.open(dest_path) as im:
        size = im.size
    return {"scanner": name, "notes": notes, "size": size}


def scan_page(dest_path, dpi=300, grayscale=True, name_hint=""):
    """Scan one page from the glass into dest_path (JPEG).

    Returns {"scanner", "mode", "notes", "size"}. Raises ScanError with a readable message.
    """
    global _first_attempt
    wc = _wia()
    errors = []
    for i in range(_first_attempt, len(ATTEMPTS)):
        label, opts = ATTEMPTS[i]
        try:
            info = _scan_once(wc, dest_path, dpi, grayscale, name_hint, **opts)
        except ScanError:
            raise
        except Exception as e:
            errors.append(f"- {label}: {describe_error(e)}")
            if error_code(e) in _GIVE_UP_CODES:
                break
            continue
        _first_attempt = i
        info["mode"] = label
        return info
    raise ScanError("Scan failed.\n" + "\n".join(errors) + "\n" + HELP)


# ---------------------------------------------------------------- terminal app (app.py)

class Scanner:
    """Used by the terminal app: asks the teacher to press Enter, falls back to image files."""

    def __init__(self, dpi=300, grayscale=True, enabled=True, name_hint=""):
        self.dpi = dpi
        self.grayscale = grayscale
        self.name_hint = name_hint
        self.name = find_scanner(name_hint) if enabled else None
        if self.name:
            print(f"  [scanner] Found: {self.name}")
        elif enabled:
            print("  [scanner] No scanner found. Is it on and plugged in? Using image files instead.")

    @property
    def connected(self):
        return self.name is not None

    def scan(self, dest_path):
        """Scan one page (or ask for an image file) and save it as a JPEG at dest_path."""
        if self.connected:
            input("  Place the page FACE DOWN on the scanner glass, close the lid, then press Enter... ")
            print("  Scanning...")
            try:
                info = scan_page(dest_path, self.dpi, self.grayscale, self.name_hint)
                for note in info["notes"]:
                    print(f"  [scanner] {note}")
                if info["mode"] != ATTEMPTS[0][0]:
                    print(f"  [scanner] Scanned using: {info['mode']}")
                return dest_path
            except ScanError as e:
                print(f"  [scanner] {e}")
                print("  You can give an image file instead.")
        return self._from_file(dest_path)

    def _from_file(self, dest_path):
        while True:
            src = input("  Image file path (you can drag the file into this window): ").strip().strip('"').strip("'")
            if os.path.isfile(src):
                try:
                    save_as_jpeg(src, dest_path, self.grayscale)
                except Exception:
                    shutil.copy(src, dest_path)
                return dest_path
            print("  File not found, try again.")
