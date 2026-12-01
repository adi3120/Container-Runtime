# Goal
#
# docker run image <cmd> <params>
# python3 main.py run <cmd> <params>

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def unmount(path):
    libc = ctypes.CDLL(None, use_errno=True)

    result = libc.umount2(
        os.fsencode(path),
        0,
    )

    if result != 0:
        error_number = ctypes.get_errno()
        raise OSError(
            error_number,
            os.strerror(error_number),
            str(path),
        )


def run():
    args = sys.argv[2:]
    print(f"Running {args} as {os.getpid()}")

    host_uid = os.getuid()
    host_gid = os.getgid()

    os.unshare(os.CLONE_NEWUSER)

    with open("/proc/self/uid_map", "w") as f:
        f.write(f"0 {host_uid} 1")

    with open("/proc/self/setgroups", "w") as f:
        f.write("deny\n")

    with open("/proc/self/gid_map", "w") as f:
        f.write(f"0 {host_gid} 1")

    os.unshare(os.CLONE_NEWNS)

    # Prevent mounts from propagating back to the host.
    subprocess.run(
        ["mount", "--make-rprivate", "/"],
        check=True,
    )

    project_dir = Path(__file__).resolve().parent
    base_rootfs = Path("/home/kali/Downloads/ubuntu-fs-new")
    runtime_parent = project_dir / "runtime"
    runtime_parent.mkdir(exist_ok=True)

    container_dir = Path(
        tempfile.mkdtemp(
            prefix="container-",
            dir=runtime_parent,
        )
    )

    upper = container_dir / "upper"
    work = container_dir / "work"
    merged = container_dir / "merged"

    upper.mkdir()
    work.mkdir()
    merged.mkdir()

    subprocess.run(
        [
            "mount",
            "-t",
            "overlay",
            "overlay",
            "-o",
            f"lowerdir={base_rootfs},upperdir={upper},workdir={work}",
            merged,
        ],
        check=True,
    )

    try:
        os.unshare(os.CLONE_NEWUTS | os.CLONE_NEWPID)

        subprocess.run(
            [
                sys.executable,
                os.path.abspath(__file__),
                "child",
                merged,
                *args,
            ]
        )
    finally:
        unmount(merged)

        shutil.rmtree(
            container_dir,
            ignore_errors=True,
        )


def child():
    rootfs = sys.argv[2]
    args = sys.argv[3:]

    print(f"Running {args} as {os.getpid()}")

    os.system("hostname isolated-host")
    os.chroot(rootfs)
    os.chdir("/")

    subprocess.run(
        ["mount", "-t", "proc", "proc", "/proc"],
        check=True,
    )

    try:
        subprocess.run(args)
    finally:
        subprocess.run(
            ["umount", "/proc"],
            check=False,
        )


def main():
    if len(sys.argv) <= 1:
        print("Bad Command!")
        return

    cmd = sys.argv[1]

    if cmd == "run":
        run()
    elif cmd == "child":
        child()
    else:
        print("Bad Command!")


if __name__ == "__main__":
    main()
