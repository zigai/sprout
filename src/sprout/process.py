from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

_ORIGINAL_SUBPROCESS_RUN = subprocess.run


def _terminate_process_group(process: subprocess.Popen[str]) -> None:
    if sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
    else:
        # Grandchildren inherit the output pipes, so communicate() blocks until the whole tree dies.
        taskkill = Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"
        subprocess.call(
            [str(taskkill), "/F", "/T", "/PID", str(process.pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        process.kill()


def run_subprocess(
    command: list[str],
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    timeout: float | None = None,
    check: bool = False,
    subprocess_run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> subprocess.CompletedProcess[str]:
    runner = subprocess_run if subprocess_run is not None else subprocess.run
    if runner is not _ORIGINAL_SUBPROCESS_RUN:
        if input_text is not None:
            return runner(
                command,
                cwd=cwd,
                check=check,
                capture_output=True,
                text=True,
                timeout=timeout,
                input=input_text,
            )

        return runner(
            command,
            cwd=cwd,
            check=check,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    stdin_mode = subprocess.DEVNULL if input_text is None else subprocess.PIPE
    process = subprocess.Popen(
        command,
        cwd=cwd,
        stdin=stdin_mode,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=sys.platform != "win32",
    )
    try:
        stdout, stderr = process.communicate(input=input_text, timeout=timeout)
    except BaseException:
        _terminate_process_group(process)
        process.communicate()
        raise

    if check and process.returncode != 0:
        raise subprocess.CalledProcessError(
            process.returncode,
            command,
            output=stdout,
            stderr=stderr,
        )

    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


__all__ = ["run_subprocess"]
