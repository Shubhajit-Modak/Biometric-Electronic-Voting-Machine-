import customtkinter as ctk
import tkinter as tk
from tkinter import simpledialog, messagebox

import os
import serial
import serial.tools.list_ports

import threading
import time

import database
import theme
import candidate_media
import fingerprint_ops


# ============================================================
# SETTINGS
# ============================================================

PASSWORD = "diby"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

VOTERS_FILE = os.path.join(BASE_DIR, "voters.json")
CANDIDATES_FILE = os.path.join(BASE_DIR, "candidates.json")
VOTES_FILE = os.path.join(BASE_DIR, "votes.json")
VOTED_FILE = os.path.join(BASE_DIR, "voted.json")

SERIAL_BAUD = 9600

# Candidate card media (Admin dashboard)
CAND_PHOTO_BOX = (76, 76)
CAND_SYMBOL_BOX = (56, 56)
CAND_TEXT_WRAP = 175

# Arduino / fingerprint operation timeout
ENROLL_TIMEOUT = 90
DELETE_TIMEOUT = 20
STATUS_TIMEOUT = 5


# ============================================================
# CUSTOMTKINTER SETTINGS
# ============================================================

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# ============================================================
# SERIAL / ARDUINO
# ============================================================

arduino = None
serial_lock = threading.RLock()


def find_arduino_port():
    ports = serial.tools.list_ports.comports()
    for port in ports:
        description = (port.description or "").lower()
        manufacturer = (port.manufacturer or "").lower()
        if (
            "arduino" in description
            or "arduino" in manufacturer
            or "ch340" in description
            or "ch341" in description
            or "usb serial" in description
            or "usb-serial" in description
        ):
            return port.device
    return None


def connect_arduino():
    global arduino
    with serial_lock:
        if arduino is not None and arduino.is_open:
            return True
        port = find_arduino_port()
        if port is None:
            return False
        try:
            arduino = serial.Serial(
                port=port,
                baudrate=SERIAL_BAUD,
                timeout=1,
                write_timeout=3
            )
            time.sleep(2)
            arduino.reset_input_buffer()
            return True
        except Exception as error:
            print("Arduino connection error:", error)
            arduino = None
            return False


def close_arduino():
    global arduino
    with serial_lock:
        try:
            if arduino is not None and arduino.is_open:
                arduino.close()
        except Exception:
            pass
        arduino = None


def clear_serial_input():
    global arduino
    if arduino is None or not arduino.is_open:
        return
    try:
        arduino.reset_input_buffer()
    except Exception:
        pass


def send_command(command):
    global arduino
    if arduino is None or not arduino.is_open:
        return False
    try:
        arduino.write((command + "\n").encode("utf-8"))
        arduino.flush()
        return True
    except Exception as error:
        print("Serial write error:", error)
        return False


def read_serial_line(timeout=1):
    global arduino
    if arduino is None or not arduino.is_open:
        return None
    try:
        old_timeout = arduino.timeout
        arduino.timeout = timeout
        line = arduino.readline().decode("utf-8", errors="ignore").strip()
        arduino.timeout = old_timeout
        if line:
            print("Arduino:", line)
        return line
    except Exception as error:
        print("Serial read error:", error)
        return None


# Serial operations handed to fingerprint_ops (enrollment / deletion logic).
serial_io = fingerprint_ops.SerialIO(
    ensure=connect_arduino,
    clear=clear_serial_input,
    send=send_command,
    readline=read_serial_line,
    reset=close_arduino,
)


# ============================================================
# SHARED DATABASE LAYER
# ============================================================

# All JSON reads and writes go through database.py.
# The wrappers keep the existing admin UI code compatible while
# ensuring admin.py and the voter/ECI modules use the same data layer.

def load_json(filename, default):
    file_name = os.path.basename(filename).lower()

    try:
        if file_name == "voters.json":
            return database.get_voters()
        if file_name == "candidates.json":
            return database.get_candidates()
        if file_name == "votes.json":
            return database.get_votes()
        if file_name == "voted.json":
            return database.get_voted()

        raise ValueError(f"Unsupported database file: {filename}")

    except Exception as error:
        print(f"Database read error ({file_name}): {error}")
        return default


def save_json(filename, data):
    file_name = os.path.basename(filename).lower()

    try:
        if file_name == "voters.json":
            result = database.save_voters(data)
        elif file_name == "candidates.json":
            result = database.save_candidates(data)
        elif file_name == "votes.json":
            result = database.save_votes(data)
        elif file_name == "voted.json":
            result = database.save_voted(data)
        else:
            raise ValueError(f"Unsupported database file: {filename}")

        # Some database implementations return None on success;
        # an explicit False is treated as a failed write.
        return result is not False

    except Exception as error:
        print(f"Database write error ({file_name}): {error}")
        return False


def load_voters():
    return load_json(VOTERS_FILE, {})


def save_voters(voters):
    return save_json(VOTERS_FILE, voters)


def get_used_fingerprint_ids():
    # Every fingerprint slot owned by a voter - first AND second fingerprint.
    used = set()
    for voter in load_voters().values():
        for fp_id in database.voter_fingerprint_ids(voter):
            if 1 <= fp_id <= 127:
                used.add(fp_id)
    return used


def get_next_fingerprint_ids(count=2):
    """The lowest ``count`` free sensor slots (empty list if not enough)."""
    return fingerprint_ops.next_free_ids(get_used_fingerprint_ids(), count)


def get_next_fingerprint_id():
    ids = fingerprint_ops.next_free_ids(get_used_fingerprint_ids(), 1)
    return ids[0] if ids else None


# ============================================================
# MAIN WINDOW
# ============================================================

screen = ctk.CTk()
screen.withdraw()
screen.title("DBVS - Admin Interface")
screen.configure(fg_color="#0b0f14")
screen.option_add("*Font", ("Arial", 15))

