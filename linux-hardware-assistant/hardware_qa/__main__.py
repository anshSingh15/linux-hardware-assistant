import argparse
import os
import sys

from .chat import Chat, MODELS
from .hardware import Hardware

HELP = "Try 'How much RAM do I have?', 'Can I add more RAM?', or 'Is my SSD NVMe?'"
MAX_QUESTION = 1500


def main():
    parser = argparse.ArgumentParser(description="Chat with your Linux laptop about its hardware.")
    parser.add_argument("question", nargs="?", help="Ask one question and exit.")
    parser.add_argument("--no-model", action="store_true", help="Use built-in routing without Ollama.")
    parser.add_argument("--model", choices=MODELS, default=MODELS[0], help="Choose a downloaded Ollama model.")
    parser.add_argument("--allow-dmi-sudo", action="store_true", help="Allow a non-interactive sudo retry only for the fixed RAM probe.")
    parser.add_argument("--trace", action="store_true", help="Show routing, tool name and normalized evidence.")
    options = parser.parse_args()

    if sys.platform != "linux":
        parser.error("Run this assistant on Linux.")
    if os.geteuid() == 0:
        parser.error("Run the assistant as a normal user. See the README for optional RAM inspection permissions.")

    chat = Chat(Hardware(options.allow_dmi_sudo), None if options.no_model else options.model, options.trace)
    if options.question is not None:
        question = options.question.strip()
        if not 1 <= len(question) <= MAX_QUESTION:
            parser.error(f"Enter a question of 1 to {MAX_QUESTION} characters.")
        print(chat.respond(question))
        return

    print("Linux Hardware Q&A")
    print(HELP)
    print("Commands: /help, /reset, /quit")
    while True:
        try:
            question = input("\nYou > ").strip()
            if question in {"/quit", "/exit"}:
                break
            if question == "/help":
                print(HELP + " You can follow up with 'And what about the GPU?' or 'How many slots are free?'")
            elif question == "/reset":
                chat.reset()
                print("Conversation and cached readings cleared.")
            elif len(question) > MAX_QUESTION:
                print(f"Please keep the question to {MAX_QUESTION} characters.")
            elif question:
                print("\n" + chat.respond(question))
        except (EOFError, KeyboardInterrupt):
            print()
            break


if __name__ == "__main__":
    main()
