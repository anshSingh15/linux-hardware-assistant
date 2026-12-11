"""Render hardware facts in plain language without model-generated specifications."""

def size(value, *, decimal=False):
    base = 1000 if decimal else 1024
    units = ("B", "kB", "MB", "GB", "TB", "PB") if decimal else ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    index = 0
    number = value
    while number >= base and index < len(units) - 1:
        number /= base
        index += 1
    return f"{number:.3g} {units[index]}"


def memory(data):
    if not data:
        return "I couldn't determine the usable RAM from Linux."
    text = f"Linux has {size(data['usable_bytes'])} of usable RAM."
    if data["available_bytes"] is not None:
        text += f" About {size(data['available_bytes'])} is available for apps right now."
    return text


def memory_topology(data):
    if not data:
        return "I couldn't determine installed modules, available slots, or the board's maximum RAM."
    lines = []
    for index, array in enumerate(data["arrays"], 1):
        prefix = f"Memory array {index}. " if len(data["arrays"]) > 1 else ""
        devices = array["devices"]
        installed = [row for row in devices if row["state"] == "installed"]
        empty = [row for row in devices if row["state"] == "empty"]
        complete = (array["reported_devices"] is not None
                    and len(devices) == array["reported_devices"]
                    and all(row["state"] != "unknown" for row in devices))
        if complete:
            installed_bytes = sum(row["size_bytes"] for row in installed)
            text = (f"Firmware reports {size(installed_bytes)} installed across {len(installed)} of "
                    f"{len(devices)} memory device positions, with {len(empty)} marked empty.")
        elif devices:
            text = (f"I can confirm {len(installed)} populated and {len(empty)} empty firmware "
                    "records. The records are incomplete, so the actual counts and installed capacity are uncertain.")
        else:
            text = "Firmware did not provide per-device records."
            if array["reported_devices"] is not None:
                text += f" The array declares {array['reported_devices']} device positions."
        if array["maximum_bytes"] is not None:
            text += f" Firmware lists a maximum total of {size(array['maximum_bytes'])} for this array."
            if complete and installed_bytes > array["maximum_bytes"]:
                text += " That limit is lower than the reported installed capacity, so I can't confirm it."
            elif complete and empty and installed_bytes < array["maximum_bytes"]:
                headroom = array["maximum_bytes"] - installed_bytes
                text += f" The reported array limit is {size(headroom)} above the installed total."
        else:
            text += " The firmware does not provide an array capacity limit."
        lines.append(prefix + text)

        for row in devices:
            label = row["locator"] or "Unlabeled device"
            parts = []
            if row["state"] == "installed":
                parts.extend([size(row["size_bytes"]), row["memory_type"]])
                if row["configured_speed"]:
                    parts.append(f"running at {row['configured_speed']}")
                if row["rated_speed"]:
                    parts.append(f"rated {row['rated_speed']}")
            else:
                parts.append("empty" if row["state"] == "empty" else "occupancy unknown")
            parts.append(row["form_factor"])
            if row["soldered_reported"]:
                parts.append("reported as onboard or soldered")
            lines.append(f"  - {label}: " + ", ".join(part for part in parts if part))
    lines.append("I can't verify the maximum per stick or whether an empty position is an accessible "
                 "socket from these records. Check the laptop's service manual before buying RAM.")
    return "\n".join(lines)


def cpu(data):
    if not data:
        return "I couldn't determine CPU details."
    text = f"CPU model: {data.get('model') or 'unavailable'}."
    details = []
    for field, label in [
        ("architecture", "architecture"), ("logical_cpus", "logical CPUs reported"),
        ("online_cpus", "online logical CPUs"), ("sockets", "sockets"),
        ("cores_per_socket", "cores per socket"), ("threads_per_core", "threads per core"),
    ]:
        if data.get(field) is not None:
            details.append(f"{label}: {data[field]}")
    if details:
        text += " " + ", ".join(details) + "."
    return text


def storage(data, question=""):
    if not data:
        return "I couldn't identify any disks in this Linux session."
    disks = data["disks"]
    lines = []
    if "nvme" in question.casefold():
        detected = [row["name"] for row in disks if row["transport"] == "nvme"]
        if detected:
            lines.append("Linux sees NVMe storage on " + ", ".join(name or "an unnamed disk" for name in detected) + ".")
        elif any(row["transport"] is None for row in disks):
            lines.append("I couldn't confirm an NVMe drive. Linux does not report the transport for every visible disk.")
        else:
            lines.append("None of the visible disks reports an NVMe transport. An enclosure or VM can hide the underlying interface.")
    for disk in disks:
        transport = disk["transport"]
        medium = {True: "rotational", False: "non-rotational", None: "rotation status unknown"}[disk["rotational"]]
        parts = [disk["model"],
                 size(disk["size_bytes"], decimal=True) if disk["size_bytes"] is not None else "capacity unknown",
                 "NVMe" if transport == "nvme" else transport.upper() if transport else "transport unknown",
                 medium]
        lines.append(f"  - {disk['name'] or 'Unnamed disk'}: " + ", ".join(part for part in parts if part))
    return "\n".join(lines).strip()


def gpu(data):
    if not data:
        return "I couldn't identify a GPU from the PCI hardware visible to Linux."
    lines = ["Linux exposes these PCI graphics controllers:"]
    for row in data["gpus"]:
        label = " ".join(part for part in (row["vendor"], row["model"]) if part) or "unknown model"
        driver = row["driver"] or "unavailable"
        lines.append(f"  - {label} ({row['address'] or 'address unknown'}), kernel driver: {driver}")
    return "\n".join(lines)


def board(data):
    if not data:
        return "I couldn't determine the laptop or motherboard model."
    labels = {
        "manufacturer": "Manufacturer", "system_model": "System model", "board_vendor": "Board vendor",
        "board_name": "Board model", "bios_version": "BIOS version",
    }
    return "\n".join(f"{label}: {data[key]}" for key, label in labels.items() if data.get(key))


RENDERERS = {
    "get_memory_summary": memory, "get_memory_topology": memory_topology,
    "get_cpu_info": cpu, "get_storage_info": storage, "get_gpu_info": gpu, "get_board_info": board,
}
