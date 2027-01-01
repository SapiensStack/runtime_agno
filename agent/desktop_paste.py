"""Short-lived X11 clipboard owner, launched only as the desktop user."""

import ctypes as c
import subprocess
import sys
import time


def main():
    text = sys.stdin.buffer.read()
    gtk = c.CDLL("libgtk-3.so.0")
    gtk.gtk_init(None, None)
    gtk.gdk_atom_intern_static_string.restype = c.c_void_p
    gtk.gtk_clipboard_get.restype = c.c_void_p
    atom = c.c_void_p(gtk.gdk_atom_intern_static_string(b"CLIPBOARD"))
    clipboard = c.c_void_p(gtk.gtk_clipboard_get(atom))
    gtk.gtk_clipboard_set_text(clipboard, text, len(text))
    # Serve the selection briefly. Never read or restore another application's data.
    try:
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+v"], check=True)
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
            gtk.gtk_main_iteration_do(False)
            time.sleep(0.005)
    finally:
        gtk.gtk_clipboard_clear(clipboard)


if __name__ == "__main__":
    main()
