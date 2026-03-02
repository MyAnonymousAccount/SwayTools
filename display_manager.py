#!/usr/bin/env python3
# Save this as: ~/.config/sway/scripts/monitor-hotplug.py
# Make it executable: chmod +x ~/.config/sway/scripts/monitor-hotplug.py
# Add to Sway config: exec ~/.config/sway/scripts/monitor-hotplug.py

import os
import sys
import fcntl
import subprocess
import json
import time
import i3ipc
from time import sleep
from datetime import datetime

LOCK_FILE = "/tmp/display_manager.lock"
LOGFILE="/home/entropia/TTT_dmlog.log"

DISPLAY_MANAGER='wdisplays'
MIRROR_TAG="sway_mirror_window"

USAGE = f"""
usage: {sys.argv[0]} [-s|-o|-h]
  -s: print JSON status\n
  -o: open display manager ({DISPLAY_MANAGER})\n
  -h: print help

 If executed without options, the display manager software
 will be launched only if multiple displays are detected.
"""

# delay before opening the display manager
DELAY=0.2 # sec
INTERNAL_PREFIXES = ("eDP-", "LVDS-", "DSI-", "HEADLESS-")

"""
 the output name prefix follows a standard convention based on the connector
  type:
  ┌────────────┬──────────────────────────────────────────────────┐
  │   Prefix   │                       Type                       │
  ├────────────┼──────────────────────────────────────────────────┤
  │ eDP-*      │ Embedded DisplayPort (laptop built-in screen)    │
  ├────────────┼──────────────────────────────────────────────────┤
  │ LVDS-*     │ Laptop internal (older laptops)                  │
  ├────────────┼──────────────────────────────────────────────────┤
  │ DSI-*      │ Display Serial Interface (tablets, some laptops) │
  ├────────────┼──────────────────────────────────────────────────┤
  │ HDMI-A-*   │ External HDMI                                    │
  ├────────────┼──────────────────────────────────────────────────┤
  │ DP-*       │ External DisplayPort                             │
  ├────────────┼──────────────────────────────────────────────────┤
  │ VGA-*      │ External VGA                                     │
  ├────────────┼──────────────────────────────────────────────────┤
  │ DVI-*      │ External DVI                                     │
  ├────────────┼──────────────────────────────────────────────────┤
  │ WL-*       │ Wayland virtual output                           │
  ├────────────┼──────────────────────────────────────────────────┤
  │ HEADLESS-* │ Headless virtual output                          │
  └────────────┴──────────────────────────────────────────────────┘

"""



