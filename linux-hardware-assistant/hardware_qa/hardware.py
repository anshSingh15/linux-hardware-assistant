"""Fixed, read-only Linux hardware probes and their normalized outputs."""

import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/run/current-system/sw/bin"
COMMANDS = {
    "cpu": ("lscpu",),
    "storage": ("lsblk", "-b", "-d", "-J", "-o", "NAME,SIZE,TYPE,MODEL,ROTA,TRAN"),
    "pci": ("lspci", "-D", "-mm", "-nn"),
    "memory_topology": ("dmidecode", "--type", "16,17"),
}
UNKNOWN = {"", "unknown", "not specified", "not provided", "n/a", "none", "to be filled by o.e.m."}


@dataclass
class Reading:
    source: str
    data: dict = field(default_factory=dict)
    note: str = ""


def clean(value):
    """Remove terminal control characters and common firmware placeholders."""
    if not isinstance(value, str):
        return None
    value = "".join(char for char in value if char.isprintable()).strip()[:200]
    return None if value.casefold() in UNKNOWN else value


def integer(value):
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def read(path, limit=65536):
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def sections(text):
    return [
        dict((key.strip(), value.strip()) for key, value in
             (line.split(":", 1) for line in block.splitlines() if ":" in line))
        for block in re.split(r"\n\s*\n", text.strip())
    ]


def capacity(value):
    match = re.fullmatch(r"(\d+)\s*(kB|MB|GB|TB)", value or "", re.IGNORECASE)
    if not match:
        return None
    powers = {"kb": 1, "mb": 2, "gb": 3, "tb": 4}
    return int(match[1]) * 1024 ** powers[match[2].lower()] or None


def parse_memory_topology(text):
    """Link Type 17 devices to Type 16 system-memory arrays by handle."""
    arrays = {}
    records = []
    pattern = r"^Handle (0x[0-9A-Fa-f]+), DMI type (16|17),[^\n]*\n"
    parts = re.split(pattern, text, flags=re.MULTILINE)
    for handle, kind, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        fields = sections(body)[0]
        if kind == "16" and fields.get("Use") == "System Memory":
            arrays[handle.lower()] = {
                "maximum_bytes": capacity(fields.get("Maximum Capacity")),
                "reported_devices": integer(fields.get("Number Of Devices")),
                "devices": [],
            }
        elif kind == "17":
            records.append(fields)

    for fields in records:
        array = arrays.get(fields.get("Array Handle", "").lower())
        if array is None:
            continue
        size = fields.get("Size")
        size_bytes = capacity(size)
        empty = size == "No Module Installed"
        form = clean(fields.get("Form Factor"))
        detail = fields.get("Type Detail", "").casefold()
        array["devices"].append({
            "locator": clean(fields.get("Locator")),
            "state": "empty" if empty else "installed" if size_bytes else "unknown",
            "size_bytes": size_bytes,
            "form_factor": form,
            "soldered_reported": (
                bool(form and form.casefold() in {"row of chips", "die", "chip", "bga", "fbga"})
                or "soldered" in detail
            ),
            "memory_type": clean(fields.get("Type")),
            "rated_speed": clean(fields.get("Speed")),
            "configured_speed": clean(fields.get("Configured Memory Speed")
                                      or fields.get("Configured Clock Speed")),
        })
    return {"arrays": list(arrays.values())} if arrays else {}