screen.protocol("WM_DELETE_WINDOW", lambda: request_exit())
screen.resizable(False, False)
theme.apply_borderless_window(screen, fullscreen=False)


# ============================================================
# PASSWORD
# ============================================================

def ask_password(exit_program=False):
    try:
        entered = theme.ask_borderless_password(
            screen,
            "Password Required",
            "Enter Password:",
        )
    except tk.TclError:
        return

    if entered is None:
        if exit_program:
            return
        try:
            screen.destroy()
        except tk.TclError:
            pass
        return

    if entered == PASSWORD:
        if exit_program:
            close_arduino()
            try:
                screen.destroy()
            except tk.TclError:
                pass
        else:
            theme.apply_borderless_window(screen, fullscreen=False)
            screen.deiconify()
            screen.update_idletasks()
            screen.lift()
            screen.focus_force()
            show_dashboard()
    else:
        messagebox.showerror("Access Denied", "Incorrect password.", parent=screen)
        screen.after(150, lambda: ask_password(exit_program))


# ============================================================
# EXIT / BACK TO MAIN, BUSY FLAGS, THREAD HELPER
# ============================================================

# Set while a fingerprint operation is running on the sensor.
busy = {"enrolling": False, "deleting": False}

ENROLL_BUTTON_TEXT = "ENROLL FINGERPRINTS (2 REQUIRED)"
FP1_IDLE_TEXT = "Fingerprint 1 (e.g. left thumb): Not enrolled"
FP2_IDLE_TEXT = "Fingerprint 2 (e.g. right thumb): Not enrolled"


def request_exit():
    """EXIT / BACK TO MAIN.

    Uses the existing password-protected exit (ask_password(True)). When it
    succeeds this panel closes - releasing the Arduino COM port - and the DBVS
    launcher, which keeps running, shows the main selection screen again.
    """
    if busy["enrolling"] or busy["deleting"]:
        messagebox.showwarning(
            "Operation in progress",
            "A fingerprint operation is still running.\n"
            "Please wait until it has finished before exiting.",
            parent=screen
        )
        return
    ask_password(True)


def call_on_main_thread(func, timeout=600):
    """Run func() on the Tk thread from a worker thread and return its result."""
    done = threading.Event()
    box = {}

    def runner():
        try:
            box["value"] = func()
        except Exception as error:
            box["error"] = error
        finally:
            done.set()

    screen.after(0, runner)
    if not done.wait(timeout):
        return None
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ============================================================
# CONTENT AREA & UTILS
# ============================================================

# Saffron / white / green gradient strips along the top and bottom edge.
# Packed first so they keep their space around the content area.
theme.install_edge_bars(screen, bg="#0b0f14")

content_frame = ctk.CTkFrame(screen, fg_color="transparent")
content_frame.pack(fill="both", expand=True, padx=25, pady=15)


def safe_configure(widget, **kwargs):
    try:
        if widget.winfo_exists():
            widget.configure(**kwargs)
    except tk.TclError:
        pass


def clear_content():
    try:
        for widget in content_frame.winfo_children():
            widget.destroy()
    except tk.TclError:
        pass


# ============================================================
# CHECK SENSOR
# ============================================================

def check_sensor_status(callback):
    def worker():
        result = "NOT_CONNECTED"
        with serial_lock:
            try:
                if not connect_arduino():
                    result = "NOT_CONNECTED"
                else:
                    clear_serial_input()
                    if not send_command("STATUS"):
                        result = "COMMUNICATION_ERROR"
                    else:
                        deadline = time.time() + STATUS_TIMEOUT
                        while time.time() < deadline:
                            response = read_serial_line(0.5)
                            if not response:
                                continue
                            if response == "SENSOR_OK":
                                result = "CONNECTED"
                                break
                            if response == "SENSOR_ERROR":
                                result = "SENSOR_ERROR"
                                break
                        else:
                            result = "NO_RESPONSE"
            except Exception as error:
                print("Status error:", error)
                result = "COMMUNICATION_ERROR"

        screen.after(0, lambda: callback(result))

    threading.Thread(target=worker, daemon=True).start()


# ============================================================
# DASHBOARD (3-COLUMN LAYOUT)
# ============================================================

