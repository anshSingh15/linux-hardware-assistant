import json
import os
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

from hardware_qa.answers import memory_topology, storage
from hardware_qa.chat import Chat, ModelUnavailable, ollama_route, validated_tools
from hardware_qa.hardware import Hardware, Reading, parse_memory_topology

GIB = 1024**3
DMI = """# dmidecode 3.5
Handle 0x000A, DMI type 16, 23 bytes
Physical Memory Array
    Maximum Capacity: 64 GB
    Use: System Memory
    Number Of Devices: 2

Handle 0x000B, DMI type 17, 92 bytes
Memory Device
    Array Handle: 0x000A
    Size: 16 GB
    Locator: DIMM0
    Form Factor: SODIMM
    Type: DDR5
    Speed: 5600 MT/s
    Configured Memory Speed: 4800 MT/s

Handle 0x000C, DMI type 17, 92 bytes
Memory Device
    Array Handle: 0x000A
    Size: No Module Installed
    Locator: DIMM1

Handle 0x000D, DMI type 16, 23 bytes
Physical Memory Array
    Use: Video Memory
    Maximum Capacity: 8 GB
    Number Of Devices: 1

Handle 0x000E, DMI type 17, 92 bytes
Memory Device
    Array Handle: 0x000D
    Size: 8 GB
    Locator: VRAM0
"""


def tool_call(name, arguments=None):
    return {"function": {"name": name, "arguments": {} if arguments is None else arguments}}