class Hardware:
    def __init__(self, allow_dmi_sudo=False):
        self.allow_dmi_sudo = allow_dmi_sudo
        self.programs = {
            name: shutil.which(argv[0], path=SYSTEM_PATH)
            for name, argv in COMMANDS.items()
        }
        self.sudo = shutil.which("sudo", path=SYSTEM_PATH) if allow_dmi_sudo else None

    def command(self, name, *, elevated=False):
        """Only application code supplies a command ID or requests elevation."""
        program = self.programs[name]
        if not program:
            return "", f"{COMMANDS[name][0]} is unavailable."
        argv = [program, *COMMANDS[name][1:]]
        if elevated:
            if name != "memory_topology" or not self.sudo:
                return "", "Elevated memory inspection is unavailable."
            argv = [self.sudo, "-n", "--", *argv]
        try:
            result = subprocess.run(
                argv, shell=False, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=5, cwd="/",
                env={"PATH": SYSTEM_PATH, "LANG": "C", "LC_ALL": "C"},
            )
        except subprocess.TimeoutExpired:
            return "", f"{COMMANDS[name][0]} timed out."
        except OSError:
            return "", f"{COMMANDS[name][0]} could not start."
        if result.returncode:
            return "", f"{COMMANDS[name][0]} exited with status {result.returncode}."
        if len(result.stdout) > 1024 * 1024:
            return "", f"{COMMANDS[name][0]} output was too large to parse."
        return result.stdout, ""

    def memory(self):
        fields = sections(read("/proc/meminfo"))
        fields = fields[0] if fields else {}
        total = capacity(fields.get("MemTotal"))
        available = capacity(fields.get("MemAvailable"))
        if fields.get("MemAvailable") == "0 kB":
            available = 0
        data = {"usable_bytes": total, "available_bytes": available} if total else {}
        return Reading("/proc/meminfo", data, "" if data else "Kernel RAM totals are unavailable.")

    def memory_topology(self):
        text, reason = self.command("memory_topology")
        source = "dmidecode / SMBIOS"
        if reason and self.sudo and self.programs["memory_topology"]:
            text, reason = self.command("memory_topology", elevated=True)
        data = parse_memory_topology(text)
        if data:
            return Reading(source, data)
        note = reason or "Firmware did not expose a system-memory array."
        if self.programs["memory_topology"] and reason and not self.allow_dmi_sudo:
            note += " For permission errors, see the optional RAM topology setup in the README."
        return Reading(source, note=note)

    def cpu(self):
        text, _ = self.command("cpu")
        fields = sections(text)
        fields = fields[0] if fields else {}
        if fields:
            data = {
                "model": clean(fields.get("Model name")),
                "architecture": clean(fields.get("Architecture")),
                "logical_cpus": integer(fields.get("CPU(s)")),
                "sockets": integer(fields.get("Socket(s)")),
                "cores_per_socket": integer(fields.get("Core(s) per socket")),
                "threads_per_core": integer(fields.get("Thread(s) per core")),
            }
            if any(data.values()):
                return Reading("lscpu", data)

        cpuinfo = sections(read("/proc/cpuinfo"))
        model = next((clean(row.get("model name") or row.get("Hardware"))
                      for row in cpuinfo if row.get("model name") or row.get("Hardware")), None)
        logical = integer(os.sysconf("SC_NPROCESSORS_ONLN"))
        return Reading("/proc/cpuinfo and sysconf", {
            "model": model, "architecture": os.uname().machine, "online_cpus": logical,
        })

    def storage(self):
        text, _ = self.command("storage")
        try:
            devices = json.loads(text)["blockdevices"] or []
            disks = [self.block_device(row) for row in devices if row.get("type") == "disk"]
            if disks:
                return Reading("lsblk", {"disks": disks})
        except (ValueError, KeyError, TypeError, AttributeError):
            pass

        disks = []
        for node in sorted(Path("/sys/block").glob("*")):
            if node.name.startswith(("loop", "ram", "zram", "dm-", "md", "sr")):
                continue
            sectors = integer(read(node / "size", 100).strip())
            if not sectors:
                continue
            disks.append(self.block_device({
                "name": node.name, "size": sectors * 512,
                "model": read(node / "device/model", 256),
                "rota": read(node / "queue/rotational", 100).strip(),
            }))
        if disks:
            return Reading("/sys/block", {"disks": disks}, "Some disk transports may be unavailable.")
        return Reading("lsblk and /sys/block", note="No whole disks were visible to this Linux session.")

    @staticmethod
    def block_device(row):
        name = clean(row.get("name"))
        transport = clean(row.get("tran"))
        rota = row.get("rota")
        if transport:
            transport = transport.lower()
        if not transport and name and re.fullmatch(r"nvme\d+(?:c\d+)?n\d+", name):
            transport = "nvme"
        return {
            "name": name, "size_bytes": integer(row.get("size")),
            "model": clean(row.get("model")), "transport": transport,
            "rotational": True if rota in (True, 1, "1") else False if rota in (False, 0, "0") else None,
        }

    def gpu(self):
        text, _ = self.command("pci")
        devices = {}
        for line in text.splitlines():
            try:
                columns = shlex.split(line)
            except ValueError:
                continue
            if len(columns) < 4 or not re.search(r"\[03[0-9a-fA-F]{2}\]$", columns[1]):
                continue
            devices[columns[0]] = {
                "address": clean(columns[0]), "vendor": clean(columns[2]), "model": clean(columns[3]),
                "driver": None,
            }
        had_pci_names = bool(devices)

        for node in sorted(Path("/sys/bus/pci/devices").glob("*")):
            pci_class = read(node / "class", 100).strip()
            if not re.fullmatch(r"0x03[0-9a-fA-F]{4}", pci_class):
                continue
            entry = devices.setdefault(node.name, {
                "address": node.name, "vendor": clean(read(node / "vendor", 100)),
                "model": clean(read(node / "device", 100)), "driver": None,
            })
            try:
                entry["driver"] = clean((node / "driver").readlink().name)
            except OSError:
                pass

        if devices:
            source = "lspci and PCI sysfs" if had_pci_names else "PCI sysfs"
            note = "" if had_pci_names else "Install pciutils for PCI model names."
            return Reading(source, {"gpus": list(devices.values())}, note)
        return Reading("lspci and PCI sysfs", note="No PCI graphics controller was visible. Some systems expose graphics outside PCI.")

    def board(self):
        base = Path("/sys/class/dmi/id")
        data = {
            "manufacturer": clean(read(base / "sys_vendor", 256)),
            "system_model": clean(read(base / "product_name", 256)),
            "board_vendor": clean(read(base / "board_vendor", 256)),
            "board_name": clean(read(base / "board_name", 256)),
            "bios_version": clean(read(base / "bios_version", 256)),
        }
        if not any(data.values()):
            return Reading("DMI sysfs", note="System and board identifiers are unavailable.")
        return Reading("DMI sysfs", data)