def show_dashboard():
    clear_content()

    voters = load_voters()
    candidates = load_json(CANDIDATES_FILE, [])
    voted_data = load_json(VOTED_FILE, {})

    # --------------------------------------------------------
    # TOP HEADER (Title Left | Sensor Status Right)
    # --------------------------------------------------------
    header_frame = ctk.CTkFrame(content_frame, fg_color="transparent")
    header_frame.pack(fill="x", pady=(0, 15))

    title_box = ctk.CTkFrame(header_frame, fg_color="transparent")
    title_box.pack(side="left", anchor="w")

    title = theme.GradientText(
        title_box,
        text="DBVS - Doorstep Biometric Voting System",
        font=("Arial", 30, "bold"),
        bg="#0b0f14"
    )
    title.pack(anchor="w")

    subtitle = ctk.CTkLabel(
        title_box,
        text="Admin Panel — Biometric Voter, Candidate & Election Management",
        font=("Arial", 16),
        text_color="#9ca3af"
    )
    subtitle.pack(anchor="w", pady=(2, 0))

    # Top-right corner: EXIT / BACK TO MAIN (sensor status sits to its left)
    exit_button = ctk.CTkButton(
        header_frame,
        text="⌂  EXIT",
        width=96,
        height=34,
        font=("Arial", 13, "bold"),
        corner_radius=8,
        fg_color="#1f2937",
        hover_color="#374151",
        border_width=1,
        border_color="#374151",
        text_color="#e5e7eb",
        command=request_exit
    )
    exit_button.pack(side="right", anchor="ne", padx=(10, 0))

    # Fixed Sensor Panel
    status_card = ctk.CTkFrame(header_frame, fg_color="#151b23", corner_radius=10)
    status_card.pack(side="right", anchor="ne")

    status_label = ctk.CTkLabel(
        status_card,
        text="● Checking sensor...",
        font=("Arial", 13, "bold"),
        text_color="#f59e0b"
    )
    status_label.pack(padx=14, pady=8)

    def status_result(result):
        if result == "CONNECTED":
            safe_configure(
                status_label,
                text="● Sensor Connected",
                text_color="#22c55e"
            )
        elif result == "SENSOR_ERROR":
            safe_configure(
                status_label,
                text="● Sensor Error",
                text_color="#ef4444"
            )
        elif result == "NO_RESPONSE":
            safe_configure(
                status_label,
                text="● Arduino Timeout",
                text_color="#ef4444"
            )
        else:
            safe_configure(
                status_label,
                text="● Sensor Disconnected",
                text_color="#ef4444"
            )

    check_sensor_status(status_result)

    # --------------------------------------------------------
    # MAIN 3-COLUMN CONTAINER
    # --------------------------------------------------------
    columns_frame = ctk.CTkFrame(content_frame, fg_color="transparent")
    columns_frame.pack(fill="both", expand=True)

    columns_frame.columnconfigure(0, weight=4)
    columns_frame.columnconfigure(1, weight=2)
    columns_frame.columnconfigure(2, weight=4)
    columns_frame.rowconfigure(0, weight=1)

    # ========================================================
    # COLUMN 1: VOTER MANAGEMENT
    # ========================================================
    col1 = ctk.CTkFrame(columns_frame, fg_color="#151b23", corner_radius=15)
    col1.grid(row=0, column=0, padx=(0, 10), sticky="nsew")

    ctk.CTkLabel(
        col1,
        text="VOTER MANAGEMENT",
        font=("Arial", 18, "bold"),
        text_color="#ffffff"
    ).pack(pady=(15, 2))

    ctk.CTkLabel(
        col1,
        text=f"Total Registered: {len(voters)}",
        font=("Arial", 13),
        text_color="#3b82f6"
    ).pack(pady=(0, 10))

    scroll_voters = ctk.CTkScrollableFrame(col1, fg_color="transparent")
    scroll_voters.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    if not voters:
        ctk.CTkLabel(
            scroll_voters,
            text="No voters registered.",
            font=("Arial", 14),
            text_color="#9ca3af"
        ).pack(pady=30)
    else:
        for voter_id, voter in voters.items():
            card = ctk.CTkFrame(
                scroll_voters,
                fg_color="#1f2937",
                corner_radius=8
            )
            card.pack(fill="x", pady=4, padx=5)

            v_txt = f"ID: {voter_id}  |  {voter.get('name', 'N/A')}"
            fp_ids = database.voter_fingerprint_ids(voter)
            if len(fp_ids) >= 2:
                fp_txt = "Fingerprint IDs: " + ", ".join(str(i) for i in fp_ids)
                fp_note = f"● {len(fp_ids)} fingerprints registered"
                fp_note_color = "#22c55e"
            elif fp_ids:
                fp_txt = f"Fingerprint ID: {fp_ids[0]}"
                fp_note = "● 1 fingerprint registered"
                fp_note_color = "#f59e0b"
            else:
                fp_txt = "Fingerprint ID: N/A"
                fp_note = "● No fingerprint registered"
                fp_note_color = "#ef4444"

            ctk.CTkLabel(
                card,
                text=v_txt,
                font=("Arial", 14, "bold"),
                text_color="#ffffff"
            ).pack(anchor="w", padx=12, pady=(8, 2))

            ctk.CTkLabel(
                card,
                text=fp_txt,
                font=("Arial", 12),
                text_color="#9ca3af"
            ).pack(anchor="w", padx=12, pady=(0, 0))

            ctk.CTkLabel(
                card,
                text=fp_note,
                font=("Arial", 11, "bold"),
                text_color=fp_note_color
            ).pack(anchor="w", padx=12, pady=(0, 8))

    # Bottom Actions for Voter Management
    voter_actions = ctk.CTkFrame(col1, fg_color="transparent")
    voter_actions.pack(fill="x", padx=12, pady=12, side="bottom")

    ctk.CTkButton(
        voter_actions,
        text="＋ REGISTER ",
        font=("Arial", 13, "bold"),
        fg_color="#2563eb",
        hover_color="#1d4ed8",
        height=40,
        command=show_register
    ).pack(side="left", fill="x", expand=True, padx=(0, 5))

    ctk.CTkButton(
        voter_actions,
        text="- DEREGISTER",
        font=("Arial", 13, "bold"),
        fg_color="#b91c1c",
        hover_color="#991b1b",
        height=40,
        command=show_delete
    ).pack(side="right", fill="x", expand=True, padx=(5, 0))

    # ========================================================
    # COLUMN 2: CANDIDATE MANAGEMENT
    # ========================================================
    col2 = ctk.CTkFrame(columns_frame, fg_color="#151b23", corner_radius=15)
    col2.grid(row=0, column=1, padx=5, sticky="nsew")

    ctk.CTkLabel(
        col2,
        text="CANDIDATE MANAGEMENT",
        font=("Arial", 18, "bold"),
        text_color="#ffffff"
    ).pack(pady=(15, 2))

    ctk.CTkLabel(
        col2,
        text=f"Total Candidates: {len(candidates)}",
        font=("Arial", 13),
        text_color="#22c55e"
    ).pack(pady=(0, 10))

    scroll_cand = ctk.CTkScrollableFrame(col2, fg_color="transparent")
    scroll_cand.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    if not candidates:
        ctk.CTkLabel(
            scroll_cand,
            text="No candidates configured.",
            font=("Arial", 14),
            text_color="#9ca3af"
        ).pack(pady=30)
    else:
        for c in candidates:
            card = ctk.CTkFrame(
                scroll_cand,
                fg_color="#1f2937",
                corner_radius=8
            )
            card.pack(fill="x", pady=5, padx=5)

            # Photograph and party symbol come from THIS candidate's own
            # record (photo / symbol fields of candidates.json), so every
            # candidate shows their own images - including after an Edit.
            media_row = ctk.CTkFrame(card, fg_color="transparent")
            media_row.pack(fill="x", padx=10, pady=(10, 4))

            photo_box = ctk.CTkFrame(
                media_row,
                width=CAND_PHOTO_BOX[0] + 8,
                height=CAND_PHOTO_BOX[1] + 8,
                fg_color="#111827",
                corner_radius=8
            )
            photo_box.pack(side="left")
            photo_box.pack_propagate(False)

            candidate_photo = candidate_media.load_photo(
                c.get("photo"), CAND_PHOTO_BOX
            )
            if candidate_photo is not None:
                photo_label = ctk.CTkLabel(
                    photo_box, text="", image=candidate_photo
                )
                photo_label.image = candidate_photo
                photo_label.place(relx=0.5, rely=0.5, anchor="center")
            else:
                ctk.CTkLabel(
                    photo_box,
                    text="NO PHOTO",
                    font=("Arial", 10),
                    text_color="#9ca3af"
                ).place(relx=0.5, rely=0.5, anchor="center")

            symbol_box = ctk.CTkFrame(
                media_row,
                width=CAND_SYMBOL_BOX[0] + 8,
                height=CAND_PHOTO_BOX[1] + 8,
                fg_color="#111827",
                corner_radius=8
            )
            symbol_box.pack(side="right")
            symbol_box.pack_propagate(False)

            symbol_image = candidate_media.load_symbol_image(
                c.get("symbol"), CAND_SYMBOL_BOX
            )
            if symbol_image is not None:
                symbol_label = ctk.CTkLabel(
                    symbol_box, text="", image=symbol_image
                )
                symbol_label.image = symbol_image
                symbol_label.place(relx=0.5, rely=0.5, anchor="center")
            else:
                # The symbol is a character/emoji rather than an image file.
                ctk.CTkLabel(
                    symbol_box,
                    text=str(c.get("symbol") or "❔"),
                    font=("Arial", 34)
                ).place(relx=0.5, rely=0.5, anchor="center")

            ctk.CTkLabel(
                card,
                text=f"ID: {c.get('id')}  |  {c.get('name')}",
                font=("Arial", 14, "bold"),
                text_color="#ffffff",
                anchor="w",
                justify="left",
                wraplength=CAND_TEXT_WRAP
            ).pack(anchor="w", padx=12)

            ctk.CTkLabel(
                card,
                text=f"Party: {c.get('party')}",
                font=("Arial", 12),
                text_color="#60a5fa",
                anchor="w",
                justify="left",
                wraplength=CAND_TEXT_WRAP
            ).pack(anchor="w", padx=12, pady=(0, 10))

    # Bottom Actions for Candidate Management
    cand_actions = ctk.CTkFrame(col2, fg_color="transparent")
    cand_actions.pack(fill="x", padx=12, pady=12, side="bottom")

    ctk.CTkButton(
        cand_actions,
        text="ADD",
        font=("Arial", 13, "bold"),
        fg_color="#16a34a",
        hover_color="#15803d",
        height=40,
        command=lambda: open_candidate_form()
    ).pack(side="left", fill="x", expand=True, padx=(0, 4))

    ctk.CTkButton(
        cand_actions,
        text="EDIT",
        font=("Arial", 13, "bold"),
        fg_color="#2563eb",
        hover_color="#1d4ed8",
        height=40,
        command=edit_candidate_by_query
    ).pack(side="left", fill="x", expand=True, padx=4)

    ctk.CTkButton(
        cand_actions,
        text="DELETE",
        font=("Arial", 13, "bold"),
        fg_color="#dc2626",
        hover_color="#b91c1c",
        height=40,
        command=delete_candidate_by_query
    ).pack(side="left", fill="x", expand=True, padx=(4, 0))

    # ========================================================
    # COLUMN 3: CASTED VOTERS INFO
    # ========================================================
    col3 = ctk.CTkFrame(columns_frame, fg_color="#151b23", corner_radius=15)
    col3.grid(row=0, column=2, padx=(10, 0), sticky="nsew")

    ctk.CTkLabel(
        col3,
        text="CASTED VOTERS INFO",
        font=("Arial", 18, "bold"),
        text_color="#ffffff"
    ).pack(pady=(15, 2))

    ctk.CTkLabel(
        col3,
        text=f"Votes Casted: {len(voted_data)}",
        font=("Arial", 13),
        text_color="#f59e0b"
    ).pack(pady=(0, 10))

    scroll_voted = ctk.CTkScrollableFrame(col3, fg_color="transparent")
    scroll_voted.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    if not voted_data:
        ctk.CTkLabel(
            scroll_voted,
            text="No casted votes recorded.",
            font=("Arial", 14),
            text_color="#9ca3af"
        ).pack(pady=30)
    else:
        for voter_id, details in voted_data.items():
            card = ctk.CTkFrame(
                scroll_voted,
                fg_color="#1f2937",
                corner_radius=8
            )
            card.pack(fill="x", pady=4, padx=5)

            name = details.get("name", "Unknown")
            fp_id = details.get("fingerprint_id", "N/A")

            ctk.CTkLabel(
                card,
                text=f"Voter ID: {voter_id}",
                font=("Arial", 14, "bold"),
                text_color="#ffffff"
            ).pack(anchor="w", padx=12, pady=(8, 2))

            ctk.CTkLabel(
                card,
                text=f"Name: {name}  |  FP ID: {fp_id}",
                font=("Arial", 12),
                text_color="#9ca3af"
            ).pack(anchor="w", padx=12, pady=(0, 8))

    # Bottom Actions for Casted Voters Info
    voted_actions = ctk.CTkFrame(col3, fg_color="transparent")
    voted_actions.pack(fill="x", padx=12, pady=12, side="bottom")

    ctk.CTkButton(
        voted_actions,
        text="⚠️ RESET ALL VOTED & VOTES DATA",
        font=("Arial", 13, "bold"),
        fg_color="#dc2626",
        hover_color="#b91c1c",
        height=40,
        command=reset_all_data
    ).pack(fill="x")


