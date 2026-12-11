"""DBVS voter interface.

Fullscreen voter terminal for the Doorstep Biometric Voting System.

The Arduino protocol and shared JSON database API are intentionally kept
compatible with the supplied arduino.ino and database.py.
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import tkinter as tk
import customtkinter as ctk

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

import database
import theme
import candidate_media


# ---------------------------------------------------------------------------
# SETTINGS
# ---------------------------------------------------------------------------

VI_PASSWORD = "karma"
BASE_DIR = Path(__file__).resolve().parent
SERIAL_BAUD = 9600
SERIAL_TIMEOUT = 0.08
SERIAL_RECONNECT_DELAY = 2.0
FINGERPRINT_RETRY_DELAY_MS = 900
KEY_TO_CANDIDATE = {"1": 1, "3": 2, "7": 3, "9": 4}

SELECTING = "SELECTING"
VERIFYING = "VERIFYING"
PROCESSING_RESULT = "PROCESSING_RESULT"
RESETTING = "RESETTING"

STATE_LOGIN = "VOTER_PASSWORD_SCREEN"
STATE_VOTER_ACTIVE = "VOTER_PANEL_ACTIVE"
STATE_EXIT_CONFIRM = "VOTER_EXIT_CONFIRM"
STATE_MAIN_GATEWAY = "MAIN_GATEWAY"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# ---------------------------------------------------------------------------
# APPLICATION STATE AND WORK QUEUES
# ---------------------------------------------------------------------------

screen = ctk.CTk()
screen.withdraw()
screen.title("DBVS - Voter Interface")
screen.configure(fg_color="#080d16")
screen.resizable(False, False)
screen.protocol("WM_DELETE_WINDOW", lambda: None)

# Use Windows-compatible borderless fullscreen (override-redirect + monitor
# dimensions) without combining it with Tk's native -fullscreen or zoomed
# attributes, which conflict on Windows.
theme.apply_borderless_window(screen, fullscreen=True)


def enforce_fullscreen() -> None:
    """Re-apply borderless fullscreen dimensions if needed."""
    if closing:
        return
    theme.apply_borderless_window(screen, fullscreen=True)


def show_initial_window() -> None:
    """Map the laid-out borderless window once and focus the initial entry."""
    if closing:
        return
    theme.apply_borderless_window(screen, fullscreen=True)
    screen.deiconify()
    screen.lift()
    screen.focus_force()
    if (
        ui_state in (STATE_LOGIN, STATE_EXIT_CONFIRM)
        and password_entry is not None
        and password_entry.winfo_exists()
    ):
        password_entry.focus_set()

SCREEN_W = max(1024, screen.winfo_screenwidth())
SCREEN_H = max(700, screen.winfo_screenheight())

app_state = SELECTING
selected_candidate_id: int | None = None
closing = False
serial_connected = False
serial_port_name: str | None = None
speech_failed = pyttsx3 is None
speech_error_reported = pyttsx3 is None

speech_queue: queue.Queue[str | None] = queue.Queue()
speech_event_queue: queue.Queue[tuple[str, str | None]] = queue.Queue()
serial_command_queue: queue.Queue[str | None] = queue.Queue()
serial_event_queue: queue.Queue[tuple] = queue.Queue()
vote_result_queue: queue.Queue[tuple[int, int] | None] = queue.Queue()

worker_stop = threading.Event()
speech_thread: threading.Thread | None = None
serial_thread: threading.Thread | None = None
vote_thread: threading.Thread | None = None

candidate_images: list[Any] = []
card_frames: dict[int, ctk.CTkFrame] = {}
status_label: ctk.CTkLabel | None = None
selection_label: ctk.CTkLabel | None = None
candidate_container: ctk.CTkFrame | None = None
main_view: ctk.CTkFrame | None = None
auth_view: ctk.CTkFrame | None = None
password_entry: ctk.CTkEntry | None = None
password_error_label: ctk.CTkLabel | None = None
ui_state: str = STATE_LOGIN
exit_mode = False
authenticated = False


# ---------------------------------------------------------------------------
# SPEECH WORKER
# ---------------------------------------------------------------------------


def _speak_with_windows_sapi(phrase: str) -> None:
    """Speak one phrase using Windows' built-in SAPI voice engine.

    A short-lived PowerShell process avoids pyttsx3/SAPI COM event-loop
    problems that can cause later announcements to be swallowed on Windows.
    The phrase is sent on stdin, not interpolated into PowerShell source.
    """
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("Windows PowerShell was not found; Windows speech is unavailable.")

    command = (
        "Add-Type -AssemblyName System.Speech; "
        "$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$voice.Rate = 0; "
        "$text = [Console]::In.ReadToEnd(); "
        "if ($text.Length -gt 0) { $voice.Speak($text) }; "
        "$voice.Dispose()"
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        input=phrase,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=60,
        creationflags=creation_flags,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip()
        raise RuntimeError(detail or f"Windows speech process exited with code {completed.returncode}.")


def speech_worker() -> None:
    """Speak every queued announcement, in order, on a dedicated thread.

    Windows uses its built-in SAPI voice in a fresh PowerShell process for
    each utterance. This avoids a pyttsx3 SAPI event loop becoming unusable
    after its first run. Other platforms use a persistent pyttsx3 engine.
    """
    if sys.platform == "win32":
        speech_event_queue.put(("READY", None))
        while not worker_stop.is_set():
            try:
                phrase = speech_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if phrase is None:
                break
            try:
                _speak_with_windows_sapi(phrase)
            except Exception as sapi_error:
                # pyttsx3 is a secondary fallback, not the primary Windows
                # backend. Initialize it on this worker thread only.
                if pyttsx3 is None:
                    speech_event_queue.put(("ERROR", str(sapi_error)))
                    worker_stop.wait(1.0)
                    continue
                try:
                    try:
                        import pythoncom  # supplied by pywin32 when available
                        pythoncom.CoInitialize()
                    except ImportError:
                        pythoncom = None
                    engine = pyttsx3.init()
                    engine.setProperty("rate", 165)
                    engine.say(phrase)
                    engine.runAndWait()
                    engine.stop()
                    if pythoncom is not None:
                        pythoncom.CoUninitialize()
                except Exception as fallback_error:
                    speech_event_queue.put(("ERROR", f"Windows SAPI: {sapi_error}; pyttsx3 fallback: {fallback_error}"))
                    worker_stop.wait(1.0)
        return

    if pyttsx3 is None:
        speech_event_queue.put(("ERROR", "Install pyttsx3 to enable voice announcements on this platform."))
        return

    engine = None
    while not worker_stop.is_set():
        try:
            phrase = speech_queue.get(timeout=0.2)
        except queue.Empty:
            continue
        if phrase is None:
            break
        try:
            if engine is None:
                engine = pyttsx3.init()
                engine.setProperty("rate", 165)
            engine.say(phrase)
            engine.runAndWait()
        except Exception as error:
            speech_event_queue.put(("ERROR", str(error)))
            if engine is not None:
                try:
                    engine.stop()
                except Exception:
                    pass
            engine = None
            # Do not silently discard an utterance after a transient failure.
            if not worker_stop.is_set():
                speech_queue.put(phrase)
                worker_stop.wait(1.0)
    if engine is not None:
        try:
            engine.stop()
        except Exception:
            pass


def speak(phrase: str) -> None:
    """Queue speech without blocking Tkinter or Arduino event processing."""
    if pyttsx3 is None:
        set_status(
            "Voice announcements unavailable. Install pyttsx3 and its system voice dependencies.",
            error=True,
        )
        return
    # Do not gate on speech_failed: the worker can recover from a transient
    # driver failure, and later announcements should remain queued for it.
    speech_queue.put(str(phrase))


def speak_candidate(candidate: dict) -> None:
    name = str(candidate.get("name", "Candidate"))
    party = str(candidate.get("party", "Party not specified"))
    speak(f"{name}. {party}.")


# ---------------------------------------------------------------------------
# SERIAL WORKER
# ---------------------------------------------------------------------------


def find_arduino_port() -> str | None:
    if serial is None:
        return None
    try:
        for port in serial.tools.list_ports.comports():
            description = (port.description or "").lower()
            manufacturer = (port.manufacturer or "").lower()
            if any(token in description or token in manufacturer for token in (
                "arduino", "ch340", "ch341", "usb serial", "usb-serial"
            )):
                return port.device
    except Exception as error:
        serial_event_queue.put(("ERROR", f"Could not enumerate serial ports: {error}"))
    return None


def serial_worker() -> None:
    """Connect, write commands, and read Arduino events off the GUI thread."""
    connection = None
    connected_port = None
    next_scan = 0.0

    while not worker_stop.is_set():
        if connection is None:
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + SERIAL_RECONNECT_DELAY
                if serial is None:
                    serial_event_queue.put(("DEPENDENCY_ERROR", "pyserial is not installed."))
                else:
                    port_name = find_arduino_port()
                    if port_name:
                        try:
                            connection = serial.Serial(
                                port=port_name,
                                baudrate=SERIAL_BAUD,
                                timeout=SERIAL_TIMEOUT,
                                write_timeout=2,
                            )
                            connected_port = port_name
                            # Opening a UNO serial port resets the board.
                            # This delay is deliberately confined to this worker.
                            time.sleep(2)
                            if worker_stop.is_set():
                                break
                            connection.reset_input_buffer()
                            serial_event_queue.put(("CONNECTED", connected_port))
                        except Exception as error:
                            serial_event_queue.put(("DISCONNECTED", f"Arduino connection error: {error}"))
                            try:
                                if connection is not None:
                                    connection.close()
                            except Exception:
                                pass
                            connection = None
                            connected_port = None
            try:
                command = serial_command_queue.get(timeout=0.05)
                if command is None:
                    break
            except queue.Empty:
                continue
            # Commands are only expected after the GUI has received CONNECTED.
            # If the device is disconnected, do not silently replay stale commands.
            continue

        # Process all queued outgoing commands before reading the next event.
        try:
            while True:
                command = serial_command_queue.get_nowait()
                if command is None:
                    worker_stop.set()
                    break
                connection.write((command + "\n").encode("utf-8"))
                connection.flush()
        except queue.Empty:
            pass
        except Exception as error:
            serial_event_queue.put(("DISCONNECTED", f"Arduino command error: {error}"))
            try:
                connection.close()
            except Exception:
                pass
            connection = None
            connected_port = None
            continue

        if worker_stop.is_set():
            break

        try:
            line = connection.readline().decode("utf-8", errors="ignore").strip()
            if line:
                serial_event_queue.put(("LINE", line))
        except Exception as error:
            serial_event_queue.put(("DISCONNECTED", f"Arduino read error: {error}"))
            try:
                connection.close()
            except Exception:
                pass
            connection = None
            connected_port = None
            next_scan = time.monotonic() + 1.0

    if connection is not None:
        try:
            connection.close()
        except Exception:
            pass
    serial_event_queue.put(("WORKER_STOPPED", None))


# ---------------------------------------------------------------------------
# DATABASE / VOTING WORKER
# ---------------------------------------------------------------------------


def vote_worker() -> None:
    """Perform database work away from Tkinter; each queued match is handled once."""
    while not worker_stop.is_set():
        try:
            task = vote_result_queue.get(timeout=0.2)
        except queue.Empty:
            continue
        if task is None:
            break
        fingerprint_id, candidate_id = task
        try:
            voter = database.find_voter(fingerprint_id)
            if voter is None:
                serial_event_queue.put(("VOTE_RESULT", "UNREGISTERED", None))
                continue

            voter_id = str(voter.get("voter_id", ""))
            if not voter_id:
                serial_event_queue.put(("VOTE_RESULT", "DATABASE_ERROR", "Registered voter record has no voter_id."))
                continue

            voted = database.get_voted()
            if voter_id in voted:
                serial_event_queue.put(("VOTE_RESULT", "ALREADY_VOTED", voter.get("name", "This voter")))
                continue

            # record_vote is the authoritative duplicate check and write.
            recorded = database.record_vote(fingerprint_id, candidate_id)
            if not recorded:
                current_voted = database.get_voted()
                if voter_id in current_voted:
                    serial_event_queue.put(("VOTE_RESULT", "ALREADY_VOTED", voter.get("name", "This voter")))
                else:
                    serial_event_queue.put(("VOTE_RESULT", "NOT_RECORDED", "The database did not accept the vote."))
                continue

            serial_event_queue.put(("VOTE_RESULT", "SUCCESS", voter.get("name", "The voter")))
        except database.DatabaseError as error:
            serial_event_queue.put(("VOTE_RESULT", "DATABASE_ERROR", str(error)))
        except Exception as error:
            serial_event_queue.put(("VOTE_RESULT", "DATABASE_ERROR", str(error)))


# ---------------------------------------------------------------------------
# CANDIDATE DATA AND PHOTOGRAPHS
# ---------------------------------------------------------------------------


def get_candidates() -> list[dict]:
    candidates = database.get_candidates()
    candidates.sort(key=lambda item: int(item.get("id", 0)))
    return candidates


def find_candidate(candidate_id: int) -> dict | None:
    for candidate in get_candidates():
        try:
            if int(candidate.get("id")) == int(candidate_id):
                return candidate
        except (TypeError, ValueError):
            continue
    return None


def load_candidate_photo(relative_path: str):
    """Candidate photograph fitted into the card without stretching it."""
    return candidate_media.load_photo(relative_path, (170, 145))


# ---------------------------------------------------------------------------
# GUI HELPERS
# ---------------------------------------------------------------------------


def set_status(message: str, error: bool = False, success: bool = False) -> None:
    if status_label is not None and status_label.winfo_exists():
        color = "#f87171" if error else "#86efac" if success else "#cbd5e1"
        status_label.configure(text=message, text_color=color)


def update_selection_display() -> None:
    if selection_label is None or not selection_label.winfo_exists():
        return
    if selected_candidate_id is None:
        selection_label.configure(text="NO CANDIDATE SELECTED", text_color="#cbd5e1")
    else:
        candidate = find_candidate(selected_candidate_id)
        if candidate:
            selection_label.configure(
                text=f"SELECTED: {candidate.get('name', 'Candidate')}  |  {candidate.get('party', '')}",
                text_color="#86efac",
            )
        else:
            selection_label.configure(text="SELECTED CANDIDATE IS NO LONGER AVAILABLE", text_color="#f87171")


def update_card_highlights() -> None:
    for candidate_id, card in card_frames.items():
        selected = candidate_id == selected_candidate_id
        card.configure(
            border_color="#22c55e" if selected else "#334155",
            border_width=4 if selected else 2,
        )


def refresh_candidate_cards() -> None:
    global candidate_images
    if candidate_container is None:
        return
    for widget in list(candidate_container.winfo_children()):
        widget.destroy()
    card_frames.clear()
    candidate_images = []

    try:
        candidates = get_candidates()
    except Exception as error:
        set_status(f"Cannot load candidates: {error}", error=True)
        return

    if not candidates:
        set_status("No candidates are available in candidates.json.", error=True)
        return

    # Four columns keep the four supplied candidates visible together.
    columns = 4
    for index, candidate in enumerate(candidates):
        try:
            candidate_id = int(candidate.get("id"))
        except (TypeError, ValueError):
            continue

        card = ctk.CTkFrame(
            candidate_container,
            corner_radius=20,
            fg_color="#121c2b",
            border_width=2,
            border_color="#334155",
        )
        row, column = divmod(index, columns)
        card.grid(row=row, column=column, padx=9, pady=9, sticky="nsew")
        card_frames[candidate_id] = card

        ctk.CTkLabel(
            card,
            text=f"CANDIDATE {candidate_id}",
            font=("Arial", 17, "bold"),
            text_color="#93c5fd",
        ).pack(pady=(13, 5))

        symbol_value = candidate.get("symbol", "")
        symbol_image = candidate_media.load_symbol_image(symbol_value, (56, 56))

        photo = load_candidate_photo(str(candidate.get("photo", "")))
        if photo is not None:
            candidate_images.append(photo)
            ctk.CTkLabel(card, text="", image=photo, height=145).pack(pady=4)
        else:
            ctk.CTkLabel(
                card,
                text="?" if symbol_image is not None else str(symbol_value or "?"),
                font=("Arial", 64),
                height=145,
            ).pack(pady=4)

        if symbol_image is not None:
            candidate_images.append(symbol_image)
            ctk.CTkLabel(card, text="", image=symbol_image).pack(pady=(0, 3))
        else:
            ctk.CTkLabel(
                card,
                text=str(symbol_value),
                font=("Arial", 34),
                text_color="#f8fafc",
            ).pack(pady=(0, 3))
        ctk.CTkLabel(
            card,
            text=str(candidate.get("name", "Unnamed candidate")),
            font=("Arial", 20, "bold"),
            text_color="#f8fafc",
            wraplength=max(190, (SCREEN_W // columns) - 65),
        ).pack(pady=3)
        ctk.CTkLabel(
            card,
            text=str(candidate.get("party", "Party not specified")),
            font=("Arial", 17),
            text_color="#cbd5e1",
            wraplength=max(190, (SCREEN_W // columns) - 65),
        ).pack(pady=(0, 13))

    for column in range(columns):
        candidate_container.grid_columnconfigure(column, weight=1, uniform="candidate")
    for row in range((len(candidates) + columns - 1) // columns):
        candidate_container.grid_rowconfigure(row, weight=1, uniform="candidate-row")
    update_selection_display()
    update_card_highlights()


# ---------------------------------------------------------------------------
# VOTING STATE MACHINE
# ---------------------------------------------------------------------------


def clear_selection() -> None:
    global selected_candidate_id
    selected_candidate_id = None
    update_selection_display()
    update_card_highlights()


def select_candidate(candidate_id: int) -> None:
    global selected_candidate_id
    if app_state != SELECTING:
        return
    candidate = find_candidate(candidate_id)
    if candidate is None:
        set_status(f"Candidate {candidate_id} is not present in candidates.json.", error=True)
        return
    selected_candidate_id = candidate_id
    update_selection_display()
    update_card_highlights()
    set_status(f"{candidate.get('name')} selected. Press # to finalize your selection.")
    # Deliberately speak on EVERY key press, including repeated presses.
    speak_candidate(candidate)


def reset_selection(announce: bool = False, message: str = "Selection reset. Please choose your preferred candidate.") -> None:
    clear_selection()
    set_status(message)
    if announce:
        speak("Selection reset. Please choose your preferred candidate.")


def begin_fingerprint_verification() -> None:
    global app_state
    if app_state != SELECTING:
        return
    if selected_candidate_id is None:
        set_status("Please select a candidate before finalizing your vote.", error=True)
        speak("Please select a candidate before finalizing your vote.")
        return
    if not serial_connected:
        set_status("Arduino is not connected. Check its USB connection and wait for reconnection.", error=True)
        return

    candidate = find_candidate(selected_candidate_id)
    if candidate is None:
        set_status("The selected candidate is no longer available. Please select again.", error=True)
        clear_selection()
        return

    speak_candidate(candidate)
    speak("Finalize your vote by providing fingerprint.")
    app_state = VERIFYING
    set_status("Place your finger on the fingerprint sensor. Press * to cancel.")
    serial_command_queue.put("VERIFY")


def cancel_verification_from_keypad() -> None:
    """Enter a safe cancellation barrier; Arduino sends KEY:* then VERIFY_CANCELLED."""
    global app_state
    if app_state == VERIFYING:
        app_state = RESETTING
        clear_selection()
        set_status("Cancelling fingerprint verification. Please wait for Arduino acknowledgement...")
        # arduino.ino already cancels VERIFY when it detects '*', then emits
        # VERIFY_CANCELLED. Sending another command is unnecessary and could
        # race with the Arduino's own keypad cancellation handling.
        return
    if app_state == SELECTING:
        reset_selection(announce=True)


def request_fingerprint_retry(message: str) -> None:
    if app_state != VERIFYING:
        return
    set_status(message + " Place your finger again, or press * to cancel.", error=True)
    screen.after(FINGERPRINT_RETRY_DELAY_MS, restart_fingerprint_if_waiting)


def restart_fingerprint_if_waiting() -> None:
    if app_state != VERIFYING:
        return
    if not serial_connected:
        set_status("Arduino connection was lost. Verification is paused; press * after reconnecting.", error=True)
        return
    serial_command_queue.put("VERIFY")
    set_status("Please place your finger on the sensor again. Press * to cancel.")


def handle_key(key: str) -> None:
    if not authenticated or ui_state != STATE_VOTER_ACTIVE or exit_mode:
        return
    if key in KEY_TO_CANDIDATE:
        select_candidate(KEY_TO_CANDIDATE[key])
    elif key == "*":
        cancel_verification_from_keypad()
    elif key == "#":
        begin_fingerprint_verification()


def handle_vote_result(result: str, detail: Any) -> None:
    global app_state
    if app_state != PROCESSING_RESULT:
        return

    app_state = SELECTING
    clear_selection()

    if result == "UNREGISTERED":
        set_status("Voter is absent in database. Vote is not eligible.", error=True)
        speak("Voter is absent in database. Vote is not eligible.")
    elif result == "ALREADY_VOTED":
        set_status("YOU HAVE ALREADY CAST YOUR VOTE. Your vote cannot be recorded again. Panel reset.", error=True)
        speak("You have already cast your vote. Panel reset.")
    elif result == "SUCCESS":
        set_status("VOTE CAST SUCCESSFULLY. Thank you. The panel is ready for the next voter.", success=True)
        speak("Vote cast successfully. Thank you.")
    elif result == "NOT_RECORDED":
        set_status(f"Vote was not recorded: {detail}", error=True)
    else:
        set_status(f"Database error. Vote was not confirmed: {detail}", error=True)


def process_arduino_line(line: str) -> None:
    global app_state
    if line.startswith("KEY:"):
        key = line.partition(":")[2].strip()
        if key:
            handle_key(key)
        return

    if line.startswith("MATCH:"):
        try:
            fingerprint_id = int(line.split(":", 2)[1])
        except (IndexError, ValueError):
            request_fingerprint_retry("The sensor returned an invalid fingerprint ID.")
            return
        if app_state == VERIFYING and selected_candidate_id is not None:
            # Lock the state before queueing DB work. Repeated MATCH messages
            # cannot enqueue a second write for this verification attempt.
            app_state = PROCESSING_RESULT
            vote_result_queue.put((fingerprint_id, selected_candidate_id))
        return

    if line == "NO_MATCH":
        request_fingerprint_retry("Fingerprint not recognized.")
        return

    if line == "VERIFY_CANCELLED":
        if app_state == RESETTING:
            app_state = SELECTING
            set_status("Fingerprint verification cancelled. Please select a candidate again.")
        elif app_state == VERIFYING:
            app_state = SELECTING
            clear_selection()
            set_status("Fingerprint verification cancelled. Please select a candidate again.")
        return

    if line in ("COMMUNICATION_ERROR", "IMAGE_ERROR", "IMAGE_CONVERSION_ERROR", "VERIFY_ERROR"):
        request_fingerprint_retry(f"Fingerprint sensor reported: {line.replace('_', ' ').lower()}.")
        return

    if line == "READY":
        set_status("Arduino and fingerprint sensor are ready. Voter may select a candidate.")
    elif line == "SENSOR_ERROR":
        set_status("Arduino detected, but fingerprint sensor reported an error.", error=True)
    elif line == "PLACE_FINGER" and app_state == VERIFYING:
        set_status("Place your finger on the fingerprint sensor. Press * to cancel.")


# ---------------------------------------------------------------------------
# EVENT QUEUE POLLING (ALL TK UPDATES OCCUR ON MAIN THREAD)
# ---------------------------------------------------------------------------


def poll_worker_events() -> None:
    global serial_connected, serial_port_name, speech_failed, speech_error_reported
    if closing:
        return

    for _ in range(100):
        try:
            event = serial_event_queue.get_nowait()
        except queue.Empty:
            break

        kind = event[0]
        if kind == "CONNECTED":
            serial_connected = True
            serial_port_name = event[1]
            set_status(f"Arduino connected on {serial_port_name}. Voter may select a candidate.")
        elif kind == "DISCONNECTED":
            serial_connected = False
            serial_port_name = None
            set_status(f"{event[1]} Reconnecting automatically...", error=True)
        elif kind == "DEPENDENCY_ERROR":
            set_status("pyserial is not installed. Install it to communicate with Arduino.", error=True)
        elif kind == "ERROR":
            set_status(str(event[1]), error=True)
        elif kind == "LINE":
            print("Arduino:", event[1])
            process_arduino_line(event[1])
        elif kind == "VOTE_RESULT":
            handle_vote_result(event[1], event[2])

    while True:
        try:
            speech_event = speech_event_queue.get_nowait()
        except queue.Empty:
            break
        if speech_event[0] == "ERROR":
            speech_failed = True
            set_status(
                f"Voice announcements encountered an error: {speech_event[1]}. The speech worker will retry.",
                error=True,
            )
        elif speech_event[0] == "READY":
            speech_failed = False

    screen.after(35, poll_worker_events)


# ---------------------------------------------------------------------------
# PASSWORD SCREENS
# ---------------------------------------------------------------------------


def show_authentication(exit_prompt: bool = False) -> None:
    global auth_view, password_entry, password_error_label, exit_mode, ui_state
    if exit_prompt and not authenticated:
        # Never allow entering exit confirmation from an unauthenticated state.
        exit_prompt = False

    exit_mode = exit_prompt
    ui_state = STATE_EXIT_CONFIRM if exit_prompt else STATE_LOGIN
    _sync_escape_binding()

    if main_view is not None:
        main_view.pack_forget()
    if auth_view is not None:
        auth_view.destroy()

    auth_view = ctk.CTkFrame(screen, fg_color="#080d16")
    auth_view.pack(fill="both", expand=True)

    panel = ctk.CTkFrame(
        auth_view,
        width=min(650, SCREEN_W - 80),
        corner_radius=26,
        fg_color="#121c2b",
        border_width=1,
        border_color="#26364d",
    )
    panel.place(relx=0.5, rely=0.5, anchor="center")
    panel.pack_propagate(False)
    panel.configure(height=min(490, SCREEN_H - 40) if exit_prompt else min(585, SCREEN_H - 40))

    theme.GradientText(
        panel,
        text="DBVS",
        font=("Arial", 24, "bold"),
        bg="#121c2b",
    ).pack(pady=(34 if not exit_prompt else 42, 8))
    ctk.CTkLabel(
        panel,
        text="VOTER PANEL EXIT" if exit_prompt else "DOORSTEP BIOMETRIC VOTING SYSTEM",
        font=("Arial", 27, "bold"),
        text_color="#f8fafc",
        wraplength=560,
    ).pack(padx=25, pady=(0, 12))
    ctk.CTkLabel(
        panel,
        text="Enter the administrator-issued panel password to continue." if exit_prompt else "Secure voter terminal authentication",
        font=("Arial", 16),
        text_color="#94a3b8",
    ).pack(pady=(0, 22 if not exit_prompt else 27))

    ctk.CTkLabel(
        panel,
        text="PASSWORD",
        font=("Arial", 15, "bold"),
        text_color="#cbd5e1",
    ).pack(anchor="w", padx=62, pady=(0, 8))

    password_entry = ctk.CTkEntry(
        panel,
        width=min(500, SCREEN_W - 180),
        height=62,
        font=("Arial", 23),
        show="*",
        placeholder_text="Enter password",
        justify="center",
        corner_radius=12,
    )
    password_entry.pack(padx=45, pady=(0, 10))
    password_entry.bind("<Return>", lambda _event: submit_password())

    password_error_label = ctk.CTkLabel(
        panel,
        text="",
        font=("Arial", 15, "bold"),
        text_color="#f87171",
        wraplength=500,
    )
    password_error_label.pack(pady=(4, 8))

    ctk.CTkButton(
        panel,
        text="UNLOCK VOTER PANEL" if not exit_prompt else "CONFIRM EXIT",
        width=min(500, SCREEN_W - 180),
        height=62,
        font=("Arial", 19, "bold"),
        corner_radius=13,
        fg_color="#2563eb",
        hover_color="#1d4ed8",
        command=submit_password,
    ).pack(padx=45, pady=(8, 10))

    if exit_prompt:
        ctk.CTkButton(
            panel,
            text="CANCEL / RETURN",
            width=min(500, SCREEN_W - 180),
            height=48,
            font=("Arial", 16, "bold"),
            corner_radius=12,
            fg_color="#334155",
            hover_color="#475569",
            command=return_to_voter_panel,
        ).pack(padx=45, pady=(5, 22))
    else:
        ctk.CTkButton(
            panel,
            text="RETURN TO MAIN PANEL",
            width=min(500, SCREEN_W - 180),
            height=48,
            font=("Arial", 16, "bold"),
            corner_radius=12,
            fg_color="#334155",
            hover_color="#475569",
            command=return_to_main_gateway,
        ).pack(padx=45, pady=(4, 10))
        ctk.CTkLabel(
            panel,
            text="Authorized access only",
            font=("Arial", 13),
            text_color="#64748b",
        ).pack(pady=(4, 16))

    password_entry.focus_set()
    screen.after(
        20,
        lambda: password_entry.focus_set()
        if password_entry is not None and password_entry.winfo_exists()
        else None,
    )


def submit_password() -> None:
    global exit_mode, authenticated, ui_state, auth_view, password_entry, password_error_label
    if ui_state not in (STATE_LOGIN, STATE_EXIT_CONFIRM):
        return
    if password_entry is None or not password_entry.winfo_exists():
        return
    entered = password_entry.get()
    if entered != VI_PASSWORD:
        if password_error_label is not None and password_error_label.winfo_exists():
            password_error_label.configure(text="Incorrect password. Please try again.")
        password_entry.delete(0, "end")
        password_entry.focus_set()
        return

    if ui_state == STATE_EXIT_CONFIRM:
        if not authenticated:
            return
        ui_state = STATE_MAIN_GATEWAY
        shutdown()
    else:
        authenticated = True
        exit_mode = False
        ui_state = STATE_VOTER_ACTIVE
        if auth_view is not None:
            auth_view.destroy()
            auth_view = None
        password_entry = None
        password_error_label = None
        if main_view is not None:
            main_view.pack(fill="both", expand=True)
        _sync_escape_binding()
        speak(
            "Welcome to Doorstep Biometric Voting System. Please choose among the candidates to cast your vote."
        )
        if serial is None:
            set_status("pyserial is not installed. Install it to connect the Arduino.", error=True)
        elif pyttsx3 is None:
            set_status("pyttsx3 is not installed. Voice announcements are disabled.", error=True)
        else:
            set_status("Voter panel ready. Waiting for Arduino connection...")


def return_to_main_gateway() -> None:
    """Return from the initial unauthenticated password screen to the DBVS gateway."""
    global ui_state
    if authenticated or ui_state != STATE_LOGIN:
        return
    ui_state = STATE_MAIN_GATEWAY
    shutdown()


def return_to_voter_panel() -> None:
    """Close only the exit password screen and resume the authenticated Voter Panel."""
    global exit_mode, ui_state, auth_view, password_entry, password_error_label
    if not authenticated or ui_state != STATE_EXIT_CONFIRM:
        return
    exit_mode = False
    ui_state = STATE_VOTER_ACTIVE
    if auth_view is not None:
        auth_view.destroy()
        auth_view = None
    password_entry = None
    password_error_label = None
    if main_view is not None and not main_view.winfo_ismapped():
        main_view.pack(fill="both", expand=True)
    _sync_escape_binding()


def request_protected_exit() -> None:
    """Open the password-protected exit screen; only allowed from active Voter Panel."""
    if not authenticated or ui_state != STATE_VOTER_ACTIVE:
        return
    if exit_mode:
        # Do not stack/rebuild the exit password screen if Escape is pressed again.
        return
    if app_state in (VERIFYING, PROCESSING_RESULT, RESETTING):
        set_status("Finish or cancel the current voting attempt before exiting.", error=True)
        return
    show_authentication(exit_prompt=True)


def handle_non_active_escape(_event=None) -> str:
    """Suppress Escape on login and exit confirmation screens without bypassing auth."""
    return "break"


def handle_escape(_event=None) -> str:
    """Escape requests a protected exit only when the authenticated Voter Panel is active."""
    if authenticated and ui_state == STATE_VOTER_ACTIVE:
        request_protected_exit()
    return "break"


def _sync_escape_binding() -> None:
    """Bind Escape to protected exit only while the authenticated Voter Panel is active."""
    screen.unbind_all("<Escape>")
    screen.unbind("<Escape>")
    if authenticated and ui_state == STATE_VOTER_ACTIVE:
        screen.bind_all("<Escape>", handle_escape)
    else:
        screen.bind_all("<Escape>", handle_non_active_escape)


def on_window_close_request() -> None:
    """Route OS close events safely according to the active authentication state."""
    if authenticated and ui_state == STATE_VOTER_ACTIVE:
        request_protected_exit()
    elif not authenticated and ui_state == STATE_LOGIN:
        return_to_main_gateway()


# ---------------------------------------------------------------------------
# SHUTDOWN
# ---------------------------------------------------------------------------


def shutdown() -> None:
    global closing
    if closing:
        return
    closing = True
    worker_stop.set()
    try:
        serial_command_queue.put_nowait(None)
    except Exception:
        pass
    try:
        vote_result_queue.put_nowait(None)
    except Exception:
        pass
    try:
        speech_queue.put_nowait(None)
    except Exception:
        pass

    # Workers use short serial timeouts and daemon threads, so closing the
    # window never waits indefinitely for a device or speech driver.
    try:
        screen.destroy()
    except tk.TclError:
        pass


# ---------------------------------------------------------------------------
# MAIN VOTER INTERFACE
# ---------------------------------------------------------------------------


def build_main_view() -> None:
    global main_view, candidate_container, selection_label, status_label
    main_view = ctk.CTkFrame(screen, fg_color="#080d16")

    header = ctk.CTkFrame(main_view, fg_color="transparent")
    header.pack(fill="x", padx=30, pady=(20, 8))

    theme.GradientText(
        header,
        text="DBVS  |  VOTER PANEL",
        font=("Arial", 30, "bold"),
        bg="#080d16",
    ).pack(side="left")

    ctk.CTkLabel(
        main_view,
        text="Read the candidate details carefully. Use the keypad and follow the four voting steps shown below.",
        font=("Arial", 17),
        text_color="#94a3b8",
        wraplength=SCREEN_W - 100,
    ).pack(pady=(2, 8))

    candidate_container = ctk.CTkFrame(main_view, fg_color="transparent")
    candidate_container.pack(fill="both", expand=True, padx=18, pady=5)

    # Full voter instructions: explicit keypad mapping, action sequence,
    # cancellation behavior, and what happens when verification fails.
    instruction_panel = ctk.CTkFrame(
        main_view, fg_color="#101a29", corner_radius=16,
        border_width=1, border_color="#334155",
    )
    instruction_panel.pack(fill="x", padx=30, pady=(5, 7))
    ctk.CTkLabel(
        instruction_panel,
        text="HOW TO CAST YOUR VOTE — FOLLOW THESE STEPS",
        font=("Arial", 19, "bold"),
        text_color="#93c5fd",
    ).pack(pady=(11, 6))

    steps = ctk.CTkFrame(instruction_panel, fg_color="transparent")
    steps.pack(fill="x", padx=12, pady=(0, 8))
    step_items = (
        ("1  CHOOSE A CANDIDATE", "Press 1, 3, 7 or 9. The selected candidate is highlighted and their name and party are announced. Press a different number to change your choice."),
        ("2  CONFIRM YOUR CHOICE", "When the correct candidate is highlighted, press # once. Fingerprint verification will then begin."),
        ("3  VERIFY YOUR IDENTITY", "When prompted, place either of the two fingers registered with the election office on the fingerprint sensor. If it is not recognized, try again."),
        ("4  CANCEL OR START AGAIN", "Press * to clear your choice or cancel fingerprint verification. Wait for the cancellation message before choosing again."),
    )
    for step_index, (step_title, step_text) in enumerate(step_items):
        step_card = ctk.CTkFrame(steps, fg_color="#172438", corner_radius=10)
        step_card.grid(row=step_index // 2, column=step_index % 2, padx=5, pady=4, sticky="nsew")
        ctk.CTkLabel(
            step_card, text=step_title, font=("Arial", 15, "bold"),
            text_color="#86efac", anchor="w",
        ).pack(fill="x", padx=11, pady=(8, 3))
        ctk.CTkLabel(
            step_card, text=step_text, font=("Arial", 14),
            text_color="#e2e8f0", wraplength=max(300, (SCREEN_W // 2) - 105),
            justify="left", anchor="w",
        ).pack(fill="x", padx=11, pady=(0, 9))
        steps.grid_columnconfigure(step_index % 2, weight=1, uniform="instruction")

    ctk.CTkLabel(
        instruction_panel,
        text="KEY GUIDE   1 = Candidate 1    3 = Candidate 2    7 = Candidate 3    9 = Candidate 4    * = Cancel / Reset    # = Confirm",
        font=("Arial", 14, "bold"), text_color="#fbbf24",
        wraplength=SCREEN_W - 110,
    ).pack(padx=12, pady=(0, 5))
    ctk.CTkLabel(
        instruction_panel,
        text="IMPORTANT: Each registered voter may cast only one vote. Unregistered voters and voters who have already voted will be rejected. A successful vote is confirmed on this screen.",
        font=("Arial", 13), text_color="#cbd5e1",
        wraplength=SCREEN_W - 110, justify="center",
    ).pack(padx=12, pady=(0, 10))

    selection_panel = ctk.CTkFrame(main_view, fg_color="#111c2b", corner_radius=15)
    selection_panel.pack(fill="x", padx=30, pady=(7, 7))
    selection_label = ctk.CTkLabel(
        selection_panel,
        text="NO CANDIDATE SELECTED",
        font=("Arial", 21, "bold"),
        text_color="#cbd5e1",
        wraplength=SCREEN_W - 100,
    )
    selection_label.pack(pady=(12, 6))

    ctk.CTkLabel(
        selection_panel,
        text="KEYPAD     1 → CANDIDATE 1       3 → CANDIDATE 2       7 → CANDIDATE 3       9 → CANDIDATE 4       * → RESET       # → FINALIZE",
        font=("Arial", 15, "bold"),
        text_color="#cbd5e1",
        wraplength=SCREEN_W - 100,
    ).pack(padx=12, pady=(2, 12))

    status_panel = ctk.CTkFrame(main_view, fg_color="#172033", corner_radius=12)
    status_panel.pack(fill="x", padx=30, pady=(0, 18))
    status_label = ctk.CTkLabel(
        status_panel,
        text="Enter password to begin.",
        font=("Arial", 16, "bold"),
        text_color="#cbd5e1",
        wraplength=SCREEN_W - 100,
    )
    status_label.pack(padx=16, pady=13)

    refresh_candidate_cards()


# ---------------------------------------------------------------------------
# STARTUP
# ---------------------------------------------------------------------------


def start_workers() -> None:
    global speech_thread, serial_thread, vote_thread
    if pyttsx3 is not None:
        speech_thread = threading.Thread(target=speech_worker, name="DBVS-Speech", daemon=True)
        speech_thread.start()
    serial_thread = threading.Thread(target=serial_worker, name="DBVS-Serial", daemon=True)
    serial_thread.start()
    vote_thread = threading.Thread(target=vote_worker, name="DBVS-VoteDB", daemon=True)
    vote_thread.start()


# Saffron / white / green gradient strips along the top and bottom edge.
# Packed before any view so they keep their space.
theme.install_edge_bars(screen, bg="#080d16", height=10)

build_main_view()
start_workers()
show_authentication(exit_prompt=False)
screen.protocol("WM_DELETE_WINDOW", on_window_close_request)
screen.after_idle(show_initial_window)
screen.after(250, enforce_fullscreen)
screen.after(35, poll_worker_events)
screen.mainloop()
