"""app_main.py — Entry point for the packaged Gear360.app.

No arguments  -> the GUI.
--stream ...  -> the streamer (gear360_webcam.main), used by the GUI as its child
                 process so the frozen app can re-launch itself.
"""
import sys


def run() -> None:
    if "--stream" in sys.argv:
        sys.argv.remove("--stream")
        # The GUI reads this process's stdout through a pipe; PYTHONUNBUFFERED is not
        # honoured by the frozen bootloader, so force line buffering (else the GUI
        # never sees "Preview window open" and stays on "Starting").
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
        import gear360_webcam
        gear360_webcam.main()
    else:
        from gui.app import main
        main()


if __name__ == "__main__":
    run()