# ============================================================
# CANDIDATE FORM & DELETE ACTIONS
# ============================================================

def open_candidate_form(candidate=None):
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Edit Candidate" if candidate else "Add Candidate")
    dialog.geometry("500x520")
    dialog.transient(screen)
    dialog.grab_set()

    ctk.CTkLabel(
        dialog,
        text="EDIT CANDIDATE DETAILS" if candidate else "ADD NEW CANDIDATE",
        font=("Arial", 18, "bold")
    ).pack(pady=15)

    entries = {}
    fields = [
        ("id", "Candidate ID"),
        ("name", "Candidate Name"),
        ("party", "Party Name"),
        ("photo", "Photo Path (candidates/...)"),
        ("symbol", "Party Symbol (emoji or image path)")
    ]

    for key, lbl_text in fields:
        ctk.CTkLabel(
            dialog,
            text=lbl_text,
            font=("Arial", 13)
        ).pack(anchor="w", padx=40, pady=(5, 0))

        entry = ctk.CTkEntry(dialog, width=420, height=35)
        entry.pack(padx=40, pady=(0, 8))

        if candidate:
            entry.insert(0, str(candidate.get(key, "")))

        entries[key] = entry

    # LOCK ID and NAME when editing existing candidate
    if candidate:
        entries["id"].configure(
            state="disabled",
            fg_color="#1f2937",
            text_color="#9ca3af"
        )
        entries["name"].configure(
            state="disabled",
            fg_color="#1f2937",
            text_color="#9ca3af"
        )

    def save():
        candidates = load_json(CANDIDATES_FILE, [])

        if candidate:
            cid = candidate["id"]
            for c in candidates:
                if c["id"] == cid:
                    c["party"] = entries["party"].get().strip()
                    c["photo"] = entries["photo"].get().strip()
                    c["symbol"] = entries["symbol"].get().strip()
                    break
        else:
            try:
                cid = int(entries["id"].get().strip())
            except ValueError:
                messagebox.showerror(
                    "Error",
                    "Candidate ID must be a valid integer.",
                    parent=dialog
                )
                return

            name = entries["name"].get().strip()
            if not name:
                messagebox.showerror(
                    "Error",
                    "Candidate Name cannot be empty.",
                    parent=dialog
                )
                return

            new_cand = {
                "id": cid,
                "name": name,
                "party": entries["party"].get().strip(),
                "photo": entries["photo"].get().strip(),
                "symbol": entries["symbol"].get().strip()
            }
            candidates.append(new_cand)

            # Auto-initialize votes.json entry
            votes = load_json(VOTES_FILE, {})
            votes[f"candidate{cid}"] = 0
            save_json(VOTES_FILE, votes)

        save_json(CANDIDATES_FILE, candidates)
        dialog.destroy()
        show_dashboard()

    ctk.CTkButton(
        dialog,
        text="SAVE CHANGES",
        font=("Arial", 15, "bold"),
        fg_color="#16a34a",
        width=420,
        height=40,
        command=save
    ).pack(pady=15)


