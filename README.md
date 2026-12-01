# container-runtime

`container-runtime` is a small, educational Linux container runtime written in Python. It builds a container-like execution environment directly from Linux primitives instead of using Docker, Podman, or another existing runtime.

The project currently supports:

- rootless user and group ID mapping;
- isolated mount, hostname, and process-ID namespaces;
- a disposable writable filesystem using OverlayFS;
- `chroot` into an Ubuntu root filesystem;
- a container-specific `/proc` filesystem;
- automatic unmounting and removal of temporary container data.

The current interface is:

```bash
python3 main.py run <command> [arguments...]
```

For example:

```bash
python3 main.py run /bin/bash
python3 main.py run /bin/hostname
python3 main.py run /usr/bin/id
```

> [!WARNING]
> This is a learning project, not a production security boundary. It does not yet implement resource limits, a network namespace, seccomp filtering, capability reduction, or all of the other protections used by production container runtimes. Do not use it to execute hostile or untrusted code.

## How it works

The runtime combines several Linux features:

| Feature | Purpose |
| --- | --- |
| User namespace | Makes the ordinary host user appear as UID/GID 0 inside the container |
| Mount namespace | Gives the container an isolated mount table |
| UTS namespace | Gives the container an independent hostname |
| PID namespace | Gives the first container process PID 1 |
| OverlayFS | Adds a disposable writable layer above the Ubuntu base filesystem |
| `chroot` | Changes the filesystem tree that the container process sees as `/` |
| procfs | Gives container processes a `/proc` view associated with their PID namespace |

The process flow is:

```text
host user
   |
   |  python3 main.py run /bin/bash
   v
run()
   |- create and configure a user namespace
   |- create a private mount namespace
   |- create upper, work, and merged directories
   |- mount OverlayFS at merged
   |- create UTS and PID namespaces
   `- start a re-executed Python child
          |
          v
       child() -- PID 1 inside the container
          |- set the container hostname
          |- chroot into the merged OverlayFS view
          |- mount procfs at /proc
          |- run the requested command
          `- unmount /proc

run()
   |- unmount OverlayFS without creating another process
   `- delete the temporary container directory
```

## Filesystem model

The Ubuntu root filesystem is used as the OverlayFS lower layer. Each invocation creates its own temporary directories:

```text
runtime/
└── container-<random-id>/
    ├── upper/
    ├── work/
    └── merged/
```

- `lowerdir` is the existing Ubuntu root filesystem. OverlayFS reads the base files from it.
- `upperdir` stores files created or changed by this container.
- `workdir` is private scratch space used internally by OverlayFS. The runtime must not place its own files there.
- `merged` is the combined view of `lowerdir` and `upperdir`. The child uses this directory as its root filesystem.

If `/hello.txt` is created inside the container, it appears in `upper/hello.txt`. It is visible through `merged/hello.txt`, but it is not written into the Ubuntu base root filesystem.

When the command exits, the runtime unmounts `merged` and deletes the unique `container-<random-id>` directory. Consequently, the writable layer is disposable.

## Requirements

The runtime must be run on Linux. It relies directly on Linux namespaces, procfs, and OverlayFS and will not run natively on macOS or Windows.

The current implementation expects:

- a Linux kernel with user namespaces, PID namespaces, UTS namespaces, mount namespaces, and OverlayFS enabled;
- unprivileged user namespaces permitted by the host configuration;
- Python with `os.unshare()` and the required `CLONE_NEW*` constants (the project is currently tested with Python 3.13);
- `mount` and `umount` from `util-linux`;
- an extracted Ubuntu root filesystem containing the command being executed.

On Debian, Ubuntu, or Kali, install the user-space requirements with:

```bash
sudo apt update
sudo apt install python3 util-linux tar wget
```

### Enabling OverlayFS

First check whether the kernel already exposes OverlayFS:

```bash
grep overlay /proc/filesystems
```

Expected output includes:

```text
nodev	overlay
```

If it is not listed, load the kernel module for the current boot and check again:

```bash
sudo modprobe overlay
grep overlay /proc/filesystems
```

`modprobe overlay` asks the kernel to load the OverlayFS module. It does not mount a filesystem or create the `lower`, `upper`, `work`, or `merged` directories. It only makes the OverlayFS filesystem driver available. `main.py` later uses that driver when it runs `mount -t overlay ...`.

Verify that the module is loaded:

```bash
lsmod | grep '^overlay'
```

To request that OverlayFS be loaded automatically during future boots, create a modules-load configuration file:

```bash
echo overlay | sudo tee /etc/modules-load.d/overlay.conf
```

The file should contain exactly:

```text
overlay
```

Rebooting is not required after running `modprobe`; the persistent configuration only affects subsequent boots. Verify the configuration with:

```bash
cat /etc/modules-load.d/overlay.conf
```

If `grep overlay /proc/filesystems` already succeeds, the runtime does not require any additional OverlayFS enablement.

### Enabling unprivileged user namespaces

Confirm that unprivileged user namespaces are allowed:

```bash
sysctl kernel.unprivileged_userns_clone
```

On systems that expose this setting, a value of `1` means it is enabled.

If the setting exists but is `0`, enable it until the next boot:

```bash
sudo sysctl -w kernel.unprivileged_userns_clone=1
```

To persist that setting, create a dedicated sysctl file:

```bash
echo 'kernel.unprivileged_userns_clone=1' \
  | sudo tee /etc/sysctl.d/99-container-runtime.conf
