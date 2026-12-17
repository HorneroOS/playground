"""Hypervisor adapters for launching ephemeral HorneroOS KVM sessions."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from hornero_playground.config import ALLOWED_EDITIONS, OrchestratorConfig

SESSION_ID_RE = re.compile(r"^[a-f0-9]{16,32}$")
LOGGER = logging.getLogger("hornero_playground.hypervisor")


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _validate_identifiers(session_id: str, edition: str) -> None:
    if not SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(f"Invalid session_id: {session_id!r}")
    if edition not in ALLOWED_EDITIONS:
        raise ValueError(f"Invalid edition: {edition!r}")


@dataclass(slots=True)
class VmHandle:
    """Handle to a running or dry-run VM session."""

    session_id: str
    edition: str
    overlay_path: Path
    vars_path: Path | None
    stream_port: int
    argv: tuple[str, ...]
    pid: int | None = None
    process: subprocess.Popen[bytes] | None = field(default=None, repr=False)
    overlay_root: Path | None = None
    display_resolution: tuple[int, int] = (1280, 800)


class HypervisorAdapter(Protocol):
    """Protocol implemented by hypervisor backends."""

    def start_session(
        self,
        session_id: str,
        edition: str,
        config: OrchestratorConfig,
        *,
        display_resolution: tuple[int, int] | None = None,
    ) -> VmHandle: ...

    def stop_session(self, handle: VmHandle) -> None: ...

    def reset_session(
        self, handle: VmHandle, config: OrchestratorConfig
    ) -> VmHandle: ...


def reconcile_orphan_overlays(
    overlay_dir: Path,
    active_session_ids: set[str],
    *,
    dry_run: bool = False,
) -> list[str]:
    """Detect and clean orphan session directories, PIDs, and systemd scopes."""
    if not overlay_dir.exists() or not overlay_dir.is_dir():
        return []

    overlay_root = overlay_dir.resolve()
    cleaned: list[str] = []
    for entry in sorted(overlay_root.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            continue
        sid = entry.name
        if not SESSION_ID_RE.fullmatch(sid) or sid in active_session_ids:
            continue

        resolved = entry.resolve()
        if not resolved.is_relative_to(overlay_root) or resolved == overlay_root:
            continue

        pid_file = resolved / "qemu.pid"
        if not dry_run and pid_file.is_file() and not pid_file.is_symlink():
            with contextlib.suppress(OSError, ValueError):
                raw_pid = pid_file.read_text(encoding="utf-8").strip()
                pid = int(raw_pid)
                if pid > 1:
                    cmdline_path = Path(f"/proc/{pid}/cmdline")
                    is_qemu = False
                    if cmdline_path.is_file():
                        cmdline = cmdline_path.read_bytes().decode("utf-8", errors="ignore")
                        is_qemu = "qemu-system" in cmdline and sid[:8] in cmdline
                    if is_qemu:
                        os.kill(pid, signal.SIGTERM)

        if not dry_run and shutil.which("systemctl") is not None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["systemctl", "--user", "stop", f"hornero-pg-{sid}.scope"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )

        shutil.rmtree(resolved, ignore_errors=True)
        cleaned.append(sid)
    return cleaned


class QemuKvmAdapter:
    """Launches ephemeral CoW QCOW2 overlays inside memory-capped QEMU/KVM."""

    def __init__(self, *, use_systemd_scope: bool | None = None) -> None:
        self._use_systemd_scope = use_systemd_scope

    def _has_systemd_run(self) -> bool:
        if self._use_systemd_scope is not None:
            return self._use_systemd_scope
        return shutil.which("systemd-run") is not None

    def build_qemu_argv(
        self,
        *,
        session_id: str,
        edition: str,
        overlay_path: Path,
        vars_path: Path | None,
        qmp_sock: Path,
        serial_log: Path,
        stream_port: int,
        config: OrchestratorConfig,
        display_resolution: tuple[int, int] = (1280, 800),
    ) -> list[str]:
        """Build the exact QEMU argv following HorneroOS/qa cgroup & VirGL conventions."""
        _validate_identifiers(session_id, edition)
        xres, yres = display_resolution
        argv: list[str] = []
        if self._has_systemd_run():
            memory_max_mb = config.ram_mb + 1200  # Host VirGL headroom matching HorneroOS/qa
            argv.extend(
                [
                    "systemd-run",
                    "--user",
                    "--scope",
                    "--quiet",
                    f"--unit=hornero-pg-{session_id}",
                    "-p",
                    f"MemoryMax={memory_max_mb}M",
                    "-p",
                    "MemorySwapMax=0",
                    "--",
                ]
            )

        if config.egress_mode == "restrict":
            netdev = f"user,id=net0,restrict=on,hostfwd=tcp:127.0.0.1:{stream_port}-:5900"
        else:
            LOGGER.warning(
                "egress_mode='filtered' allows SLIRP egress; host nftables/netns isolation is "
                "required and host loopback 10.0.2.2:{%s,6080} ports are blocked via guestfwd",
                config.port,
            )
            netdev = (
                f"user,id=net0,hostfwd=tcp:127.0.0.1:{stream_port}-:5900,"
                f"guestfwd=tcp:10.0.2.2:{config.port}-cmd:/bin/false,"
                "guestfwd=tcp:10.0.2.2:6080-cmd:/bin/false"
            )

        argv.extend(
            [
                "qemu-system-x86_64",
                "-enable-kvm",
                "-cpu",
                "host",
                "-name",
                f"hornero-playground-{edition}-{session_id[:8]}",
                "-machine",
                "q35",
                "-smp",
                str(config.vcpus),
                "-m",
                str(config.ram_mb),
                "-device",
                f"virtio-vga-gl,id=hxgpu0,xres={xres},yres={yres}",
                "-display",
                "egl-headless,gl=on",
                "-drive",
                f"file={overlay_path},format=qcow2,if=virtio",
                "-netdev",
                netdev,
                "-device",
                "virtio-net-pci,netdev=net0",
                "-audiodev",
                "none,id=snd0",
                "-device",
                "ich9-intel-hda",
                "-device",
                "hda-duplex,audiodev=snd0",
                "-serial",
                f"file:{serial_log}",
                "-qmp",
                f"unix:{qmp_sock},server,nowait",
                "-usb",
                "-device",
                "qemu-xhci",
                "-device",
                "usb-tablet",
                "-device",
                "usb-kbd",
            ]
        )
        if vars_path is not None:
            argv.extend(
                [
                    "-drive",
                    f"if=pflash,format=raw,readonly=on,file={config.ovmf_code_path}",
                    "-drive",
                    f"if=pflash,format=raw,file={vars_path}",
                ]
            )
        return argv

    def start_session(
        self,
        session_id: str,
        edition: str,
        config: OrchestratorConfig,
        *,
        display_resolution: tuple[int, int] | None = None,
    ) -> VmHandle:
        _validate_identifiers(session_id, edition)
        if not config.base_image_path.is_file():
            raise FileNotFoundError(f"Base QCOW2 image not found: {config.base_image_path}")

        res = display_resolution or (1280, 800)
        overlay_root = config.overlay_dir.resolve()
        overlay_root.mkdir(parents=True, exist_ok=True)
        session_dir = (overlay_root / session_id).resolve()
        if not session_dir.is_relative_to(overlay_root):
            raise ValueError("Overlay path escaped overlay_dir")
        session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(session_dir, 0o700)

        overlay_path = session_dir / "disk.qcow2"
        qmp_sock = session_dir / "qmp.sock"
        serial_log = session_dir / "serial.log"
        pid_file = session_dir / "qemu.pid"
        vars_path: Path | None = None

        try:
            subprocess.run(
                [
                    "qemu-img",
                    "create",
                    "-q",
                    "-f",
                    "qcow2",
                    "-F",
                    "qcow2",
                    "-b",
                    str(config.base_image_path),
                    str(overlay_path),
                ],
                check=True,
                shell=False,
            )

            if config.ovmf_code_path.is_file() and config.ovmf_vars_template.is_file():
                vars_path = session_dir / "OVMF_VARS.4m.fd"
                shutil.copyfile(config.ovmf_vars_template, vars_path)

            stream_port = _free_local_port()
            argv = self.build_qemu_argv(
                session_id=session_id,
                edition=edition,
                overlay_path=overlay_path,
                vars_path=vars_path,
                qmp_sock=qmp_sock,
                serial_log=serial_log,
                stream_port=stream_port,
                config=config,
                display_resolution=res,
            )
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
            pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
        except Exception:
            shutil.rmtree(session_dir, ignore_errors=True)
            raise

        return VmHandle(
            session_id=session_id,
            edition=edition,
            overlay_path=overlay_path,
            vars_path=vars_path,
            stream_port=stream_port,
            argv=tuple(argv),
            pid=proc.pid,
            process=proc,
            overlay_root=overlay_root,
            display_resolution=res,
        )

    def stop_session(self, handle: VmHandle) -> None:
        if handle.process is not None:
            with contextlib.suppress(OSError):
                handle.process.terminate()
            try:
                handle.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    handle.process.kill()
                    handle.process.wait(timeout=3)

        if "systemd-run" in handle.argv and shutil.which("systemctl") is not None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["systemctl", "--user", "stop", f"hornero-pg-{handle.session_id}.scope"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )

        session_dir = handle.overlay_path.parent.resolve()
        if handle.overlay_root is not None:
            overlay_root = handle.overlay_root.resolve()
            if not session_dir.is_relative_to(overlay_root) or session_dir == overlay_root:
                LOGGER.error("Refusing to remove session_dir outside overlay_root: %s", session_dir)
                return
        shutil.rmtree(session_dir, ignore_errors=True)

    def reset_session(
        self, handle: VmHandle, config: OrchestratorConfig
    ) -> VmHandle:
        """Tear down the current VM + CoW overlay and boot a fresh overlay."""
        self.stop_session(handle)
        return self.start_session(
            handle.session_id,
            handle.edition,
            config,
            display_resolution=handle.display_resolution,
        )


class DryRunHypervisorAdapter:
    """Hermetic in-memory hypervisor adapter for dry-run mode and tests."""

    def __init__(self, *, base_port: int = 26000) -> None:
        self._next_port = base_port
        self.started: list[VmHandle] = []
        self.stopped: list[str] = []
        self.reset_calls: list[str] = []
        self._qemu_builder = QemuKvmAdapter(use_systemd_scope=True)

    def start_session(
        self,
        session_id: str,
        edition: str,
        config: OrchestratorConfig,
        *,
        display_resolution: tuple[int, int] | None = None,
    ) -> VmHandle:
        _validate_identifiers(session_id, edition)
        res = display_resolution or (1280, 800)
        port = self._next_port
        self._next_port += 1
        session_dir = config.overlay_dir / session_id
        overlay_path = session_dir / "disk.qcow2"
        vars_path = session_dir / "OVMF_VARS.4m.fd"
        argv = self._qemu_builder.build_qemu_argv(
            session_id=session_id,
            edition=edition,
            overlay_path=overlay_path,
            vars_path=vars_path,
            qmp_sock=session_dir / "qmp.sock",
            serial_log=session_dir / "serial.log",
            stream_port=port,
            config=config,
            display_resolution=res,
        )
        handle = VmHandle(
            session_id=session_id,
            edition=edition,
            overlay_path=overlay_path,
            vars_path=vars_path,
            stream_port=port,
            argv=tuple(argv),
            pid=None,
            process=None,
            overlay_root=config.overlay_dir,
            display_resolution=res,
        )
        self.started.append(handle)
        return handle

    def stop_session(self, handle: VmHandle) -> None:
        self.stopped.append(handle.session_id)

    def reset_session(
        self, handle: VmHandle, config: OrchestratorConfig
    ) -> VmHandle:
        self.reset_calls.append(handle.session_id)
        self.stop_session(handle)
        return self.start_session(
            handle.session_id,
            handle.edition,
            config,
            display_resolution=handle.display_resolution,
        )