def find_candidate_by_id_or_name(action):
    query = simpledialog.askstring(
        f"{action} Candidate",
        "Enter Candidate ID or exact Candidate Name:",
        parent=screen
    )

    if query is None:
        return None

    query = query.strip()
    if not query:
        messagebox.showwarning(
            "Missing Information",
            "Enter a Candidate ID or name.",
            parent=screen
        )
        return None

    candidates = load_json(CANDIDATES_FILE, [])
    search_value = query.casefold()

    # Check ID first; if no ID matches, search by exact name.
    matches = [
        candidate for candidate in candidates
        if str(candidate.get("id", "")).strip().casefold() == search_value
    ]

    if not matches:
        matches = [
            candidate for candidate in candidates
            if str(candidate.get("name", "")).strip().casefold() == search_value
        ]

    if not matches:
        messagebox.showerror(
            "Candidate Not Found",
            f"No candidate found for: {query}",
            parent=screen
        )
        return None

    if len(matches) > 1:
        messagebox.showwarning(
            "Multiple Matches",
            "More than one candidate matches. Please enter the Candidate ID.",
            parent=screen
        )
        return None

    return matches[0]


def edit_candidate_by_query():
    candidate = find_candidate_by_id_or_name("Edit")
    if candidate is not None:
        open_candidate_form(candidate)


def delete_candidate_by_query():
    candidate = find_candidate_by_id_or_name("Delete")
    if candidate is not None:
        delete_candidate(candidate)


def delete_candidate(candidate):
    if messagebox.askyesno(
        "Confirm Delete",
        f"Delete {candidate.get('name')} (ID: {candidate.get('id')})?"
    ):
        candidates = load_json(CANDIDATES_FILE, [])
        candidates = [
            c for c in candidates
            if c["id"] != candidate["id"]
        ]
        save_json(CANDIDATES_FILE, candidates)

        # Clean votes.json key
        votes = load_json(VOTES_FILE, {})
        key = f"candidate{candidate['id']}"
        if key in votes:
            del votes[key]
            save_json(VOTES_FILE, votes)

        show_dashboard()


def reset_all_data():
    confirm = messagebox.askyesno(
        "⚠️ WARNING: RESET ALL ELECTION DATA",
        "This will permanently clear the list of people who voted & nullify the Votes Counted after casting . Continue?"
    )
    if confirm:
        # 1. Clear voted.json
        save_json(VOTED_FILE, {})

        # 2. Reset votes.json to 0
        votes = load_json(VOTES_FILE, {})
        for k in votes:
            votes[k] = 0
        save_json(VOTES_FILE, votes)

        # 3. Clear voted flags in voters.json
        # voters = load_voters()
        # for v in voters.values():
        #     v["has_voted"] = False
        #     v["voted"] = False
        # save_voters(voters)

        messagebox.showinfo("Success", "All election data has been reset.")
        show_dashboard()