sudo sysctl --system
```

This sysctl enables ordinary users to create user namespaces. It does not enable OverlayFS itself. Rootless operation requires both a usable OverlayFS driver and permission to create the user namespace used by `main.py`.

## Creating the Ubuntu root filesystem

This runtime needs an extracted Linux filesystem tree, not an ISO installer image and not a virtual-machine disk.

Ubuntu publishes small Ubuntu Base archives for this purpose. Download an archive matching the host CPU architecture from the [Ubuntu Base releases](https://cdimage.ubuntu.com/ubuntu-base/releases/).

For a typical 64-bit Intel or AMD Kali system, select an `amd64` archive. Its filename will have a form similar to:

```text
ubuntu-base-<version>-base-amd64.tar.gz
```

Check the host architecture with:

```bash
dpkg --print-architecture
```

Create the rootfs directory:

```bash
mkdir -p /home/kali/Downloads/ubuntu-fs-new
```

Extract the downloaded archive as the same ordinary user who runs `container-runtime`:

```bash
tar \
  --extract \
  --file /home/kali/Downloads/ubuntu-base-<version>-base-amd64.tar.gz \
  --directory /home/kali/Downloads/ubuntu-fs-new \
  --no-same-owner
```

`--no-same-owner` makes the extracted files belong to the current host user. This matches the runtime's current one-ID user mapping:

```text
container UID 0 -> host UID of the user running main.py
```

This is useful for the current educational, rootless implementation. A more complete runtime would configure subordinate UID/GID ranges so that different users and groups stored in the image retain distinct ownership.

Do not extract over an old rootfs. Create a clean directory when replacing the base image.

Verify the extracted filesystem:

```bash
test -x /home/kali/Downloads/ubuntu-fs-new/bin/bash \
  && echo "rootfs is ready"
```

Also confirm that `/proc` exists as a directory:

```bash
test -d /home/kali/Downloads/ubuntu-fs-new/proc \
  && echo "/proc mount point exists"
```

The current source code uses this hard-coded location:

```python
base_rootfs = Path("/home/kali/Downloads/ubuntu-fs-new")
```

Change that line if the rootfs is stored elsewhere.

## Running the project

From the directory containing `main.py`:

```bash
python3 main.py run /bin/bash
```

The output should resemble:

```text
Running ['/bin/bash'] as <host-visible-pid>
Running ['/bin/bash'] as 1
root@isolated-host:/#
```

The first PID is visible outside the new PID namespace. The re-executed child reports PID 1 because it is the first process inside the container's PID namespace.

Inside the container, inspect the isolation:

```bash
hostname
id
echo $$
cat /proc/self/uid_map
cat /proc/self/gid_map
```

Expected properties:

- the hostname is `isolated-host`;
- the process appears to run as UID and GID 0;
- the container process is PID 1;
- UID 0 maps to the ordinary user's UID on the host;
- GID 0 maps to the ordinary user's GID on the host.

Create a file to test OverlayFS:

```bash
touch /overlay-test
ls -l /overlay-test
```

From another host terminal, inspect the active writable layer:

```bash
find runtime -path '*/upper/overlay-test' -print
```

The file should appear in the active container's `upper` directory. It should not appear in the base rootfs:

```bash
find /home/kali/Downloads/ubuntu-fs-new -name overlay-test -print
```

Exit the container:

```bash
exit
```

The per-container directory should then be removed:

```bash
tree runtime
```

For a clean runtime directory, the result is:

```text
runtime

