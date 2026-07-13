import os
import subprocess
import sys
import time


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PYTHON_EXE = sys.executable or "python"

START_AIR_LOCAL_BAT = os.path.join(BASE_DIR, "start_air_local.bat")
MAIN_PID_FILE = os.path.join(BASE_DIR, "airdw.pid")
WEB_BOT_SCRIPT = os.path.join(BASE_DIR, "air_channel_web_uploader_bot.py")
WEB_BOT_PID_FILE = os.path.join(BASE_DIR, "air_web_channel_bot.pid")
WEB_BOT_OUT_LOG = os.path.join(BASE_DIR, "air_web_channel_bot.out.log")
WEB_BOT_ERR_LOG = os.path.join(BASE_DIR, "air_web_channel_bot.err.log")
AIRDW_SCRIPT = os.path.join(BASE_DIR, "airdw.py")


def read_pid(pid_file):
    try:
        with open(pid_file, "r", encoding="utf-8") as handle:
            return int(handle.read().strip())
    except Exception:
        return 0


def write_pid(pid_file, pid):
    with open(pid_file, "w", encoding="utf-8") as handle:
        handle.write(str(int(pid)))


def clear_pid(pid_file):
    try:
        os.remove(pid_file)
    except FileNotFoundError:
        pass


def is_pid_running(pid):
    if not pid:
        return False
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except Exception:
        return False
    return str(int(pid)) in (result.stdout or "")


def kill_pid(pid):
    if not is_pid_running(pid):
        return False
    subprocess.run(
        ["taskkill", "/PID", str(int(pid)), "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
        check=False,
    )
    return True


def run_bat(path, *args):
    command = ["cmd", "/c", path]
    command.extend(args)
    return subprocess.run(command, cwd=BASE_DIR, check=False).returncode


def ensure_local_stack(restart=False):
    returncode = run_bat(START_AIR_LOCAL_BAT, *(["restart"] if restart else []))
    if returncode != 0:
        raise RuntimeError("Main air/local bot stack start fail")


def start_web_bot(restart=False):
    pid = read_pid(WEB_BOT_PID_FILE)
    if restart and pid:
        kill_pid(pid)
        clear_pid(WEB_BOT_PID_FILE)
        pid = 0

    if pid and is_pid_running(pid):
        return pid, False

    clear_pid(WEB_BOT_PID_FILE)
    stdout_handle = open(WEB_BOT_OUT_LOG, "a", encoding="utf-8")
    stderr_handle = open(WEB_BOT_ERR_LOG, "a", encoding="utf-8")
    process = subprocess.Popen(
        [PYTHON_EXE, WEB_BOT_SCRIPT],
        cwd=BASE_DIR,
        stdin=subprocess.DEVNULL,
        stdout=stdout_handle,
        stderr=stderr_handle,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    write_pid(WEB_BOT_PID_FILE, process.pid)
    return process.pid, True


def stop_web_bot():
    pid = read_pid(WEB_BOT_PID_FILE)
    if kill_pid(pid):
        clear_pid(WEB_BOT_PID_FILE)
        return pid
    clear_pid(WEB_BOT_PID_FILE)
    return 0


def stop_main_bot():
    pid = read_pid(MAIN_PID_FILE)
    if kill_pid(pid):
        clear_pid(MAIN_PID_FILE)
        return pid
    clear_pid(MAIN_PID_FILE)
    return 0


def print_status():
    main_pid = read_pid(MAIN_PID_FILE)
    web_pid = read_pid(WEB_BOT_PID_FILE)
    print("Air main bot:", f"running (PID {main_pid})" if is_pid_running(main_pid) else "stopped")
    print("Air web watcher:", f"running (PID {web_pid})" if is_pid_running(web_pid) else "stopped")
    print("Local Bot API: managed by start_air_local.bat / airdw.py")


def start_all(restart=False):
    ensure_local_stack(restart=restart)
    web_pid, started = start_web_bot(restart=restart)
    time.sleep(1)
    main_pid = read_pid(MAIN_PID_FILE)
    print("Air main bot:", f"running (PID {main_pid})" if is_pid_running(main_pid) else "starting")
    print("Air web watcher:", f"{'started' if started else 'already running'} (PID {web_pid})")
    print("Done.")


def run_single_target(target_args):
    ensure_local_stack(restart=False)
    web_pid, started = start_web_bot(restart=False)
    print("Air web watcher:", f"{'started' if started else 'already running'} (PID {web_pid})")
    command = [PYTHON_EXE, AIRDW_SCRIPT]
    command.extend(target_args)
    raise SystemExit(subprocess.call(command, cwd=BASE_DIR))


def print_help():
    print("Usage:")
    print("  python air.py")
    print("  python air.py restart")
    print("  python air.py status")
    print("  python air.py stop")
    print('  python air.py "C:\\path\\to\\folder"')
    print('  python air.py "C:\\path\\to\\video.mkv"')


def main():
    args = sys.argv[1:]
    if not args:
        start_all(restart=False)
        return 0

    command = args[0].strip().lower()
    if command in {"restart", "start"} and len(args) == 1:
        start_all(restart=(command == "restart"))
        return 0
    if command == "status" and len(args) == 1:
        print_status()
        return 0
    if command == "stop" and len(args) == 1:
        main_pid = stop_main_bot()
        web_pid = stop_web_bot()
        print("Stopped main bot PID:" if main_pid else "Main bot already stopped", main_pid or "")
        print("Stopped web watcher PID:" if web_pid else "Web watcher already stopped", web_pid or "")
        return 0
    if command in {"help", "-h", "--help"}:
        print_help()
        return 0

    run_single_target(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