# ============================================================
# REGISTER VOTER VIEW
# ============================================================

def show_register():
    clear_content()

    title = theme.GradientText(
        content_frame,
        text="REGISTER NEW VOTER",
        font=("Arial", 30, "bold"),
        bg="#0b0f14"
    )
    title.pack(pady=(20, 5))

    subtitle = ctk.CTkLabel(
        content_frame,
        text="Enter voter details and enroll TWO different fingerprints",
        font=("Arial", 16),
        text_color="#9ca3af"
    )
    subtitle.pack(pady=(0, 20))

    form = ctk.CTkFrame(
        content_frame,
        width=600,
        corner_radius=15,
        fg_color="#151b23"
    )
    form.pack(pady=5)

    ctk.CTkLabel(
        form,
        text="Voter ID",
        font=("Arial", 16, "bold")
    ).pack(anchor="w", padx=40, pady=(25, 5))

    voter_id_entry = ctk.CTkEntry(
        form,
        width=500,
        height=45,
        placeholder_text="Enter Voter ID"
    )
    voter_id_entry.pack(padx=40, pady=(0, 12))

    ctk.CTkLabel(
        form,
        text="Voter Name",
        font=("Arial", 16, "bold")
    ).pack(anchor="w", padx=40, pady=(5, 5))

    name_entry = ctk.CTkEntry(
        form,
        width=500,
        height=45,
        placeholder_text="Enter full name"
    )
    name_entry.pack(padx=40, pady=(0, 15))

    # Main instruction line (tells the administrator what to do right now).
    fingerprint_status = ctk.CTkLabel(
        form,
        text="Fingerprints: Not enrolled",
        font=("Arial", 16, "bold"),
        text_color="#f59e0b",
        wraplength=500
    )
    fingerprint_status.pack(pady=(5, 6), padx=40)

    # One status line per fingerprint, so it is always clear which one
    # is being enrolled.
    fp1_label = ctk.CTkLabel(
        form,
        text=FP1_IDLE_TEXT,
        font=("Arial", 14),
        text_color="#9ca3af"
    )
    fp1_label.pack(pady=(0, 2))

    fp2_label = ctk.CTkLabel(
        form,
        text=FP2_IDLE_TEXT,
        font=("Arial", 14),
        text_color="#9ca3af"
    )
    fp2_label.pack(pady=(0, 10))

    enrollment_running = {"value": False}

    def reset_fingerprint_labels():
        safe_configure(fp1_label, text=FP1_IDLE_TEXT, text_color="#9ca3af")
        safe_configure(fp2_label, text=FP2_IDLE_TEXT, text_color="#9ca3af")

    def enroll():
        if enrollment_running["value"]:
            return

        voter_id = voter_id_entry.get().strip()
        name = name_entry.get().strip()

        if not voter_id or not name:
            messagebox.showwarning(
                "Missing Information",
                "Please enter both Voter ID and Name."
            )
            return

        try:
            voters = database.get_voters()
        except database.DatabaseError as error:
            messagebox.showerror(
                "Database Error",
                f"The voter database could not be read:\n{error}\n\n"
                "Registration was stopped so that no voter data is overwritten."
            )
            return

        if voter_id in voters:
            messagebox.showerror(
                "Duplicate Voter ID",
                "This Voter ID is already registered."
            )
            return

        # Every voter needs TWO free fingerprint slots on the sensor.
        fp_ids = get_next_fingerprint_ids(2)
        if len(fp_ids) < 2:
            messagebox.showerror(
                "Fingerprint Storage Full",
                "Two free fingerprint IDs are needed to register a voter, "
                "but fewer than two are available."
            )
            return

        first_id, second_id = fp_ids

        enrollment_running["value"] = True
        busy["enrolling"] = True
        reset_fingerprint_labels()
        safe_configure(
            fingerprint_button,
            state="disabled",
            text="ENROLLING..."
        )
        safe_configure(
            fingerprint_status,
            text="Preparing fingerprint sensor...",
            text_color="#f59e0b"
        )

        threading.Thread(
            target=perform_enrollment,
            args=(first_id, second_id, voter_id, name),
            daemon=True
        ).start()

    def show_progress(stage, event, first_id, second_id):
        """Update the on-screen instructions (runs on the Tk thread)."""
        ordinal = "first" if stage == 1 else "second"
        label = fp1_label if stage == 1 else fp2_label
        slot_id = first_id if stage == 1 else second_id
        header = f"FINGERPRINT {stage} OF 2"

        if event in ("begin", "place"):
            text = f"👉 {header}: Place your {ordinal} finger on the sensor."
            if stage == 2:
                text = (
                    f"👉 {header}: Place your second finger on the sensor "
                    "(it must be a DIFFERENT finger)."
                )
            safe_configure(fingerprint_status, text=text, text_color="#3b82f6")
            safe_configure(
                label,
                text=f"Fingerprint {stage}: Waiting for finger...",
                text_color="#3b82f6"
            )
        elif event == "image":
            safe_configure(
                fingerprint_status,
                text=f"✓ {header}: Fingerprint image captured.",
                text_color="#22c55e"
            )
        elif event == "checking":
            safe_configure(
                fingerprint_status,
                text=f"{header}: Checking whether this fingerprint is already registered...",
                text_color="#f59e0b"
            )
        elif event == "new":
            safe_configure(
                fingerprint_status,
                text=f"{header}: New fingerprint detected. Continue enrollment...",
                text_color="#22c55e"
            )
        elif event == "remove":
            safe_configure(
                fingerprint_status,
                text=f"☝ {header}: Remove your finger.",
                text_color="#f59e0b"
            )
        elif event == "place_same":
            safe_configure(
                fingerprint_status,
                text=f"👉 {header}: Place the SAME {ordinal} finger again.",
                text_color="#3b82f6"
            )
        elif event == "model":
            safe_configure(
                fingerprint_status,
                text=f"{header}: Creating fingerprint model...",
                text_color="#f59e0b"
            )
        elif event == "retry":
            safe_configure(
                fingerprint_status,
                text=f"{header}: Trying the second fingerprint again...",
                text_color="#f59e0b"
            )
        elif event == "done":
            safe_configure(
                label,
                text=f"✓ Fingerprint {stage}: Enrolled (sensor ID {slot_id})",
                text_color="#22c55e"
            )
            if stage == 1:
                safe_configure(
                    fingerprint_status,
                    text=(
                        "✓ First fingerprint captured successfully.\n"
                        "☝ Remove your finger."
                    ),
                    text_color="#22c55e"
                )
            else:
                safe_configure(
                    fingerprint_status,
                    text="✓ Second fingerprint captured successfully.",
                    text_color="#22c55e"
                )

    def perform_enrollment(first_id, second_id, voter_id, name):
        success = False
        failure_reason = None
        notes = []

        def status(stage, event):
            screen.after(
                0,
                lambda: show_progress(stage, event, first_id, second_id)
            )

        def ask_retry_second(reason):
            def ask():
                return messagebox.askretrycancel(
                    "Second Fingerprint Failed",
                    f"{reason}\n\n"
                    "The first fingerprint was captured successfully.\n\n"
                    "Retry: enroll the second finger again.\n"
                    "Cancel: abandon this registration "
                    "(the first fingerprint will be removed from the sensor).",
                    parent=screen
                )
            return bool(call_on_main_thread(ask))

        def owner_of(fp_id):
            owner = database.find_voter(fp_id)
            if owner is None:
                return None
            return owner.get("voter_id"), owner.get("name", "")

        hooks = fingerprint_ops.DualHooks(
            status=status,
            ask_retry_second=ask_retry_second,
            owner_of=owner_of
        )

        try:
            with serial_lock:
                outcome = fingerprint_ops.run_dual_enrollment(
                    serial_io, first_id, second_id, hooks
                )

                if not outcome.ok:
                    failure_reason = outcome.reason
                    notes.extend(outcome.notes)
                else:
                    # Registration is only complete once BOTH fingerprints
                    # are enrolled AND the voter record has been saved.
                    voters = load_voters()
                    if voter_id in voters:
                        failure_reason = (
                            "This Voter ID was registered while enrollment was running."
                        )
                    else:
                        voters[voter_id] = {
                            "name": name,
                            "fingerprint_id": first_id,
                            "fingerprint_ids": [first_id, second_id]
                        }
                        if save_voters(voters):
                            success = True
                        else:
                            failure_reason = "voters.json could not be saved."

                    if not success:
                        problems = fingerprint_ops.delete_templates(
                            serial_io, [first_id, second_id]
                        )
                        if problems:
                            notes.append(
                                "These fingerprint templates could not be removed from "
                                "the sensor: " + "; ".join(problems)
                            )
                        else:
                            notes.append(
                                "Both fingerprints were removed from the sensor again."
                            )

        except Exception as error:
            print("Enrollment exception:", error)
            failure_reason = f"Communication error:\n{error}"
            close_arduino()

        screen.after(
            0,
            lambda: enrollment_success(first_id, second_id)
            if success
            else enrollment_failed(failure_reason, notes)
        )

    def enrollment_success(first_id, second_id):
        enrollment_running["value"] = False
        busy["enrolling"] = False
        safe_configure(
            fingerprint_button,
            state="disabled",
            text="✓ FINGERPRINTS ENROLLED"
        )
        safe_configure(
            fingerprint_status,
            text="✓ Both fingerprints registered successfully.",
            text_color="#22c55e"
        )
        messagebox.showinfo(
            "Registration Complete",
            "Voter registered successfully.\n\n"
            "Both fingerprints registered successfully.\n\n"
            f"Fingerprint IDs: {first_id} and {second_id}"
        )
        show_dashboard()

    def enrollment_failed(reason, notes):
        enrollment_running["value"] = False
        busy["enrolling"] = False
        reset_fingerprint_labels()
        safe_configure(
            fingerprint_button,
            state="normal",
            text=ENROLL_BUTTON_TEXT
        )
        safe_configure(
            fingerprint_status,
            text="Fingerprints: Registration failed - voter was NOT registered",
            text_color="#ef4444"
        )
        message = str(reason)
        if notes:
            message += "\n\n" + "\n".join(notes)
        messagebox.showerror("Fingerprint Enrollment Failed", message)

    fingerprint_button = ctk.CTkButton(
        form,
        text=ENROLL_BUTTON_TEXT,
        width=500,
        height=50,
        font=("Arial", 15, "bold"),
        command=enroll
    )
    fingerprint_button.pack(padx=40, pady=(0, 20))

    def back_to_dashboard():
        if enrollment_running["value"]:
            messagebox.showinfo(
                "Enrollment in progress",
                "Please wait until fingerprint enrollment has finished."
            )
            return
        show_dashboard()

    ctk.CTkButton(
        form,
        text="BACK TO DASHBOARD",
        width=500,
        height=45,
        fg_color="#374151",
        hover_color="#4b5563",
        command=back_to_dashboard
    ).pack(padx=40, pady=(0, 25))


