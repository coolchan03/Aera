"""Drive the app on a running emulator. First on its own: open the example company, restart, and check it comes back.
Then the optional connection to a computer: enter the server address, sign in, open a screen. Needs adb."""
import pathlib
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

OUT = pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)


def adb(*args, binary=False):
    done = subprocess.run(["adb", *args], capture_output=True, timeout=90)
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


def shot(name):
    (OUT / f"{name}.png").write_bytes(adb("exec-out", "screencap", "-p", binary=True))


def nodes():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    text = adb("exec-out", "cat", "/sdcard/ui.xml")
    try:
        return list(ET.fromstring(text[text.index("<"):]).iter("node"))
    except (ValueError, ET.ParseError):
        return []


def dismiss_system_wait(found):
    """Tap Wait on an emulator 'isn't responding' dialog before it can swallow our taps."""
    for node in found:
        if node.get("text") == "Wait":
            tap(node)
            time.sleep(1)
            return True
    return False


def why():
    """What the phone itself recorded, so a crash can be told from a slow or unfocused emulator."""
    shot("failed")
    log = adb("logcat", "-d", "-t", "4000")
    (OUT / "logcat.txt").write_text(log)
    keep = ("FATAL", "AndroidRuntime", "com.aera.app", "chromium", "lowmemorykiller", "Force removing")
    print("\n".join([line for line in log.splitlines() if any(word in line for word in keep)][-80:]))
    # Why the app is gone or stuck: the crash buffer and the system's own record of starts and deaths.
    crash = adb("logcat", "-b", "crash", "-d")
    events = [line for line in adb("logcat", "-b", "events", "-d").splitlines()
              if re.search(r"am_(anr|crash|kill|proc_died|proc_start|low_memory)|wm_", line) and "aera" in line]
    system = [line for line in adb("logcat", "-b", "system", "-d").splitlines()
              if re.search(r"com\.aera|ANR in|Watchdog|Slow (Looper|dispatch)", line)]
    state = adb("shell", "ps", "-A", "-o", "PID,STAT,RSS,NAME")
    (OUT / "why.txt").write_text("\n".join([crash, *events, *system, state]))
    print("--- crash buffer", crash[-6000:], "--- events", *events[-40:], "--- system", *system[-30:],
          "--- processes", *[line for line in state.splitlines() if "aera" in line or "webview" in line], sep="\n")


def find(want, seconds=60):
    """want(node) -> bool. Waits for the element, dismissing 'not responding' dialogs of the emulator itself."""
    end = time.time() + seconds
    while time.time() < end:
        found = nodes()
        if dismiss_system_wait(found):
            continue
        for node in found:
            if want(node):
                return node
        time.sleep(1)
    why()
    seen = [n.get("text") or n.get("content-desc") for n in nodes()]
    raise SystemExit(f"FAILED: element not found. On screen: {[s for s in seen if s]}")


def tap(node):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
    adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    time.sleep(1)


def label(text):
    return lambda n: text in (n.get("text"), n.get("content-desc"))


def fill(node, value):
    tap(node)
    time.sleep(0.5)
    # A slow emulator can drop key events when a whole string is sent at once.
    for start in range(0, len(value), 4):
        adb("shell", "input", "text", value[start:start + 4])
        time.sleep(0.4)
    time.sleep(0.8)
    adb("shell", "input", "keyevent", "111")  # Escape closes the keyboard
    time.sleep(1)


def field(identity):
    return lambda n: n.get("resource-id", "").endswith(identity) and "EditText" in n.get("class", "")


def stop(*command):
    """Close (or wipe) the app, then give Android time to tidy away its old window. Starting again at once lets
    that tidying, when it runs late, kill the new copy of the app ("Destroy timeout of remove-task")."""
    adb("shell", *command, "com.aera.app")
    time.sleep(5)


def start():
    try:
        print(adb("shell", "am", "start", "-W", "-n", "com.aera.app/.LocalAppActivity"))
    except subprocess.TimeoutExpired:
        why()
        raise


print(adb("install", "-r", sys.argv[1]))
adb("logcat", "-G", "16M")  # or the screen dumps push out the start of the log
start()
# Python starts on the device, which takes a while on an emulator.
find(label("Ready."), 240)
shot("0-first-start")
tap(find(label("Open the example company")))
find(label("Cash and bank"), 240)
shot("0-example")
stop("am", "force-stop")
start()
find(label("Cash and bank"), 240)  # back in the company with nothing tapped
shot("0-resumed")
# A fresh install again, to reach the start screen's button for connecting to a computer.
stop("pm", "clear")
start()
find(label("Ready."), 240)
adb("shell", "input", "swipe", "500", "1800", "500", "500")
time.sleep(1)
tap(find(label("Connect to Aera on a computer instead")))
fill(find(lambda n: "EditText" in n.get("class", "")), "http://10.0.2.2:8000")
shot("1-address")
tap(find(label("Open Aera")))
find(field("username"))  # the page loaded; Android does not report the text of a closed drop-down
fill(find(field("username")), "tester")
fill(find(field("password")), "synthetic-pass-1")
shot("2-sign-in")
tap(find(lambda n: n.get("text") == "Sign in" and "Button" in n.get("class", "")))
find(label("Bank transactions"))
shot("3-home")
tap(find(label("Menu")))
tap(find(label("Transactions")))  # the menu groups start closed
tap(find(label("Journal")))
find(label("New journal entry"))
shot("4-journal")
adb("shell", "input", "keyevent", "4")  # Back returns to Home, not out of the app
find(label("Bank transactions"))
print("PASSED: address, sign-in, home, menu, journal and Back all work in the app")
