import os
import tkinter as tk

from media_engine.ui import MediaEngineProUI


def main():
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    MediaEngineProUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