class HardwareTests(unittest.TestCase):
    def test_memory_topology_associates_devices_to_system_memory(self):
        data = parse_memory_topology(DMI)
        self.assertEqual(len(data["arrays"]), 1)
        array = data["arrays"][0]
        self.assertEqual(array["maximum_bytes"], 64 * GIB)
        self.assertEqual(array["devices"][0]["size_bytes"], 16 * GIB)
        self.assertEqual(array["devices"][0]["configured_speed"], "4800 MT/s")
        self.assertEqual(array["devices"][1]["state"], "empty")
        answer = memory_topology(data)
        self.assertIn("16 GiB installed across 1 of 2", answer)
        self.assertIn("maximum total of 64 GiB", answer)
        self.assertIn("can't verify the maximum per stick", answer)

    def test_unknown_dmi_size_and_soldered_form_factor(self):
        sample = DMI.replace("Size: 16 GB", "Size: Unknown").replace("Form Factor: SODIMM", "Form Factor: Row Of Chips")
        data = parse_memory_topology(sample)
        self.assertTrue(data["arrays"][0]["devices"][0]["soldered_reported"])
        self.assertIn("incomplete", memory_topology(data))

    def test_storage_handles_nvme_and_unknown_transport(self):
        data = {"disks": [
            Hardware.block_device({"name": "nvme0n1", "size": 512_000_000_000, "rota": False}),
            Hardware.block_device({"name": "vda", "rota": "0"}),
        ]}
        self.assertIn("sees NVMe storage on nvme0n1", storage(data, "Is my SSD NVMe?"))
        self.assertIn("512 GB", storage(data))
        self.assertIn("couldn't confirm", storage({"disks": data["disks"][1:]}, "NVMe?"))

    def test_lscpu_fields_are_normalized(self):
        sample = (
            "Architecture: x86_64\nCPU(s): 12\nModel name: Example CPU\n"
            "Socket(s): 1\nCore(s) per socket: 6\nThread(s) per core: 2\n"
        )
        probe = Hardware()
        with patch.object(probe, "command", return_value=(sample, "")):
            reading = probe.cpu()
        self.assertEqual(reading.source, "lscpu")
        self.assertEqual(reading.data["model"], "Example CPU")
        self.assertEqual(reading.data["cores_per_socket"], 6)

    def test_pci_class_filters_non_graphics_devices(self):
        sample = (
            '0000:00:02.0 "VGA compatible controller [0300]" "Example [8086]" "Graphics [1234]"\n'
            '0000:00:14.0 "USB controller [0c03]" "Example [8086]" "USB [5678]"\n'
        )
        probe = Hardware()
        with patch.object(probe, "command", return_value=(sample, "")), patch("hardware_qa.hardware.Path.glob", return_value=[]):
            reading = probe.gpu()
        self.assertEqual(len(reading.data["gpus"]), 1)
        self.assertEqual(reading.data["gpus"][0]["model"], "Graphics [1234]")

    def test_command_denies_elevated_non_memory_probe(self):
        probe = Hardware(allow_dmi_sudo=True)
        probe.programs["cpu"] = "/usr/bin/lscpu"
        probe.sudo = "/usr/bin/sudo"
        with patch("hardware_qa.hardware.subprocess.run") as run:
            self.assertEqual(probe.command("cpu", elevated=True)[0], "")
            run.assert_not_called()

    def test_elevated_command_uses_fixed_arguments_and_no_shell(self):
        probe = Hardware(allow_dmi_sudo=True)
        probe.programs["memory_topology"] = "/usr/sbin/dmidecode"
        probe.sudo = "/usr/bin/sudo"
        failed = subprocess.CompletedProcess([], 1, "", "Permission denied")
        okay = subprocess.CompletedProcess([], 0, DMI, "")
        with patch("hardware_qa.hardware.subprocess.run", side_effect=[failed, okay]) as run:
            self.assertTrue(probe.memory_topology().data)
            args, kwargs = run.call_args
            self.assertEqual(args[0], ["/usr/bin/sudo", "-n", "--", "/usr/sbin/dmidecode", "--type", "16,17"])
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_missing_dmidecode_returns_unavailable(self):
        probe = Hardware()
        probe.programs["memory_topology"] = None
        reading = probe.memory_topology()
        self.assertEqual(reading.data, {})
        self.assertIn("dmidecode is unavailable", reading.note)


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.probe = Mock(spec=Hardware)
        self.probe.memory.return_value = Reading("/proc/meminfo", {"usable_bytes": 15 * GIB, "available_bytes": 8 * GIB})
        self.probe.memory_topology.return_value = Reading("dmidecode", parse_memory_topology(DMI))
        self.probe.gpu.return_value = Reading("lspci", {"gpus": [
            {"vendor": "Intel", "model": "Graphics", "address": "0000:00:02.0", "driver": "i915"},
        ]})

    def test_follow_ups_switch_topics_and_reuse_evidence(self):
        chat = Chat(self.probe, model=None)
        self.assertIn("15 GiB", chat.respond("How much RAM do I have?"))
        self.assertIn("16 GiB installed", chat.respond("Can I add more?"))
        self.assertIn("Intel Graphics", chat.respond("and what about the GPU?"))
        self.assertIn("i915", chat.respond("Tell me more"))
        self.probe.gpu.assert_called_once()
        chat.reset()
        self.assertIn("Ask me about", chat.respond("Tell me more"))

    def test_model_can_route_without_keyword_match(self):
        chat = Chat(self.probe, trace=True)
        with patch("hardware_qa.chat.ollama_route", return_value=[tool_call("get_gpu_info")]):
            answer = chat.respond("What renders the picture?")
        self.assertIn("[routing] Ollama", answer)
        self.assertIn("Intel Graphics", answer)

    def test_bad_calls_do_not_become_commands(self):
        calls = [
            tool_call("get_gpu_info", {"command": "arbitrary"}),
            tool_call("unknown_tool"),
            tool_call(["get_gpu_info"]),
            {"function": 3},
            tool_call("get_gpu_info"),
            tool_call("get_gpu_info"),
        ]
        self.assertEqual(validated_tools(calls), ["get_gpu_info"])

    def test_local_model_request_and_response_contract(self):
        client = MagicMock()
        response = client.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "message": {"content": "untrusted model text", "tool_calls": [tool_call("get_gpu_info")]},
        }).encode()
        with patch("hardware_qa.chat.http.client.HTTPConnection", return_value=client) as connection:
            calls = ollama_route("And the graphics?", [("How much RAM?", ("get_memory_summary",))], "qwen2.5:3b")
        connection.assert_called_once_with("127.0.0.1", 11434, timeout=45)
        method, path, payload, _ = client.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/chat"))
        request = json.loads(payload)
        self.assertFalse(request["stream"])
        self.assertIn("get_memory_summary", request["messages"][2]["content"])
        self.assertTrue(all(tool["function"]["parameters"]["properties"] == {} for tool in request["tools"]))
        self.assertEqual(validated_tools(calls), ["get_gpu_info"])
        client.close.assert_called_once()

    def test_model_unavailable_falls_back_and_preserves_uncertainty(self):
        self.probe.memory_topology.return_value = Reading("dmidecode", note="Permission unavailable.")
        with patch("hardware_qa.chat.ollama_route", side_effect=ModelUnavailable("Offline.")):
            answer = Chat(self.probe).respond("Can I add more RAM?")
        self.assertIn("Using built-in routing", answer)
        self.assertIn("couldn't determine installed modules", answer)
        self.assertIn("Linux reports 15 GiB of usable RAM", answer)

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "needs an unprivileged Linux user")
    def test_cli_entry_point(self):
        result = subprocess.run(
            [sys.executable, "-m", "hardware_qa", "--no-model", "How much RAM is available?"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("Source: /proc/meminfo", result.stdout)


if __name__ == "__main__":
    unittest.main()
