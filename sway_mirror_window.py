#!/usr/bin/env python3
"""
sway_mirror_window.py – xdg-desktop-portal-wlr chooser for per-window sharing.

xdpw blocks its Wayland event loop while the chooser runs (blocking waitpid
in chooser.c), so it never sees outputs created during the chooser's lifetime.
To work around this, the headless output must exist *before* xdpw calls us.

Modes:
  (default)   Chooser — called by xdpw to pick a window and return an output.
  --init      Create the persistent headless output (run once at sway startup).
  --cleanup   Tear down wl-mirror on the headless output, reset output.

Setup:

  1. Sway config:
       exec /path/to/sway_mirror_window.py --init

  2. ~/.config/xdg-desktop-portal-wlr/config:
       [screencast]
       chooser_type=simple
       chooser_cmd=/path/to/sway_mirror_window.py
       exec_after=/path/to/sway_mirror_window.py --cleanup

  3. Ensure the portal + PipeWire stack is running:
       systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service

  4. Hide the share workspace from the bar (optional):

     waybar (~/.config/waybar/config):
       "sway/workspaces": { "all-outputs": false }

     swaybar (sway config):
       bar { … strip_workspace_name yes }
"""

import subprocess
import sys
import time

import i3ipc

HEADLESS_MARK = "XDPW_SHARE_OUTPUT"
SHARE_WS = "mirror:share"


def find_output(con):
    """Walk the parent chain to find which output contains a container."""
    node = con
    while node:
        if node.type == "output":
            return node.name
        node = node.parent
    return None


def get_share_output(i3):
    """Return the name of our pre-created headless output, or None."""
    tree = i3.get_tree()
    for node in tree.descendants():
        if node.type == "workspace" and HEADLESS_MARK in node.marks:
            return find_output(node)
    # Fallback: any HEADLESS output (e.g. first run before mark is set)
    for o in i3.get_outputs():
        if o.name.startswith("HEADLESS-"):
            return o.name
    return None


def init():
    """Create a persistent headless output for screen sharing."""
    i3 = i3ipc.Connection()

    # Remember the currently focused workspace so we can restore it.
    focused = i3.get_tree().find_focused()
    orig_ws = focused.workspace().name if focused else None

    headless = get_share_output(i3)
    if not headless:
        before = {o.name for o in i3.get_outputs() if o.name.startswith("HEADLESS-")}
        i3.command("create_output")
        after = {o.name for o in i3.get_outputs() if o.name.startswith("HEADLESS-")}

        created = after - before
        if not created:
            print("Failed to create headless output.", file=sys.stderr)
            sys.exit(1)

        headless = sorted(created)[-1]

    i3.command(f"output {headless} enable mode --custom 1920x1080")

    # Pin a named workspace to the headless output so sway doesn't use a
    # numbered one (which would show as "0" or similar in the bar).
    i3.command(f'workspace "{SHARE_WS}" output {headless}')
    i3.command(f'workspace "{SHARE_WS}"')

    # Mark the workspace so get_share_output() can find it later.
    tree = i3.get_tree()
    for node in tree.descendants():
        if node.type == "workspace" and node.name == SHARE_WS:
            node.command(f"mark {HEADLESS_MARK}")
            break

    # Restore focus to the workspace the user was on before.
    if orig_ws:
        i3.command(f'workspace "{orig_ws}"')


def cleanup():
    """Kill wl-mirror on the headless output, reset output."""
    i3 = i3ipc.Connection()
    tree = i3.get_tree()

    for con in tree.find_marked("SHARED_WINDOW_MIRROR"):
        con.command("kill")

    # Reset headless output to idle (keep alive for next share).
    headless = get_share_output(i3)
    if headless:
        i3.command(f"output {headless} enable mode --custom 1920x1080")
    enable_swaync()



def disable_swaync():
    """ disable notifications to prevent them to show up during sharing"""
    # try:
    swaync_disable_proc = subprocess.Popen(["swaync-client","-dn"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    )
    # except:
        # pass

def enable_swaync():
    """ enable notifications"""
    try:
        swaync_enable_proc = subprocess.Popen(["swaync-client","-df"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    )
    except:
        pass


def chooser():
    """Present windows in wofi, set up mirroring, return headless output name."""
    i3 = i3ipc.Connection()

    headless = get_share_output(i3)
    if not headless:
        print(
            "No headless output found. Run with --init first "
            "(e.g. 'exec sway_mirror_window.py --init' in sway config).",
            file=sys.stderr,
        )
        sys.exit(1)

    tree = i3.get_tree()
    windows = [
        w for w in tree.leaves()
        if find_output(w) != headless  # hide windows living on the share output
    ]

    if not windows:
        print("No windows found.", file=sys.stderr)
        sys.exit(1)

    # --- Present in wofi ---
    lines = []
    for w in windows:
        app = w.app_id or w.window_class or "unknown"
        title = w.name or "untitled"
        lines.append(f"{w.id}\t{app} — {title}")

    proc = subprocess.run(
        ["wofi", "--dmenu", "-i", "--prompt", "Mirror window"],
        input="\n".join(lines),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        sys.exit(0)

    chosen_id = int(proc.stdout.strip().split("\t", 1)[0])
    target = tree.find_by_id(chosen_id)
    if target is None:
        print("Selected window not found.", file=sys.stderr)
        sys.exit(1)

    width = target.rect.width
    height = target.rect.height

    source_output = find_output(target)
    if not source_output:
        print("Cannot determine source output for window.", file=sys.stderr)
        sys.exit(1)

    # --- Clean up any previous mirror session ---
    for con in tree.find_marked("SHARED_WINDOW_MIRROR"):
        con.command("kill")

    # --- Focus the target window so it is visible and on top ---
    if target.floating and target.floating.endswith("on"):
        # Raise floating window above siblings by re-enabling float.
        target.command("floating enable")
    target.command("focus")

    # --- Resize headless output to match the window ---
    i3.command(f"output {headless} enable mode --custom {width}x{height}")

    # --- Compute window region relative to its output ---
    # Re-fetch target geometry after focus (sway may have adjusted it).
    refreshed = i3.get_tree().find_by_id(chosen_id)
    if refreshed:
        rect = refreshed.rect
    else:
        rect = target.rect

    outputs = {o.name: o for o in i3.get_outputs()}
    src = outputs.get(source_output)
    if src:
        rel_x = rect.x - src.rect.x
        rel_y = rect.y - src.rect.y
    else:
        rel_x, rel_y = rect.x, rect.y

    disable_swaync()
    # --- Launch wl-mirror targeting the window region on its output ---
    mirror_proc = subprocess.Popen(
        ["wl-mirror", "-r", f"{rel_x},{rel_y} {width}x{height}", source_output]
    )

    # --- Wait for wl-mirror window, move it to headless and fullscreen ---
    for _ in range(40):  # up to ~5 seconds
        time.sleep(0.125)
        matches = i3.get_tree().find_by_pid(mirror_proc.pid)
        if matches:
            mirror_con = matches[0]
            mirror_con.command("mark SHARED_WINDOW_MIRROR")
            mirror_con.command(f"move to output {headless}")
            mirror_con.command("fullscreen enable")
            break
    else:
        print(
            f"Warning: could not locate wl-mirror window (PID {mirror_proc.pid})",
            file=sys.stderr,
        )

    # --- Return the headless output name to xdpw on stdout ---
    print(headless)


def main():
    if "--init" in sys.argv:
        init()
    elif "--cleanup" in sys.argv:
        cleanup()
    else:
        chooser()


if __name__ == "__main__":
    main()
