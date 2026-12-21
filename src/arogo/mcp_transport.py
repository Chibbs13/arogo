"""Bound the trusted server's stdio lines before the official SDK parses them.

This byte relay does not implement MCP. Only approved fixed server commands reach it.
"""

import json
import os
import signal
import subprocess
import sys
import threading

MAX_LINE = 1_048_576


def main():
    if os.name != "nt" and os.getpgrp() != os.getpid():
        os.setsid()
    command = json.loads(sys.argv[1])
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    done = threading.Event()

    def relay(source, target):
        try:
            while line := source.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE:
                    break
                target.write(line)
                target.flush()
        except (OSError, ValueError):
            pass
        finally:
            done.set()

    threading.Thread(target=relay, args=(sys.stdin.buffer, process.stdin), daemon=True).start()
    threading.Thread(target=relay, args=(process.stdout, sys.stdout.buffer), daemon=True).start()
    try:
        done.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if os.name != "nt":
            # Our dedicated group includes server descendants, never the application.
            os.killpg(os.getpgrp(), signal.SIGKILL)
        # A relay can still be blocked in an SDK pipe. Do not finalize Python's
        # buffered stdin while its daemon thread owns that lock; close all handles.
        os._exit(0)


if __name__ == "__main__":
    main()