class SwayDisplayManager:
    """DOCUMENTATION GOES HERE"""

    WOFI_WIDTH="550"
    WOFI_HEIGHT="275"

    def __init__(self, argv:list) -> None:
        self.argv = argv
        self.log("------------------------\nCalled with: %s"% "|".join(argv))
        self.connection = i3ipc.Connection()
        self._is_multidisplay = False
        self.update_output_info()
        self.run()

    def update_output_info(self):
        """get the output info from the sway connection"""
        self.output_info = self.connection.get_outputs()
        self._is_multidisplay = False
        for o in self.output_info:
            # print("ENABLED", o.active)
            if o.name.startswith(INTERNAL_PREFIXES):
                if o.name.startswith("HEADLESS"):
                    o.symbol_tag = ""
                else:
                    o.symbol_tag = ""
                    self.MAIN_DISPLAY = o.name
            else:
                o.symbol_tag = " 󰍹"
                o.symbol_tag = "󰡁"
                self._is_multidisplay = True
        return self.output_info

    def run(self):
        """the logic is evaluated here"""
        if len(self.argv) > 0:
            if self.argv[0] == "-s":
                # Status is read-only — no lock needed.
                # This prevents the race condition where a concurrent
                # -o or hotplug call holds the lock, causing -s to exit
                # with no output and making Waybar remove the icon.
                # output_info = get_outputs()
                print(self.status())
                sys.exit(0)
            elif self.argv[0] == "-o":
                lock_fd = self.acquire_lock()
                if lock_fd is None:
                    self.log("Another instance is running, exiting...")
                    sys.exit(0)
                try:
                    self.log("called with -o, trying to open")
                    self.run_menu()
                finally:
                    self.release_lock(lock_fd)
                sys.exit(0)
            else:
                print(USAGE)
                sys.exit(1)
        # No-arg path: hotplug handler
        lock_fd = self.acquire_lock()
        if lock_fd is None:
            self.log("Another instance is running, exiting...")
            sys.exit(0)
        try:
            # Wait for displays to stabilize after hotplug event
            time.sleep(DELAY)
            self.log("we got output_info: %d" % (len(self.update_output_info())))
            # Retry logic: sometimes display takes a moment to register
            max_retries = 3
            for i in range(max_retries):
                if len(self.update_output_info()) > 1:
                    break
                time.sleep(DELAY)
                self.log(f"[try:{i}]we got output_info: {len(self.update_output_info())}")
            # Launch wdisplays if multiple displays detected
            if self._is_multidisplay:
                self.log("we got many output_info, opening DM: %d" % (len(self.output_info)))
                self.run_menu()
        finally:
            self.release_lock(lock_fd)
        sys.exit(0)


    def log(self, msg):
        if os.path.exists(LOGFILE):
            mode="a"
        else:
            mode='w'
        with open(LOGFILE, mode) as fp:
            fp.write(f"{msg}\n")

    def acquire_lock(self, ):
        """Acquire an exclusive lock to prevent concurrent execution"""
        lock_fd = os.open(LOCK_FILE, os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock_fd
        except BlockingIOError:
            os.close(lock_fd)
            return None

    def release_lock(self, lock_fd):
        """Release the lock"""
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)
            except OSError:
                pass  # Already closed, ignore

    def status(self)->str:
        """return the status of the displays"""
        if self._is_multidisplay:
        # if len(self.output_info)>1:
            text = "󰍺"
            _class = "multi"
        else:
            text = "󰍹"
            _class = "single"
        tooltip = []
        for dev in self.output_info:
            name = dev.name
            symbol = dev.symbol_tag
            if dev.active:
                resolution = f"{dev.current_mode.width} x {dev.current_mode.height}"
            else:
                resolution = f" (inactive) "
            tooltip.append(f"{name:>12} {symbol} : {resolution}")
        return json.dumps({"text": text, "class": _class, "tooltip": "\n".join(tooltip)})

    def open_display_manager(self, dm_command=DISPLAY_MANAGER):
        """open the display manager (default: wdisplays)
            if the display manager is already running, raise it
         """
        tree = self.connection.get_tree()
        matches = [c for c in tree.descendants()
                   if c.app_id == dm_command or c.window_class == dm_command]
        if matches:
            matches[0].command("focus")
            self.log("%s window focused" % dm_command)
        else:
            self.log("%s not running" % dm_command)
            subprocess.Popen([dm_command])

    # def run_menu(self):
    #     """run the menu that provides the first choice"""
    #     # find if we're already mirroring
    #     marked = self.connection.get_tree().find_marked(f"{MIRROR_TAG}")
    #     if len(marked):
    #         self.ask_stop_mirror(marked)
    #     self.choose_display_policy()


    def ask_stop_mirror(self, marked):
        """ ask if the existing mirroring needs to be stopped """
        title = "Stop mirroring?"
        options = ("Yes\nNo")
        width = "250"
        height = "275"
        # We pass the options string directly into the 'input' argument.
        # This bypasses the shell's echo entirely.
        process = subprocess.run(
            ["wofi", "--allow-markup", "-d", "-i", "-p", title, "-W", width, "-H",height, "-k", "/dev/null"],
            input=options,
            text=True,
            capture_output=True,
            check=False
        )
        choice = process.stdout.strip()
        if choice == "Yes":
            for found in marked:
                # found.kill
                self.connection.command(f'[con_mark="{MIRROR_TAG}"] kill')
                # sys.exit(0)
        else:
            pass
            # sys.exit(0)

    def run_menu(self):
        """run the menu that provides the first choice"""
        # find if we're already mirroring
        # there is more than one display

        # TODO check here if there is more than one device active and if so,
        # add option to disable current extension
        # - stop extending on other monitors


        # there is only one monitor, just open the display manager
        if not self._is_multidisplay:
        # if len(self.output_info) == 1:
            self.open_display_manager()
            return
        # manage the multiple options
        keys = {
            "󰨇    Configure...": self.open_display_manager,
        }
        # check what's the deal with mirroring
        marked = self.connection.get_tree().find_marked(f"{MIRROR_TAG}")
        # print("MIRRORED",marked )
        if len(marked):
            mirror_text =  "    Stop mirroring..."
            mirror_cmd = lambda: self.ask_stop_mirror(marked)
        else:
            mirror_text =  "    Start mirroring..."
            mirror_cmd = self.ask_mirror
        keys[mirror_text] = mirror_cmd

        options = "\n".join(keys.keys())
        process = subprocess.run(
            ["wofi", "--allow-markup", "-d", "-i", "-p", "Multi-display setup", "-W", self.WOFI_WIDTH, "-H", self.WOFI_HEIGHT, "-k", "/dev/null"],
            input=options,
            text=True,
            capture_output=True,
            check=False
        )
        choice = process.stdout.strip()
        if choice in keys:
            action_cmd = keys[choice]()
        else:
            return

    def ask_mirror(self, ):
        """ handle the choice of which external screen to be used for
        mirroring; if only one external monitor is present, default on the
        """
        output_info = self.update_output_info()
        display_info = {}
        for output in output_info:
            if output.name == self.MAIN_DISPLAY:
                continue
            d_width = output.rect.width
            d_height = output.rect.height
            if d_width > 0:
                res_info = f"({d_width}x{d_height})"
            else:
                res_info = "[inactive]"

            display_info[output.name] = f"{output.name}\t {res_info}"
        if not self._is_multidisplay:
            target_display = list(display_info.keys())[0]
        else:
            info_to_display = {}
            for k,v in display_info.items():
                info_to_display[v] = k
            options = "\n".join(info_to_display.keys())
            process = subprocess.run(
                ["wofi", "--allow-markup", "-d", "-i", "-p", "Select target display for mirroring", "-W", self.WOFI_WIDTH, "-H", self.WOFI_HEIGHT, "-k", "/dev/null"],
                input=options,
                text=True,
                capture_output=True,
                check=False
            )
            choice = process.stdout.strip()
            target_display = info_to_display[choice]
        self.run_mirror(target_display)
        # return to the menu after updating
        # self.update_output_info()
        # self.run_menu()

    def run_mirror(self, target):
        """run wl-mirror with the configured display, enabling it if
        necessary
        """
        # check if screen needs to be enabled
        for dev in self.connection.get_outputs():
            if not dev.name == target:
                continue
            if not dev.active:
                self.connection.command(f"output {target} enable")
        proc = subprocess.Popen(["wl-mirror",self.MAIN_DISPLAY])

        sleep(0.5)
        tree = self.connection.get_tree()
        for leaf in tree.descendants():
            if not leaf.app_id == "at.yrlf.wl_mirror":
                continue
            leaf.command(f"move to output {target}")
            leaf.command(f'mark "{MIRROR_TAG}"')
            leaf.command("fullscreen enable")


if __name__ == "__main__":
    dm = SwayDisplayManager(sys.argv[1:])