0 directories, 0 files
```

## Code walkthrough

### `unmount(path)`

The runtime uses `ctypes` to invoke the Linux `umount2` system call directly:

```python
libc = ctypes.CDLL(None, use_errno=True)
result = libc.umount2(os.fsencode(path), 0)
```

This is necessary because `run()` creates a new PID namespace before starting the container child. After PID 1 exits, attempting to launch a new `umount` subprocess in that terminated PID namespace can fail. Calling `umount2` directly does not create another process.

If the system call fails, the function reads `errno` and raises an `OSError` containing the kernel error.

### `run()`

`run()` performs the host-side setup.

It first saves the requested command:

```python
args = sys.argv[2:]
```

It records the ordinary user's UID and GID before entering a new user namespace. The mapping files then make namespace UID/GID 0 refer to that ordinary host account:

```text
0 <host-id> 1
```

The three values mean:

1. start at ID 0 inside the namespace;
2. map it to the current user's ID outside the namespace;
3. map one ID.

Writing `deny` to `/proc/self/setgroups` is required before an unprivileged process writes its GID map. It prevents the process from gaining access through supplementary groups that were not represented by the mapping.

The mount namespace isolates mount-table changes. This command recursively makes existing mounts private:

```bash
mount --make-rprivate /
```

Consequently, the OverlayFS and procfs mounts created by the runtime do not propagate back into the host's mount namespace.

The runtime uses `tempfile.mkdtemp()` to create a unique directory atomically for each invocation. This prevents two simultaneous containers from sharing the same writable layer.

After mounting OverlayFS, `run()` creates the UTS and PID namespaces and re-executes `main.py` in `child` mode. The dynamically generated `merged` path is passed explicitly because the child must use that specific overlay mount as its root.

The `finally` block unmounts the overlay and removes the temporary directory even when the requested command fails.

### `child()`

`child()` reads two different kinds of arguments:

```python
rootfs = sys.argv[2]
args = sys.argv[3:]
```

`rootfs` is the unique `merged` directory supplied by `run()`. The remainder is the command requested by the user.

The child changes the hostname in its UTS namespace, changes its filesystem root to `merged`, and changes its current working directory to the new `/`.

It then mounts procfs:

```bash
mount -t proc proc /proc
```

The arguments mean:

- `mount` performs the mount operation;
- `-t proc` selects the proc pseudo-filesystem type;
- the second `proc` is a conventional source label, not a disk device;
- `/proc` is where the pseudo-filesystem becomes visible.

This mount is created after entering the PID namespace so that tools inside the container see the container's process view through `/proc`.

Finally, the child executes the requested command and unmounts `/proc` before PID 1 exits.

## Current limitations

The current implementation intentionally remains small. It does not yet provide:

- configurable image or rootfs selection—the path is hard-coded;
- a network namespace or network policy;
- CPU, memory, process-count, storage, or execution-time limits;
- cgroups v2 integration;
- seccomp syscall filtering;
- explicit Linux capability reduction;
- `no_new_privs` enforcement;
- a minimal init implementation that forwards signals and reaps orphaned processes;
- `pivot_root()` isolation;
- subordinate UID/GID ranges;
- structured stdout, stderr, exit-code, and timing results;
- durable container state or reusable images;
- robust handling of every partial-setup and cleanup failure.

The base rootfs acts as OverlayFS's lower layer, so container writes are redirected to `upper`. The host directory itself is not globally read-only: another host process could still modify it directly.

`chroot()` changes pathname resolution but is not, by itself, a complete security mechanism. The namespaces and rootless mapping improve isolation, but this runtime must not yet be treated as equivalent to Docker, Podman, or `runc`.

## Roadmap

Likely next steps are:

1. keep a supervisor outside the container PID namespace;
2. implement signal forwarding and orphan-process reaping for PID 1;
3. return the container command's exit status;
4. add execution time, process-count, memory, and CPU limits;
5. add an isolated network namespace with no network by default;
6. set `no_new_privs`, remove unnecessary capabilities, and introduce seccomp;
7. replace the hard-coded rootfs path with an explicit image/rootfs argument;
8. move from `chroot()` to a safer `pivot_root()` design;
9. add tests for isolation, cleanup, and failure paths.

## Project scope

`container-runtime` is intentionally a separate project. A future AI-agent sandbox may use it as its execution engine, but agent-specific policy, tool orchestration, and application behavior do not belong in this repository.

Keeping the runtime separate makes the isolation layer easier to understand, test, and reuse independently.

## License

No license has been selected yet. Add a `LICENSE` file before distributing or accepting external contributions.

