# Linux Hardware Q&A Assistant

A local CLI for asking about a Linux laptop's RAM, CPU, disks, PCI graphics, and motherboard. It reads the running Linux system. For physical laptop specifications, run it directly on the laptop's Linux installation. A VM, container, or WSL may expose virtual hardware or hide devices.

## Run it

Extract the ZIP and open a terminal in the extracted directory. Use Python 3.11 or newer as a normal user. The project uses the Python standard library, so there is no virtual environment or pip installation step.

```bash
sudo -v && python3 -m hardware_qa --allow-dmi-sudo --trace
```

Try **How much RAM do I have?**, then **Can I add more?**, then **And what about the GPU?** You can also pass a quoted question for a one-shot answer.

```bash
python3 -m hardware_qa --no-model --trace "Is my SSD NVMe?"
```

Enter `/help` for example questions, `/reset` to clear the session and cached readings, or `/quit` to exit. The built-in router supports common wording. Use Ollama to handle more varied natural-language phrasing.

## Enable local LLM tool calling

1. Install [Ollama for Linux](https://docs.ollama.com/linux).
2. Start Ollama on the laptop. If you manage the server manually, run `OLLAMA_NO_CLOUD=1 ollama serve` in a separate terminal. If Ollama is already running as a service, enable local-only mode on that service and restart it. [Ollama's local-only settings](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)
3. Download the local model once, then start the assistant.

   ```bash
   ollama pull qwen2.5:3b
   python3 -m hardware_qa --trace
   ```

The initial model download requires internet access. Subsequent tool selection can run offline with the downloaded model. For the larger supported model, pull `qwen2.5:7b` and pass `--model qwen2.5:7b`. The app connects directly to `127.0.0.1:11434` with no proxy, redirects, or cloud fallback. It sends questions and recent tool names to Ollama. Hardware readings stay in the Python process and are rendered locally. If Ollama is unavailable, the app reports the fallback and uses its built-in router. [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling)

## Optional RAM upgrade details

Linux reports usable RAM through `/proc/meminfo`. Physical module sizes, slot records, and the firmware's advertised total memory limit come from SMBIOS, when exposed.

On Debian or Ubuntu, install the optional tools with:

```bash
sudo apt install util-linux pciutils dmidecode
```

On other distros, use the equivalent packages from your distribution. If the default RAM topology probe fails with a permissions error and your account is authorized to use sudo, enable the optional read from the same terminal:

```bash
sudo -v
python3 -m hardware_qa --allow-dmi-sudo --trace "Can I add more RAM?"
```

Omit the question to use this option in an interactive session. After trying the ordinary probe, the flag permits a non-interactive retry of only `dmidecode --type 16,17` with the discovered system binary. It uses existing sudo permissions and credentials. The app never requests a password, modifies sudoers or runs the chat as root. If the authorization expires or firmware data is missing, the assistant can still show usable RAM and explain which physical details it could not confirm.

An SMBIOS array maximum applies to the array as a whole. Empty positions can represent unpopulated or inaccessible locations. The app reports what firmware says without deriving a per-stick limit or treating every position as a replaceable socket. For purchasing decisions, compare those observations with the laptop's service manual.

## How the assignment requirements are implemented

| Requirement | Implementation |
| --- | --- |
| Local chat | Interactive CLI and one-shot questions with the same session logic. |
| LLM tool calling | Ollama receives six named, zero-argument inspection functions. The client validates the returned tool names and arguments before dispatch. It ignores free-form model text. |
| Read-only inspection | Fixed commands, direct argument vectors, a fixed system search path, a five-second command timeout, and bounded reads of fixed Linux hardware interfaces. Questions never become command arguments, file paths, or flags. |
| Structured evidence | Probes normalize command and kernel data into dictionaries. The CLI renders plain-language answers and lists sources. `--trace` shows the routing choice and normalized JSON. |
| Follow-ups | The session remembers recent questions and tool names. Successful hardware readings other than live RAM totals are cached for up to 60 seconds. |
| Portability | CPU falls back to `/proc/cpuinfo` and system counters, disks to `/sys/block`, GPU names to PCI identifiers, and physical RAM details to a usable-memory summary when topology is unavailable. |
| Accuracy | Rendering is deterministic. Values missing from system data stay unknown. Storage capacity uses decimal units and RAM uses binary units. A non-rotational flag alone does not establish that a disk uses NVMe. |

Each turn gives the local model the recent conversational context and a fixed set of tool schemas. The application executes validated selections once, then formats the resulting evidence. The small model handles intent selection, while the application controls all hardware claims and privilege decisions. Hardware inspection is limited to the supported domains. The app does not inspect GPU VRAM, sensor temperatures, disk health, or per-filesystem usage.

## Verification

```bash
python3 -m unittest discover -s tests -v
```

Tests exercise firmware parsing, NVMe identification, permission handling, tool validation, the Ollama HTTP contract with a simulated response, follow-up context, and the normal CLI entry point.
