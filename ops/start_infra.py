"""start_infra.py - bring the own Bitcoin node, the local ckpool and the Home Assistant publisher back after a reboot.

Replaces start-infra.ps1 (a hidden PowerShell startup script with an execution-policy bypass, which Norton's behaviour
protection blocked as IDP.Generic on 29 Nov). Same logic, no PowerShell: run by the scheduled task "pcsolo-infra" as
pythonw.exe -I ops\\start_infra.py at logon and every 10 minutes. Idempotent: starts only what is not running; ckpool
only once the node is synced (starting it during a node restart made it hang on 29 Nov). Logs only when it acts.
"""
import json
import os
import subprocess
import time

OPS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(OPS)
CFG = json.load(open(os.path.join(ROOT, "mcp", "node.json"), encoding="utf-8"))
LOG = os.path.join(OPS, "start-infra.log")
NOWIN = 0x08000000                      # CREATE_NO_WINDOW
DETACH = 0x00000008 | 0x00000200        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + msg + "\n")


def publisher_running():
    """the publisher writes its PID to ops/ha-mqtt.pid; it runs if that PID is a live python process"""
    try:
        pid = int(open(os.path.join(OPS, "ha-mqtt.pid"), encoding="ascii").read().strip())
    except (OSError, ValueError):
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=NOWIN).stdout.lower()
    return "python" in out


def cli(*args):
    r = subprocess.run([os.path.join(CFG["bitcoin_bin"], "bitcoin-cli.exe"), f"-datadir={CFG['datadir']}", *args],
                       capture_output=True, text=True, creationflags=NOWIN, timeout=120)
    return r.returncode, r.stdout


# 1. node
tl = subprocess.run(["tasklist", "/FI", "IMAGENAME eq bitcoind.exe", "/NH"], capture_output=True, text=True,
                    creationflags=NOWIN).stdout
if "bitcoind.exe" not in tl:
    log("bitcoind not running -> starting")
    subprocess.Popen([os.path.join(CFG["bitcoin_bin"], "bitcoind.exe"), f"-datadir={CFG['datadir']}"],
                     creationflags=DETACH | NOWIN, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# 2. wait until the node answers and has caught up (up to 60 min)
ready = False
deadline = time.time() + 3600
while time.time() < deadline:
    rc, out = cli("-rpcwait", "-rpcwaittimeout=60", "getblockchaininfo")
    if rc == 0:
        i = json.loads(out)
        if not i["initialblockdownload"] and i["headers"] > 0 and i["blocks"] >= i["headers"] - 1:
            ready = True
            break
    time.sleep(30)
if not ready:
    log("node not synced after 60 min -> ckpool not started (Bitaxes stay on their fallback pool)")
    raise SystemExit(1)

# 3. pool inside WSL: running AND listening on 3333 (ckpool-ensure.sh prints one status word)
sh = subprocess.run(["wsl.exe", "-d", CFG["wsl_distro"], "--", "wslpath", "-a",
                     os.path.join(OPS, "ckpool-ensure.sh").replace("\\", "/")],
                    capture_output=True, text=True, creationflags=NOWIN).stdout.strip()
r = subprocess.run(["wsl.exe", "-d", CFG["wsl_distro"], "--", "bash", sh], capture_output=True, text=True,
                   creationflags=NOWIN, timeout=120).stdout.strip()
if "OK-RUNNING" not in r:
    log(f"ckpool: {r}")
if "FAILED" in r:
    raise SystemExit(2)

# 3b. C11 instrument proxy on :3334 (R0 -> ckpool :3333). Start it ONCE PER BOOT if it is not already
# listening, so it comes back after a reboot but is NOT relaunched if the owner stops it mid-session to
# switch experiment modes (proxy-live.json encodes the current mode). The boot is identified by its wall
# time (now - uptime); proxy-autostart-boot.txt records the boot already handled. A later manual stop
# within the same boot is left alone; the next reboot is a new boot and starts it again.
import ctypes
import socket
PROXY = os.path.join(ROOT, "c11", "stratum_proxy.py")
PROXY_CFG = os.path.join(ROOT, "c11", "live", "proxy-live.json")
PROXY_MARK = os.path.join(ROOT, "c11", "live", "proxy-autostart-boot.txt")
PYW = os.path.join(os.environ["LOCALAPPDATA"], "Python", "pythoncore-3.15-64", "pythonw.exe")


def _proxy_listening():
    s = socket.socket()
    s.settimeout(2)
    try:
        s.connect(("192.168.4.20", 3334))
        return True
    except OSError:
        return False
    finally:
        s.close()


_k = ctypes.windll.kernel32
_k.GetTickCount64.restype = ctypes.c_uint64          # 64-bit: correct past 24.8 days of uptime
boot_epoch = int(time.time() - _k.GetTickCount64() / 1000.0)
try:
    _handled = int(open(PROXY_MARK, encoding="ascii").read().strip())
except (OSError, ValueError):
    _handled = None
_new_boot = _handled is None or abs(_handled - boot_epoch) > 120   # tolerate small clock drift
if _proxy_listening():
    if _new_boot:                                    # already up on a fresh boot: just record it as handled
        open(PROXY_MARK, "w", encoding="ascii").write(str(boot_epoch))
elif _new_boot:                                      # down on a fresh boot: bring it back once
    log("C11 proxy not listening on :3334 after boot -> starting (once per boot)")
    subprocess.Popen([PYW, "-I", PROXY, PROXY_CFG], creationflags=DETACH | NOWIN,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    open(PROXY_MARK, "w", encoding="ascii").write(str(boot_epoch))
# else: same boot already handled and the proxy is down -> the owner stopped it on purpose; leave it.

# 4. Home Assistant publisher, once configured (broker IP in ha-mqtt.json + ha-mqtt.secret present)
cfg_p, sec_p = os.path.join(OPS, "ha-mqtt.json"), os.path.join(OPS, "ha-mqtt.secret")
if os.path.exists(cfg_p) and os.path.exists(sec_p) and json.load(open(cfg_p, encoding="utf-8")).get("broker", "")[:1].isdigit():
    if not publisher_running():
        log("ha_mqtt_publisher not running -> starting")
        with open(os.path.join(OPS, "ha-mqtt.log"), "a", encoding="utf-8") as out:
            subprocess.Popen(["pythonw.exe", "-I", os.path.join(OPS, "ha_mqtt_publisher.py")], cwd=OPS,
                             creationflags=DETACH | NOWIN, stdout=out, stderr=out)