# ============================================================
# DELETE VOTER VIEW
# ============================================================

def show_delete():
    clear_content()

    title = theme.GradientText(
        content_frame,
        text="DELETE VOTER",
        font=("Arial", 30, "bold"),
        bg="#0b0f14"
    )
    title.pack(pady=(25, 5))

    subtitle = ctk.CTkLabel(
        content_frame,
        text="Search by Voter ID or Name",
        font=("Arial", 16),
        text_color="#9ca3af"
    )
    subtitle.pack(pady=(0, 20))

    search_frame = ctk.CTkFrame(content_frame, fg_color="transparent")
    search_frame.pack(pady=10)

    search_entry = ctk.CTkEntry(
        search_frame,
        width=450,
        height=50,
        placeholder_text="Enter Voter ID or Name"
    )
    search_entry.grid(row=0, column=0, padx=10)

    result_frame = ctk.CTkFrame(
        content_frame,
        width=600,
        height=200,
        corner_radius=15,
        fg_color="#151b23"
    )
    result_frame.pack(pady=25)
    result_frame.pack_propagate(False)

    result_label = ctk.CTkLabel(
        result_frame,
        text="Search for a voter",
        font=("Arial", 18),
        text_color="#9ca3af"
    )
    result_label.pack(expand=True)

    selected_voter = {"id": None}
    deleting = {"value": False}

    def describe_fingerprints(voter):
        ids = database.voter_fingerprint_ids(voter)
        if not ids:
            return "Not assigned"
        if len(ids) == 1:
            return f"{ids[0]}  (1 fingerprint registered)"
        return ", ".join(str(i) for i in ids) + f"  ({len(ids)} fingerprints registered)"

    def search_voter():
        query = search_entry.get().strip().lower()
        if not query:
            return

        voters = load_voters()
        matches = []

        for voter_id, voter in voters.items():
            voter_name = str(voter.get("name", "")).lower()
            if str(voter_id).lower() == query or voter_name == query:
                matches.append((voter_id, voter))

        if not matches:
            selected_voter["id"] = None
            result_label.configure(
                text="No voter found.",
                text_color="#ef4444"
            )
            return

        if len(matches) > 1:
            selected_voter["id"] = None
            result_label.configure(
                text="Multiple voters found. Search by exact Voter ID.",
                text_color="#f59e0b"
            )
            return

        voter_id, voter = matches[0]
        selected_voter["id"] = voter_id
        result_label.configure(
            text=(
                f"Voter ID: {voter_id}\n\n"
                f"Name: {voter.get('name', '')}\n\n"
                f"Fingerprint IDs: {describe_fingerprints(voter)}"
            ),
            text_color="#ffffff"
        )

    def delete_voter():
        if deleting["value"]:
            return

        voter_id = selected_voter["id"]
        if voter_id is None:
            return

        voters = load_voters()
        if voter_id not in voters:
            return

        voter = voters[voter_id]
        fp_ids = database.voter_fingerprint_ids(voter)

        if fp_ids:
            question = (
                f"Delete voter {voter.get('name')}?\n\n"
                f"This also deletes their {len(fp_ids)} registered "
                f"fingerprint(s) (ID {', '.join(str(i) for i in fp_ids)}) "
                "from the sensor."
            )
        else:
            question = (
                f"Delete voter {voter.get('name')}?\n\n"
                "This voter has no fingerprint registered on the sensor, "
                "so only the voter record will be removed."
            )

        if not messagebox.askyesno("Confirm Deletion", question):
            return

        deleting["value"] = True
        busy["deleting"] = True
        delete_button.configure(state="disabled", text="DELETING...")
        threading.Thread(
            target=perform_delete,
            args=(voter_id,),
            daemon=True
        ).start()

    def perform_delete(voter_id):
        success = False
        failure_reason = None
        try:
            with serial_lock:
                # Deletes ONLY this voter's own fingerprint templates (both of
                # them), then removes the voter record.
                success, failure_reason = fingerprint_ops.deregister_voter(
                    serial_io, voter_id, load_voters, save_voters
                )
        except Exception as error:
            failure_reason = str(error)

        if (
            not success
            and failure_reason
            and "not connected" in str(failure_reason).lower()
        ):
            close_arduino()

        screen.after(
            0,
            delete_success
            if success
            else lambda: delete_failed(failure_reason)
        )

    def delete_success():
        deleting["value"] = False
        busy["deleting"] = False
        messagebox.showinfo(
            "Voter Deleted",
            "Voter and all registered fingerprints deleted successfully."
        )
        show_dashboard()

    def delete_failed(reason):
        deleting["value"] = False
        busy["deleting"] = False
        safe_configure(
            delete_button,
            state="normal",
            text="DELETE SELECTED VOTER"
        )
        messagebox.showerror("Deletion Failed", str(reason))

    ctk.CTkButton(
        search_frame,
        text="SEARCH",
        width=150,
        height=50,
        font=("Arial", 15, "bold"),
        command=search_voter
    ).grid(row=0, column=1, padx=10)

    delete_button = ctk.CTkButton(
        content_frame,
        text="DELETE SELECTED VOTER",
        width=400,
        height=55,
        font=("Arial", 16, "bold"),
        fg_color="#b91c1c",
        hover_color="#991b1b",
        command=delete_voter
    )
    delete_button.pack(pady=10)

    def back_to_dashboard():
        if deleting["value"]:
            messagebox.showinfo(
                "Deletion in progress",
                "Please wait until the deletion has finished."
            )
            return
        show_dashboard()

    ctk.CTkButton(
        content_frame,
        text="BACK TO DASHBOARD",
        width=400,
        height=45,
        fg_color="#374151",
        hover_color="#4b5563",
        command=back_to_dashboard
    ).pack(pady=10)


# ============================================================
# EXIT BUTTON & START
# ============================================================

# exit_button = ctk.CTkButton(
#     screen, text="⛔", width=40, height=30, command=lambda: ask_password(True),
#     font=("Arial", 12), fg_color="#991b1b", hover_color="#7f1d1d"
# )
# exit_button.place(relx=0, rely=1, anchor="sw", x=5, y=-5)


screen.after(100, ask_password)
screen.mainloop()