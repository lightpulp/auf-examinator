"""Scanner diagnostic. Shows what Windows (WIA) knows about the scanner, then tries test scans.

    python scan_test.py            list everything, then scan once with NOTHING changed
    python scan_test.py --list     only list, do not scan
    python scan_test.py --app      also scan the way the app does (scanner.scan_page)
    python scan_test.py --each     scan once per setting the app changes, to find the one that breaks it

Put a page on the glass and close the lid before running. Test images are saved in this folder
as scan_test_*.jpg. Copy the whole output when asking for help.
"""
import os
import sys
import time

import pythoncom
import win32com.client

import config
import scanner as sc

HERE = os.path.dirname(os.path.abspath(__file__))
NAME_HINT = config.SCANNER_NAME


def show_props(title, props):
    print(f"\n--- {title} ---")
    for p in props:
        try:
            value = p.Value
        except Exception as e:
            value = f"<cannot read: {sc.describe_error(e)}>"
        line = f"  {p.PropertyID:>5}  {p.Name:<38} = {value!s:<14}"
        extra = []
        try:
            if p.IsReadOnly:
                extra.append("read-only")
            st = p.SubType
            if st == 1:
                extra.append(f"range {p.SubTypeMin}..{p.SubTypeMax} step {p.SubTypeStep}")
            elif st == 2:
                extra.append("allowed " + ", ".join(str(v) for v in p.SubTypeValues))
            elif st == 3:
                extra.append("flags " + ", ".join(str(v) for v in p.SubTypeValues))
        except Exception:
            pass
        print(line + ("  [" + "; ".join(extra) + "]" if extra else ""))


def connect():
    devices = sc._scanners(win32com.client)
    if not devices:
        print("No WIA scanner found. Is it on and plugged in? Does it show in Windows Fax and Scan?")
        sys.exit(1)
    for i, info in enumerate(devices, 1):
        print(f"\nScanner {i}: {sc._device_name(info)}")
        show_props("device info", info.Properties)
    info = sc._pick(devices, NAME_HINT)
    if info is None:
        print(f"\nNo scanner with '{NAME_HINT}' in its name. Turn the Epson on and plug it in, or run with")
        print("  set CHECKER_SCANNER=<part of the name above>   (or set it to nothing to use any scanner)")
        sys.exit(1)
    print(f"\nUsing: {sc._device_name(info)}")
    try:
        return info.Connect()
    except Exception as e:
        print(f"Could not connect: {sc.describe_error(e)}\n  raw error: {e!r}")
        sys.exit(1)


def try_scan(label, setup):
    """Connect fresh, run setup(item), transfer as BMP with no other changes, save a JPEG."""
    out = os.path.join(HERE, f"scan_test_{label}.jpg")
    print(f"\n>>> Test scan '{label}' ...", flush=True)
    t = time.time()
    try:
        device = connect_quiet()
        item = sc._flatbed_item(device)
        notes = setup(item) or []
        for n in notes:
            print(f"    note: {n}")
        image = item.Transfer(sc._pick_format(item))
        raw = out + ".wia"
        if os.path.exists(raw):
            os.remove(raw)
        image.SaveFile(raw)
        sc.save_as_jpeg(raw, out)
        os.remove(raw)
        print(f"    OK in {time.time() - t:.0f}s: {image.Width}x{image.Height} px, "
              f"{image.HorizontalResolution} dpi -> {out}")
        return True
    except Exception as e:
        print(f"    FAILED after {time.time() - t:.0f}s: {sc.describe_error(e)}")
        print(f"    raw error: {e!r}")
        return False


def connect_quiet():
    return sc._connect(win32com.client, NAME_HINT)[0]


def main():
    pythoncom.CoInitialize()
    device = connect()
    show_props("device properties", device.Properties)
    items = list(device.Items)
    print(f"\nThe device has {len(items)} item(s) (scan areas).")
    for i, item in enumerate(items, 1):
        show_props(f"item {i} properties", item.Properties)
        try:
            print("  formats:", ", ".join(str(f) for f in item.Formats), f"(BMP is {sc.FORMAT_BMP})")
        except Exception as e:
            print("  formats: <cannot read>", e)
    del device, items

    if "--list" in sys.argv:
        return
    print("\nIf scans below fail with 'busy' or 'unspecified error', close Epson ScanSmart,")
    print("Epson Scan 2 and Epson Event Manager (check the system tray) and run this again.")

    try_scan("defaults", lambda item: [])

    if "--each" in sys.argv:
        def only(*settings):
            def setup(item):
                notes = []
                for prop_id, value, label in settings:
                    sc._set(item, prop_id, value, label, notes)
                return notes
            return setup
        try_scan("grayscale", only((sc.PROP_INTENT, sc.INTENT_GRAYSCALE, "colour mode")))
        try_scan("300dpi", only((sc.PROP_H_RES, 300, "horizontal DPI"), (sc.PROP_V_RES, 300, "vertical DPI")))
        try_scan("300dpi_gray", lambda item: sc._apply_settings(item, 300, True, extents=False))
        try_scan("300dpi_gray_A4", lambda item: sc._apply_settings(item, 300, True, extents=True))

    if "--app" in sys.argv:
        out = os.path.join(HERE, "scan_test_app.jpg")
        print("\n>>> Scanning the way the app does (scanner.scan_page) ...")
        try:
            info = sc.scan_page(out, 300, True, NAME_HINT)
            print(f"    OK: {info}")
        except sc.ScanError as e:
            print(f"    FAILED: {e}")


if __name__ == "__main__":
    main()
